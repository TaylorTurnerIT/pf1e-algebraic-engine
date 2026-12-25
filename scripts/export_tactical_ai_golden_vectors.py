#!/usr/bin/env python3
"""
Export deterministic golden parity vectors from `engine/tactical_ai.py`, `engine/belief.py`,
and `engine/spatial.py` plus the trained 6x16 `W_v21` CMA-ES matrix for pure-TS Vitest parity
verification in `pf1e-next`.

Provenance: `original_book_verified: false`.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.belief import BeliefBoardV2
from engine.spatial import BattleMap, IncrementalThreatGrid
from engine.tactical_ai import ARCH_NAMES, V2TacticalController, load_cma_weights
from engine.types import (
    ActionV2,
    ActiveBuff,
    AoESpec,
    AttackSpec,
    BuffSpec,
    CombatEvent,
    ControlSpec,
    CreatureV2,
    HealSpec,
    TerrainSpec,
    TileModifier,
    UnitV2,
    VisibleAppearance,
)


def _ser_attack(a: AttackSpec | None) -> Dict[str, Any] | None:
    if a is None:
        return None
    return {
        "name": a.name,
        "atk": a.atk,
        "dmg": a.dmg,
        "dmg_type": a.dmg_type,
        "materials": sorted(a.materials),
        "is_touch": a.is_touch,
        "is_spell": a.is_spell,
        "has_grab": a.has_grab,
        "has_trip": a.has_trip,
        "crit_mult": a.crit_mult,
        "attack_kind": a.attack_kind,
        "limb_id": a.limb_id,
        "is_primary": a.is_primary,
        "bonus_dice_dmg": a.bonus_dice_dmg,
        "precision_dmg": a.precision_dmg,
        "str_mod": a.str_mod,
        "crit_range_min": a.crit_range_min,
        "energy_drain_levels": a.energy_drain_levels,
        "is_manyshot": a.is_manyshot,
    }


def _ser_unit(u: UnitV2) -> Dict[str, Any]:
    sp = u.spec
    return {
        "uid": u.uid,
        "team": u.team,
        "x": u.x,
        "y": u.y,
        "z": u.z,
        "hp": u.hp,
        "aoe_uses": list(u.aoe_uses),
        "aoe_cds": list(u.aoe_cds),
        "ctrl_uses": list(u.ctrl_uses),
        "heal_uses": list(u.heal_uses),
        "buff_uses": list(u.buff_uses),
        "terrain_uses": list(u.terrain_uses),
        "summon_uses": list(u.summon_uses),
        "poly_uses": list(u.poly_uses),
        "active_buffs": [asdict(ab) for ab in u.active_buffs],
        "debuff_turns": u.debuff_turns,
        "grappled_turns": u.grappled_turns,
        "grappler_uid": u.grappler_uid,
        "prone": u.prone,
        "hidden": u.hidden,
        "charge_ac_pen": u.charge_ac_pen,
        "total_def": u.total_def,
        "aoo_left": u.aoo_left,
        "disarmed_turns": u.disarmed_turns,
        "active_conditions": sorted(u.conditions.active_set()),
        "combat_consumables": list(u.combat_consumables),
        "spec": {
            "name": sp.name,
            "cr": sp.cr,
            "ctype": sp.ctype,
            "size": sp.size,
            "footprint": sp.footprint,
            "hp": sp.hp,
            "ac": sp.ac,
            "touch_ac": sp.touch_ac,
            "flat_footed_ac": sp.effective_flat_ac,
            "fort": sp.fort,
            "ref": sp.ref,
            "will": sp.will,
            "cmd": sp.cmd,
            "init_mod": sp.init_mod,
            "land_sq": sp.land_sq,
            "fly_sq": sp.fly_sq,
            "reach_sq": sp.reach_sq,
            "min_reach_sq": sp.min_reach_sq,
            "melee_full": [_ser_attack(a) for a in sp.melee_full],
            "melee_single": _ser_attack(sp.melee_single),
            "ranged_full": [_ser_attack(a) for a in sp.ranged_full],
            "ranged_single": _ser_attack(sp.ranged_single),
            "ranged_range_sq": sp.ranged_range_sq,
            "aoes": [asdict(a) for a in sp.aoes],
            "controls": [asdict(c) for c in sp.controls],
            "heals": [asdict(h) for h in sp.heals],
            "buffs": [asdict(b) for b in sp.buffs],
            "terrains": [asdict(t) for t in sp.terrains],
            "summons": [asdict(s) for s in sp.summons],
            "polymorphs": [
                {
                    **asdict(p),
                    "natural_attacks": [_ser_attack(na) for na in p.natural_attacks],
                }
                for p in sp.polymorphs
            ],
            "dr_amount": sp.dr_amount,
            "dr_bypass": sorted(sp.dr_bypass),
            "energy_resist": [list(x) for x in sp.energy_resist],
            "energy_immune": sorted(sp.energy_immune),
            "sr": sp.sr,
            "spell_immune": sp.spell_immune,
            "precision_immune": sp.precision_immune,
            "mind_immune": sp.mind_immune,
            "is_incorporeal": sp.is_incorporeal,
            "fast_heal": sp.fast_heal,
            "regen_amount": sp.regen_amount,
            "regen_suppress": sorted(sp.regen_suppress),
            "has_pounce": sp.has_pounce,
            "has_grab": sp.has_grab,
            "has_trip": sp.has_trip,
            "has_sneak": sp.has_sneak,
            "sneak_dice": sp.sneak_dice,
            "aoos_per_round": sp.aoos_per_round,
            "acrobatics_mod": sp.acrobatics_mod,
            "int_val": sp.int_val,
            "int_tier": sp.int_tier,
            "is_mindless": sp.is_mindless,
            "morale_retreat_hp": sp.morale_retreat_hp,
            "dom_arch": sp.dom_arch,
            "arch_w": list(sp.arch_w),
            "appearance": asdict(sp.appearance),
            "feats": list(sp.feats),
            "tags": sorted(sp.tags),
            "constrict_dmg": sp.constrict_dmg,
            "has_vital_strike": sp.has_vital_strike,
            "use_elephant_in_the_room": sp.use_elephant_in_the_room,
            "has_savage_charge": sp.has_savage_charge,
        },
    }


def _ser_action(act: ActionV2) -> Dict[str, Any]:
    return {
        "kind": act.kind,
        "dest": [act.dest[0], act.dest[1]],
        "dest_z": act.dest_z,
        "target_uid": act.target_uid,
        "ability_idx": act.ability_idx,
        "aoe_center": [act.aoe_center[0], act.aoe_center[1]],
        "path_aoos": act.path_aoos,
        "move_cost": act.move_cost,
    }


def _ser_event(ev: CombatEvent) -> Dict[str, Any]:
    return {
        "round_num": ev.round_num,
        "kind": ev.kind,
        "actor_uid": ev.actor_uid,
        "target_uid": ev.target_uid,
        "roll_total": ev.roll_total,
        "is_nat1": ev.is_nat1,
        "is_nat20": ev.is_nat20,
        "hit": ev.hit,
        "is_touch": ev.is_touch,
        "dmg_dealt": ev.dmg_dealt,
        "dmg_blocked": ev.dmg_blocked,
        "dmg_type": ev.dmg_type,
        "materials": sorted(ev.materials),
        "save_type": ev.save_type,
        "dc": ev.dc,
        "passed": ev.passed,
        "detail": ev.detail,
    }


def _ser_bmap(bmap: BattleMap) -> Dict[str, Any]:
    return {
        "width": bmap.width,
        "height": bmap.height,
        "walls": sorted([[x, y] for x, y in bmap.walls]),
        "objectives": [
            {"x": x, "y": y, "weight": w}
            for (x, y), w in sorted(bmap.objectives.items())
        ],
        "modifiers": [
            {
                "x": x,
                "y": y,
                "kind": m.kind,
                "difficult": m.difficult,
                "concealment": m.concealment,
                "blocks_move": m.blocks_move,
                "blocks_los": m.blocks_los,
                "turns_left": m.turns_left,
                "owner_team": m.owner_team,
            }
            for (x, y), m in sorted(bmap.modifiers.items())
        ],
    }


def _make_pc_fighter() -> CreatureV2:
    sword = AttackSpec("Longsword", atk=11, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic"}), crit_range_min=19)
    return CreatureV2(
        name="Valeros (Fighter)", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=64, ac=23, touch_ac=12, fort=8, ref=4, will=3, cmd=22, init_mod=2,
        land_sq=4, fly_sq=0, reach_sq=1,
        melee_full=(sword, AttackSpec("Longsword -5", atk=6, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic"}), crit_range_min=19)),
        melee_single=sword,
        int_val=10, int_tier=3, dom_arch=1, arch_w=(0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )


def _make_pc_wizard() -> CreatureV2:
    ray = AttackSpec("Scorching Ray", atk=7, dmg=14.0, dmg_type="fire", is_touch=True, is_spell=True)
    staff = AttackSpec("Quarterstaff", atk=3, dmg=3.5, dmg_type="bludgeoning")
    return CreatureV2(
        name="Ezren (Wizard)", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=36, ac=14, touch_ac=13, fort=3, ref=4, will=8, cmd=13, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(staff,), melee_single=staff,
        ranged_full=(ray,), ranged_single=ray, ranged_range_sq=10,
        aoes=(AoESpec("Fireball", "burst", 2, 16, 21.0, "fire", 18, "ref", True, True, True, 2, 0, 3),),
        int_val=18, int_tier=4, dom_arch=0, arch_w=(1.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )


def _make_pc_rogue() -> CreatureV2:
    dagger = AttackSpec("Dagger", atk=10, dmg=6.5, dmg_type="piercing", materials=frozenset({"magic"}), crit_range_min=19)
    return CreatureV2(
        name="Merisiel (Rogue)", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=45, ac=19, touch_ac=14, fort=4, ref=9, will=4, cmd=18, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(dagger, dagger), melee_single=dagger,
        has_sneak=True, sneak_dice=3, acrobatics_mod=12,
        int_val=12, int_tier=3, dom_arch=4, arch_w=(0.0, 0.0, 0.0, 0.0, 1.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
    )


def _make_goblin_flanker() -> CreatureV2:
    shortsword = AttackSpec("Short Sword", atk=9, dmg=6.0, dmg_type="piercing")
    return CreatureV2(
        name="Hobgoblin Stalker", cr=5.0, ctype="humanoid", size="Medium", footprint=1,
        hp=44, ac=18, touch_ac=14, fort=5, ref=8, will=4, cmd=17, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(shortsword, AttackSpec("Short Sword -5", atk=4, dmg=6.0, dmg_type="piercing")),
        melee_single=shortsword,
        has_sneak=True, sneak_dice=3, acrobatics_mod=11,
        morale_retreat_hp=0.25,
        int_val=12, int_tier=3, dom_arch=4, arch_w=(0.0, 0.1, 0.0, 0.0, 0.9, 0.0),
        tags=frozenset({"pack_flanker"}),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
    )


def _make_orc_bruiser() -> CreatureV2:
    axe = AttackSpec("Greataxe", atk=11, dmg=16.5, dmg_type="slashing", crit_mult=3.0)
    return CreatureV2(
        name="Orc Cleaver", cr=5.0, ctype="humanoid", size="Medium", footprint=1,
        hp=58, ac=17, touch_ac=11, fort=8, ref=3, will=2, cmd=19, init_mod=1,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(axe, AttackSpec("Greataxe -5", atk=6, dmg=16.5, dmg_type="slashing", crit_mult=3.0)),
        melee_single=axe,
        morale_retreat_hp=0.20,
        int_val=10, int_tier=3, dom_arch=1, arch_w=(0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )


def _make_enemy_caster() -> CreatureV2:
    staff = AttackSpec("Staff", atk=4, dmg=4.0, dmg_type="bludgeoning")
    acid = AttackSpec("Acid Splash", atk=7, dmg=2.0, dmg_type="acid", is_touch=True, is_spell=True)
    return CreatureV2(
        name="Drow Evoker", cr=6.0, ctype="humanoid", size="Medium", footprint=1,
        hp=38, ac=15, touch_ac=13, fort=4, ref=5, will=8, cmd=14, init_mod=3,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(staff,), melee_single=staff,
        ranged_full=(acid,), ranged_single=acid, ranged_range_sq=10,
        aoes=(AoESpec("Fireball", "burst", 2, 16, 21.0, "fire", 17, "ref", True, True, True, 2, 0, 3),),
        controls=(
            ControlSpec("Hold Person", 12, 17, "will", "paralyzed", 2, True, True, True, 2, 2),
            ControlSpec("Dispel Magic", 12, 17, "none", "dispel", 1, True, False, False, 2, 3),
        ),
        buffs=(BuffSpec("Haste", "allies", 1, 1, 1, True, 0.0, 0, 6, 1, 3, "dodge"),),
        int_val=16, int_tier=4, dom_arch=0, arch_w=(1.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )


def _make_enemy_cleric() -> CreatureV2:
    mace = AttackSpec("Heavy Mace", atk=7, dmg=6.5, dmg_type="bludgeoning")
    return CreatureV2(
        name="Cult Warpriest", cr=5.0, ctype="humanoid", size="Medium", footprint=1,
        hp=48, ac=19, touch_ac=11, fort=7, ref=3, will=8, cmd=16, init_mod=1,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(mace,), melee_single=mace,
        heals=(HealSpec("Cure Serious Wounds", 1, 19.5, False, 0, 3),),
        buffs=(BuffSpec("Bless", "allies", 0, 0, 1, False, 0.0, 0, 6, 1, 1, "morale"),),
        int_val=12, int_tier=3, dom_arch=0, arch_w=(0.7, 0.3, 0.0, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )


def _make_young_dragon() -> CreatureV2:
    bite = AttackSpec("Bite", atk=13, dmg=15.0, dmg_type="piercing", attack_kind="natural")
    claw = AttackSpec("Claw", atk=13, dmg=10.5, dmg_type="slashing", attack_kind="natural")
    return CreatureV2(
        name="Young Brine Dragon", cr=7.0, ctype="dragon", size="Large", footprint=2,
        hp=85, ac=22, touch_ac=10, fort=8, ref=6, will=7, cmd=23, init_mod=2,
        land_sq=8, fly_sq=12, reach_sq=2,
        melee_full=(bite, claw, claw), melee_single=bite,
        aoes=(AoESpec("Acid Breath", "line", 12, 0, 21.0, "acid", 16, "ref", True, False, False, -1, 3, 0),),
        int_val=14, int_tier=4, dom_arch=2, arch_w=(0.2, 0.1, 0.7, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Large", 2, "dragon", "natural_scales", "natural_claws", True),
    )


def _make_mindless_zombie() -> CreatureV2:
    slam = AttackSpec("Slam", atk=8, dmg=11.0, dmg_type="bludgeoning", attack_kind="natural")
    return CreatureV2(
        name="Ogre Zombie", cr=5.0, ctype="undead", size="Large", footprint=2,
        hp=60, ac=15, touch_ac=8, fort=4, ref=1, will=4, cmd=18, init_mod=-1,
        land_sq=6, fly_sq=0, reach_sq=2,
        melee_full=(slam,), melee_single=slam,
        int_val=None, int_tier=0, is_mindless=True, dom_arch=5, arch_w=(0.0, 0.0, 0.0, 0.0, 0.0, 1.0),
        appearance=VisibleAppearance("Large", 2, "undead", "natural_scales", "natural_claws", False),
    )


def _make_ooze_pc() -> CreatureV2:
    slam = AttackSpec("Pseudopod", atk=9, dmg=10.0, dmg_type="bludgeoning", attack_kind="natural")
    return CreatureV2(
        name="Cave Ooze", cr=6.0, ctype="ooze", size="Large", footprint=2,
        hp=70, ac=10, touch_ac=9, fort=7, ref=1, will=2, cmd=18, init_mod=-2,
        land_sq=4, fly_sq=0, reach_sq=2,
        melee_full=(slam,), melee_single=slam,
        precision_immune=True, mind_immune=True,
        int_val=None, int_tier=0, is_mindless=True, dom_arch=5, arch_w=(0.0, 0.0, 0.0, 0.0, 0.0, 1.0),
        appearance=VisibleAppearance("Large", 2, "ooze", "amorphous", "none", False),
    )


def _make_outsider_pc() -> CreatureV2:
    blade = AttackSpec("Scimitar", atk=11, dmg=11.0, dmg_type="slashing")
    return CreatureV2(
        name="Planar Guardian", cr=7.0, ctype="outsider", size="Medium", footprint=1,
        hp=66, ac=20, touch_ac=13, fort=7, ref=7, will=7, cmd=20, init_mod=3,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=(blade,), melee_single=blade,
        sr=18,
        int_val=12, int_tier=3, dom_arch=1, arch_w=(0.0, 1.0, 0.0, 0.0, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "outsider", "natural_scales", "shield_melee", True),
    )


def _run_tactical_case(
    case_id: str,
    description: str,
    actor_uid: int,
    units: List[UnitV2],
    bmap: BattleMap,
    belief_mode: str = "blind",
    events: List[CombatEvent] | None = None,
    round_num: int = 1,
    override_mode: str = "normal",
    can_delay: bool = True,
    pending_ally_uids: List[int] | None = None,
) -> Dict[str, Any]:
    actor = next(u for u in units if u.uid == actor_uid)
    allies = [u for u in units if u.alive and u.team == actor.team]
    enemies = [u for u in units if u.alive and u.team != actor.team]

    board = BeliefBoardV2(team=actor.team, mode=belief_mode)
    board.initialize_encounter(allies, enemies)
    for ev in (events or []):
        board.observe_event(ev)

    tgrid = IncrementalThreatGrid(bmap, units)
    ctrl = V2TacticalController(override_mode=override_mode)
    act, receipt = ctrl.choose_action(
        actor,
        units,
        bmap,
        board,
        tgrid,
        round_num=round_num,
        can_delay=can_delay,
        pending_ally_uids=set(pending_ally_uids) if pending_ally_uids is not None else None,
    )
    return {
        "id": case_id,
        "description": description,
        "input": {
            "actor_uid": actor_uid,
            "belief_mode": belief_mode,
            "round_num": round_num,
            "override_mode": override_mode,
            "can_delay": can_delay,
            "pending_ally_uids": pending_ally_uids,
            "bmap": _ser_bmap(bmap),
            "units": [_ser_unit(u) for u in units],
            "events": [_ser_event(e) for e in (events or [])],
        },
        "expected": {
            "chosen": _ser_action(act),
            "doctrine": receipt.doctrine,
            "role": receipt.role,
            "chosen_action_desc": receipt.chosen_action,
            "top_candidates": [asdict(c) for c in receipt.top_candidates],
            "belief_summary": receipt.belief_summary,
            "recent_tms_events": receipt.recent_tms_events,
        },
    }


def build_golden_bundle() -> Dict[str, Any]:
    w_v21 = load_cma_weights()
    with open(REPO_ROOT / "out" / "v21_cma_retrain.json", "r", encoding="utf-8") as f:
        cma_meta = json.load(f)

    # 1. BeliefBoardV2 deterministic parity scenarios
    fighter = _make_pc_fighter()
    wizard = _make_pc_wizard()
    outsider = _make_outsider_pc()
    orc = _make_orc_bruiser()
    caster = _make_enemy_caster()

    u_orc = UnitV2(uid=10, team=1, spec=orc, x=2, y=5, z=0, hp=orc.hp)
    u_caster = UnitV2(uid=11, team=1, spec=caster, x=1, y=5, z=0, hp=caster.hp)
    u_ftr = UnitV2(uid=0, team=0, spec=fighter, x=5, y=5, z=0, hp=fighter.hp)
    u_wiz = UnitV2(uid=1, team=0, spec=wizard, x=7, y=5, z=0, hp=wizard.hp)
    u_out = UnitV2(uid=2, team=0, spec=outsider, x=6, y=3, z=0, hp=outsider.hp)

    belief_events = [
        CombatEvent(1, "attack", actor_uid=10, target_uid=0, roll_total=21, hit=False),
        CombatEvent(1, "attack", actor_uid=10, target_uid=0, roll_total=23, hit=True),
        CombatEvent(1, "damage", actor_uid=10, target_uid=0, dmg_dealt=10, dmg_blocked=5, dmg_type="slashing", materials=frozenset({"magic"})),
        CombatEvent(1, "cast_buff", actor_uid=1, target_uid=0, detail="Shield"),
        CombatEvent(1, "save", actor_uid=11, target_uid=0, save_type="will", dc=17, passed=False),
        CombatEvent(1, "save", actor_uid=11, target_uid=0, save_type="will", dc=17, passed=True, is_nat20=True),
        CombatEvent(2, "sr_block", actor_uid=11, target_uid=2, roll_total=16, passed=False),
        CombatEvent(2, "damage", actor_uid=11, target_uid=1, dmg_dealt=0, dmg_blocked=18, dmg_type="fire"),
        CombatEvent(2, "regen", actor_uid=2, target_uid=2, dmg_dealt=5, detail="tick"),
    ]
    bb = BeliefBoardV2(team=1, mode="blind")
    bb.initialize_encounter([u_orc, u_caster], [u_ftr, u_wiz, u_out])
    for ev in belief_events:
        bb.observe_event(ev)

    probe_act = ActionV2("probe", (1, 5), 0, 2, 0)
    high_aoe_act = ActionV2("aoe", (1, 5), 0, 2, 0, (6, 3))
    belief_case = {
        "id": "belief_tms_and_voi",
        "mode": "blind",
        "allies": [_ser_unit(u_orc), _ser_unit(u_caster)],
        "enemies": [_ser_unit(u_ftr), _ser_unit(u_wiz), _ser_unit(u_out)],
        "events": [_ser_event(e) for e in belief_events],
        "expected": {
            "summary": bb.summary_dict(),
            "recent_tms_events": bb.recent_tms_events(10),
            "fighter_expected_ac": round(bb.expected_ac(0, False), 4),
            "fighter_will_mean": round(bb.expected_save(0, "will"), 4),
            "fighter_will_pass_dc17": round(bb.save_pass_prob(0, "will", 17), 4),
            "fighter_slash_magic_mult": [round(x, 4) for x in bb.expected_damage_multiplier(0, "slashing", frozenset({"magic"}))],
            "wizard_fire_mult": [round(x, 4) for x in bb.expected_damage_multiplier(1, "fire")],
            "outsider_sr_mult_cl6": [round(x, 4) for x in bb.expected_damage_multiplier(2, "fire", frozenset(), True, True, 6)],
            "voi_probe_outsider_r2": round(bb.compute_voi_bonus(u_caster, probe_act, 2, 2), 4),
            "voi_high_aoe_outsider_r2": round(bb.compute_voi_bonus(u_caster, high_aoe_act, 2, 2), 4),
        },
    }

    # 2. Tactical Decision Cases
    tactical_cases: List[Dict[str, Any]] = []

    # Case 1: Flanking move with Sneak Attack
    bmap_open = BattleMap(12, 12)
    tactical_cases.append(_run_tactical_case(
        "tactical_flank_sneak",
        "Hobgoblin flanker steps opposite Orc Cleaver to flank Valeros for +3d6 sneak attack",
        actor_uid=11,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 5, 5, 0, 64),
            UnitV2(10, 1, _make_orc_bruiser(), 4, 5, 0, 58),
            UnitV2(11, 1, _make_goblin_flanker(), 5, 3, 0, 44),
        ],
        bmap=bmap_open,
    ))

    # Case 2: Delay for Flank when frontline ally has not acted yet
    tactical_cases.append(_run_tactical_case(
        "tactical_delay_for_flank",
        "Flanker delays when unacted Orc frontline ally has not engaged Valeros yet",
        actor_uid=11,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 6, 5, 0, 64),
            UnitV2(10, 1, _make_orc_bruiser(), 2, 5, 0, 58),
            UnitV2(11, 1, _make_goblin_flanker(), 2, 6, 0, 44),
        ],
        bmap=bmap_open,
        can_delay=True,
        pending_ally_uids=[10],
    ))

    # Case 3a: Round-1 Haste buff opener
    tactical_cases.append(_run_tactical_case(
        "tactical_buff_haste_opener",
        "Drow Evoker opens Round 1 with party-wide Haste",
        actor_uid=11,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 6, 5, 0, 64),
            UnitV2(1, 0, _make_pc_rogue(), 7, 6, 0, 45),
            UnitV2(10, 1, _make_orc_bruiser(), 5, 5, 0, 58),
            UnitV2(11, 1, _make_enemy_caster(), 1, 5, 0, 38),
        ],
        bmap=bmap_open,
    ))

    # Case 3b: Zero-FF Fireball placement sparing adjacent ally (after Haste spent)
    tactical_cases.append(_run_tactical_case(
        "tactical_zero_ff_aoe",
        "Drow Evoker casts zero-friendly-fire Fireball hitting 2 PCs while sparing melee ally",
        actor_uid=11,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 6, 5, 0, 64),
            UnitV2(1, 0, _make_pc_rogue(), 7, 6, 0, 45),
            UnitV2(10, 1, _make_orc_bruiser(), 5, 5, 0, 58),
            UnitV2(11, 1, _make_enemy_caster(), 1, 5, 0, 38, buff_uses=[0]),
        ],
        bmap=bmap_open,
    ))

    # Case 4: Flying Dragon Breath Line & Altitude across distant aligned PCs
    tactical_cases.append(_run_tactical_case(
        "tactical_dragon_breath_line",
        "Young Brine Dragon lines up Acid Breath across two aligned PCs at range",
        actor_uid=10,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 8, 5, 0, 64),
            UnitV2(1, 0, _make_pc_wizard(), 10, 5, 0, 36),
            UnitV2(10, 1, _make_young_dragon(), 1, 5, 0, 85),
        ],
        bmap=bmap_open,
    ))

    # Case 5: Healer KO-save on critically wounded ally
    tactical_cases.append(_run_tactical_case(
        "tactical_healer_ko_save",
        "Cult Warpriest prioritizes healing a critically wounded Orc ally over melee strike",
        actor_uid=11,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 6, 5, 0, 64),
            UnitV2(10, 1, _make_orc_bruiser(), 5, 5, 0, 12),
            UnitV2(11, 1, _make_enemy_cleric(), 4, 5, 0, 48),
        ],
        bmap=bmap_open,
    ))

    # Case 6: Observed-buff Dispel Magic vs. humanoid-only Hold Person guard on Ooze
    tactical_cases.append(_run_tactical_case(
        "tactical_dispel_and_ooze_guard",
        "Drow Evoker dispels observed buffs on Valeros and avoids casting Hold Person on Cave Ooze",
        actor_uid=11,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 7, 5, 0, 64, active_buffs=[
                ActiveBuff("Haste", 1, 1, 1, True, 0.0, 0, 5),
                ActiveBuff("Displacement", 0, 0, 0, False, 0.5, 0, 5),
            ]),
            UnitV2(1, 0, _make_ooze_pc(), 7, 2, 0, 70),
            UnitV2(11, 1, _make_enemy_caster(), 2, 5, 0, 38, aoe_uses=[0], buff_uses=[0]),
        ],
        bmap=bmap_open,
        events=[
            CombatEvent(1, "cast_buff", actor_uid=0, target_uid=0, detail="Haste"),
            CombatEvent(1, "cast_buff", actor_uid=0, target_uid=0, detail="Displacement"),
        ],
        round_num=2,
    ))

    # Case 7: GM Override focus:<uid>
    tactical_cases.append(_run_tactical_case(
        "tactical_gm_override_focus",
        "GM focus:1 override forces Orc Cleaver to target Ezren instead of closer Valeros",
        actor_uid=10,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 5, 5, 0, 64),
            UnitV2(1, 0, _make_pc_wizard(), 6, 6, 0, 36),
            UnitV2(10, 1, _make_orc_bruiser(), 4, 5, 0, 58),
        ],
        bmap=bmap_open,
        override_mode="focus:1",
    ))

    # Case 8: GM Override retreat
    tactical_cases.append(_run_tactical_case(
        "tactical_gm_override_retreat",
        "GM retreat override directs creature to withdraw away from threats",
        actor_uid=10,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 5, 5, 0, 64),
            UnitV2(10, 1, _make_orc_bruiser(), 4, 5, 0, 35),
        ],
        bmap=bmap_open,
        override_mode="retreat",
    ))

    # Case 9: Prone recovery (Stand Up + Strike)
    tactical_cases.append(_run_tactical_case(
        "tactical_prone_recovery",
        "Prone Orc stands up and strikes adjacent Valeros",
        actor_uid=10,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 5, 5, 0, 64),
            UnitV2(10, 1, _make_orc_bruiser(), 4, 5, 0, 50, prone=True),
        ],
        bmap=bmap_open,
    ))

    # Case 10: Squad-HTN coordination with 3 allies & walls
    bmap_pillared = BattleMap(
        12, 12,
        walls={(5, 3), (5, 4), (5, 7), (5, 8)},
        objectives={(6, 5): 4.0},
    )
    tactical_cases.append(_run_tactical_case(
        "tactical_squad_htn_pillared",
        "3-creature intelligent squad coordinates around pillared cover with objective tile",
        actor_uid=10,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 7, 5, 0, 64),
            UnitV2(1, 0, _make_pc_rogue(), 7, 6, 0, 45),
            UnitV2(2, 0, _make_pc_wizard(), 9, 5, 0, 36),
            UnitV2(10, 1, _make_orc_bruiser(), 3, 5, 0, 58),
            UnitV2(11, 1, _make_goblin_flanker(), 3, 6, 0, 44),
            UnitV2(12, 1, _make_enemy_cleric(), 2, 5, 0, 48),
        ],
        bmap=bmap_pillared,
    ))

    # Case 11: Mindless zombie ignores counter-threat vs reckless rush
    tactical_cases.append(_run_tactical_case(
        "tactical_mindless_zombie",
        "Mindless Ogre Zombie (int_tier=0) advances directly into melee without 2-ply fear",
        actor_uid=10,
        units=[
            UnitV2(0, 0, _make_pc_fighter(), 6, 5, 0, 64),
            UnitV2(1, 0, _make_pc_rogue(), 6, 6, 0, 45),
            UnitV2(10, 1, _make_mindless_zombie(), 2, 5, 0, 60),
        ],
        bmap=bmap_open,
    ))

    # 3. Selective AoO holding parity checks
    ctrl_aoo = V2TacticalController()
    aoo_units_hold = [
        UnitV2(0, 0, _make_pc_fighter(), 5, 5, 0, 64),
        UnitV2(1, 0, _make_pc_wizard(), 3, 5, 0, 36),
        UnitV2(10, 1, _make_orc_bruiser(), 4, 5, 0, 58, aoo_left=1),
    ]
    bb_aoo = BeliefBoardV2(team=1, mode="blind")
    bb_aoo.initialize_encounter([aoo_units_hold[2]], [aoo_units_hold[0], aoo_units_hold[1]])
    take_single_vs_tank = ctrl_aoo.should_take_aoo(aoo_units_hold[2], aoo_units_hold[0], aoo_units_hold, bmap_open, bb_aoo)

    aoo_units_cr = [
        UnitV2(0, 0, _make_pc_fighter(), 5, 5, 0, 64),
        UnitV2(1, 0, _make_pc_wizard(), 3, 5, 0, 36),
        UnitV2(10, 1, _make_orc_bruiser(), 4, 5, 0, 58, aoo_left=2),
    ]
    take_cr_vs_tank = ctrl_aoo.should_take_aoo(aoo_units_cr[2], aoo_units_cr[0], aoo_units_cr, bmap_open, bb_aoo)

    aoo_cases = [
        {
            "id": "aoo_hold_for_caster",
            "reactor_uid": 10,
            "provoker_uid": 0,
            "units": [_ser_unit(u) for u in aoo_units_hold],
            "bmap": _ser_bmap(bmap_open),
            "expected_take_aoo": take_single_vs_tank,
        },
        {
            "id": "aoo_combat_reflexes_take",
            "reactor_uid": 10,
            "provoker_uid": 0,
            "units": [_ser_unit(u) for u in aoo_units_cr],
            "bmap": _ser_bmap(bmap_open),
            "expected_take_aoo": take_cr_vs_tank,
        },
    ]

    return {
        "schema_version": "1.0.0",
        "original_book_verified": False,
        "arch_names": list(ARCH_NAMES),
        "dial_names": list(cma_meta["dial_names"]),
        "W_v21": [[round(float(v), 6) for v in row] for row in w_v21.tolist()],
        "belief_cases": [belief_case],
        "tactical_cases": tactical_cases,
        "aoo_cases": aoo_cases,
    }


def main() -> None:
    bundle = build_golden_bundle()
    default_out = Path(
        "/Users/taylor/.t3/worktrees/taylor/t3-80aead42-5dbaf262f56e8d14/Projects/pf1e-next/tests/fixtures/tactical-ai-golden-vectors.json"
    )
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else default_out
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2)
    print(
        f"Exported {len(bundle['belief_cases'])} belief cases, "
        f"{len(bundle['tactical_cases'])} tactical cases, "
        f"{len(bundle['aoo_cases'])} AoO cases -> {out_path}"
    )


if __name__ == "__main__":
    main()
