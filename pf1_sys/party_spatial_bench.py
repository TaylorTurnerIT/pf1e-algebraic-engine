#!/usr/bin/env python3
"""Tier 2.3: Unified 4-PC Spatial Party Shapley & Force-Multiplier Benchmark (`pf1_sys/party_spatial_bench.py`).

Eliminates the solo non-spatial simulator gap by running full 4-PC PF1e Level-10 parties
directly inside the 2D/3D spatial combat engine (`engine/sim.py`) with ALL Tier 0 + Tier 1 + Tier 2
mechanics active:
- `DependentLink` (Summoner + Eidolon Life Link & KO banishment vs Druid/Hunter + Big Cat persistence)
- `Share Spells`, `Pack Flanking` + `Outflank` shared teamwork feats, `Synthesist` temp HP pool
- `Summon Monster V` 1-round pending cast vs Standard-Action SLA & `Sacred Summons` (via Tier 0 overrides)
- `Protection from Evil` summon hedging vs Eidolon bypass, `Swarm` weapon immunity, `Grab + Constrict`, `Energy Drain`
- Exact 16-coalition 4-Player Shapley attribution (`φ1 + φ2 + φ3 + φ4 = V(1234) - V(∅)`, Lean `shapley4_efficiency`)
- Party Force-Multiplier Synergy (`I_party = V(1234) - Σ V({slot_i})`) & Spatial `Fragility_SPF`
"""
from __future__ import annotations

import json
import pathlib
import time
from typing import Any, Dict, List, Tuple

import numpy as np

from engine.sim import run_battle_v2
from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController
from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    SummonSpec,
    VisibleAppearance,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "out" / "pf1_party_spatial_shapley_report.json"

W_WIN = 0.65
W_SURV = 0.35


# ============================================================================
# 1. Level-10 Z3-Legal PC Slots (Shared 62,000 gp WBL per Slot)
# ============================================================================

def _slot_fighter10() -> List[CreatureV2]:
    sw = AttackSpec("Greatsword +2", atk=19, dmg=24.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=17, crit_mult=2.0)
    sw2 = AttackSpec("Greatsword +2 (Iter)", atk=14, dmg=24.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=17, crit_mult=2.0)
    bow = AttackSpec("Composite Longbow +1", atk=14, dmg=11.5, dmg_type="piercing", materials=frozenset({"magic"}))
    return [CreatureV2(
        name="Fighter 10", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=104, ac=27, touch_ac=13, fort=11, ref=7, will=6, cmd=28, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        melee_full=(sw, sw2), melee_single=sw, ranged_full=(bow,), ranged_single=bow, ranged_range_sq=12,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )]


def _slot_rogue10() -> List[CreatureV2]:
    dag1 = AttackSpec("Keen Rapier +2", atk=16, dmg=11.0, dmg_type="piercing", materials=frozenset({"magic"}), crit_range_min=15, crit_mult=2.0)
    dag2 = AttackSpec("Keen Rapier +2 (Iter)", atk=11, dmg=11.0, dmg_type="piercing", materials=frozenset({"magic"}), crit_range_min=15, crit_mult=2.0)
    return [CreatureV2(
        name="Unchained Rogue 10", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=78, ac=24, touch_ac=16, fort=6, ref=12, will=6, cmd=24, init_mod=8,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10, has_sneak=True, sneak_dice=5,
        melee_full=(dag1, dag2), melee_single=dag1, tags=frozenset({"uncanny_dodge"}),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
    )]


def _slot_paladin10() -> List[CreatureV2]:
    sw1 = AttackSpec("Holy Longsword +2", atk=18, dmg=21.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=19, crit_mult=2.0)
    sw2 = AttackSpec("Holy Longsword +2 (Iter)", atk=13, dmg=21.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=19, crit_mult=2.0)
    return [CreatureV2(
        name="Paladin 10", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=102, ac=28, touch_ac=13, fort=14, ref=10, will=12, cmd=27, init_mod=3,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        melee_full=(sw1, sw2), melee_single=sw1,
        heals=(HealSpec("Lay on Hands", range_sq=1, heal_avg=17.5, uses=4),),
        initial_wards=frozenset({"protection_from_evil"}),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )]


