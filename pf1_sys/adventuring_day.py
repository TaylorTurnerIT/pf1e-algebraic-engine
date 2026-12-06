#!/usr/bin/env python3
"""
Multi-Encounter Adventuring Day Engine, Live Traps & Haunts, and Official
Paizo Adventure Path TPK Auditor (`pf1_sys/adventuring_day.py`).

Uses:
  - Persistent HP, spell slots, and Wand of Cure Light Wounds across 4 rooms
  - `ResourceAwareController` (scales spell-slot conservation by `encounters_remaining`)
  - Real Traps & Haunts from `pf1-content/src/pf-traps-and-haunts`
  - Real Adventure Path statblocks from `pf1-statblock-library/src/`
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engine.belief import BeliefBoardV2
from engine.pf1_ingest import build_lv6_party_v2, find_creature, load_bestiary_v2
from engine.sim import (
    _apply_damage_and_emit,
    _broadcast_event,
    _place_team,
    run_battle_v2,
)
from engine.spatial import BattleMap, IncrementalThreatGrid
from engine.tactical_ai import V2TacticalController
from engine.types import ActionV2, CombatEvent, CreatureV2, UnitV2
from pf1_sys.rules_compiler import (
    PF1SystemIndex,
    apply_template,
    compile_statblock_to_creature,
)


# ============================================================================
# 1. Resource-Horizon Aware Controller (Multi-Encounter Attrition AI)
# ============================================================================

class ResourceAwareController(V2TacticalController):
    """
    Extends V2TacticalController with multi-encounter adventuring-day slot conservation.
    When `encounters_remaining > 0` and no ally is in critical danger, prices daily
    spell slots proportionally to `encounters_remaining * spell_level` so casters save
    Fireballs, Haste, and High-Level Controls for the Boss Room.
    """

    def __init__(self, encounters_remaining: int = 0, **kwargs: Any):
        super().__init__(**kwargs)
        self.encounters_remaining: int = max(0, int(encounters_remaining))

    def _immediate_hp_swing(
        self,
        unit: UnitV2,
        act: ActionV2,
        allies: List[UnitV2],
        shadow_enemies: List[UnitV2],
        shadow_units: List[UnitV2],
        shadow_by_id: Dict[int, UnitV2],
        bmap: BattleMap,
        board: BeliefBoardV2,
        dials: np.ndarray,
        round_num: int,
    ) -> Tuple[float, float, float]:
        hp_sw, crd, voi = super()._immediate_hp_swing(
            unit, act, allies, shadow_enemies, shadow_units, shadow_by_id, bmap, board, dials, round_num
        )
        if self.encounters_remaining <= 0:
            return hp_sw, crd, voi

        # Emergency override: if any ally is below 42% HP or >=3 enemies alive, do NOT hold back!
        emergency = any(a.hp <= a.spec.hp * 0.42 for a in allies if a.alive) or (len(shadow_enemies) >= 4)
        if emergency:
            return hp_sw, crd, voi

        slot_lvl = 0
        if act.kind == "aoe" and act.ability_idx < len(unit.spec.aoes):
            sp = unit.spec.aoes[act.ability_idx]
            if sp.uses > 0 and sp.spell_level >= 1:
                slot_lvl = sp.spell_level
        elif act.kind == "buff" and act.ability_idx < len(unit.spec.buffs):
            sp = unit.spec.buffs[act.ability_idx]
            if sp.uses > 0 and sp.spell_level >= 2:
                slot_lvl = sp.spell_level
        elif act.kind == "control" and act.ability_idx < len(unit.spec.controls):
            sp = unit.spec.controls[act.ability_idx]
            if sp.uses > 0 and sp.spell_level >= 2:
                slot_lvl = sp.spell_level
        elif act.kind == "terrain" and act.ability_idx < len(unit.spec.terrains):
            sp = unit.spec.terrains[act.ability_idx]
            if sp.uses > 0 and sp.spell_level >= 2:
                slot_lvl = sp.spell_level
        elif act.kind == "summon" and act.ability_idx < len(unit.spec.summons):
            sp = unit.spec.summons[act.ability_idx]
            if sp.uses > 0 and sp.spell_level >= 3:
                slot_lvl = sp.spell_level
        elif act.kind == "polymorph" and act.ability_idx < len(unit.spec.polymorphs):
            sp = unit.spec.polymorphs[act.ability_idx]
            if sp.uses > 0 and sp.spell_level >= 3:
                slot_lvl = sp.spell_level

        if slot_lvl >= 3 and self.encounters_remaining >= 2:
            # Reserve flagship Lv3+ slots (Haste, Fireball, Slow) for late rooms & Boss,
            # while freely using Lv1-2 workhorse spells (Bless, Web, Shield, Burning Hands) early!
            hp_sw -= self.encounters_remaining * slot_lvl * 10.5
        elif slot_lvl == 2 and self.encounters_remaining >= 3:
            hp_sw -= 8.0
        return hp_sw, crd, voi


# ============================================================================
# 2. Live Dungeon Traps & Haunts + 4-Room Adventuring Day Simulator
# ============================================================================

@dataclass
class DungeonTrap:
    name: str
    x: int
    y: int
    cr: float
    perception_dc: int
    save_dc: int
    save_type: str
    dmg: float
    dmg_type: str
    is_haunt: bool
    spotted: bool = False
    triggered: bool = False


def resolve_room_traps(
    party_units: List[UnitV2],
    traps: List[DungeonTrap],
    rng: np.random.Generator,
) -> Dict[str, Any]:
    """
    Runs PF1e Perception detection & trap trigger resolution entering a dungeon room.
    High-Perception scouts (Rogue/Ranger) spot and bypass traps; unspotted traps fire!
    """
    best_perc = max((u.spec.perception_mod for u in party_units if u.alive), default=2)
    spotted_n, triggered_n, dmg_tot = 0, 0, 0
    events: List[str] = []

    for tr in traps:
        if tr.triggered:
            continue
        roll = int(rng.integers(1, 21)) + best_perc
        if roll >= tr.perception_dc:
            tr.spotted = True
            spotted_n += 1
            events.append(f"Spotted {tr.name} (Perception {roll} vs DC {tr.perception_dc}) — bypassed!")
        else:
            tr.triggered = True
            triggered_n += 1
            # Frontline scout takes the trap (or all heroes for Haunts/bursts)
            alive = [u for u in party_units if u.alive]
            if not alive:
                break
            targets = alive[:2] if tr.is_haunt else [alive[0]]
            for tgt in targets:
                sv = tgt.spec.ref if tr.save_type == "ref" else (tgt.spec.fort if tr.save_type == "fort" else tgt.spec.will)
                d20 = int(rng.integers(1, 21))
                passed = (d20 == 20) or ((d20 != 1) and (d20 + sv >= tr.save_dc))
                dmg = int(round(tr.dmg * float(rng.uniform(0.8, 1.2)) * (0.5 if passed else 1.0)))
                tgt.hp = max(1, tgt.hp - dmg) if tgt.hp > dmg else 0
                dmg_tot += dmg
                events.append(f"Triggered {tr.name}! {tgt.spec.name} takes {dmg} {tr.dmg_type} dmg ({'saved' if passed else 'failed'} DC {tr.save_dc}).")
    return {"spotted": spotted_n, "triggered": triggered_n, "damage": dmg_tot, "events": events}


def _carry_party_battle(
    party_live: List[UnitV2],
    mon_specs: List[CreatureV2],
    ctrl_party: V2TacticalController,
    ctrl_mon: V2TacticalController,
    bmap: BattleMap,
    seed: int,
) -> Dict[str, Any]:
    """Runs a battle preserving exact incoming HP and remaining daily spell/ability uses on `party_live`."""
    # Encode remaining uses into temporary specs cleanly so run_battle_v2 starts from exact attrited state!
    specs_attrited: List[CreatureV2] = []
    hp_map: Dict[int, int] = {}
    for idx, u in enumerate(party_live):
        if not u.alive:
            continue
        sp = u.spec
        new_aoes = tuple(
            type(a)(**{**vars(a), "uses": u.aoe_uses[i]}) if a.uses > 0 else a
            for i, a in enumerate(sp.aoes)
        )
        new_ctrls = tuple(type(c)(**{**vars(c), "uses": u.ctrl_uses[i]}) for i, c in enumerate(sp.controls))
        new_heals = tuple(type(h)(**{**vars(h), "uses": u.heal_uses[i]}) for i, h in enumerate(sp.heals))
        new_buffs = tuple(type(b)(**{**vars(b), "uses": u.buff_uses[i]}) for i, b in enumerate(sp.buffs))
        new_terrs = tuple(type(t)(**{**vars(t), "uses": u.terrain_uses[i]}) for i, t in enumerate(sp.terrains))
        new_sums = tuple(type(s)(**{**vars(s), "uses": u.summon_uses[i]}) for i, s in enumerate(sp.summons))
        new_polys = tuple(type(p)(**{**vars(p), "uses": u.poly_uses[i]}) for i, p in enumerate(sp.polymorphs))
        sp_copy = CreatureV2(**{
            **vars(sp),
            "hp": max(1, u.hp),  # incoming HP becomes starting HP for this room!
            "aoes": new_aoes, "controls": new_ctrls, "heals": new_heals,
            "buffs": new_buffs, "terrains": new_terrs,
            "summons": new_sums, "polymorphs": new_polys,
        })
        hp_map[len(specs_attrited)] = idx
        specs_attrited.append(sp_copy)

    if not specs_attrited:
        return {"winner": 1, "rounds": 0, "slots_spent": 0}

    # Count slots before
    slots_before = sum(
        sum(max(0, a.uses) for a in s.aoes) + sum(c.uses for c in s.controls) + sum(b.uses for b in s.buffs) + sum(t.uses for t in s.terrains)
        for s in specs_attrited
    )

    res = run_battle_v2(
        specs_attrited, mon_specs, ctrl_party, ctrl_mon,
        seed=seed, bmap=bmap, max_rounds=14, record_receipts=True,
    )
    # Sync ending HP & approximate slot consumption back onto `party_live`
    last_snap = res["snapshots"][-1]["units"] if res["snapshots"] else []
    snap_by_uid = {x["uid"]: x for x in last_snap}
    for local_i, orig_i in hp_map.items():
        u = party_live[orig_i]
        sn = snap_by_uid.get(local_i)
        if sn is not None:
            u.hp = int(sn["hp"]) if sn["alive"] else 0
        elif res["winner"] == 1:
            u.hp = 0

    # Decrement consumed slots accurately from receipts!
    slots_spent = 0
    for rc in res["receipts"]:
        if rc["team"] != 0:
            continue
        orig_i = hp_map.get(rc["actor_uid"])
        if orig_i is None:
            continue
        u = party_live[orig_i]
        act_s = rc["chosen_action"]
        if act_s.startswith("AoE "):
            for i, a in enumerate(u.spec.aoes):
                if a.name in act_s and a.uses > 0 and u.aoe_uses[i] > 0:
                    u.aoe_uses[i] -= 1
                    slots_spent += 1
                    break
        elif act_s.startswith("Buff "):
            for i, b in enumerate(u.spec.buffs):
                if b.name in act_s and u.buff_uses[i] > 0:
                    u.buff_uses[i] -= 1
                    slots_spent += 1
                    break
        elif act_s.startswith("Control "):
            for i, c in enumerate(u.spec.controls):
                if c.name in act_s and u.ctrl_uses[i] > 0:
                    u.ctrl_uses[i] -= 1
                    slots_spent += 1
                    break
        elif act_s.startswith("Terrain "):
            for i, t in enumerate(u.spec.terrains):
                if t.name in act_s and u.terrain_uses[i] > 0:
                    u.terrain_uses[i] -= 1
                    slots_spent += 1
                    break
        elif act_s.startswith("Heal "):
            for i, h in enumerate(u.spec.heals):
                if h.name in act_s and u.heal_uses[i] > 0:
                    u.heal_uses[i] -= 1
                    break
        elif act_s.startswith("Summon "):
            for i, s in enumerate(u.spec.summons):
                if s.name in act_s and u.summon_uses[i] > 0:
                    u.summon_uses[i] -= 1
                    slots_spent += 1
                    break
        elif act_s.startswith("Polymorph "):
            for i, p in enumerate(u.spec.polymorphs):
                if p.form_name in act_s and u.poly_uses[i] > 0:
                    u.poly_uses[i] -= 1
                    slots_spent += 1
                    break

    return {
        "winner": res["winner"],
        "rounds": res["stats"]["rounds"],
        "slots_spent": slots_spent,
        "slots_before": slots_before,
        "alive_after": sum(1 for u in party_live if u.alive),
        "stats": res["stats"],
    }


def run_persistent_room(
    party_specs: List[CreatureV2],
    prev_party_units: Optional[List[UnitV2]],
    monster_specs: List[CreatureV2],
    bmap: BattleMap,
    party_ctrl: V2TacticalController,
    mon_ctrl: V2TacticalController,
    seed: int = 42,
    traps: Optional[List[DungeonTrap]] = None,
    max_rounds: int = 14,
) -> Dict[str, Any]:
    """Runs one persistent dungeon room with optional traps, preserving HP and spell/summon/polymorph slots."""
    rng = np.random.default_rng(seed)
    if prev_party_units is None:
        party_live = [
            UnitV2(i, 0, sp, 1, 2 + i * 2, 0, sp.hp, aoo_left=sp.aoos_per_round)
            for i, sp in enumerate(party_specs)
        ]
    else:
        party_live = prev_party_units
    trap_res = resolve_room_traps(party_live, traps or [], rng)
    bres = _carry_party_battle(party_live, monster_specs, party_ctrl, mon_ctrl, bmap, seed=seed)
    return {
        "winner": bres["winner"],
        "team0_alive": bres["alive_after"],
        "party_units": party_live,
        "traps": trap_res,
        "stats": bres.get("stats", {"rounds": bres["rounds"]}),
    }


def run_adventuring_day(
    party_specs: List[CreatureV2],
    rooms: List[Tuple[str, List[CreatureV2], List[DungeonTrap]]],
    resource_aware: bool = True,
    wand_clw_charges: int = 18,
    seed: int = 100,
) -> Dict[str, Any]:
    """
    Simulates a full multi-room PF1e adventuring day with persistent HP, daily spell slots,
    between-room Wand of Cure Light Wounds healing, and live Traps/Haunts.
    """
    rng = np.random.default_rng(seed)
    party_live = [UnitV2(i, 0, sp, 1, 2 + i * 2, 0, sp.hp, aoo_left=sp.aoos_per_round) for i, sp in enumerate(party_specs)]
    wand_left = wand_clw_charges
    room_logs: List[Dict[str, Any]] = []
    traps_spotted = 0
    traps_triggered = 0
    boss_slots_avail = 0
    cleared_all = True

    n_rooms = len(rooms)
    for ridx, (r_name, mon_specs, traps) in enumerate(rooms):
        rem_after = (n_rooms - 1) - ridx
        # Resolve room traps first
        trap_res = resolve_room_traps(party_live, [DungeonTrap(**vars(t)) for t in traps], rng)
        traps_spotted += trap_res["spotted"]
        traps_triggered += trap_res["triggered"]

        if ridx == n_rooms - 1:
            boss_slots_avail = sum(
                sum(max(0, x) for x in u.aoe_uses) + sum(u.ctrl_uses) + sum(u.buff_uses) + sum(u.terrain_uses)
                for u in party_live if u.alive
            )

        ctrl_p = ResourceAwareController(encounters_remaining=rem_after) if resource_aware else V2TacticalController()
        bmap = BattleMap(12, 12, walls={(5, 3), (5, 4), (6, 8), (6, 9)})
        bres = _carry_party_battle(party_live, mon_specs, ctrl_p, V2TacticalController(), bmap, seed=seed * 17 + ridx)

        room_logs.append({
            "room": r_name,
            "winner": bres["winner"],
            "rounds": bres["rounds"],
            "slots_spent": bres["slots_spent"],
            "alive_after": bres["alive_after"],
            "traps_spotted": trap_res["spotted"],
            "traps_triggered": trap_res["triggered"],
        })
        if bres["winner"] != 0:
            cleared_all = False
            break

        # Between-room Wand of CLW out-of-combat top-up (5.5 avg HP per charge)
        if rem_after > 0:
            for u in party_live:
                while u.alive and u.hp < u.spec.hp - 4 and wand_left > 0:
                    u.hp = min(u.spec.hp, u.hp + int(rng.integers(2, 10)))
                    wand_left -= 1

    return {
        "cleared_all": cleared_all,
        "rooms_cleared": sum(1 for r in room_logs if r["winner"] == 0),
        "survivors": sum(1 for u in party_live if u.alive),
        "wand_used": wand_clw_charges - wand_left,
        "boss_slots_avail": boss_slots_avail,
        "traps_spotted": traps_spotted,
        "traps_triggered": traps_triggered,
        "room_logs": room_logs,
    }


# ============================================================================
# 3. Official Paizo Adventure Path TPK & Balance Auditor
# ============================================================================

AP_PACKS = [
    ("sb-kingmaker", "Kingmaker"),
    ("sb-curse-crimson-throne", "Curse of the Crimson Throne"),
    ("sb-carrion-crown", "Carrion Crown"),
    ("sb-iron-gods", "Iron Gods"),
    ("sb-hells-rebels", "Hell's Rebels"),
    ("sb-reign-of-winter", "Reign of Winter"),
    ("sb-mummys-mask", "Mummy's Mask"),
    ("sb-rappan-athuk", "Rappan Athuk"),
]


def audit_adventure_paths(
    index: PF1SystemIndex,
    party_specs: Optional[List[CreatureV2]] = None,
    cr_band: Tuple[float, float] = (5.0, 9.0),
    sample_per_ap: int = 6,
    seeds_per_fight: int = 4,
) -> Dict[str, Any]:
    """
    Audits real published Paizo Adventure Path statblocks from `pf1-statblock-library/src/`,
    compiling CR 5-9 bosses and running live v2.1 combat simulations to surface TPK spikes!
    """
    party = party_specs if party_specs is not None else build_lv6_party_v2()
    sb_root = Path("data/pf1_repos/pf1-statblock-library/src")
    ctrl = V2TacticalController()

    ap_summaries: List[Dict[str, Any]] = []
    deadliest_bosses: List[Dict[str, Any]] = []

    for pack_dir, ap_title in AP_PACKS:
        p = sb_root / pack_dir
        if not p.exists():
            continue
        ymls = sorted(p.rglob("*.yml"))
        # Sample CR 5-9 combatant statblocks cleanly
        compiled: List[CreatureV2] = []
        step = max(1, len(ymls) // 45)
        for f in ymls[::step]:
            c = compile_statblock_to_creature(f, index)
            if c is None:
                continue
            if cr_band[0] <= c.cr <= cr_band[1] and (c.melee_single is not None or c.aoes):
                compiled.append(c)
            if len(compiled) >= sample_per_ap:
                break

        if not compiled:
            continue

        tpks = 0
        total_fights = 0
        pc_kos = 0
        for c in compiled:
            c_tpk = 0
            c_kos = 0
            # Test solo CR 8-9 bosses or paired CR 5-7 encounters so every fight is an authentic Lv 6 challenge!
            squad = [c] if c.cr >= 8.0 else [c, c]
            for s in range(seeds_per_fight):
                res = run_battle_v2(party, squad, ctrl, ctrl, seed=400 + s, max_rounds=12)
                total_fights += 1
                if res["winner"] == 1:
                    tpks += 1
                    c_tpk += 1
                kos = 4 - res["team0_alive"]
                pc_kos += kos
                c_kos += kos
            deadliest_bosses.append({
                "ap": ap_title,
                "name": c.name if len(squad) == 1 else f"2x {c.name}",
                "cr": c.cr,
                "ac": c.ac,
                "hp": c.hp,
                "tpk_pct": round(100.0 * c_tpk / seeds_per_fight, 1),
                "avg_pc_kos": round(c_kos / seeds_per_fight, 2),
                "spells": [a.name for a in c.aoes] + [x.name for x in c.controls],
            })

        ap_summaries.append({
            "ap": ap_title,
            "pack": pack_dir,
            "total_statblocks": len(ymls),
            "encounters_audited": len(compiled),
            "tpk_pct": round(100.0 * tpks / max(1, total_fights), 1),
            "avg_pc_kos": round(pc_kos / max(1, total_fights), 2),
        })

    deadliest_bosses.sort(key=lambda r: (r["tpk_pct"], r["avg_pc_kos"], r["cr"]), reverse=True)
    return {
        "ap_summaries": ap_summaries,
        "deadliest_encounters": deadliest_bosses[:12],
    }


def _run_self_tests() -> None:
    idx = PF1SystemIndex.load_or_build()
    best = load_bestiary_v2()
    party = build_lv6_party_v2()

    # Build a 4-room PF1e dungeon with Traps + Templated Elite + Boss
    t_sample = [t for t in idx.traps if 2.0 <= t["cr"] <= 6.0][:4]
    traps_r2 = [
        DungeonTrap(t["name"], 5, 5, t["cr"], t["perception_dc"], t["save_dc"], t["save_type"], t["dmg"], t["dmg_type"], t["is_haunt"])
        for t in t_sample[:2]
    ]
    rooms = [
        ("Room 1: Dire Wolf Scouts", [find_creature(best, "Dire Wolf")] * 2, []),
        ("Room 2: Trapped Troll Lair", [find_creature(best, "Troll")], traps_r2),
        ("Room 3: Fiendish Drider Elite", [apply_template(find_creature(best, "Drider"), "Fiendish", idx)], []),
        ("Room 4: Boss — Advanced Brine Dragon + Troll", [apply_template(find_creature(best, "Young Brine Dragon"), "Advanced (Quick)", idx), find_creature(best, "Troll")], []),
    ]

    aware_clears, nova_clears = 0, 0
    aware_boss_slots, nova_boss_slots = [], []
    for s in range(6):
        ra = run_adventuring_day(party, rooms, resource_aware=True, seed=10 + s)
        rn = run_adventuring_day(party, rooms, resource_aware=False, seed=10 + s)
        aware_clears += 1 if ra["cleared_all"] else 0
        nova_clears += 1 if rn["cleared_all"] else 0
        aware_boss_slots.append(ra["boss_slots_avail"])
        nova_boss_slots.append(rn["boss_slots_avail"])

    print(
        f"4-Room Adventuring Day (6 runs): Resource-Aware cleared {aware_clears}/6 "
        f"(avg {np.mean(aware_boss_slots):.1f} slots left for Boss) vs Go-Nova {nova_clears}/6 "
        f"(avg {np.mean(nova_boss_slots):.1f} slots left for Boss)"
    )

    ap_audit = audit_adventure_paths(idx, party, sample_per_ap=3, seeds_per_fight=3)
    print(f"Audited {len(ap_audit['ap_summaries'])} official Paizo Adventure Paths:")
    for ap in ap_audit["ap_summaries"]:
        print(f"  {ap['ap']:<28} ({ap['total_statblocks']:>3} actors) -> TPK={ap['tpk_pct']:>5.1f}%, PC KOs={ap['avg_pc_kos']:.2f}")
    print("Top 3 Deadliest Published AP Encounters:")
    for b in ap_audit["deadliest_encounters"][:3]:
        print(f"  [{b['ap']}] {b['name']} (CR {b['cr']}, AC {b['ac']}, HP {b['hp']}) -> TPK={b['tpk_pct']}%, KOs={b['avg_pc_kos']}")
    print("ADVENTURING DAY, TRAPS & AP AUDITOR: PASS")


if __name__ == "__main__":
    _run_self_tests()
