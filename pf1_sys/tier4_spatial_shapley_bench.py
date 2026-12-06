#!/usr/bin/env python3
"""Live Tier 4 4-PC Spatial Party Shapley Benchmark (`pf1_sys/tier4_spatial_shapley_bench.py`).

Evaluates 4 contrasting Level-12 4-PC Parties across 4 CR 12-14 Boss Strata
directly inside the 2D/3D spatial combat engine (`engine/sim.py`, BattleMap 14x14)
with exact 16-coalition 4-player Shapley attribution (`2^4 = 16`):
  1. `core_baseline_4pc`: Fighter 12, Wizard 12, Cleric 12, Rogue 12
  2. `tier4_specialist_4pc`: Gunslinger 12, Kineticist 12, Psychic 12, ShadowWizard 12
  3. `tier4_mythic_t3_4pc`: Same 4 Tier 4 specialists EACH upgraded with MythicProfile(tier=3),
     using tightened RAI Amazing Initiative policy (`amazing_initiative_allow_sla=False`)
  4. `tier4_mythic_t3_raw_sla_4pc`: Same 4 Tier 4 Mythic Tier 3 specialists under literal RAW
     (`amazing_initiative_allow_sla=True`, permitting `(Sp)` Kinetic Blast on Amazing Initiative)

Boss Strata (CR 12-14):
  - `high_ac_juggernaut`: High Full AC (34), Low Touch AC (12), SR 0, strong melee
  - `high_sr_demon`: High Full AC (30), Touch AC (14), High SR (25), High Will (+14), energy resistances
  - `fear_aura_undead`: Shaken/fear pressure (initial shaken + Fear Aura), AC (28), Touch (13), Will (+12)
  - `high_will_archmage`: High Will (+17), moderate Full AC (26), Touch (15), SR (22), control/AoE pressure

Outputs: `out/pf1_tier4_spatial_shapley_report.json` (`original_book_verified: false`).
"""
from __future__ import annotations

import json
import pathlib
import time
from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from engine.mythic_and_pools import FirearmSpec, MythicProfile, compute_resource_pool
from engine.occult_kineticist import KineticistState
from engine.sim import Tier4CombatConfig, run_battle_v2
from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController
from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    VisibleAppearance,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "out" / "pf1_tier4_spatial_shapley_report.json"

ORIGINAL_BOOK_VERIFIED: bool = False

SEEDS: List[int] = [4101, 4102, 4103]

TELEMETRY_KEYS: Tuple[str, ...] = (
    "shadow_disbelief_rolls",
    "shadow_disbelieved",
    "psychic_emotion_blocks",
    "kinetic_burn_taken",
    "mythic_surges_used",
    "mythic_surges_converted",
    "amazing_initiative_uses",
    "amazing_initiative_spell_blocks",
    "amazing_initiative_sla_blocks",
    "amf_ability_blocks",
    "firearm_touch_shots",
    "firearm_misfires",
    "firearm_explosions",
)


# ============================================================================
# 1. Level-12 PC Slots & Tier 4 Configurations
# ============================================================================

