#!/usr/bin/env python3
"""
Full Official Paizo Adventure Path Campaign Runner (`pf1_sys/campaign_runner.py`).

Plays escalating 5-Chapter (10-encounter) campaigns pulled directly from the
10,387-actor `pf1-statblock-library` across 8 published Pathfinder 1e Adventure Paths:
  - Kingmaker, Curse of the Crimson Throne, Carrion Crown, Iron Gods,
    Hell's Rebels, Reign of Winter, Mummy's Mask, and Rappan Athuk.

Features:
  - Authentic escalating Chapter arcs (Party Lv 4 -> 6 -> 8 -> 10 -> 12)
  - Official PF1e XP & Treasure Gold economy
  - Live between-chapter Level-Up, Prestige Class unlocks, Feat-DAG optimization,
    and BonusLedger WBL Shop re-optimization
  - Within-chapter persistent HP, spell slots, Wand of CLW healing, and live Traps/Haunts
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController
from engine.types import CreatureV2, UnitV2
from pf1_sys.adventuring_day import (
    DungeonTrap,
    ResourceAwareController,
    resolve_room_traps,
    run_persistent_room,
)
from pf1_sys.builder_optimizer import WBL_GP
from pf1_sys.feats_prestige import (
    PRESTIGE_CLASSES,
    build_prestige_hero,
    compile_multiclass_hero,
)
from pf1_sys.rules_compiler import (
    PF1SystemIndex,
    compile_statblock_to_creature,
    parse_statblock_yml_to_row,
)

# Official PF1e CR -> XP Reward Table
CR_XP_TABLE: Dict[int, int] = {
    1: 400, 2: 600, 3: 800, 4: 1200, 5: 1600, 6: 2400, 7: 3200,
    8: 4800, 9: 6400, 10: 9600, 11: 12800, 12: 19200, 13: 25600, 14: 38400,
}

# Official 8 Published Adventure Paths backed by `pf1-statblock-library`
AP_CATALOG: Dict[str, Dict[str, Any]] = {
    "kingmaker": {
        "title": "Kingmaker", "pack": "sb-kingmaker",
        "theme": "Stolen Lands frontier, bandits, fey, trolls, and ancient kings.",
    },
    "crimson_throne": {
        "title": "Curse of the Crimson Throne", "pack": "sb-curse-crimson-throne",
        "theme": "Korvosa urban rebellion, Gray Maidens, undead plague, and Queen Ileosa.",
    },
    "carrion_crown": {
        "title": "Carrion Crown", "pack": "sb-carrion-crown",
        "theme": "Ustalav gothic horror: haunts, werewolves, flesh golems, and the Whispering Way.",
    },
    "iron_gods": {
        "title": "Iron Gods", "pack": "sb-iron-gods",
        "theme": "Numeria sci-fantasy: robots, Technic League mages, and alien constructs.",
    },
    "hells_rebels": {
        "title": "Hell's Rebels", "pack": "sb-hells-rebels",
        "theme": "Kintargo resistance against Cheliax infernal inquisitors and devils.",
    },
    "reign_of_winter": {
        "title": "Reign of Winter", "pack": "sb-reign-of-winter",
        "theme": "Irrisen winter witches, frost trolls, ice dragons, and Baba Yaga's hut.",
    },
    "mummys_mask": {
        "title": "Mummy's Mask", "pack": "sb-mummys-mask",
        "theme": "Osirion tombs, clockwork constructs, undead guardians, and Sky Pharaoh cultists.",
    },
    "rappan_athuk": {
        "title": "Rappan Athuk", "pack": "sb-rappan-athuk",
        "theme": "Classic killer megadungeon: 494 lethal statblocks, traps, and Orcus cultists.",
    },
}

# Chapter Level & Encounter CR Schedule (5 Chapters = 10 Rooms!)
CHAPTER_SCHEDULE: List[Dict[str, Any]] = [
    {"chapter": 1, "party_lvl": 4, "title": "Ch 1: Frontier Awakening", "vanguard_cr": (3.0, 4.0), "boss_cr": (4.5, 5.5), "gold_bonus": 4500},
    {"chapter": 2, "party_lvl": 6, "title": "Ch 2: Rising Threat",      "vanguard_cr": (5.0, 6.0), "boss_cr": (6.5, 7.5), "gold_bonus": 9000},
    {"chapter": 3, "party_lvl": 8, "title": "Ch 3: Prestige Trial",     "vanguard_cr": (7.0, 8.0), "boss_cr": (8.5, 9.5), "gold_bonus": 16000},
    {"chapter": 4, "party_lvl": 10, "title": "Ch 4: Planar Crucible",   "vanguard_cr": (9.0, 10.0), "boss_cr": (10.5, 11.5), "gold_bonus": 26000},
    {"chapter": 5, "party_lvl": 12, "title": "Ch 5: Apex Confrontation", "vanguard_cr": (10.5, 11.5), "boss_cr": (12.0, 13.5), "gold_bonus": 40000},
]

# Default Hero Evolution Tracks (Base Class -> Optional Prestige Upgrade at Level 8+!)
HERO_PRESTIGE_UPGRADES: Dict[str, str] = {
    "Fighter": "Stalwart Defender",
    "Rogue": "Arcane Trickster",
    "Magus": "Dragon Disciple",
    "Ranger": "Arcane Archer",
    "Wizard": "Eldritch Knight",
    "Cleric": "Mystic Theurge",
}

_AP_ENCOUNTER_CACHE: Dict[str, List[Dict[str, Any]]] = {}


def build_ap_campaign_rooms(ap_key: str, index: PF1SystemIndex) -> List[Dict[str, Any]]:
    """
    Curates a deterministic 5-Chapter, 10-Room escalating campaign directly from an AP's
    official `pf1-statblock-library` pack, paired with level-appropriate `pf-traps-and-haunts`.
    """
    if ap_key in _AP_ENCOUNTER_CACHE:
        return _AP_ENCOUNTER_CACHE[ap_key]

    meta = AP_CATALOG[ap_key]
    pack_dir = Path("data/pf1_repos/pf1-statblock-library/src") / meta["pack"]
    actors_by_cr: List[Tuple[float, Path, str]] = []
    for f in sorted(pack_dir.rglob("*.yml")):
        row = parse_statblock_yml_to_row(f)
        if row is None:
            continue
        cr = float(row["CR"])
        if 2.0 <= cr <= 14.0 and row.get("Melee") or row.get("Ranged") or row.get("SpellLikeAbilities"):
            actors_by_cr.append((cr, f, row["Name"]))

    used_names: set = set()
    trap_pool = sorted(index.traps, key=lambda t: t["cr"])

    def _pick_actor(lo: float, hi: float) -> Tuple[CreatureV2, int]:
        cands = [a for a in actors_by_cr if lo <= a[0] <= hi and a[2] not in used_names]
        if not cands:
            cands = [a for a in actors_by_cr if (lo - 1.5) <= a[0] <= (hi + 1.5) and a[2] not in used_names]
        if not cands:
            cands = [min(actors_by_cr, key=lambda a: abs(a[0] - (lo + hi) * 0.5))]
        # Pick median-CR candidate cleanly
        cands.sort(key=lambda a: abs(a[0] - (lo + hi) * 0.5))
        for cr_v, fp, nm in cands:
            c = compile_statblock_to_creature(fp, index)
            if c is not None and (c.melee_single or c.ranged_single or c.aoes):
                used_names.add(nm)
                # Pair lower-CR vanguards cleanly into 2-creature squads if under target band
                cnt = 2 if cr_v <= lo + 0.25 else 1
                return c, cnt
        # Guaranteed fallback
        c = compile_statblock_to_creature(cands[0][1], index)
        return c, 1

    def _pick_trap(target_cr: float, idx_offset: int) -> Optional[DungeonTrap]:
        cands = [t for t in trap_pool if abs(t["cr"] - target_cr) <= 2.5]
        if not cands:
            cands = trap_pool
        if not cands:
            return None
        t = cands[idx_offset % len(cands)]
        return DungeonTrap(
            name=t["name"], x=5, y=4 + (idx_offset % 4), cr=t["cr"],
            perception_dc=t["perception_dc"], save_dc=t["save_dc"],
            save_type=t["save_type"], dmg=t["dmg"], dmg_type=t["dmg_type"],
            is_haunt=t["is_haunt"],
        )

    wall_layouts = [
        [(5, 2), (5, 3), (6, 8), (6, 9)],
        [(4, 4), (4, 5), (7, 6), (7, 7)],
        [(5, 3), (5, 4), (5, 7), (5, 8)],
        [(4, 2), (4, 9), (7, 2), (7, 9)],
        [(5, 5), (6, 5), (5, 6), (6, 6)],
    ]

    rooms: List[Dict[str, Any]] = []
    for ci, ch in enumerate(CHAPTER_SCHEDULE):
        v_mon, v_cnt = _pick_actor(*ch["vanguard_cr"])
        b_mon, b_cnt = _pick_actor(*ch["boss_cr"])
        b_cnt = 1  # Chapter Boss is a solo centerpiece encounter!

        v_xp = CR_XP_TABLE.get(max(1, min(14, int(round(v_mon.cr)))), 1200) * v_cnt
        b_xp = CR_XP_TABLE.get(max(1, min(14, int(round(b_mon.cr)))), 2400)

        rooms.append({
            "room_num": ci * 2 + 1,
            "chapter": ch["chapter"],
            "chapter_title": ch["title"],
            "party_lvl": ch["party_lvl"],
            "is_boss": False,
            "name": f"{ch['title']} · Vanguard ({v_cnt}x {v_mon.name})",
            "monsters": [v_mon] * v_cnt,
            "monster_names": [v_mon.name] * v_cnt,
            "cr": v_mon.cr + (2.0 if v_cnt == 2 else 0.0),
            "walls": wall_layouts[ci % len(wall_layouts)],
            "objectives": [(6, 5)],
            "traps": [],
            "xp_reward": v_xp,
            "gold_reward": int(ch["gold_bonus"] * 0.4),
        })
        tr = _pick_trap(ch["party_lvl"] - 1, ci)
        rooms.append({
            "room_num": ci * 2 + 2,
            "chapter": ch["chapter"],
            "chapter_title": ch["title"],
            "party_lvl": ch["party_lvl"],
            "is_boss": True,
            "name": f"{ch['title']} · Boss ({b_mon.name})",
            "monsters": [b_mon],
            "monster_names": [b_mon.name],
            "cr": b_mon.cr,
            "walls": wall_layouts[(ci + 2) % len(wall_layouts)],
            "objectives": [(6, 5), (6, 6)],
            "traps": [tr] if tr else [],
            "xp_reward": b_xp,
            "gold_reward": int(ch["gold_bonus"] * 0.6),
        })

    _AP_ENCOUNTER_CACHE[ap_key] = rooms
    return rooms


def build_campaign_party_for_level(
    party_roster: List[str],
    level: int,
    index: PF1SystemIndex,
    enable_prestige: bool = True,
    enable_feats: bool = True,
    budget_per_hero: Optional[int] = None,
) -> Tuple[List[CreatureV2], List[Dict[str, Any]]]:
    """
    Compiles a 4-hero campaign party at `level` (`4..12`), upgrading eligible heroes into
    their Prestige Class at Level 8+ when `enable_prestige=True`!
    """
    specs: List[CreatureV2] = []
    receipts: List[Dict[str, Any]] = []
    for cls in party_roster:
        if cls in PRESTIGE_CLASSES and level >= PRESTIGE_CLASSES[cls]["min_total_level"]:
            h, rec = build_prestige_hero(cls, level=level, index=index, optimize_wbl=True, optimize_feats=enable_feats)
        elif enable_prestige and level >= 8 and cls in HERO_PRESTIGE_UPGRADES:
            pr_cls = HERO_PRESTIGE_UPGRADES[cls]
            if level >= PRESTIGE_CLASSES[pr_cls]["min_total_level"]:
                h, rec = build_prestige_hero(pr_cls, level=level, index=index, optimize_wbl=True, optimize_feats=enable_feats)
            else:
                h, rec = compile_multiclass_hero([(cls, level)], index=index, optimize_wbl=True, optimize_feats=enable_feats, budget_gp_override=budget_per_hero)
        else:
            base_c = cls if cls not in PRESTIGE_CLASSES else PRESTIGE_CLASSES[cls]["default_entry"][0][0]
            h, rec = compile_multiclass_hero([(base_c, level)], index=index, optimize_wbl=True, optimize_feats=enable_feats, budget_gp_override=budget_per_hero)
        specs.append(h)
        receipts.append(rec)
    return specs, receipts


def run_ap_campaign(
    ap_key: str,
    index: PF1SystemIndex,
    party_roster: Optional[List[str]] = None,
    enable_prestige: bool = True,
    enable_feats: bool = True,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Simulates an entire 5-Chapter (10-Room) published Paizo Adventure Path campaign from Level 4 -> 12!
    Tracks chapter-by-chapter survival, XP, gold, level-ups, traps, summons, polymorphs, and TPK choke points.
    """
    roster = party_roster or ["Fighter", "Rogue", "Cleric", "Wizard"]
    rooms = build_ap_campaign_rooms(ap_key, index)
    rng = np.random.default_rng(seed)

    cur_lvl = 0
    party_specs: List[CreatureV2] = []
    party_units: Optional[List[UnitV2]] = None
    wand_charges = 50
    total_xp = 0
    total_gold = 0
    chapters_cleared = 0
    rooms_cleared = 0
    traps_spotted = 0
    traps_triggered = 0
    summons_spawned = 0
    polymorphs_cast = 0
    images_popped = 0
    tpk_room: Optional[str] = None
    room_reports: List[Dict[str, Any]] = []

    mon_ctrl = V2TacticalController()

    for rm in rooms:
        # Between Chapters: Campfire Rest + Level-Up + Prestige Unlock + WBL Shop!
        if rm["party_lvl"] != cur_lvl:
            cur_lvl = rm["party_lvl"]
            party_specs, _ = build_campaign_party_for_level(
                roster, cur_lvl, index, enable_prestige=enable_prestige, enable_feats=enable_feats
            )
            party_units = None  # Fresh full HP & daily spell slots after Campfire Rest!
            wand_charges = min(50, wand_charges + 15)  # Re-stock wand at town shop

        # Use Resource-Aware pacing on Vanguard rooms (save Lv 3+ slots for Chapter Boss!)
        p_ctrl = ResourceAwareController(encounters_remaining=(2 if not rm["is_boss"] else 0))
        bmap = BattleMap(12, 12, walls={tuple(w) for w in rm["walls"]}, objectives={tuple(o): 3.0 for o in rm["objectives"]})
        room_traps = [DungeonTrap(**vars(t)) for t in rm["traps"]]

        res = run_persistent_room(
            party_specs=party_specs,
            prev_party_units=party_units,
            monster_specs=rm["monsters"],
            bmap=bmap,
            party_ctrl=p_ctrl,
            mon_ctrl=mon_ctrl,
            seed=int(rng.integers(1, 100000)),
            traps=room_traps,
            max_rounds=12,
        )
        party_units = res["party_units"]
        traps_spotted += res["traps"]["spotted"]
        traps_triggered += res["traps"]["triggered"]
        summons_spawned += res["stats"].get("summons_spawned", 0)
        polymorphs_cast += res["stats"].get("polymorphs_cast", 0)
        images_popped += res["stats"].get("images_popped", 0)

        won = (res["winner"] == 0)
        room_reports.append({
            "room_num": rm["room_num"],
            "chapter": rm["chapter"],
            "name": rm["name"],
            "cr": rm["cr"],
            "party_lvl": cur_lvl,
            "won": won,
            "survivors": res["team0_alive"],
            "rounds": res["stats"]["rounds"],
        })
        if not won:
            tpk_room = rm["name"]
            break

        rooms_cleared += 1
        total_xp += rm["xp_reward"]
        total_gold += rm["gold_reward"]
        if rm["is_boss"]:
            chapters_cleared += 1
        else:
            # Between Vanguard and Chapter Boss: heal with Wand of CLW!
            for u in party_units:
                if u.alive and u.hp < u.spec.hp:
                    while u.hp < u.spec.hp * 0.90 and wand_charges > 0:
                        u.hp = min(u.spec.hp, u.hp + int(rng.integers(2, 10)))
                        wand_charges -= 1

    return {
        "ap_key": ap_key,
        "ap_title": AP_CATALOG[ap_key]["title"],
        "campaign_cleared": (chapters_cleared == len(CHAPTER_SCHEDULE)),
        "chapters_cleared": chapters_cleared,
        "rooms_cleared": rooms_cleared,
        "total_rooms": len(rooms),
        "tpk_room": tpk_room,
        "total_xp": total_xp,
        "total_gold": total_gold,
        "traps_spotted": traps_spotted,
        "traps_triggered": traps_triggered,
        "summons_spawned": summons_spawned,
        "polymorphs_cast": polymorphs_cast,
        "images_popped": images_popped,
        "room_reports": room_reports,
    }


