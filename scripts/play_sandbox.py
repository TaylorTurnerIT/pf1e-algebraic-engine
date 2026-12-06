#!/usr/bin/env python3
"""
PF1e Whole-System v3.0 Interactive Tabletop Sandbox & Roguelike Dungeon Server.

Run locally:
    .venv/bin/python scripts/play_sandbox.py
Then open http://127.0.0.1:8765 in a browser.

Supports three live modes powered by all 39,156 PF1e documents on disk:
  1. Skirmish Mode: 8 boss presets + search across 2,925 Bestiary & 10,387 Statblock-Library actors
     + live algebraic composition of 198 official Monster Templates (Advanced, Fiendish, Giant, Lich, ...).
  2. Custom 12-Class Party + Algebraic WBL Gear Optimizer: Pick any 4 classes (Fighter, Rogue, Cleric,
     Wizard, Paladin, Barbarian, Magus, Alchemist, Ranger, Witch, Inquisitor, Monk), Levels 3-12,
     equipped by BonusLedger Semilattice WBL Knapsack (zero wasted overlapping bonuses).
  3. 4-Room PF1e Roguelike Dungeon Run: Persistent HP, spell slots, Wand of Cure Light Wounds charges,
     live hidden Traps & Haunts, and between-room Wondrous Loot drafting.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import numpy as np

REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from engine.belief import BeliefBoardV2
from engine.pf1_ingest import build_lv6_party_v2, find_creature, load_bestiary_v2
from engine.sim import (
    _apply_damage_and_emit,
    _broadcast_event,
    _check_spell_defenses,
    _check_spell_interrupt,
    _place_team,
    _resolve_single_attack,
    _trigger_aoos,
    apply_polymorph_to_unit,
    spawn_summon_units,
)
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    aoe_affected_tiles,
    can_melee_reach,
    dijkstra_move_map,
    find_best_terrain_v2,
    has_cover,
    is_flanking_v2,
    unit_dist_3d,
)
from engine.tactical_ai import V2TacticalController, _describe_action
from engine.types import (
    ActionV2,
    ActiveBuff,
    AoESpec,
    CombatEvent,
    CreatureV2,
    TileModifier,
    UnitV2,
)
from pf1_sys.adventuring_day import DungeonTrap, resolve_room_traps
from pf1_sys.builder_optimizer import (
    CLASS_PROFILES,
    build_hero_v3,
    build_optimized_party,
    optimize_gear_loadout,
)
from pf1_sys.campaign_runner import (
    AP_CATALOG,
    build_ap_campaign_rooms,
    build_campaign_party_for_level,
)
from pf1_sys.feats_prestige import (
    PRESTIGE_CLASSES,
    build_prestige_hero,
    compile_multiclass_hero,
)
from pf1_sys.rules_compiler import (
    BonusLedger,
    PF1SystemIndex,
    apply_template,
    compile_statblock_to_creature,
    eval_pf1_formula,
)

PRESETS: Dict[str, Dict[str, Any]] = {
    "drider_troll_wolf": {
        "title": "Drider + Troll + Dire Wolf (Pillared Chamber)",
        "monsters": ["Drider", "Troll", "Dire Wolf"],
        "walls": [[5, 3], [5, 4], [6, 8], [6, 9]],
        "objectives": [[6, 5], [6, 6]],
        "desc": "Large 2x2 squad: SR 18, Web, Invisibility, Regen 5 (Acid/Fire), and Free Trip.",
    },
    "brine_dragon": {
        "title": "Young Brine Dragon (Open Sanctuary)",
        "monsters": ["Young Brine Dragon"],
        "walls": [[5, 2], [5, 3], [5, 8], [5, 9]],
        "objectives": [[6, 5]],
        "desc": "CR 7 Flyer: 60-ft Acid Line Breath, Obscuring Mist, Acid Immunity, and 3D altitude.",
    },
    "bralani_pair": {
        "title": "2x Bralani Azata (Celestial Skirmish)",
        "monsters": ["Bralani Azata", "Bralani Azata"],
        "walls": [[4, 5], [7, 5]],
        "objectives": [],
        "desc": "DR 10/Cold Iron, SR 17, Blur/Mirror Image Epoch-TMS shifts, Healing, Lightning Bolt.",
    },
    "brain_ooze_pair": {
        "title": "2x Brain Ooze (Deceptive Ambusher)",
        "monsters": ["Brain Ooze", "Brain Ooze"],
        "walls": [[5, 5], [6, 5]],
        "objectives": [],
        "desc": "AC 23 / Touch 19 disguised as oozes, Precision Immunity, Dominate Person.",
    },
    "wisp_pair": {
        "title": "2x Will-o'-Wisp (Spell Immunity Trap)",
        "monsters": ["Will-o'-Wisp", "Will-o'-Wisp"],
        "walls": [[5, 4], [6, 7]],
        "objectives": [],
        "desc": "AC 26 / Touch 26 + Immunity to Magic (tests Knowledge checks & VoI cantrip probes).",
    },
    "troll_wolf": {
        "title": "2x Troll + Dire Wolf (Regen & Trip)",
        "monsters": ["Troll", "Troll", "Dire Wolf"],
        "walls": [[5, 5], [5, 6]],
        "objectives": [],
        "desc": "2x2 Reach-2 Trolls that refuse to die until suppressed by Acid or Fire.",
    },
    "dire_wolf_pack": {
        "title": "4x Dire Wolf Pack (Flank & Trip)",
        "monsters": ["Dire Wolf", "Dire Wolf", "Dire Wolf", "Dire Wolf"],
        "walls": [[5, 3], [6, 8]],
        "objectives": [],
        "desc": "Fast Large pack flankers using Delay-for-Flank, Free Trip, and Morale retreat.",
    },
    "ankylosaurus": {
        "title": "Ankylosaurus (Huge 3x3 Juggernaut)",
        "monsters": ["Ankylosaurus"],
        "walls": [[4, 2], [4, 9]],
        "objectives": [],
        "desc": "Huge 3x3 footprint with 15-ft reach (reach_sq=3) and AC 22 natural armor.",
    },
}

FEATURED_TEMPLATES = [
    "", "Advanced (Quick)", "Fiendish", "Celestial", "Giant", "Young",
    "Skeleton", "Zombie", "Entropic", "Resolute", "Half-Dragon", "Lich", "Vampire",
]


class SandboxSession:
    """Live turn-by-turn playable encounter & 4-room roguelike engine backed by PF1e v3.0."""

    def __init__(self, bestiary: Dict[str, CreatureV2], sys_index: PF1SystemIndex):
        self.bestiary = bestiary
        self.sys_index = sys_index
        self.lock = threading.Lock()
        self.gm_override = "normal"
        self.belief_mode_party = "realistic"
        self.belief_mode_monster = "realistic"
        self.party_classes = ["Fighter", "Rogue", "Cleric", "Wizard"]
        self.party_level = 6
        self.optimize_wbl = True
        self.optimize_feats = True
        self.enable_prestige_transitions = True
        self.party_feat_lists: List[List[str]] = [[], [], [], []]
        self.party_specs, self.party_gear_receipts = build_optimized_party(self.party_classes, self.party_level, self.sys_index)

        # Roguelike & Full 8-AP Campaign state
        self.roguelike_active = False
        self.campaign_mode = False
        self.campaign_ap_key = ""
        self.campaign_ap_title = ""
        self.campaign_xp = 0
        self.campaign_gold = 0
        self.campaign_chapter = 1
        self.campaign_needs_campfire = False
        self.roguelike_room_idx = 0
        self.roguelike_rooms: List[Dict[str, Any]] = []
        self.wand_charges = 20
        self.loot_offers: List[Dict[str, Any]] = []
        self.loot_claimed = False
        self.hero_ledgers: List[BonusLedger] = [BonusLedger() for _ in range(4)]
        self.room_traps: List[DungeonTrap] = []

        self.configure_party(self.party_classes, self.party_level, self.optimize_wbl, self.optimize_feats)
        self.new_game("drider_troll_wolf", seed=12)

    def _resolve_monster(self, name: str, template_name: str = "") -> CreatureV2:
        try:
            c = find_creature(self.bestiary, name)
        except KeyError:
            # Fallback to 10,387 statblock-library official actors!
            path_str = self.sys_index.statblock_paths.get(name)
            if not path_str:
                nl = name.lower()
                for k, v in self.sys_index.statblock_paths.items():
                    if nl in k.lower():
                        path_str = v
                        break
            if path_str:
                c = compile_statblock_to_creature(Path(path_str), self.sys_index)
            else:
                c = None
            if c is None:
                c = find_creature(self.bestiary, "Troll")
        if template_name and self.sys_index.lookup_template(template_name):
            c = apply_template(c, template_name, self.sys_index)
        return c

    def configure_party(
        self,
        classes: Optional[List[str]] = None,
        level: Optional[int] = None,
        optimize_wbl: Optional[bool] = None,
        optimize_feats: Optional[bool] = None,
    ) -> None:
        valid_classes = set(CLASS_PROFILES.keys()) | set(PRESTIGE_CLASSES.keys())
        if classes and len(classes) == 4 and all(c in valid_classes for c in classes):
            self.party_classes = list(classes)
        if level is not None:
            self.party_level = max(3, min(15, int(level)))
        if optimize_wbl is not None:
            self.optimize_wbl = bool(optimize_wbl)
        if optimize_feats is not None:
            self.optimize_feats = bool(optimize_feats)

        specs: List[CreatureV2] = []
        gear_recs: List[Dict[str, Any]] = []
        feat_lists: List[List[str]] = []
        for c in self.party_classes:
            if c in PRESTIGE_CLASSES:
                eff_lv = max(self.party_level, PRESTIGE_CLASSES[c]["min_total_level"])
                h, rec = build_prestige_hero(c, level=eff_lv, index=self.sys_index, optimize_wbl=self.optimize_wbl, optimize_feats=self.optimize_feats)
                specs.append(h)
                gear_recs.append(rec["gear"])
                feat_lists.append(rec["feats"])
            elif self.optimize_feats:
                h, rec = compile_multiclass_hero([(c, self.party_level)], index=self.sys_index, optimize_wbl=self.optimize_wbl, optimize_feats=True)
                specs.append(h)
                gear_recs.append(rec["gear"])
                feat_lists.append(rec["feats"])
            elif self.optimize_wbl:
                h, rec = optimize_gear_loadout(c, self.party_level, self.sys_index)
                specs.append(h)
                gear_recs.append(rec)
                feat_lists.append([])
            else:
                specs.append(build_hero_v3(c, self.party_level, self.sys_index, weapon_enh=1, armor_enh=1))
                gear_recs.append({"class_name": c, "level": self.party_level, "spent_gp": 0, "budget_gp": 0, "items": [], "wasted_bonuses": []})
                feat_lists.append([])
        self.party_specs = specs
        self.party_gear_receipts = gear_recs
        self.party_feat_lists = feat_lists
        self.hero_ledgers = [BonusLedger() for _ in range(4)]

    def new_game(
        self,
        preset_id: str = "drider_troll_wolf",
        custom_monsters: Optional[List[str]] = None,
        template_name: str = "",
        seed: int = 12,
        belief_mode_party: str = "realistic",
        party_classes: Optional[List[str]] = None,
        party_level: Optional[int] = None,
        optimize_wbl: Optional[bool] = None,
        optimize_feats: Optional[bool] = None,
    ) -> Dict[str, Any]:
        self.roguelike_active = False
        self.campaign_mode = False
        self.campaign_needs_campfire = False
        self.roguelike_rooms = []
        self.loot_offers = []
        self.room_traps = []
        if party_classes or party_level is not None or optimize_wbl is not None or optimize_feats is not None:
            self.configure_party(party_classes, party_level, optimize_wbl, optimize_feats)

        self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)
        self.belief_mode_party = belief_mode_party
        self.gm_override = "normal"
        self.template_name = template_name or ""

        if custom_monsters:
            mon_specs = [self._resolve_monster(nm, self.template_name) for nm in custom_monsters[:6]]
            walls = {(5, 3), (5, 4), (6, 8), (6, 9)}
            objectives = {(6, 5): 3.0}
            self.title = "Custom: " + " + ".join(m.name for m in mon_specs)
            self.preset_id = "custom"
        else:
            p = PRESETS.get(preset_id, PRESETS["drider_troll_wolf"])
            mon_specs = [self._resolve_monster(nm, self.template_name) for nm in p["monsters"]]
            walls = {tuple(w) for w in p["walls"]}
            objectives = {tuple(o): 3.0 for o in p["objectives"]}
            tpl_tag = f" [{self.template_name}]" if self.template_name else ""
            self.title = p["title"] + tpl_tag
            self.preset_id = preset_id

        self._setup_room_battle(self.party_specs, mon_specs, walls, objectives, preserve_party=None)
        return self.get_state()

    def start_roguelike(
        self,
        seed: int = 42,
        party_classes: Optional[List[str]] = None,
        party_level: Optional[int] = None,
        optimize_wbl: bool = True,
    ) -> Dict[str, Any]:
        """Launches a 4-room PF1e Roguelike Dungeon Run with persistent HP, slots, traps & loot!"""
        self.configure_party(party_classes, party_level, optimize_wbl)
        self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)
        self.roguelike_active = True
        self.roguelike_room_idx = 0
        self.wand_charges = 20
        self.loot_offers = []
        self.loot_claimed = False
        self.gm_override = "normal"

        t_pool = [t for t in self.sys_index.traps if 2.0 <= t["cr"] <= 6.0]
        r2_traps = [
            DungeonTrap(t["name"], 4 + i * 2, 5, t["cr"], t["perception_dc"], t["save_dc"], t["save_type"], t["dmg"], t["dmg_type"], t["is_haunt"])
            for i, t in enumerate(t_pool[:2])
        ]
        self.roguelike_rooms = [
            {
                "name": "Room 1/4: Scout Ambush (2x Dire Wolf)",
                "monsters": ["Dire Wolf", "Dire Wolf"], "template": "",
                "walls": [(5, 2), (5, 3), (6, 8), (6, 9)], "objectives": [(6, 5)], "traps": [],
            },
            {
                "name": "Room 2/4: Trapped Lair (Troll + Live Traps)",
                "monsters": ["Troll"], "template": "",
                "walls": [(4, 4), (4, 5), (7, 6), (7, 7)], "objectives": [(6, 6)], "traps": r2_traps,
            },
            {
                "name": "Room 3/4: Templated Elite (Fiendish Drider)",
                "monsters": ["Drider"], "template": "Fiendish",
                "walls": [(5, 3), (5, 4), (5, 7), (5, 8)], "objectives": [(6, 5)], "traps": [],
            },
            {
                "name": "Room 4/4: Boss Sanctum (Advanced Young Brine Dragon)",
                "monsters": ["Young Brine Dragon"], "template": "Advanced (Quick)",
                "walls": [(4, 2), (4, 9), (7, 2), (7, 9)], "objectives": [(6, 5), (6, 6)], "traps": [],
            },
        ]
        self._enter_roguelike_room(0, preserve_party=None)
        return self.get_state()

    def start_campaign(
        self,
        ap_key: str = "crimson_throne",
        seed: int = 42,
        party_classes: Optional[List[str]] = None,
        enable_prestige: bool = True,
        optimize_feats: bool = True,
    ) -> Dict[str, Any]:
        """Launches a full 5-Chapter (10-Room) published Paizo Adventure Path campaign (Lv 4 -> Lv 12)!"""
        if ap_key not in AP_CATALOG:
            ap_key = "crimson_throne"
        if party_classes and len(party_classes) == 4:
            self.party_classes = list(party_classes)
        self.enable_prestige_transitions = bool(enable_prestige)
        self.optimize_feats = bool(optimize_feats)
        self.optimize_wbl = True
        self.party_level = 4
        self.seed = int(seed)
        self.rng = np.random.default_rng(self.seed)
        self.roguelike_active = True
        self.campaign_mode = True
        self.campaign_ap_key = ap_key
        self.campaign_ap_title = AP_CATALOG[ap_key]["title"]
        self.campaign_xp = 0
        self.campaign_gold = 0
        self.campaign_chapter = 1
        self.campaign_needs_campfire = False
        self.roguelike_room_idx = 0
        self.wand_charges = 50
        self.loot_offers = []
        self.loot_claimed = False
        self.gm_override = "normal"

        specs, recs = build_campaign_party_for_level(
            self.party_classes, 4, self.sys_index,
            enable_prestige=self.enable_prestige_transitions, enable_feats=self.optimize_feats,
        )
        self.party_specs = specs
        self.party_gear_receipts = [r["gear"] for r in recs]
        self.party_feat_lists = [r["feats"] for r in recs]
        self.hero_ledgers = [BonusLedger() for _ in range(4)]

        ap_rooms = build_ap_campaign_rooms(ap_key, self.sys_index)
        self.roguelike_rooms = ap_rooms
        self._enter_roguelike_room(0, preserve_party=None)
        return self.get_state()

    def campfire_rest_and_levelup(self) -> Dict[str, Any]:
        """Between-chapter Campfire Rest: levels party up (Lv 4->6->8->10->12), unlocks Prestige, refreshes HP/slots/Wand."""
        if not self.campaign_mode or self.winner != 0:
            return self.get_state()
        nxt = self.roguelike_room_idx + 1
        if nxt >= len(self.roguelike_rooms):
            return self.get_state()
        rm = self.roguelike_rooms[nxt]
        self.party_level = rm["party_lvl"]
        self.campaign_chapter = rm["chapter"]
        self.campaign_needs_campfire = False
        self.wand_charges = min(50, self.wand_charges + 15)
        specs, recs = build_campaign_party_for_level(
            self.party_classes, self.party_level, self.sys_index,
            enable_prestige=self.enable_prestige_transitions, enable_feats=self.optimize_feats,
        )
        self.party_specs = specs
        self.party_gear_receipts = [r["gear"] for r in recs]
        self.party_feat_lists = [r["feats"] for r in recs]
        self.hero_ledgers = [BonusLedger() for _ in range(4)]
        self._enter_roguelike_room(nxt, preserve_party=None)
        self.combat_log.insert(0, f"[Campfire & Level Up!] Party reached Level {self.party_level} ({', '.join(s.name for s in specs)}) with fresh HP, slots & WBL upgrades!")
        return self.get_state()

    def _enter_roguelike_room(self, ridx: int, preserve_party: Optional[List[UnitV2]]) -> None:
        rm = self.roguelike_rooms[ridx]
        self.roguelike_room_idx = ridx
        prefix = f"{self.campaign_ap_title} · " if self.campaign_mode else "Roguelike · "
        self.title = f"{prefix}{rm['name']}"
        self.preset_id = "campaign" if self.campaign_mode else "roguelike"
        self.loot_offers = []
        self.loot_claimed = False
        if self.campaign_mode:
            mon_specs = list(rm["monsters"])
            self.campaign_chapter = rm["chapter"]
        else:
            mon_specs = [self._resolve_monster(nm, rm["template"]) for nm in rm["monsters"]]
        self.room_traps = [DungeonTrap(**vars(t)) for t in rm["traps"]]
        self._setup_room_battle(
            self.party_specs, mon_specs,
            {tuple(w) for w in rm["walls"]},
            {tuple(o): 3.0 for o in rm["objectives"]},
            preserve_party=preserve_party,
        )
        if self.room_traps:
            tres = resolve_room_traps(self.t0_units, self.room_traps, self.rng)
            for ev in tres["events"]:
                self.combat_log.append(f"[Trap] {ev}")

    def _generate_loot_offers(self) -> None:
        pool = [
            it for it in self.sys_index.magic_items
            if it.get("changes") and 1000 <= float(it.get("price", 0)) <= 16000
        ]
        if not pool:
            self.loot_offers = []
            return
        idxs = self.rng.choice(len(pool), size=min(3, len(pool)), replace=False)
        self.loot_offers = [
            {
                "idx": int(k),
                "name": pool[i]["name"],
                "slot": pool[i]["slot"],
                "price": int(pool[i]["price"]),
                "changes": pool[i]["changes"],
            }
            for k, i in enumerate(idxs)
        ]

    def draft_loot(self, offer_idx: int, hero_uid: int) -> Dict[str, Any]:
        if not self.roguelike_active or self.loot_claimed or not (0 <= offer_idx < len(self.loot_offers)):
            return self.get_state()
        it = self.loot_offers[offer_idx]
        u = self.u_by_id.get(hero_uid)
        if u is None or u.team != 0:
            return self.get_state()
        # Apply item's exact incremental BonusLedger delta permanently onto this hero for the rest of the run!
        led = self.hero_ledgers[hero_uid]
        prev_ac = int(round(led.total("ac") + led.total("nac") + led.total("aac")))
        prev_sv = int(round(led.total("allSavingThrows")))
        prev_str = int(round(led.total("str") / 2.0))
        prev_con = int(round(led.total("con") / 2.0))
        for ch in it["changes"]:
            val = eval_pf1_formula(ch["formula"], {"cl": float(self.party_level), "level": float(self.party_level)})
            led.add(ch["target"], ch.get("type", "untyped"), val, it["name"])
        d_ac = int(round(led.total("ac") + led.total("nac") + led.total("aac"))) - prev_ac
        d_sv = int(round(led.total("allSavingThrows"))) - prev_sv
        d_str = int(round(led.total("str") / 2.0)) - prev_str
        d_con = int(round(led.total("con") / 2.0)) - prev_con
        sp = self.party_specs[hero_uid]
        new_melee = tuple(type(a)(**{**vars(a), "atk": a.atk + d_str, "dmg": round(a.dmg + d_str, 1)}) for a in sp.melee_full)
        self.party_specs[hero_uid] = CreatureV2(**{
            **vars(sp),
            "ac": sp.ac + max(0, d_ac),
            "hp": sp.hp + max(0, d_con * self.party_level),
            "fort": sp.fort + max(0, d_sv + d_con),
            "ref": sp.ref + max(0, d_sv),
            "will": sp.will + max(0, d_sv),
            "melee_full": new_melee,
            "melee_single": new_melee[0] if new_melee else None,
        })
        u.spec = self.party_specs[hero_uid]
        self.loot_claimed = True
        self.combat_log.append(f"[Loot Draft] {u.spec.name} equipped {it['name']} ({it['price']} gp)!")
        return self.get_state()

    def use_wand_clw(self) -> Dict[str, Any]:
        if not self.roguelike_active or self.winner != 0 or self.wand_charges <= 0:
            return self.get_state()
        used = 0
        for u in self.t0_units:
            while u.alive and u.hp < u.spec.hp and self.wand_charges > 0:
                u.hp = min(u.spec.hp, u.hp + int(self.rng.integers(2, 10)))
                self.wand_charges -= 1
                used += 1
        self.combat_log.append(f"[Wand CLW] Used {used} charges ({self.wand_charges} left); party HP restored.")
        return self.get_state()

    def next_roguelike_room(self) -> Dict[str, Any]:
        if not self.roguelike_active or self.winner != 0:
            return self.get_state()
        if self.roguelike_room_idx + 1 >= len(self.roguelike_rooms):
            return self.get_state()
        self._enter_roguelike_room(self.roguelike_room_idx + 1, preserve_party=self.t0_units)
        return self.get_state()

    def _setup_room_battle(
        self,
        party_specs: List[CreatureV2],
        mon_specs: List[CreatureV2],
        walls: set,
        objectives: dict,
        preserve_party: Optional[List[UnitV2]],
    ) -> None:
        self.bmap = BattleMap(12, 12, walls=walls, objectives=objectives)
        self.t0_units = _place_team(party_specs, team=0, start_uid=0, bmap=self.bmap)
        if preserve_party is not None:
            for nu, old in zip(self.t0_units, preserve_party):
                nu.hp = old.hp if old.alive else 0
                nu.aoe_uses = list(old.aoe_uses)
                nu.ctrl_uses = list(old.ctrl_uses)
                nu.heal_uses = list(old.heal_uses)
                nu.buff_uses = list(old.buff_uses)
                nu.terrain_uses = list(old.terrain_uses)
                nu.summon_uses = list(old.summon_uses)
                nu.poly_uses = list(old.poly_uses)
        self.t1_units = _place_team(mon_specs, team=1, start_uid=100, bmap=self.bmap)
        self.units: List[UnitV2] = self.t0_units + self.t1_units
        self.u_by_id: Dict[int, UnitV2] = {u.uid: u for u in self.units}

        self.boards: Dict[int, BeliefBoardV2] = {
            0: BeliefBoardV2(team=0, mode=self.belief_mode_party),
            1: BeliefBoardV2(team=1, mode=self.belief_mode_monster),
        }
        self.boards[0].initialize_encounter(self.t0_units, self.t1_units, self.rng)
        self.boards[1].initialize_encounter(self.t1_units, self.t0_units, self.rng)

        self.ctrl_party = V2TacticalController()
        self.ctrl_mon = V2TacticalController(override_mode=self.gm_override)
        self.controllers = {0: self.ctrl_party, 1: self.ctrl_mon}
        self.threat_grid = IncrementalThreatGrid(self.bmap, self.units)

        inits = {u.uid: int(self.rng.integers(1, 21)) + u.spec.init_mod + 0.01 * u.spec.init_mod for u in self.units}
        self.base_order = sorted([u.uid for u in self.units], key=lambda uid: inits[uid], reverse=True)
        self.round_num = 0
        self.queue: List[Tuple[int, bool]] = []
        self.delayed_waiting: List[int] = []
        self.active_turn: Optional[Tuple[int, bool]] = None
        self.winner: Optional[int] = None
        self.last_monster_receipt: Optional[Dict[str, Any]] = None
        self.combat_log: List[str] = [f"Encounter started: {self.title} (Seed {self.seed})"]
        for ev in self.boards[0].tms_log:
            self.combat_log.append(f"[Party Knowledge] {ev}")

        self.stats: Dict[str, Any] = {
            "rounds": 0, "aoe_casts": 0, "aoe_ff_hits": 0, "aoe_multi_hits": 0,
            "flank_attacks": 0, "total_melee_attacks": 0, "delays_used": 0,
            "heals_cast": 0, "buffs_cast": 0, "terrains_cast": 0, "probes_used": 0,
            "aoos_taken": 0, "aoos_held": 0, "retreats": 0, "dr_bypasses": 0,
            "sr_blocks": 0, "spell_immune_blocks": 0, "regen_suppressions": 0,
            "sneak_hits": 0, "concealment_misses": 0, "trips_landed": 0,
            "tumbles_succeeded": 0, "spells_interrupted": 0, "stealth_hides": 0,
            "summons_cast": 0, "summons_spawned": 0, "polymorphs_cast": 0, "images_popped": 0,
        }
        self._advance_to_next_actor()

    def _start_new_round(self) -> None:
        self.round_num += 1
        self.stats["rounds"] = self.round_num
        self.bmap.tick_modifiers()
        self.combat_log.append(f"--- Round {self.round_num} ---")
        for u in self.units:
            if not u.alive:
                continue
            u.aoo_left = u.spec.aoos_per_round
            u.charge_ac_pen = 0
            u.total_def = 0
            u.ready_interrupt = False
            for i in range(len(u.aoe_cds)):
                if u.aoe_cds[i] > 0:
                    u.aoe_cds[i] -= 1
            for ab in u.active_buffs:
                ab.turns_left -= 1
            u.active_buffs = [ab for ab in u.active_buffs if ab.turns_left > 0 and (ab.mirror_images > 0 or "mirror image" not in ab.name.lower())]
            if u.is_summon and u.summon_turns_left > 0:
                u.summon_turns_left -= 1
                if u.summon_turns_left <= 0:
                    u.hp = 0
                    self.threat_grid.update_unit(u)
                    self.combat_log.append(f"[Summon] {u.spec.name} vanishes as spell expires.")
                    continue
            if u.polymorphed_turns > 0:
                u.polymorphed_turns -= 1
                if u.polymorphed_turns <= 0 and u.original_spec is not None:
                    u.spec = u.original_spec
                    u.hp = min(u.hp, u.spec.hp)
                    u.polymorph_form = ""
                    u.original_spec = None
            if u.hidden:
                if not any("invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(self.round_num, "stealth_reveal", u.uid, detail=f"{u.x},{u.y},{u.z}"), self.boards)
                else:
                    spotted = any(
                        opp.alive and opp.team != u.team
                        and int(self.rng.integers(1, 21)) + opp.spec.perception_mod >= 20 + max(0, u.spec.stealth_mod // 2)
                        for opp in self.units
                    )
                    if spotted:
                        _broadcast_event(CombatEvent(self.round_num, "stealth_reveal", u.uid, detail=f"{u.x},{u.y},{u.z}"), self.boards)
                    else:
                        _broadcast_event(CombatEvent(self.round_num, "stealth_drift", u.uid), self.boards)
            if u.spec.regen_amount > 0 and u.hp < u.spec.hp:
                if u.regen_suppressed_turns > 0:
                    u.regen_suppressed_turns -= 1
                else:
                    healed = min(u.spec.regen_amount, u.spec.hp - u.hp)
                    u.hp += healed
                    _broadcast_event(CombatEvent(self.round_num, "regen", u.uid, u.uid, dmg_dealt=healed, detail="regenerated"), self.boards)
                    self.combat_log.append(f"{u.spec.name} regenerates +{healed} HP.")
            elif u.spec.fast_heal > 0 and u.hp < u.spec.hp:
                u.hp = min(u.spec.hp, u.hp + u.spec.fast_heal)
            self.threat_grid.update_unit(u)

        self.queue = [(uid, True) for uid in self.base_order if self.u_by_id[uid].alive]
        self.delayed_waiting = []

    def _check_winner(self) -> bool:
        t0_alive = any(u.alive and not u.is_summon for u in self.t0_units)
        t1_alive = any(u.alive and not u.is_summon for u in self.t1_units)
        if not t0_alive:
            self.winner = 1
            self.active_turn = None
            self.combat_log.append("DEFEAT — Monsters eliminated the Party.")
            return True
        if not t1_alive:
            self.winner = 0
            self.active_turn = None
            if self.campaign_mode and self.roguelike_room_idx < len(self.roguelike_rooms):
                rm = self.roguelike_rooms[self.roguelike_room_idx]
                self.campaign_xp += int(rm.get("xp_reward", 0))
                self.campaign_gold += int(rm.get("gold_reward", 0))
                nxt_idx = self.roguelike_room_idx + 1
                if nxt_idx < len(self.roguelike_rooms):
                    nxt_rm = self.roguelike_rooms[nxt_idx]
                    self.campaign_needs_campfire = (nxt_rm["chapter"] != rm["chapter"])
                    self._generate_loot_offers()
                    if self.campaign_needs_campfire:
                        self.combat_log.append(f"CHAPTER {rm['chapter']} BOSS DEFEATED! +{rm['xp_reward']} XP, +{rm['gold_reward']} gp. Campfire Rest to Level Up to Lv {nxt_rm['party_lvl']}!")
                    else:
                        self.combat_log.append(f"VANGUARD CLEARED! +{rm['xp_reward']} XP, +{rm['gold_reward']} gp. Draft Loot / Heal Wand before Chapter Boss!")
                else:
                    self.combat_log.append(f"ADVENTURE PATH CONQUERED — {self.campaign_ap_title} Complete! Total XP: {self.campaign_xp:,}, Gold: {self.campaign_gold:,} gp!")
            elif self.roguelike_active and self.roguelike_room_idx + 1 < len(self.roguelike_rooms):
                self._generate_loot_offers()
                self.combat_log.append("ROOM CLEARED! Draft Wondrous Loot, use Wand CLW, and advance!")
            elif self.roguelike_active:
                self.combat_log.append("DUNGEON CONQUERED — All 4 Roguelike Rooms Cleared!")
            else:
                self.combat_log.append("VICTORY — Party defeated or routed all Monsters!")
            return True
        return False

    def _advance_to_next_actor(self) -> None:
        if self._check_winner():
            return
        while True:
            if not self.queue and self.delayed_waiting:
                self.queue = [(duid, False) for duid in self.delayed_waiting]
                self.delayed_waiting = []
            if not self.queue:
                self._start_new_round()
                if not self.queue:
                    self._check_winner()
                    return
            uid, can_delay = self.queue.pop(0)
            u = self.u_by_id[uid]
            if not u.alive:
                continue
            if u.debuff_turns > 0:
                u.debuff_turns -= 1
                self.combat_log.append(f"{u.spec.name} is incapacitated ({u.debuff_turns} rnd left).")
                continue
            if u.grappled_turns > 0:
                u.grappled_turns -= 1
                continue
            self.active_turn = (uid, can_delay)
            return

    def _execute_action(self, u: UnitV2, act: ActionV2, can_delay: bool) -> None:
        rnd = self.round_num
        if act.kind == "delay" and can_delay:
            self.stats["delays_used"] += 1
            self.delayed_waiting.append(u.uid)
            self.combat_log.append(f"R{rnd} {u.spec.name} delays for a flanking opening.")
            return

        prev_pos, prev_z = (u.x, u.y), u.z
        moved = (act.dest != prev_pos) or (act.dest_z != prev_z)
        if moved:
            if act.path_aoos > 0:
                before_hp = u.hp
                _trigger_aoos(u, prev_pos, prev_z, self.units, self.bmap, self.threat_grid, self.controllers, self.boards, self.rng, rnd, self.stats, max_aoos=act.path_aoos)
                if u.hp < before_hp:
                    self.combat_log.append(f"  AoO hits {u.spec.name} for {before_hp - u.hp} dmg!")
            if not u.alive:
                return
            u.x, u.y, u.z = act.dest[0], act.dest[1], act.dest_z
            if u.z > 0:
                _broadcast_event(CombatEvent(rnd, "fly", u.uid), self.boards)
            self.threat_grid.update_unit(u)

        if act.kind == "stand_up":
            if self.threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                _trigger_aoos(u, (u.x, u.y), u.z, self.units, self.bmap, self.threat_grid, self.controllers, self.boards, self.rng, rnd, self.stats, max_aoos=1, is_movement=False)
            if u.alive:
                u.prone = False
                msg = f"R{rnd} {u.spec.name} stands up"
                if act.target_uid >= 0 and u.spec.melee_single is not None:
                    tgt = self.u_by_id.get(act.target_uid)
                    if tgt and tgt.alive and can_melee_reach(u, tgt, self.bmap):
                        dmg = _resolve_single_attack(u, u.spec.melee_single, tgt, self.units, self.bmap, self.boards, self.rng, rnd, self.stats, flanking=is_flanking_v2(u, tgt, self.units, self.bmap))
                        msg += f" & hits {tgt.spec.name} ({dmg} dmg)"
                        if not tgt.alive:
                            self.threat_grid.update_unit(tgt)
                self.combat_log.append(msg + ".")
        elif act.kind == "ready_interrupt":
            u.ready_interrupt = True
            self.combat_log.append(f"R{rnd} {u.spec.name} readies a spell interrupt.")
        elif act.kind in ("full_melee", "move_melee", "charge"):
            if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                u.hidden = False
                _broadcast_event(CombatEvent(rnd, "stealth_reveal", u.uid, detail=f"{u.x},{u.y},{u.z}"), self.boards)
            tgt = self.u_by_id.get(act.target_uid)
            if tgt and tgt.alive and can_melee_reach(u, tgt, self.bmap):
                flk = is_flanking_v2(u, tgt, self.units, self.bmap)
                if act.kind == "charge":
                    u.charge_ac_pen = 2
                routine = u.spec.melee_full if (act.kind == "full_melee" or (act.kind == "charge" and u.spec.has_pounce)) else (u.spec.melee_single,)
                if u.has_haste() and act.kind == "full_melee" and u.spec.melee_full:
                    routine = routine + (u.spec.melee_full[0],)
                tot_d, hits, was_prone = 0, 0, tgt.prone
                for a in routine:
                    if not tgt.alive:
                        break
                    self.stats["total_melee_attacks"] += 1
                    if flk:
                        self.stats["flank_attacks"] += 1
                    d = _resolve_single_attack(u, a, tgt, self.units, self.bmap, self.boards, self.rng, rnd, self.stats, flanking=flk, charge=(act.kind == "charge"))
                    if d > 0:
                        hits += 1
                        tot_d += d
                flk_s = " [FLANK]" if flk else ""
                trip_s = " [TRIPPED!]" if (not was_prone and tgt.prone) else ""
                ko_s = " [KO!]" if not tgt.alive else f" ({tgt.hp}/{tgt.spec.hp})"
                self.combat_log.append(f"R{rnd} {u.spec.name} {act.kind}{flk_s} -> {tgt.spec.name}: {hits}/{len(routine)} hits, {tot_d} dmg{trip_s}{ko_s}")
                if not tgt.alive:
                    self.threat_grid.update_unit(tgt)
        elif act.kind in ("ranged", "probe"):
            if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                u.hidden = False
                _broadcast_event(CombatEvent(rnd, "stealth_reveal", u.uid, detail=f"{u.x},{u.y},{u.z}"), self.boards)
            tgt = self.u_by_id.get(act.target_uid)
            if tgt and tgt.alive:
                if act.kind == "probe":
                    self.stats["probes_used"] += 1
                cov = has_cover(self.bmap, u.x, u.y, u.spec.footprint, tgt.x, tgt.y, tgt.spec.footprint, self.units, {u.uid, tgt.uid})
                if act.kind == "probe" and act.ability_idx < len(u.spec.ranged_full):
                    routine = (u.spec.ranged_full[act.ability_idx],)
                elif not moved and len(u.spec.ranged_full) > 1 and not u.spec.ranged_full[0].is_spell:
                    routine = u.spec.ranged_full + ((u.spec.ranged_full[0],) if u.has_haste() else ())
                else:
                    routine = (u.spec.ranged_full[0] if u.spec.ranged_full else u.spec.ranged_single,)
                tot_d = 0
                for a in routine:
                    if not tgt.alive:
                        break
                    if a.is_spell:
                        _broadcast_event(CombatEvent(rnd, "cast_spell", u.uid, detail=a.name), self.boards)
                    tot_d += _resolve_single_attack(u, a, tgt, self.units, self.bmap, self.boards, self.rng, rnd, self.stats, cover=cov)
                self.combat_log.append(f"R{rnd} {u.spec.name} {routine[0].name} -> {tgt.spec.name}: {tot_d} dmg")
                if not tgt.alive:
                    self.threat_grid.update_unit(tgt)
        elif act.kind == "aoe":
            aspec = u.spec.aoes[act.ability_idx]
            if aspec.uses > 0:
                u.aoe_uses[act.ability_idx] -= 1
            if aspec.cooldown > 0:
                u.aoe_cds[act.ability_idx] = aspec.cooldown
            fizzled = False
            if aspec.is_spell:
                _broadcast_event(CombatEvent(rnd, "cast_spell", u.uid, detail=aspec.name), self.boards)
                fizzled = _check_spell_interrupt(u, aspec.spell_level, self.units, self.bmap, self.boards, self.rng, rnd, self.stats)
            if fizzled:
                self.combat_log.append(f"R{rnd} {u.spec.name}'s {aspec.name} INTERRUPTED!")
            elif u.alive:
                self.stats["aoe_casts"] += 1
                ox, oy = u.x + u.spec.footprint // 2, u.y + u.spec.footprint // 2
                tiles = aoe_affected_tiles(self.bmap, (ox, oy), act.aoe_center, aspec)
                hit_parts = []
                for tgt in self.units:
                    if not tgt.alive or (tgt.uid == u.uid and aspec.shape in ("line", "cone")):
                        continue
                    if set(tgt.footprint_tiles()) & tiles:
                        if not _check_spell_defenses(u, tgt, aspec.is_spell, aspec.subject_to_sr, rnd, self.boards, self.rng, self.stats):
                            hit_parts.append(f"{tgt.spec.name}(blocked)")
                            continue
                        sv = tgt.spec.ref if aspec.save_type == "ref" else (tgt.spec.fort if aspec.save_type == "fort" else tgt.spec.will)
                        d20 = int(self.rng.integers(1, 21))
                        passed = (d20 == 20) or ((d20 != 1) and (d20 + sv >= aspec.dc))
                        _broadcast_event(CombatEvent(rnd, "save", u.uid, tgt.uid, save_type=aspec.save_type, dc=aspec.dc, passed=passed, detail=aspec.name), self.boards)
                        dmg = aspec.dmg * float(self.rng.uniform(0.80, 1.20)) * ((0.5 if aspec.half_on_save else 0.0) if passed else 1.0)
                        dealt = _apply_damage_and_emit(u, tgt, dmg, aspec.dmg_type, frozenset(), 0.0, rnd, self.boards, self.rng, self.stats) if dmg > 0 else 0
                        hit_parts.append(f"{tgt.spec.name}({dealt})")
                        if not tgt.alive:
                            self.threat_grid.update_unit(tgt)
                self.combat_log.append(f"R{rnd} {u.spec.name} casts {aspec.name} @ {act.aoe_center}: {', '.join(hit_parts) or 'none'}")
        elif act.kind == "control":
            cspec = u.spec.controls[act.ability_idx]
            u.ctrl_uses[act.ability_idx] -= 1
            tgt = self.u_by_id.get(act.target_uid)
            if tgt and tgt.alive and _check_spell_defenses(u, tgt, cspec.is_spell, cspec.subject_to_sr, rnd, self.boards, self.rng, self.stats):
                sv = tgt.spec.will if cspec.save_type == "will" else (tgt.spec.fort if cspec.save_type == "fort" else tgt.spec.ref)
                d20 = int(self.rng.integers(1, 21))
                passed = (d20 == 20) or ((d20 != 1) and (d20 + sv >= cspec.dc))
                _broadcast_event(CombatEvent(rnd, "save", u.uid, tgt.uid, save_type=cspec.save_type, dc=cspec.dc, passed=passed, detail=cspec.name), self.boards)
                if not passed:
                    tgt.debuff_turns = max(tgt.debuff_turns, cspec.duration)
                self.combat_log.append(f"R{rnd} {u.spec.name} casts {cspec.name} -> {tgt.spec.name}: {'SAVED' if passed else cspec.effect.upper() + '!'}")
        elif act.kind == "heal":
            hspec = u.spec.heals[act.ability_idx]
            u.heal_uses[act.ability_idx] -= 1
            self.stats["heals_cast"] += 1
            if hspec.is_aoe_allies:
                for a in self.units:
                    if a.alive and a.team == u.team and unit_dist_3d(u, a) <= hspec.radius_sq:
                        a.hp = min(a.spec.hp, a.hp + int(round(hspec.heal_avg)))
                self.combat_log.append(f"R{rnd} {u.spec.name} casts {hspec.name}.")
            else:
                ally_t = self.u_by_id.get(act.target_uid)
                if ally_t and ally_t.alive:
                    amt = int(round(hspec.heal_avg))
                    ally_t.hp = min(ally_t.spec.hp, ally_t.hp + amt)
                    self.combat_log.append(f"R{rnd} {u.spec.name} heals {ally_t.spec.name} +{amt} HP.")
        elif act.kind == "buff":
            bspec = u.spec.buffs[act.ability_idx]
            u.buff_uses[act.ability_idx] -= 1
            self.stats["buffs_cast"] += 1
            targets = [a for a in self.units if a.alive and a.team == u.team] if bspec.target_scope == "allies" else [u]
            for a in targets:
                a.active_buffs.append(ActiveBuff(bspec.name, bspec.ac_bonus, bspec.touch_ac_bonus, bspec.atk_bonus, bspec.extra_attack, bspec.concealment, bspec.mirror_images, bspec.duration))
                _broadcast_event(CombatEvent(rnd, "cast_buff", a.uid, detail=bspec.name), self.boards)
                if "invisibility" in bspec.name.lower():
                    a.hidden = True
                    _broadcast_event(CombatEvent(rnd, "stealth_hide", a.uid, detail=f"{a.x},{a.y},{a.z}"), self.boards)
            self.combat_log.append(f"R{rnd} {u.spec.name} casts {bspec.name}" + (f" ({bspec.mirror_images} images)." if bspec.mirror_images else "."))
        elif act.kind == "summon":
            sspec = u.spec.summons[act.ability_idx]
            u.summon_uses[act.ability_idx] -= 1
            team_list = self.t0_units if u.team == 0 else self.t1_units
            anchor = act.aoe_center if act.aoe_center != (-1, -1) else (u.x, u.y)
            spawned = spawn_summon_units(u, sspec, anchor, self.units, self.u_by_id, team_list, self.bmap, self.boards, self.threat_grid, self.rng, rnd, self.stats)
            for su in spawned:
                self.base_order.append(su.uid)
                self.queue.insert(0, (su.uid, False))
            self.combat_log.append(f"R{rnd} {u.spec.name} casts {sspec.name} -> summoned {len(spawned)}x {spawned[0].spec.name if spawned else sspec.creature_name}!")
        elif act.kind == "polymorph":
            pspec = u.spec.polymorphs[act.ability_idx]
            u.poly_uses[act.ability_idx] -= 1
            apply_polymorph_to_unit(u, pspec, self.units, self.bmap, self.boards, self.threat_grid, rnd, self.stats)
            self.combat_log.append(f"R{rnd} {u.spec.name} polymorphs into {pspec.form_name} ({u.spec.footprint}x{u.spec.footprint}, AC {u.spec.ac})!")
        elif act.kind == "terrain":
            tspec = u.spec.terrains[act.ability_idx]
            u.terrain_uses[act.ability_idx] -= 1
            self.stats["terrains_cast"] += 1
            if act.aoe_center != (-1, -1) and not tspec.blocks_move:
                tiles = aoe_affected_tiles(self.bmap, (u.x, u.y), act.aoe_center, AoESpec(tspec.name, "burst", tspec.radius_sq, tspec.range_sq, 0.0, "force", tspec.dc))
            else:
                tres = find_best_terrain_v2(u, tspec, self.units, self.bmap)
                tiles = tres[1] if tres else set()
            if tiles:
                self.bmap.add_modifier(tiles, TileModifier(tspec.name.lower().replace(" ", "_"), tspec.difficult, tspec.concealment, tspec.blocks_move, tspec.blocks_los, tspec.duration, u.team))
            self.combat_log.append(f"R{rnd} {u.spec.name} places {tspec.name} ({len(tiles)} tiles).")
        elif act.kind == "retreat":
            self.stats["retreats"] += 1
            if u.x == 0 or u.y == 0 or u.x + u.spec.footprint >= self.bmap.width or u.y + u.spec.footprint >= self.bmap.height or u.z > 0:
                u.fled = True
                self.threat_grid.update_unit(u)
                self.combat_log.append(f"R{rnd} {u.spec.name} FLED!")
        elif act.kind == "defend":
            u.total_def = 4
            self.combat_log.append(f"R{rnd} {u.spec.name} defends (+4 AC).")
        elif act.kind == "disengage":
            self.combat_log.append(f"R{rnd} {u.spec.name} moves to ({u.x},{u.y}).")

        if self.delayed_waiting:
            is_front = (u.spec.melee_single is not None) and (not u.spec.heals) and (not u.spec.aoes)
            more_front = any(
                self.u_by_id[q].alive and self.u_by_id[q].team == u.team
                and self.u_by_id[q].spec.melee_single is not None and not self.u_by_id[q].spec.heals and not self.u_by_id[q].spec.aoes
                for q, _ in self.queue
            )
            if is_front or not more_front:
                wake = [d for d in self.delayed_waiting if self.u_by_id[d].team == u.team]
                if wake:
                    self.delayed_waiting = [d for d in self.delayed_waiting if d not in wake]
                    self.queue = [(d, False) for d in wake] + self.queue

    def step_ai(self) -> Dict[str, Any]:
        if self.winner is not None or self.active_turn is None:
            return self.get_state()
        uid, can_delay = self.active_turn
        u = self.u_by_id[uid]
        pending = {q for q, _ in self.queue if self.u_by_id[q].alive and self.u_by_id[q].team == u.team}
        act, rec = self.controllers[u.team].choose_action(u, self.units, self.bmap, self.boards[u.team], self.threat_grid, self.round_num, can_delay=can_delay, pending_ally_uids=pending)
        if u.team == 1:
            self.last_monster_receipt = asdict(rec)
        self._execute_action(u, act, can_delay)
        self._advance_to_next_actor()
        return self.get_state()

    def apply_player_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.winner is not None or self.active_turn is None:
            return self.get_state()
        uid, can_delay = self.active_turn
        u = self.u_by_id[uid]
        if u.team != 0:
            return self.step_ai()
        act = ActionV2(
            kind=str(payload.get("kind", "defend")),
            dest=(int(payload.get("dest", [u.x, u.y])[0]), int(payload.get("dest", [u.x, u.y])[1])),
            dest_z=int(payload.get("dest_z", u.z)),
            target_uid=int(payload.get("target_uid", -1)),
            ability_idx=int(payload.get("ability_idx", 0)),
            aoe_center=(int(payload.get("aoe_center", [-1, -1])[0]), int(payload.get("aoe_center", [-1, -1])[1])),
            path_aoos=int(payload.get("path_aoos", 0)),
            move_cost=int(payload.get("move_cost", 0)),
        )
        self._execute_action(u, act, can_delay)
        self._advance_to_next_actor()
        return self.get_state()

    def set_override(self, mode: str) -> Dict[str, Any]:
        self.gm_override = mode
        self.ctrl_mon.override_mode = mode
        self.combat_log.append(f"[GM Override] Monster AI directive: {mode}")
        return self.get_state()

    def preview_aoe(self, kind: str, ability_idx: int, cx: int, cy: int) -> Dict[str, Any]:
        if self.active_turn is None:
            return {"tiles": [], "enemies": [], "allies": []}
        u = self.u_by_id[self.active_turn[0]]
        if kind == "aoe" and 0 <= ability_idx < len(u.spec.aoes):
            spec = u.spec.aoes[ability_idx]
        elif kind == "terrain" and 0 <= ability_idx < len(u.spec.terrains):
            t = u.spec.terrains[ability_idx]
            spec = AoESpec(t.name, "burst", t.radius_sq, t.range_sq, 0.0, "force", t.dc)
        else:
            return {"tiles": [], "enemies": [], "allies": []}
        tiles = aoe_affected_tiles(self.bmap, (u.x + u.spec.footprint // 2, u.y + u.spec.footprint // 2), (cx, cy), spec)
        hit_e = [x.spec.name for x in self.units if x.alive and x.team != u.team and (set(x.footprint_tiles()) & tiles)]
        hit_a = [x.spec.name for x in self.units if x.alive and x.team == u.team and (set(x.footprint_tiles()) & tiles)]
        return {"tiles": [list(t) for t in sorted(tiles)], "enemies": hit_e, "allies": hit_a}

    def get_state(self) -> Dict[str, Any]:
        active_uid = self.active_turn[0] if self.active_turn else -1
        can_delay = self.active_turn[1] if self.active_turn else False
        active_u = self.u_by_id.get(active_uid)

        reachable: Dict[str, Any] = {}
        legal_actions: List[Dict[str, Any]] = []
        ai_hint: Optional[Dict[str, Any]] = None

        if active_u is not None and active_u.team == 0 and self.winner is None:
            dmap = dijkstra_move_map(active_u, self.units, self.bmap, threat_grid=self.threat_grid, dest_z=0)
            enemies = [x for x in self.units if x.alive and x.team == 1]
            for (px, py), (mc, aoos) in dmap.items():
                flanks = [e.uid for e in enemies if not e.hidden and is_flanking_v2(active_u, e, self.units, self.bmap, ax=px, ay=py, az=0)]
                reachable[f"{px},{py}"] = {"cost": mc, "aoos": aoos, "flanks": flanks}

            pending = {q for q, _ in self.queue if self.u_by_id[q].alive and self.u_by_id[q].team == 0}
            cands = self.ctrl_party._generate_candidates(
                active_u,
                [x for x in self.units if x.alive and x.team == 0],
                [self.boards[0].build_belief_shadow_unit(e) for e in enemies],
                [x for x in self.units if x.alive and x.team == 0] + [self.boards[0].build_belief_shadow_unit(e) for e in enemies],
                self.bmap, self.threat_grid, self.boards[0], can_delay, pending,
            )
            hint_act, hint_rec = self.ctrl_party.choose_action(active_u, self.units, self.bmap, self.boards[0], self.threat_grid, self.round_num, can_delay=can_delay, pending_ally_uids=pending)
            ai_hint = {"desc": hint_rec.chosen_action}
            for c in cands:
                legal_actions.append({
                    "desc": _describe_action(active_u, c, self.u_by_id),
                    "kind": c.kind, "dest": list(c.dest), "dest_z": c.dest_z,
                    "target_uid": c.target_uid, "ability_idx": c.ability_idx,
                    "aoe_center": list(c.aoe_center), "path_aoos": c.path_aoos, "move_cost": c.move_cost,
                })

        units_out = [
            {
                "uid": u.uid, "name": u.spec.name, "team": u.team,
                "x": u.x, "y": u.y, "z": u.z, "hp": u.hp, "max_hp": u.spec.hp,
                "fp": u.spec.footprint, "alive": u.alive, "fled": u.fled,
                "prone": u.prone, "hidden": u.hidden, "ready": u.ready_interrupt,
                "is_summon": u.is_summon, "polymorph_form": u.polymorph_form,
                "mirror_images": u.mirror_images_count(),
                "feats": list(u.spec.feats),
                "buffs": [b.name for b in u.active_buffs],
                "aoes": [{"idx": i, "name": a.name, "uses": u.aoe_uses[i], "cd": u.aoe_cds[i], "shape": a.shape} for i, a in enumerate(u.spec.aoes)],
                "terrains": [{"idx": i, "name": t.name, "uses": u.terrain_uses[i]} for i, t in enumerate(u.spec.terrains)],
                "summons": [{"idx": i, "name": s.name, "creature": s.creature_name, "uses": u.summon_uses[i]} for i, s in enumerate(u.spec.summons)],
                "polymorphs": [{"idx": i, "name": p.name, "form": p.form_name, "uses": u.poly_uses[i]} for i, p in enumerate(u.spec.polymorphs)],
            }
            for u in self.units
        ]
        traps_out = [
            {"name": t.name, "x": t.x, "y": t.y, "spotted": t.spotted, "triggered": t.triggered}
            for t in self.room_traps if t.spotted or t.triggered
        ]

        return {
            "title": self.title,
            "preset_id": self.preset_id,
            "seed": self.seed,
            "round": self.round_num,
            "winner": self.winner,
            "gm_override": self.gm_override,
            "roguelike": {
                "active": self.roguelike_active,
                "campaign_mode": self.campaign_mode,
                "ap_key": self.campaign_ap_key,
                "ap_title": self.campaign_ap_title,
                "chapter": self.campaign_chapter,
                "xp": self.campaign_xp,
                "gold": self.campaign_gold,
                "needs_campfire": self.campaign_needs_campfire,
                "room_idx": self.roguelike_room_idx,
                "total_rooms": len(self.roguelike_rooms),
                "wand_charges": self.wand_charges,
                "loot_offers": self.loot_offers,
                "loot_claimed": self.loot_claimed,
            },
            "party_config": {
                "classes": self.party_classes,
                "level": self.party_level,
                "optimize_wbl": self.optimize_wbl,
                "optimize_feats": self.optimize_feats,
                "feat_lists": self.party_feat_lists,
                "gear_receipts": self.party_gear_receipts,
            },
            "map_w": self.bmap.width, "map_h": self.bmap.height,
            "walls": [list(w) for w in sorted(self.bmap.walls)],
            "objectives": [list(o) for o in sorted(self.bmap.objectives.keys())],
            "modifiers": [{"x": p[0], "y": p[1], "kind": m.kind, "turns": m.turns_left} for p, m in self.bmap.modifiers.items()],
            "traps": traps_out,
            "units": units_out,
            "active_uid": active_uid,
            "active_team": active_u.team if active_u else -1,
            "active_name": active_u.spec.name if active_u else "",
            "reachable": reachable,
            "legal_actions": legal_actions,
            "ai_hint": ai_hint,
            "party_beliefs": self.boards[0].summary_dict(),
            "monster_beliefs": self.boards[1].summary_dict(),
            "monster_tms": self.boards[1].recent_tms_events(6),
            "party_tms": self.boards[0].recent_tms_events(6),
            "last_monster_receipt": self.last_monster_receipt,
            "combat_log": self.combat_log[-26:],
            "stats": self.stats,
        }


def make_handler(session: SandboxSession, html_path: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any, status: int = 200) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                html = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if parsed.path == "/api/presets":
                self._send_json(PRESETS)
                return
            if parsed.path == "/api/templates":
                self._send_json({"featured": FEATURED_TEMPLATES, "all_count": len(session.sys_index.templates)})
                return
            if parsed.path == "/api/classes":
                self._send_json(list(CLASS_PROFILES.keys()) + list(PRESTIGE_CLASSES.keys()))
                return
            if parsed.path == "/api/ap_catalog":
                self._send_json(AP_CATALOG)
                return
            if parsed.path == "/api/state":
                with session.lock:
                    self._send_json(session.get_state())
                return
            if parsed.path == "/api/search":
                qs = parse_qs(parsed.query)
                q = (qs.get("q", [""])[0]).strip().lower()
                matches = []
                seen = set()
                for c in session.bestiary.values():
                    if not q or q in c.name.lower():
                        matches.append({"name": c.name, "cr": c.cr, "source": "Bestiary"})
                        seen.add(c.name.lower())
                for k in session.sys_index.statblock_paths:
                    if "[" in k:
                        continue
                    if (not q or q in k.lower()) and k.lower() not in seen:
                        matches.append({"name": k, "cr": 0, "source": "StatblockLib"})
                        seen.add(k.lower())
                        if len(matches) >= 60:
                            break
                matches.sort(key=lambda r: (0 if r["source"] == "Bestiary" else 1, abs((r["cr"] or 6.0) - 6.0), r["name"]))
                self._send_json(matches[:25])
                return
            self._send_json({"error": "not found"}, status=404)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            with session.lock:
                if self.path == "/api/new_game":
                    self._send_json(session.new_game(
                        preset_id=payload.get("preset_id", "drider_troll_wolf"),
                        custom_monsters=payload.get("custom_monsters"),
                        template_name=payload.get("template", ""),
                        seed=int(payload.get("seed", 12)),
                        belief_mode_party=payload.get("belief_mode_party", "realistic"),
                        party_classes=payload.get("party_classes"),
                        party_level=payload.get("party_level"),
                        optimize_wbl=payload.get("optimize_wbl"),
                        optimize_feats=payload.get("optimize_feats"),
                    ))
                elif self.path == "/api/start_campaign":
                    self._send_json(session.start_campaign(
                        ap_key=str(payload.get("ap_key", "crimson_throne")),
                        seed=int(payload.get("seed", 42)),
                        party_classes=payload.get("party_classes"),
                        enable_prestige=bool(payload.get("enable_prestige", True)),
                        optimize_feats=bool(payload.get("optimize_feats", True)),
                    ))
                elif self.path == "/api/campfire_rest":
                    self._send_json(session.campfire_rest_and_levelup())
                elif self.path == "/api/start_roguelike":
                    self._send_json(session.start_roguelike(
                        seed=int(payload.get("seed", 42)),
                        party_classes=payload.get("party_classes"),
                        party_level=payload.get("party_level"),
                        optimize_wbl=bool(payload.get("optimize_wbl", True)),
                    ))
                elif self.path == "/api/draft_loot":
                    self._send_json(session.draft_loot(int(payload.get("offer_idx", 0)), int(payload.get("hero_uid", 0))))
                elif self.path == "/api/use_wand":
                    self._send_json(session.use_wand_clw())
                elif self.path == "/api/next_room":
                    self._send_json(session.next_roguelike_room())
                elif self.path == "/api/player_action":
                    self._send_json(session.apply_player_action(payload))
                elif self.path == "/api/auto_player":
                    self._send_json(session.step_ai())
                elif self.path == "/api/step_ai":
                    self._send_json(session.step_ai())
                elif self.path == "/api/override":
                    self._send_json(session.set_override(str(payload.get("mode", "normal"))))
                elif self.path == "/api/preview_aoe":
                    self._send_json(session.preview_aoe(str(payload.get("kind", "aoe")), int(payload.get("ability_idx", 0)), int(payload.get("cx", 0)), int(payload.get("cy", 0))))
                else:
                    self._send_json({"error": "unknown endpoint"}, status=404)

    return Handler


def start_server(host: str = "127.0.0.1", port: int = 8765) -> Tuple[ThreadingHTTPServer, SandboxSession]:
    bestiary = load_bestiary_v2()
    sys_index = PF1SystemIndex.load_or_build()
    session = SandboxSession(bestiary, sys_index)
    html_path = Path(REPO_ROOT) / "sandbox" / "index.html"
    server = ThreadingHTTPServer((host, port), make_handler(session, html_path))
    return server, session


def main() -> None:
    ap = argparse.ArgumentParser(description="PF1e v3.0 Whole-System Playable Sandbox & Roguelike")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    server, _ = start_server(args.host, args.port)
    print(f"PF1e v3.0 Playable Tabletop Sandbox & Roguelike running at http://{args.host}:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down sandbox server.")
        server.shutdown()


if __name__ == "__main__":
    main()