def _slot_bard10() -> List[CreatureV2]:
    bow = AttackSpec("Shortbow +1", atk=12, dmg=8.5, dmg_type="piercing", materials=frozenset({"magic"}))
    # Inspire Courage +3 (+3 atk/dmg aura modeled as party buff) + Party Haste!
    return [CreatureV2(
        name="Bard 10 (Inspire+Haste)", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=74, ac=22, touch_ac=14, fort=6, ref=11, will=9, cmd=21, init_mod=6,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        ranged_full=(bow,), ranged_single=bow, ranged_range_sq=10,
        buffs=(
            BuffSpec("Inspire Courage +3 & Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=4, extra_attack=True, duration=8, uses=2, spell_level=3),
            BuffSpec("Good Hope", target_scope="allies", atk_bonus=2, duration=8, uses=1, spell_level=3),
        ),
        heals=(HealSpec("Cure Serious Wounds", range_sq=1, heal_avg=23.5, uses=2),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )]


def _slot_wizard10() -> List[CreatureV2]:
    ray = AttackSpec("Force Ray", atk=9, dmg=14.0, dmg_type="force", materials=frozenset({"force"}), is_touch=True, is_spell=True)
    return [CreatureV2(
        name="Wizard 10 (Evoker/Conj)", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=64, ac=21, touch_ac=14, fort=6, ref=7, will=10, cmd=18, init_mod=9,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        ranged_full=(ray,), ranged_single=ray, ranged_range_sq=12,
        buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=8, uses=1, spell_level=3),),
        aoes=(AoESpec("Fireball", shape="burst", radius_sq=3, range_sq=14, dmg=35.0, dmg_type="fire", dc=20, save_type="ref", uses=3, spell_level=3),),
        summons=(SummonSpec("Summon Monster V (1-rnd)", spell_level=5, creature_name="Dire Lion", template_name="Celestial", count=2, duration=10, uses=1, augment_summoning=True, superior_summoning=True, actual_hd=8),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )]


def _slot_cleric10_standard() -> List[CreatureV2]:
    mace = AttackSpec("Heavy Mace +1", atk=12, dmg=11.0, dmg_type="bludgeoning", materials=frozenset({"magic", "good"}))
    return [CreatureV2(
        name="Cleric 10 (Support)", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=84, ac=25, touch_ac=12, fort=10, ref=5, will=12, cmd=22, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        melee_full=(mace,), melee_single=mace,
        buffs=(BuffSpec("Bless & Protection from Evil", target_scope="allies", ac_bonus=2, atk_bonus=1, duration=8, uses=1, spell_level=2),),
        heals=(HealSpec("Channel Energy 5d6", range_sq=6, heal_avg=17.5, is_aoe_allies=True, radius_sq=6, uses=4),),
        aoes=(AoESpec("Flame Strike", shape="burst", radius_sq=2, range_sq=12, dmg=35.0, dmg_type="fire", dc=19, save_type="ref", uses=2, spell_level=5),),
        initial_wards=frozenset({"death_ward"}),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )]


def _slot_cleric10_sacred_summons() -> List[CreatureV2]:
    base = _slot_cleric10_standard()[0]
    from dataclasses import replace
    return [replace(
        base,
        name="Cleric 10 (Sacred Summons)",
        has_sacred_summons=True,
        summons=(SummonSpec("Summon Monster V (Sacred)", spell_level=5, creature_name="Dire Lion", template_name="Celestial", count=2, duration=10, uses=2, augment_summoning=True, superior_summoning=True, actual_hd=8, alignment_subtype_match=True),),
    )]


def _slot_apg_summoner10() -> List[CreatureV2]:
    """2-Body Slot: APG Summoner 10 + Quadruped Pounce Eidolon (Life Link, KO banishment, Bypass PfE!)."""
    xbow = AttackSpec("Light Crossbow +1", atk=10, dmg=7.5, dmg_type="piercing", materials=frozenset({"magic"}))
    pc = CreatureV2(
        name="APG Summoner 10", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=74, ac=22, touch_ac=13, fort=6, ref=6, will=9, cmd=19, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        ranged_full=(xbow,), ranged_single=xbow, ranged_range_sq=12,
        buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=8, uses=1, spell_level=2),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    claw = AttackSpec("Eidolon Claw", atk=16, dmg=15.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True)
    eid = CreatureV2(
        name="Quadruped Eidolon (14 EP)", cr=10.0, ctype="outsider", size="Large", footprint=2,
        hp=84, ac=26, touch_ac=13, fort=9, ref=9, will=5, cmd=26, init_mod=5,
        land_sq=8, fly_sq=0, reach_sq=2, hit_dice=8, has_pounce=True, is_eidolon=True,
        melee_full=(claw, claw, claw, claw, claw), melee_single=claw,
        dependent_kind="eidolon", owner_slot_idx=0, life_link_active=True, share_spells=True,
        appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", False),
    )
    return [pc, eid]


def _slot_master_summoner10() -> List[CreatureV2]:
    """Master Summoner 10 (Standard-Action SM V SLA x3 waves, minute/lvl, Augment+Superior!)."""
    xbow = AttackSpec("Crossbow +1", atk=9, dmg=7.0, dmg_type="piercing", materials=frozenset({"magic"}))
    return [CreatureV2(
        name="Master Summoner 10 (SM V SLA)", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=72, ac=22, touch_ac=14, fort=6, ref=6, will=9, cmd=19, init_mod=6,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        ranged_full=(xbow,), ranged_single=xbow, ranged_range_sq=12,
        buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=8, uses=1, spell_level=2),),
        summons=(SummonSpec("SM V SLA (Master)", spell_level=5, creature_name="Dire Lion", template_name="Celestial", count=2, duration=10, uses=3, augment_summoning=True, superior_summoning=True, actual_hd=8, is_summoner_sla=True),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "bow_ranged", False),
    )]