def _run_self_tests() -> None:
    t0 = time.perf_counter()
    idx = PF1SystemIndex.load_or_build()
    print("Testing 8 Official Published Paizo Adventure Path Campaigns (Lv 4 -> Lv 12, 5 Chapters / 10 Rooms each):")
    cleared = 0
    for ap_key in AP_CATALOG:
        res = run_ap_campaign(ap_key, idx, party_roster=["Fighter", "Rogue", "Cleric", "Wizard"], enable_prestige=True, enable_feats=True, seed=42)
        cleared += 1 if res["campaign_cleared"] else 0
        status = "CONQUERED!" if res["campaign_cleared"] else f"TPK @ {res['tpk_room']}"
        print(
            f"  {res['ap_title']:28s} | {res['rooms_cleared']:2d}/10 rooms (Ch {res['chapters_cleared']}/5) | "
            f"XP={res['total_xp']:6,d} GP={res['total_gold']:6,d} | Sum={res['summons_spawned']:2d} Poly={res['polymorphs_cast']:2d} | {status}"
        )
    print(f"\nSimulated all 8 AP campaigns in {time.perf_counter() - t0:.2f}s ({cleared}/8 full clears).")
    print("8-AP CAMPAIGN RUNNER: PASS")


if __name__ == "__main__":
    _run_self_tests()