def _make_core_baseline_slots() -> List[Tuple[str, CreatureV2, Optional[Tier4CombatConfig]]]:
    fighter = CreatureV2(
        name="Fighter_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=128,
        ac=28,
        touch_ac=13,
        fort=12,
        ref=8,
        will=7,
        cmd=32,
        init_mod=5,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        melee_full=(
            AttackSpec("Greatsword +3", atk=22, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=17, crit_mult=2.0),
            AttackSpec("Greatsword +3 (Iter1)", atk=17, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=17, crit_mult=2.0),
            AttackSpec("Greatsword +3 (Iter2)", atk=12, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=17, crit_mult=2.0),
        ),
        melee_single=AttackSpec("Greatsword +3", atk=22, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), crit_range_min=17, crit_mult=2.0),
        ranged_full=(
            AttackSpec("Composite Longbow +2", atk=17, dmg=13.0, dmg_type="piercing", materials=frozenset({"magic"})),
        ),
        ranged_single=AttackSpec("Composite Longbow +2", atk=17, dmg=13.0, dmg_type="piercing", materials=frozenset({"magic"})),
        ranged_range_sq=12,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )

    wizard = CreatureV2(
        name="Wizard_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=78,
        ac=22,
        touch_ac=14,
        fort=7,
        ref=8,
        will=11,
        cmd=19,
        init_mod=9,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        int_val=22,
        ranged_full=(
            AttackSpec("Force Ray", atk=10, dmg=15.0, dmg_type="force", materials=frozenset({"force"}), is_touch=True, is_spell=True),
        ),
        ranged_single=AttackSpec("Force Ray", atk=10, dmg=15.0, dmg_type="force", materials=frozenset({"force"}), is_touch=True, is_spell=True),
        ranged_range_sq=12,
        buffs=(
            BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=1, spell_level=3),
        ),
        aoes=(
            AoESpec("Cone of Cold", shape="cone", radius_sq=5, range_sq=0, dmg=44.0, dmg_type="cold", dc=22, save_type="ref", uses=3, spell_level=5),
            AoESpec("Empowered Fireball", shape="burst", radius_sq=3, range_sq=12, dmg=48.0, dmg_type="fire", dc=21, save_type="ref", uses=3, spell_level=5),
        ),
        controls=(
            ControlSpec("Hold Monster", range_sq=10, dc=22, save_type="will", effect="paralyzed", duration=2, is_mind_affecting=True, uses=2, spell_level=5),
            ControlSpec("Slow", range_sq=10, dc=20, save_type="will", effect="staggered", duration=3, is_mind_affecting=False, uses=2, spell_level=3),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )

    cleric = CreatureV2(
        name="Cleric_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=104,
        ac=26,
        touch_ac=12,
        fort=11,
        ref=6,
        will=14,
        cmd=24,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        wis_val=22,
        melee_full=(
            AttackSpec("Heavy Mace +2", atk=15, dmg=12.5, dmg_type="bludgeoning", materials=frozenset({"magic", "good"})),
            AttackSpec("Heavy Mace +2 (Iter)", atk=10, dmg=12.5, dmg_type="bludgeoning", materials=frozenset({"magic", "good"})),
        ),
        melee_single=AttackSpec("Heavy Mace +2", atk=15, dmg=12.5, dmg_type="bludgeoning", materials=frozenset({"magic", "good"})),
        buffs=(
            BuffSpec("Blessing of Fervor", target_scope="allies", ac_bonus=2, touch_ac_bonus=1, atk_bonus=2, extra_attack=True, duration=10, uses=1, spell_level=4),
        ),
        heals=(
            HealSpec("Channel Energy 6d6", range_sq=6, heal_avg=21.0, is_aoe_allies=True, radius_sq=6, uses=5),
            HealSpec("Cure Critical Wounds", range_sq=1, heal_avg=28.0, uses=3),
        ),
        aoes=(
            AoESpec("Flame Strike", shape="burst", radius_sq=2, range_sq=12, dmg=42.0, dmg_type="fire", dc=21, save_type="ref", uses=2, spell_level=5),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )

    rogue = CreatureV2(
        name="Rogue_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=94,
        ac=25,
        touch_ac=17,
        fort=7,
        ref=13,
        will=7,
        cmd=26,
        init_mod=9,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        has_sneak=True,
        sneak_dice=6,
        melee_full=(
            AttackSpec("Keen Rapier +2", atk=18, dmg=13.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0),
            AttackSpec("Keen Rapier +2 (Iter)", atk=13, dmg=13.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0),
        ),
        melee_single=AttackSpec("Keen Rapier +2", atk=18, dmg=13.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0),
        tags=frozenset({"uncanny_dodge"}),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
    )

    return [
        ("Fighter_12", fighter, None),
        ("Wizard_12", wizard, None),
        ("Cleric_12", cleric, None),
        ("Rogue_12", rogue, None),
    ]


def _make_tier4_specialist_slots(
    mythic_tier: Optional[int] = None,
    amazing_initiative_allow_sla: bool = False,
) -> List[Tuple[str, CreatureV2, Tier4CombatConfig]]:
    def _mprof(con_score: int) -> Optional[MythicProfile]:
        if mythic_tier is None:
            return None
        return MythicProfile(tier=mythic_tier, con_score=con_score, has_hard_to_kill=True)

    # 1. Gunslinger 12 (Rapid Shot + Deadly Aim): Early firearm Touch AC full attacks within 20ft (4 sq);
    # enhancement_bonus=0 on FirearmSpec since +2 enhancement is already in AttackSpec.atk.
    gs_shot1 = AttackSpec("Pistol +2 (Rapid)", atk=18, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, bonus_dice_dmg=3.5, crit_mult=4.0, crit_range_min=20)
    gs_shot2 = AttackSpec("Pistol +2 (Rapid2)", atk=18, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, bonus_dice_dmg=3.5, crit_mult=4.0, crit_range_min=20)
    gs_shot3 = AttackSpec("Pistol +2 (Iter1)", atk=13, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, bonus_dice_dmg=3.5, crit_mult=4.0, crit_range_min=20)
    gs_shot4 = AttackSpec("Pistol +2 (Iter2)", atk=8, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, bonus_dice_dmg=3.5, crit_mult=4.0, crit_range_min=20)
    gunslinger = CreatureV2(
        name="Gunslinger_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=116,
        ac=27,
        touch_ac=19,
        fort=11,
        ref=13,
        will=8,
        cmd=28,
        init_mod=8,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        ranged_full=(gs_shot1, gs_shot2, gs_shot3, gs_shot4),
        ranged_single=gs_shot1,
        ranged_range_sq=4,  # 20 ft early firearm Touch AC range increment
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    gs_cfg = Tier4CombatConfig(
        firearm_spec=FirearmSpec(
            name="Flaming Pistol +2",
            firearm_type="early",
            range_increment_ft=20,
            base_misfire=1,
            damage_num_dice=1,
            damage_die_sides=8,
            crit_mult=4,
            crit_min=20,
            enhancement_bonus=0,
            dex_to_damage=17,  # +6 Dex +2 enhancement +8 Deadly Aim +1 PBS
        ),
        resource_pool=compute_resource_pool("gunslinger", level=12, ability_mod=3, current_points=1),
        mythic_profile=_mprof(16),
        amazing_initiative_allow_sla=amazing_initiative_allow_sla,
    )

    # 2. Kineticist 12: Physical Composite Blast + Move Gather Power + Extended Range (1 raw infusion burn - 3 Infusion Spec = 0)
    kin_blast = AttackSpec("Composite Physical Blast", atk=18, dmg=59.0, dmg_type="bludgeoning", materials=frozenset({"magic"}))
    kineticist = CreatureV2(
        name="Kineticist_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=124,
        ac=26,
        touch_ac=15,
        fort=13,
        ref=12,
        will=7,
        cmd=26,
        init_mod=6,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        ranged_full=(kin_blast,),
        ranged_single=kin_blast,
        ranged_range_sq=10,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    kin_cfg = Tier4CombatConfig(
        kineticist_state=KineticistState(
            level=12,
            con_mod=5,
            dex_mod=4,
            current_burn=0,
            attack_misc_bonus=2,
            is_composite=True,
            blast_kind="physical",
            raw_infusion_burn=1,
            gather_mode="move",
        ),
        kinetic_blast_config={"dmg_type": "bludgeoning", "materials": ("magic",)},
        mythic_profile=_mprof(20),
        amazing_initiative_allow_sla=amazing_initiative_allow_sla,
    )

    # 3. Psychic 12: Thought+Emotion casting + Center Self + non-spell crossbow backup under fear disruption
    psy_xbow = AttackSpec("Light Crossbow +1", atk=11, dmg=5.5, dmg_type="piercing", materials=frozenset({"magic"}))
    psychic = CreatureV2(
        name="Psychic_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=92,
        ac=24,
        touch_ac=14,
        fort=7,
        ref=8,
        will=13,
        cmd=20,
        init_mod=7,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        int_val=22,
        wis_val=14,
        ranged_full=(psy_xbow,),
        ranged_single=psy_xbow,
        ranged_range_sq=10,
        buffs=(
            BuffSpec("Telepathic Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=2, spell_level=3),
        ),
        aoes=(
            AoESpec("Mind Thrust V (Burst)", shape="burst", radius_sq=1, range_sq=10, dmg=46.0, dmg_type="force", dc=22, save_type="will", uses=4, spell_level=5),
        ),
        controls=(
            ControlSpec("Synaptic Scramble", range_sq=10, dc=22, save_type="will", effect="staggered", duration=3, is_mind_affecting=True, uses=3, spell_level=4),
            ControlSpec("Ego Whip III", range_sq=10, dc=22, save_type="will", effect="dazed", duration=2, is_mind_affecting=True, uses=2, spell_level=5),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    psy_cfg = Tier4CombatConfig(
        is_psychic_caster=True,
        psychic_center_self=True,
        psychic_has_thought_component=True,
        psychic_has_emotion_component=True,
        mythic_profile=_mprof(14),
        amazing_initiative_allow_sla=amazing_initiative_allow_sla,
    )

    # 4. ShadowWizard 12: Greater Shadow Evocation + Solid Shadows (80% reality live Will disbelief)
    sh_ray = AttackSpec("Force Ray", atk=10, dmg=14.0, dmg_type="force", materials=frozenset({"force"}), is_touch=True, is_spell=True)
    shadow_wizard = CreatureV2(
        name="ShadowWizard_12",
        cr=12.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=78,
        ac=22,
        touch_ac=14,
        fort=7,
        ref=8,
        will=11,
        cmd=19,
        init_mod=9,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        int_val=22,
        ranged_full=(sh_ray,),
        ranged_single=sh_ray,
        ranged_range_sq=12,
        buffs=(
            BuffSpec("Shadow Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=1, spell_level=3),
        ),
        aoes=(
            AoESpec("Greater Shadow Evocation (Cone of Cold)", shape="cone", radius_sq=5, range_sq=0, dmg=52.0, dmg_type="cold", dc=24, save_type="ref", uses=3, spell_level=8),
            AoESpec("Greater Shadow Evocation (Fireball)", shape="burst", radius_sq=3, range_sq=12, dmg=50.0, dmg_type="fire", dc=24, save_type="ref", uses=3, spell_level=8),
        ),
        controls=(
            ControlSpec("Greater Shadow Evocation (Icy Prison)", range_sq=10, dc=24, save_type="ref", effect="paralyzed", duration=2, is_mind_affecting=False, uses=2, spell_level=8),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    sh_cfg = Tier4CombatConfig(
        shadow_spell_spec={
            "spell_key": "greater_shadow_evocation",
            "caster_stat_mod": 6,
            "spell_focus_bonus": 2,
            "solid_shadows": True,
        },
        mythic_profile=_mprof(14),
        amazing_initiative_allow_sla=amazing_initiative_allow_sla,
    )

    return [
        ("Gunslinger_12", gunslinger, gs_cfg),
        ("Kineticist_12", kineticist, kin_cfg),
        ("Psychic_12", psychic, psy_cfg),
        ("ShadowWizard_12", shadow_wizard, sh_cfg),
    ]


# ============================================================================
# 2. Four CR 12-14 Boss Strata
# ============================================================================

def build_boss_strata() -> Dict[str, List[CreatureV2]]:
    # 1. high_ac_juggernaut: High Full AC (34), Low Touch AC (12), SR 0, strong melee
    jug_slam = AttackSpec("Adamantine Slam", atk=26, dmg=32.0, dmg_type="bludgeoning", materials=frozenset({"magic", "adamantine"}))
    jug_iter = AttackSpec("Adamantine Slam (Iter)", atk=21, dmg=32.0, dmg_type="bludgeoning", materials=frozenset({"magic", "adamantine"}))
    juggernaut = CreatureV2(
        name="Ironclad Juggernaut (CR 14)",
        cr=14.0,
        ctype="monstrous humanoid",
        size="Large",
        footprint=2,
        hp=330,
        ac=34,
        touch_ac=12,
        fort=15,
        ref=10,
        will=11,
        cmd=38,
        init_mod=5,
        land_sq=6,
        fly_sq=0,
        reach_sq=2,
        hit_dice=16,
        dr_amount=10,
        dr_bypass=frozenset({"adamantine"}),
        sr=0,
        melee_full=(jug_slam, jug_slam, jug_iter),
        melee_single=jug_slam,
        appearance=VisibleAppearance("Large", 2, "humanoid", "heavy_armor", "two_handed_melee", False),
    )
    jug_guard = CreatureV2(
        name="Armored Sentinel (CR 10)",
        cr=10.0,
        ctype="monstrous humanoid",
        size="Medium",
        footprint=1,
        hp=135,
        ac=32,
        touch_ac=11,
        fort=12,
        ref=8,
        will=9,
        cmd=30,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=12,
        dr_amount=5,
        dr_bypass=frozenset({"adamantine"}),
        melee_full=(
            AttackSpec("Heavy Mace", atk=20, dmg=19.0, dmg_type="bludgeoning", materials=frozenset({"magic"})),
            AttackSpec("Heavy Mace (Iter)", atk=15, dmg=19.0, dmg_type="bludgeoning", materials=frozenset({"magic"})),
        ),
        melee_single=AttackSpec("Heavy Mace", atk=20, dmg=19.0, dmg_type="bludgeoning", materials=frozenset({"magic"})),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )

    # 2. high_sr_demon: High Full AC (30), Touch AC (14), High SR (25), High Will (+14), energy resistances
    dem_claw = AttackSpec("Abyssal Claw", atk=25, dmg=25.0, dmg_type="slashing", materials=frozenset({"magic", "evil"}), attack_kind="natural", is_primary=True)
    demon = CreatureV2(
        name="Abyssal Warlord Demon (CR 14)",
        cr=14.0,
        ctype="outsider",
        size="Large",
        footprint=2,
        hp=310,
        ac=30,
        touch_ac=14,
        fort=15,
        ref=11,
        will=14,
        cmd=36,
        init_mod=7,
        land_sq=6,
        fly_sq=0,
        reach_sq=2,
        hit_dice=15,
        dr_amount=10,
        dr_bypass=frozenset({"good"}),
        energy_resist=(("fire", 15), ("cold", 15), ("acid", 15)),
        energy_immune=frozenset({"electricity"}),
        sr=25,
        is_evil=True,
        melee_full=(dem_claw, dem_claw, dem_claw, dem_claw),
        melee_single=dem_claw,
        aoes=(
            AoESpec("Unholy Blight", shape="burst", radius_sq=3, range_sq=10, dmg=38.0, dmg_type="negative", dc=22, save_type="will", uses=2, spell_level=4),
        ),
        appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", False),
    )
    dem_brute = CreatureV2(
        name="Fiendish Enforcer (CR 10)",
        cr=10.0,
        ctype="outsider",
        size="Medium",
        footprint=1,
        hp=125,
        ac=27,
        touch_ac=13,
        fort=11,
        ref=8,
        will=11,
        cmd=28,
        init_mod=4,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=11,
        sr=21,
        dr_amount=5,
        dr_bypass=frozenset({"good"}),
        energy_resist=(("fire", 10), ("cold", 10)),
        is_evil=True,
        melee_full=(
            AttackSpec("Fiendish Cleaver", atk=19, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic", "evil"})),
            AttackSpec("Fiendish Cleaver (Iter)", atk=14, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic", "evil"})),
        ),
        melee_single=AttackSpec("Fiendish Cleaver", atk=19, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic", "evil"})),
        appearance=VisibleAppearance("Medium", 1, "outsider", "natural_scales", "two_handed_melee", False),
    )

    # 3. fear_aura_undead: Shaken/fear pressure + moderate AC (28), Touch (13), Will (+12)
    und_blade = AttackSpec("Unholy Bastard Sword", atk=24, dmg=26.0, dmg_type="slashing", materials=frozenset({"magic", "evil"}))
    und_blade2 = AttackSpec("Unholy Bastard Sword (Iter)", atk=19, dmg=26.0, dmg_type="slashing", materials=frozenset({"magic", "evil"}))
    undead_lord = CreatureV2(
        name="Dread Fearbound Tyrant (CR 13)",
        cr=13.0,
        ctype="undead",
        size="Medium",
        footprint=1,
        hp=265,
        ac=28,
        touch_ac=13,
        fort=11,
        ref=10,
        will=12,
        cmd=31,
        init_mod=7,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=15,
        dr_amount=10,
        dr_bypass=frozenset({"magic", "bludgeoning"}),
        energy_immune=frozenset({"cold"}),
        mind_immune=True,
        is_evil=True,
        melee_full=(und_blade, und_blade, und_blade2),
        melee_single=und_blade,
        controls=(
            ControlSpec("Fear Aura", range_sq=10, dc=20, save_type="will", effect="shaken", duration=4, is_spell=False, subject_to_sr=False, is_mind_affecting=True, uses=4),
        ),
        appearance=VisibleAppearance("Medium", 1, "undead", "heavy_armor", "two_handed_melee", False),
    )
    wight_guard = CreatureV2(
        name="Dread Vanguard (CR 10)",
        cr=10.0,
        ctype="undead",
        size="Medium",
        footprint=1,
        hp=135,
        ac=26,
        touch_ac=12,
        fort=9,
        ref=8,
        will=11,
        cmd=27,
        init_mod=5,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=11,
        mind_immune=True,
        is_evil=True,
        melee_full=(
            AttackSpec("Grave Halberd", atk=19, dmg=19.0, dmg_type="slashing", materials=frozenset({"magic"})),
            AttackSpec("Grave Halberd (Iter)", atk=14, dmg=19.0, dmg_type="slashing", materials=frozenset({"magic"})),
        ),
        melee_single=AttackSpec("Grave Halberd", atk=19, dmg=19.0, dmg_type="slashing", materials=frozenset({"magic"})),
        appearance=VisibleAppearance("Medium", 1, "undead", "heavy_armor", "two_handed_melee", False),
    )

    # 4. high_will_archmage: High Will (+17), moderate Full AC (26), Touch (15), SR (22), control/AoE + bodyguard
    arch_ray = AttackSpec("Arcane Disintegration Ray", atk=16, dmg=28.0, dmg_type="force", materials=frozenset({"force"}), is_touch=True, is_spell=True)
    archmage = CreatureV2(
        name="High Will Archmage (CR 13)",
        cr=13.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=185,
        ac=26,
        touch_ac=15,
        fort=10,
        ref=12,
        will=17,
        cmd=24,
        init_mod=9,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=14,
        sr=22,
        int_val=24,
        wis_val=16,
        ranged_full=(arch_ray,),
        ranged_single=arch_ray,
        ranged_range_sq=12,
        buffs=(
            BuffSpec("Mirror Image & Shield", target_scope="self", ac_bonus=4, mirror_images=3, duration=8, uses=1, spell_level=4),
        ),
        aoes=(
            AoESpec("Empowered Fireball", shape="burst", radius_sq=3, range_sq=14, dmg=38.0, dmg_type="fire", dc=21, save_type="ref", uses=3, spell_level=5),
        ),
        controls=(
            ControlSpec("Hold Monster", range_sq=10, dc=21, save_type="will", effect="paralyzed", duration=2, is_mind_affecting=True, uses=2, spell_level=5),
            ControlSpec("Slow", range_sq=10, dc=20, save_type="will", effect="staggered", duration=3, is_mind_affecting=False, uses=2, spell_level=3),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    bodyguard = CreatureV2(
        name="Arcane Shield Guard (CR 9)",
        cr=9.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=115,
        ac=26,
        touch_ac=12,
        fort=10,
        ref=6,
        will=9,
        cmd=26,
        init_mod=3,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        hit_dice=10,
        melee_full=(
            AttackSpec("Runed Greatsword +2", atk=18, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic"})),
            AttackSpec("Runed Greatsword +2 (Iter)", atk=13, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic"})),
        ),
        melee_single=AttackSpec("Runed Greatsword +2", atk=18, dmg=18.0, dmg_type="slashing", materials=frozenset({"magic"})),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )

    return {
        "high_ac_juggernaut": [juggernaut, jug_guard],
        "high_sr_demon": [demon, dem_brute],
        "fear_aura_undead": [undead_lord, wight_guard],
        "high_will_archmage": [archmage, bodyguard],
    }


# ============================================================================
# 3. Coalition Assembly, Evaluation, & Exact 4-Player Shapley
# ============================================================================

def _with_shaken(cfg: Optional[Tier4CombatConfig]) -> Tier4CombatConfig:
    if cfg is None:
        return Tier4CombatConfig(initial_conditions=("shaken",))
    if "shaken" in cfg.initial_conditions:
        return cfg
    return replace(cfg, initial_conditions=cfg.initial_conditions + ("shaken",))


def _assemble_coalition(
    slots: List[Tuple[str, CreatureV2, Optional[Tier4CombatConfig]]],
    mask: int,
    apply_shaken: bool,
) -> Tuple[List[CreatureV2], List[Optional[Tier4CombatConfig]]]:
    specs: List[CreatureV2] = []
    cfgs: List[Optional[Tier4CombatConfig]] = []
    for i, (_, sp, cfg) in enumerate(slots):
        if mask & (1 << i):
            specs.append(sp)
            cfgs.append(_with_shaken(cfg) if apply_shaken else cfg)
    return specs, cfgs


def _eval_coalition(
    team_specs: List[CreatureV2],
    team_cfgs: List[Optional[Tier4CombatConfig]],
    enemies: List[CreatureV2],
    seeds: List[int],
    bmap: BattleMap,
    ctrl_party: V2TacticalController,
    ctrl_enemy: V2TacticalController,
) -> Dict[str, Any]:
    if not team_specs:
        return {
            "v": 0.0,
            "win_rate": 0.0,
            "avg_hp_frac": 0.0,
            "telemetry_totals": {k: 0 for k in TELEMETRY_KEYS},
        }

    wins = 0.0
    hp_frac_sum = 0.0
    telem_totals: Dict[str, int] = {k: 0 for k in TELEMETRY_KEYS}

    for sd in seeds:
        res = run_battle_v2(
            team_specs,
            enemies,
            ctrl_party,
            ctrl_enemy,
            seed=sd,
            bmap=bmap,
            max_rounds=12,
            record_receipts=False,
            team0_tier4=team_cfgs,
        )
        if res["winner"] == 0:
            wins += 1.0
        hp_frac_sum += float(res["team0_hp_pct"])
        st = res["stats"]
        for tk in TELEMETRY_KEYS:
            telem_totals[tk] += int(st.get(tk, 0))

    n = float(len(seeds))
    win_rate = wins / n
    avg_hp_frac = hp_frac_sum / n
    v = win_rate + 0.25 * avg_hp_frac
    return {
        "v": v,
        "win_rate": win_rate,
        "avg_hp_frac": avg_hp_frac,
        "telemetry_totals": telem_totals,
    }


def compute_exact_shapley4(v_map: Dict[int, float]) -> Dict[str, Any]:
    """Exact 16-coalition 4-player Shapley values with full-precision efficiency check."""
    phis: List[float] = [0.0, 0.0, 0.0, 0.0]
    weight_by_sz = {0: 6.0 / 24.0, 1: 2.0 / 24.0, 2: 2.0 / 24.0, 3: 6.0 / 24.0}
    for i in range(4):
        bit = 1 << i
        acc = 0.0
        for mask in range(16):
            if mask & bit:
                continue
            sz = mask.bit_count()
            acc += weight_by_sz[sz] * (v_map[mask | bit] - v_map[mask])
        phis[i] = float(acc)

    grand_gain = float(v_map[15] - v_map[0])
    eff_error = abs(sum(phis) - grand_gain)
    assert eff_error < 1e-9, f"Shapley efficiency conservation violated: err={eff_error}"

    shares_pct = [
        (100.0 * phi / grand_gain) if abs(grand_gain) > 1e-12 else 0.0
        for phi in phis
    ]
    solo_sum = sum(v_map[1 << i] for i in range(4))
    synergy = grand_gain - solo_sum
    return {
        "phis": phis,
        "shares_pct": shares_pct,
        "grand_gain": grand_gain,
        "efficiency_error": eff_error,
        "solo_sum": solo_sum,
        "synergy": synergy,
    }


def _round_dict(d: Dict[str, Any], ndigits: int = 6) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in d.items():
        if isinstance(v, float):
            out[k] = round(v, ndigits)
        else:
            out[k] = v
    return out


# ============================================================================
# 4. Main Benchmark Runner
# ============================================================================

def run_tier4_spatial_shapley_benchmark(seeds: Optional[List[int]] = None) -> Dict[str, Any]:
    t0 = time.perf_counter()
    active_seeds = list(seeds) if seeds is not None else list(SEEDS)
    strata = build_boss_strata()
    stratum_names = list(strata.keys())

    parties: Dict[str, List[Tuple[str, CreatureV2, Optional[Tier4CombatConfig]]]] = {
        "core_baseline_4pc": _make_core_baseline_slots(),
        "tier4_specialist_4pc": _make_tier4_specialist_slots(mythic_tier=None),
        "tier4_mythic_t3_4pc": _make_tier4_specialist_slots(
            mythic_tier=3, amazing_initiative_allow_sla=False
        ),
        "tier4_mythic_t3_raw_sla_4pc": _make_tier4_specialist_slots(
            mythic_tier=3, amazing_initiative_allow_sla=True
        ),
    }

    bmap = BattleMap(14, 14)
    ctrl_party = V2TacticalController(override_mode="normal")
    ctrl_enemy = V2TacticalController(override_mode="normal")

    party_results: Dict[str, Any] = {}
    max_eff_err = 0.0
    total_fights = 0

    for pname, slots in parties.items():
        slot_names = [s[0] for s in slots]
        per_stratum_reports: Dict[str, Any] = {}
        overall_v_map: Dict[int, float] = {m: 0.0 for m in range(16)}
        overall_wr_map: Dict[int, float] = {m: 0.0 for m in range(16)}
        overall_hp_map: Dict[int, float] = {m: 0.0 for m in range(16)}
        overall_telem: Dict[str, int] = {k: 0 for k in TELEMETRY_KEYS}

        for sname, enemies in strata.items():
            apply_shaken = (sname == "fear_aura_undead")
            v_map: Dict[int, float] = {0: 0.0}
            wr_map: Dict[int, float] = {0: 0.0}
            hp_map: Dict[int, float] = {0: 0.0}
            coalitions_out: Dict[str, Any] = {
                "0": {"mask": 0, "members": [], "v": 0.0, "win_rate": 0.0, "avg_hp_frac": 0.0}
            }
            full_telem: Dict[str, int] = {k: 0 for k in TELEMETRY_KEYS}

            for mask in range(1, 16):
                team_specs, team_cfgs = _assemble_coalition(slots, mask, apply_shaken=apply_shaken)
                ev = _eval_coalition(team_specs, team_cfgs, enemies, active_seeds, bmap, ctrl_party, ctrl_enemy)
                total_fights += len(active_seeds)
                v_map[mask] = ev["v"]
                wr_map[mask] = ev["win_rate"]
                hp_map[mask] = ev["avg_hp_frac"]
                overall_v_map[mask] += ev["v"] / len(stratum_names)
                overall_wr_map[mask] += ev["win_rate"] / len(stratum_names)
                overall_hp_map[mask] += ev["avg_hp_frac"] / len(stratum_names)

                members = [slot_names[i] for i in range(4) if (mask & (1 << i))]
                coalitions_out[str(mask)] = {
                    "mask": mask,
                    "members": members,
                    "v": ev["v"],
                    "win_rate": ev["win_rate"],
                    "avg_hp_frac": ev["avg_hp_frac"],
                }
                if mask == 15:
                    full_telem = dict(ev["telemetry_totals"])
                    for tk in TELEMETRY_KEYS:
                        overall_telem[tk] += full_telem[tk]

            shap = compute_exact_shapley4(v_map)
            max_eff_err = max(max_eff_err, shap["efficiency_error"])

            per_stratum_reports[sname] = {
                "full_party_v": v_map[15],
                "full_party_win_rate": wr_map[15],
                "full_party_avg_hp_frac": hp_map[15],
                "solo_sum_v": shap["solo_sum"],
                "synergy": shap["synergy"],
                "efficiency_error": shap["efficiency_error"],
                "shapley": {
                    slot_names[i]: {
                        "phi": shap["phis"][i],
                        "share_pct": shap["shares_pct"][i],
                    }
                    for i in range(4)
                },
                "full_party_telemetry": full_telem,
                "coalitions": coalitions_out,
            }

        overall_shap = compute_exact_shapley4(overall_v_map)
        max_eff_err = max(max_eff_err, overall_shap["efficiency_error"])

        party_results[pname] = {
            "slots": slot_names,
            "overall": {
                "full_party_v": overall_v_map[15],
                "full_party_win_rate": overall_wr_map[15],
                "full_party_avg_hp_frac": overall_hp_map[15],
                "solo_sum_v": overall_shap["solo_sum"],
                "synergy": overall_shap["synergy"],
                "efficiency_error": overall_shap["efficiency_error"],
                "shapley": {
                    slot_names[i]: {
                        "phi": overall_shap["phis"][i],
                        "share_pct": overall_shap["shares_pct"][i],
                    }
                    for i in range(4)
                },
                "full_party_telemetry_totals": overall_telem,
                "coalitions": {
                    str(m): {
                        "mask": m,
                        "members": [slot_names[i] for i in range(4) if (m & (1 << i))],
                        "v": overall_v_map[m],
                        "win_rate": overall_wr_map[m],
                        "avg_hp_frac": overall_hp_map[m],
                    }
                    for m in range(16)
                },
            },
            "per_stratum": per_stratum_reports,
        }

    # Direct comparison deltas
    def _build_delta(p_a: str, p_b: str) -> Dict[str, Any]:
        # p_a minus p_b
        oa = party_results[p_a]["overall"]
        ob = party_results[p_b]["overall"]
        slots_a = party_results[p_a]["slots"]
        slots_b = party_results[p_b]["slots"]

        per_stratum_delta: Dict[str, Any] = {}
        for sname in stratum_names:
            sa = party_results[p_a]["per_stratum"][sname]
            sb = party_results[p_b]["per_stratum"][sname]
            role_shift = {
                f"slot_{i}_{slots_a[i]}_vs_{slots_b[i]}": {
                    "phi_delta": sa["shapley"][slots_a[i]]["phi"] - sb["shapley"][slots_b[i]]["phi"],
                    "share_pct_delta": sa["shapley"][slots_a[i]]["share_pct"] - sb["shapley"][slots_b[i]]["share_pct"],
                }
                for i in range(4)
            }
            per_stratum_delta[sname] = {
                "v_delta": sa["full_party_v"] - sb["full_party_v"],
                "win_rate_lift": sa["full_party_win_rate"] - sb["full_party_win_rate"],
                "hp_remaining_lift": sa["full_party_avg_hp_frac"] - sb["full_party_avg_hp_frac"],
                "role_shapley_shift": role_shift,
            }

        overall_role_shift = {
            f"slot_{i}_{slots_a[i]}_vs_{slots_b[i]}": {
                "phi_delta": oa["shapley"][slots_a[i]]["phi"] - ob["shapley"][slots_b[i]]["phi"],
                "share_pct_delta": oa["shapley"][slots_a[i]]["share_pct"] - ob["shapley"][slots_b[i]]["share_pct"],
            }
            for i in range(4)
        }
        return {
            "overall": {
                "v_delta": oa["full_party_v"] - ob["full_party_v"],
                "win_rate_lift": oa["full_party_win_rate"] - ob["full_party_win_rate"],
                "hp_remaining_lift": oa["full_party_avg_hp_frac"] - ob["full_party_avg_hp_frac"],
                "role_shapley_shift": overall_role_shift,
            },
            "per_stratum": per_stratum_delta,
        }

    comparisons = {
        "tier4_specialist_vs_core_baseline": _build_delta("tier4_specialist_4pc", "core_baseline_4pc"),
        "tier4_mythic_t3_vs_tier4_specialist": _build_delta("tier4_mythic_t3_4pc", "tier4_specialist_4pc"),
        "tier4_mythic_t3_rai_vs_raw_sla": _build_delta("tier4_mythic_t3_4pc", "tier4_mythic_t3_raw_sla_4pc"),
    }

    elapsed = round(time.perf_counter() - t0, 3)
    report: Dict[str, Any] = {
        "schema_version": "4.0.0",
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        "simulator": "engine/sim.py (BattleMap 14x14, Tier 4 live mechanics)",
        "composite_value_formula": "v(S) = win_rate + 0.25 * avg_hp_frac",
        "paired_seeds": active_seeds,
        "strata": stratum_names,
        "total_coalition_fights_executed": total_fights,
        "total_grid_cells_evaluated": 16 * len(active_seeds) * len(stratum_names) * len(parties),
        "max_efficiency_error": max_eff_err,
        "elapsed_seconds": elapsed,
        "parties": party_results,
        "comparisons": comparisons,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def print_summary_table(report: Dict[str, Any]) -> None:
    print(
        f"\n=== Live Tier 4 4-PC Spatial Party Shapley Benchmark "
        f"({report['total_coalition_fights_executed']} battles, {report['elapsed_seconds']}s) ==="
    )
    print(f"max_efficiency_error = {report['max_efficiency_error']:.3e} (assert < 1e-9)")

    print("\n--- Overall Party Summary & Shapley Attribution ---")
    for pname, pdata in report["parties"].items():
        ov = pdata["overall"]
        print(
            f"  {pname:24s} | v(N)={ov['full_party_v']:.4f} | Win={ov['full_party_win_rate']:6.1%} "
            f"| HP%={ov['full_party_avg_hp_frac']:6.1%} | Syn={ov['synergy']:+.4f}"
        )
        sh_str = ", ".join(
            f"{slot}: phi={ov['shapley'][slot]['phi']:.4f} ({ov['shapley'][slot]['share_pct']:.1f}%)"
            for slot in pdata["slots"]
        )
        print(f"    Shapley: {sh_str}")
        telem = ov["full_party_telemetry_totals"]
        nz = {k: v for k, v in telem.items() if v > 0}
        print(f"    Telemetry (full-party sums): {nz}")

    print("\n--- Per-Stratum Breakdown ---")
    for sname in report["strata"]:
        print(f"  Stratum: {sname}")
        for pname, pdata in report["parties"].items():
            st = pdata["per_stratum"][sname]
            sh_str = ", ".join(
                f"{slot}={st['shapley'][slot]['phi']:.3f}({st['shapley'][slot]['share_pct']:.0f}%)"
                for slot in pdata["slots"]
            )
            print(
                f"    {pname:22s} | v={st['full_party_v']:.3f} | Win={st['full_party_win_rate']:5.1%} "
                f"| HP%={st['full_party_avg_hp_frac']:5.1%} | {sh_str}"
            )
            if pname != "core_baseline_4pc":
                nz = {k: v for k, v in st["full_party_telemetry"].items() if v > 0}
                print(f"      Telemetry: {nz}")

    print("\n--- Comparison Deltas ---")
    for cname, cdata in report["comparisons"].items():
        ov = cdata["overall"]
        print(
            f"  {cname}: v_delta={ov['v_delta']:+.4f}, "
            f"win_rate_lift={ov['win_rate_lift']:+.1%}, "
            f"hp_remaining_lift={ov['hp_remaining_lift']:+.1%}"
        )
        for k, rv in ov["role_shapley_shift"].items():
            print(f"    {k}: phi_delta={rv['phi_delta']:+.4f}, share_pct_delta={rv['share_pct_delta']:+.2f}pp")


if __name__ == "__main__":
    rep = run_tier4_spatial_shapley_benchmark()
    print_summary_table(rep)
    print(f"\nReport written -> {OUT_PATH}")