def _slot_synthesist10() -> List[CreatureV2]:
    """Synthesist Summoner 10 (Single Fused Body with 84 temp HP pool!)."""
    claw = AttackSpec("Fused Claw", atk=16, dmg=15.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True)
    return [CreatureV2(
        name="Synthesist 10 (Fused)", cr=10.0, ctype="outsider", size="Large", footprint=2,
        hp=74, ac=28, touch_ac=14, fort=9, ref=9, will=10, cmd=28, init_mod=5,
        land_sq=8, fly_sq=8, reach_sq=2, hit_dice=10, has_pounce=True, is_eidolon=True,
        synthesist_temp_hp=84,
        melee_full=(claw, claw, claw, claw), melee_single=claw,
        buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=8, uses=1, spell_level=2),),
        appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", True),
    )]


def _slot_hunter10_packflank() -> List[CreatureV2]:
    """2-Body Slot: Hunter 10 + Big Cat Companion (Pack Flanking + Outflank + Precise Strike!)."""
    tw = frozenset({"pack_flanking", "outflank", "precise_strike"})
    falc = AttackSpec("Keen Falchion +2", atk=16, dmg=17.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0)
    falc2 = AttackSpec("Keen Falchion +2 (Iter)", atk=11, dmg=17.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0)
    pc = CreatureV2(
        name="Hunter 10 (PackFlank)", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=88, ac=25, touch_ac=13, fort=10, ref=10, will=6, cmd=25, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        melee_full=(falc, falc2), melee_single=falc,
        feats=("Pack Flanking", "Outflank", "Precise Strike"),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "two_handed_melee", False),
    )
    bite = AttackSpec("Cat Bite", atk=15, dmg=13.5, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True, has_grab=True, crit_range_min=19)
    claw = AttackSpec("Cat Claw", atk=15, dmg=10.5, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True, crit_range_min=19)
    cat = CreatureV2(
        name="Hunter Big Cat (EDL 10)", cr=9.0, ctype="animal", size="Large", footprint=2,
        hp=86, ac=25, touch_ac=14, fort=9, ref=10, will=5, cmd=25, init_mod=5,
        land_sq=8, fly_sq=0, reach_sq=1, hit_dice=9, has_pounce=True, has_grab=True,
        melee_full=(bite, claw, claw), melee_single=bite,
        dependent_kind="animal_companion", owner_slot_idx=0, share_spells=True, shared_teamwork_feats=tw,
        appearance=VisibleAppearance("Large", 2, "beast", "natural_scales", "natural_claws", False),
    )
    return [pc, cat]


def _slot_druid10_bigcat() -> List[CreatureV2]:
    """2-Body Slot: Druid 10 (Flame Strike + Share Spells Barkskin) + Big Cat Companion."""
    scim = AttackSpec("Scimitar +1", atk=13, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic"}), crit_range_min=18)
    pc = CreatureV2(
        name="Druid 10", cr=10.0, ctype="humanoid", size="Medium", footprint=1,
        hp=84, ac=24, touch_ac=13, fort=10, ref=6, will=11, cmd=23, init_mod=3,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=10,
        melee_full=(scim,), melee_single=scim,
        buffs=(BuffSpec("Barkskin (Share Spells)", target_scope="self", ac_bonus=4, duration=10, uses=1, spell_level=2),),
        aoes=(AoESpec("Flame Strike", shape="burst", radius_sq=2, range_sq=12, dmg=35.0, dmg_type="fire", dc=19, save_type="ref", uses=3, spell_level=4),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "staff_focus", False),
    )
    bite = AttackSpec("Cat Bite", atk=14, dmg=12.5, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True, has_grab=True)
    claw = AttackSpec("Cat Claw", atk=14, dmg=9.5, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True)
    cat = CreatureV2(
        name="Druid Big Cat (EDL 10)", cr=9.0, ctype="animal", size="Large", footprint=2,
        hp=82, ac=24, touch_ac=14, fort=9, ref=10, will=5, cmd=24, init_mod=5,
        land_sq=8, fly_sq=0, reach_sq=1, hit_dice=9, has_pounce=True, has_grab=True,
        melee_full=(bite, claw, claw), melee_single=bite,
        dependent_kind="animal_companion", owner_slot_idx=0, share_spells=True,
        appearance=VisibleAppearance("Large", 2, "beast", "natural_scales", "natural_claws", False),
    )
    return [pc, cat]


# ============================================================================
# 2. Stratified CR 12-13 Spatial Boss Encounters (4-PC APL 10 Challenging!)
# ============================================================================

def build_4pc_spatial_encounters() -> Dict[str, List[CreatureV2]]:
    # 1. Twin Grab + Constrict Brutes (tests DR 10/good, Grab+Constrict UMR, frontline durability)
    claw_b = AttackSpec("Barbed Claw", atk=20, dmg=22.0, dmg_type="slashing", materials=frozenset({"magic", "evil"}), attack_kind="natural", is_primary=True, has_grab=True)
    brute = CreatureV2(
        name="Barbed Devil Brute (CR 11)", cr=11.0, ctype="outsider", size="Large", footprint=2,
        hp=152, ac=26, touch_ac=12, fort=13, ref=9, will=10, cmd=30, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=2, hit_dice=12, dr_amount=10, dr_bypass=frozenset({"good"}),
        is_evil=True, has_grab=True, constrict_dmg=14.0,
        melee_full=(claw_b, claw_b, claw_b), melee_single=claw_b,
        appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", False),
    )

    # 2. Adult Flying Dragon (tests Fly altitude, AoE breath weapon punishing clustered summons!)
    dbite = AttackSpec("Dragon Bite", atk=22, dmg=26.0, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True)
    dclaw = AttackSpec("Dragon Claw", atk=22, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True)
    dragon = CreatureV2(
        name="Adult Red Dragon (CR 13)", cr=13.0, ctype="dragon", size="Huge", footprint=3,
        hp=225, ac=28, touch_ac=10, fort=15, ref=10, will=13, cmd=34, init_mod=5,
        land_sq=8, fly_sq=16, reach_sq=3, hit_dice=17, dr_amount=10, dr_bypass=frozenset({"magic"}),
        energy_immune=frozenset({"fire"}), is_evil=True,
        melee_full=(dbite, dclaw, dclaw), melee_single=dbite,
        aoes=(AoESpec("Fire Breath", shape="cone", radius_sq=6, range_sq=0, dmg=42.0, dmg_type="fire", dc=22, save_type="ref", is_spell=False, subject_to_sr=False, uses=-1, cooldown=2),),
        appearance=VisibleAppearance("Huge", 3, "dragon", "natural_scales", "natural_claws", True),
    )

    # 3. Evil Arch-Conjurer (PfE hedging regular summons vs Eidolon bypass + Fireball + Hold Person!) + 2 Vanguard Knights
    ray_e = AttackSpec("Scorching Ray", atk=14, dmg=24.0, dmg_type="fire", is_touch=True, is_spell=True)
    boss_wiz = CreatureV2(
        name="Evil Arch-Conjurer (PfE)", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=110, ac=23, touch_ac=14, fort=8, ref=9, will=13, cmd=20, init_mod=8,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12, is_evil=True,
        initial_wards=frozenset({"protection_from_evil"}),
        ranged_full=(ray_e,), ranged_single=ray_e, ranged_range_sq=12,
        aoes=(AoESpec("Empowered Fireball", shape="burst", radius_sq=3, range_sq=14, dmg=45.0, dmg_type="fire", dc=21, save_type="ref", uses=3, spell_level=5),),
        controls=(ControlSpec("Hold Person", range_sq=10, dc=20, save_type="will", effect="paralyzed", duration=2, is_mind_affecting=True, uses=2, spell_level=3),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    kn_sw = AttackSpec("Unholy Greatsword", atk=17, dmg=20.0, dmg_type="slashing", materials=frozenset({"magic", "evil"}))
    knight = CreatureV2(
        name="Hellknight Vanguard (CR 9)", cr=9.0, ctype="humanoid", size="Medium", footprint=1,
        hp=95, ac=25, touch_ac=11, fort=10, ref=5, will=7, cmd=25, init_mod=2,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=9, is_evil=True,
        melee_full=(kn_sw, AttackSpec("Unholy Greatsword (Iter)", atk=12, dmg=20.0, dmg_type="slashing", materials=frozenset({"magic", "evil"}))),
        melee_single=kn_sw,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )

    # 4. Dread Wraith Lord (Incorporeal + Energy Drain!) + Hellwasp Swarm (Weapon-Immune!)
    wtouch = AttackSpec("Incorporeal Drain Touch", atk=16, dmg=16.0, dmg_type="negative", is_touch=True, attack_kind="natural", energy_drain_levels=2)
    wraith = CreatureV2(
        name="Dread Wraith Lord (CR 11)", cr=11.0, ctype="undead", size="Large", footprint=2,
        hp=136, ac=24, touch_ac=24, fort=8, ref=12, will=12, cmd=26, init_mod=9,
        land_sq=0, fly_sq=12, reach_sq=2, hit_dice=14, is_incorporeal=True, is_evil=True,
        precision_immune=True, mind_immune=True,
        melee_full=(wtouch, wtouch), melee_single=wtouch,
        appearance=VisibleAppearance("Large", 2, "undead", "incorporeal", "natural_claws", False),
    )
    sw_atk = AttackSpec("Hellwasp Swarm", atk=25, dmg=18.0, dmg_type="piercing", is_touch=True, attack_kind="natural")
    swarm = CreatureV2(
        name="Hellwasp Swarm (CR 9, Weapon-Immune)", cr=9.0, ctype="vermin", size="Diminutive", footprint=1,
        hp=102, ac=20, touch_ac=16, fort=8, ref=12, will=6, cmd=18, init_mod=8,
        land_sq=1, fly_sq=8, reach_sq=1, hit_dice=12, is_swarm=True, is_evil=True, precision_immune=True,
        melee_full=(sw_atk,), melee_single=sw_atk,
        appearance=VisibleAppearance("Diminutive", 1, "beast", "amorphous", "none", True),
    )

    return {
        "Brute_Grab_Constrict": [brute, brute],
        "Dragon_Flyer_Breath": [dragon],
        "Evil_Conjurer_PfE": [boss_wiz, knight, knight],
        "Swarm_Wraith_Drain": [wraith, swarm],
    }


def _assemble_coalition_specs(slots: List[List[CreatureV2]], mask: int) -> List[CreatureV2]:
    """Assemble selected PC slots (remapping `owner_slot_idx` cleanly inside the combined spec list!)."""
    from dataclasses import replace
    combined: List[CreatureV2] = []
    for i, slot_units in enumerate(slots):
        if not (mask & (1 << i)):
            continue
        base_idx = len(combined)
        for u in slot_units:
            if u.owner_slot_idx >= 0:
                combined.append(replace(u, owner_slot_idx=base_idx + u.owner_slot_idx))
            else:
                combined.append(u)
    return combined


def _eval_party_coalition(
    team_specs: List[CreatureV2],
    encounters: Dict[str, List[CreatureV2]],
    seeds: List[int],
    adversarial: bool = False,
) -> Dict[str, Any]:
    if not team_specs:
        return {"utility": 0.0, "win_rate": 0.0, "per_stratum": {k: 0.0 for k in encounters}, "telemetry": {}}

    ctrl_party = V2TacticalController(override_mode="normal")
    # Adversarial focus-fire: target the party's lowest-HP core caster/summoner (tests Life Link, KO banishment & 1-rnd interrupt!)
    if adversarial:
        core_idxs = [i for i, sp in enumerate(team_specs) if sp.owner_slot_idx < 0]
        target_idx = min(core_idxs, key=lambda i: team_specs[i].hp) if core_idxs else 0
        ctrl_enemy = V2TacticalController(override_mode=f"focus:{target_idx}")
    else:
        ctrl_enemy = V2TacticalController(override_mode="normal")
    bmap = BattleMap(14, 14)

    utils, wins = [], []
    per_stratum: Dict[str, float] = {}
    telem = {
        "life_link_hp_transferred": 0.0,
        "eidolons_banished_on_ko": 0.0,
        "outflank_aoos": 0.0,
        "pfe_blocks": 0.0,
        "constrict_dmg_dealt": 0.0,
        "negative_levels_inflicted": 0.0,
        "summons_spawned": 0.0,
        "spells_interrupted": 0.0,
        "temp_hp_absorbed": 0.0,
    }
    n_fights = 0
    for ename, enemies in encounters.items():
        su = []
        for sd in seeds:
            res = run_battle_v2(
                team_specs, enemies, ctrl_party, ctrl_enemy,
                seed=sd, bmap=bmap, max_rounds=12, record_receipts=False,
            )
            w = 1.0 if res["winner"] == 0 else 0.0
            hp_f = float(res["team0_hp_pct"])
            u = W_WIN * w + W_SURV * hp_f
            su.append(u)
            utils.append(u)
            wins.append(w)
            n_fights += 1
            st = res["stats"]
            for tk in telem:
                telem[tk] += float(st.get(tk, 0))
        per_stratum[ename] = round(float(np.mean(su)), 4)

    return {
        "utility": round(float(np.mean(utils)), 4),
        "win_rate": round(float(np.mean(wins)), 4),
        "per_stratum": per_stratum,
        "telemetry": {k: round(v / max(1, n_fights), 2) for k, v in telem.items()},
    }


def compute_exact_shapley4(v_map: Dict[int, float]) -> Tuple[List[float], float]:
    """Exact 16-coalition 4-player Shapley values matching Lean `PF1e.shapley4_efficiency`."""
    phis = [0.0, 0.0, 0.0, 0.0]
    weight_by_sz = {0: 6.0 / 24.0, 1: 2.0 / 24.0, 2: 2.0 / 24.0, 3: 6.0 / 24.0}
    for i in range(4):
        bit = 1 << i
        acc = 0.0
        for mask in range(16):
            if mask & bit:
                continue
            sz = bin(mask).count("1")
            acc += weight_by_sz[sz] * (v_map[mask | bit] - v_map[mask])
        phis[i] = round(acc, 4)
    # Verify Lean 4 `shapley4_efficiency` conservation to 1e-3!
    assert abs(sum(phis) - (v_map[15] - v_map[0])) < 2e-3, f"Shapley4 mismatch: {sum(phis)} vs {v_map[15]}"
    solo_sum = sum(v_map[1 << i] for i in range(4))
    party_synergy = round(v_map[15] - solo_sum, 4)
    return phis, party_synergy


def run_4pc_spatial_benchmark() -> Dict[str, Any]:
    t0 = time.perf_counter()
    encounters = build_4pc_spatial_encounters()
    seeds = [2001, 2002, 2003]  # 3 paired seeds x 4 spatial encounters x 16 coalitions = 192 spatial fights per party!

    parties: Dict[str, Tuple[List[str], List[List[CreatureV2]]]] = {
        "Classic_Control_4PC": (
            ["Fighter 10", "Unchained Rogue 10", "Cleric 10", "Wizard 10"],
            [_slot_fighter10(), _slot_rogue10(), _slot_cleric10_standard(), _slot_wizard10()],
        ),
        "MultiBody_ForceMult_4PC": (
            ["Bard 10 (Inspire+Haste)", "APG Summoner 10 + Eidolon", "Hunter 10 + Big Cat", "Cleric 10 (Sacred SM V)"],
            [_slot_bard10(), _slot_apg_summoner10(), _slot_hunter10_packflank(), _slot_cleric10_sacred_summons()],
        ),
        "MasterSummoner_Army_4PC": (
            ["Bard 10 (Inspire+Haste)", "Master Summoner 10 (SLA)", "Druid 10 + Big Cat", "Paladin 10"],
            [_slot_bard10(), _slot_master_summoner10(), _slot_druid10_bigcat(), _slot_paladin10()],
        ),
        "Synthesist_AntiFragile_4PC": (
            ["Synthesist 10 (Fused)", "Hunter 10 + Big Cat", "Cleric 10 (Support)", "Wizard 10 (Evoker)"],
            [_slot_synthesist10(), _slot_hunter10_packflank(), _slot_cleric10_standard(), _slot_wizard10()],
        ),
    }

    print("[Tier 2.3] Running Unified 4-PC Spatial Party Shapley & Force-Multiplier Benchmark (engine/sim.py)...")
    party_reports: Dict[str, Any] = {}
    for pname, (slot_names, slots) in parties.items():
        v_map: Dict[int, float] = {0: 0.0}
        full_norm: Dict[str, Any] = {}
        for mask in range(1, 16):
            specs = _assemble_coalition_specs(slots, mask)
            res = _eval_party_coalition(specs, encounters, seeds, adversarial=False)
            v_map[mask] = res["utility"]
            if mask == 15:
                full_norm = res
        full_adv = _eval_party_coalition(_assemble_coalition_specs(slots, 15), encounters, seeds, adversarial=True)
        phis, party_synergy = compute_exact_shapley4(v_map)
        solo_vals = [v_map[1 << i] for i in range(4)]
        fragility = round(full_norm["utility"] - full_adv["utility"], 4)

        party_reports[pname] = {
            "slots": slot_names,
            "v_joint_normal": full_norm["utility"],
            "v_joint_adversarial": full_adv["utility"],
            "win_rate_normal": full_norm["win_rate"],
            "win_rate_adversarial": full_adv["win_rate"],
            "fragility_spf": fragility,
            "solo_slot_utilities": {slot_names[i]: solo_vals[i] for i in range(4)},
            "solo_sum_utility": round(sum(solo_vals), 4),
            "party_force_multiplier_synergy": party_synergy,
            "shapley4_attribution": {slot_names[i]: phis[i] for i in range(4)},
            "per_stratum_normal": full_norm["per_stratum"],
            "per_stratum_adversarial": full_adv["per_stratum"],
            "telemetry_normal": full_norm["telemetry"],
            "telemetry_adversarial": full_adv["telemetry"],
        }
        print(
            f"  {pname:28s} | V_norm={full_norm['utility']:.3f} (Win={full_norm['win_rate']:.1%}) "
            f"| V_adv={full_adv['utility']:.3f} | Frag={fragility:+.3f} "
            f"| SoloSum={sum(solo_vals):.3f} | PartySyn={party_synergy:+.3f}"
        )
        print("    Shapley4:", ", ".join(f"{slot_names[i]}={phis[i]:.3f}" for i in range(4)))

    elapsed = round(time.perf_counter() - t0, 2)
    report = {
        "schema_version": "2.0.0",
        "simulator": "engine/sim.py (2D/3D spatial BattleMap 14x14 + Tier 0/1/2 rules)",
        "pre_registered_utility": f"{W_WIN}*WinRate + {W_SURV}*CorePC_HP_Retention",
        "paired_seeds": seeds,
        "encounter_strata": list(encounters.keys()),
        "elapsed_seconds": elapsed,
        "parties": party_reports,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote 4-PC Spatial Party Shapley Report -> {OUT_PATH} in {elapsed}s")
    return report


if __name__ == "__main__":
    run_4pc_spatial_benchmark()
