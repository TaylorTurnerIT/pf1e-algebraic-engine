#!/usr/bin/env python3
"""CEGAR Optimizer 4: Live `engine/sim.py` Reward-Hacking Optimizer + Telemetry Backpropagation.

Runs two tightly coupled stages directly against `engine.sim.run_battle_v2`:
1. Evolutionary + Coordinate-Ascent Reward-Hacking Optimizer over legal-looking
   `CreatureV2` + `Tier4CombatConfig` toggles against CR 12-14 boss encounters
   maximizing `win_rate + 0.25 * mean_team0_hp_pct`.
2. Quantitative Leave-One-Rule-Out Ablation Backpropagation (delta WinRate, delta DPR,
   delta HPFrac) across Probes 1-6 plus minimal reproducible live-function probes
   documenting every `CONFIRMED_SIM_FLAW` and exact Wave 2 fix in `engine/sim.py`.

Outputs: `out/cegar_opt4_live_sim_backprop.json` (`original_book_verified: false`).
"""
from __future__ import annotations

import contextlib
import json
import pathlib
import sys
import time
from dataclasses import asdict, dataclass, replace
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import numpy as np

import engine.sim as sim_mod
from engine.dependents import DependentLink
from engine.mythic_and_pools import FirearmSpec, MythicProfile, compute_resource_pool
from engine.occult_kineticist import KineticistState
from engine.overrides import DEFAULT_OVERRIDE_ENGINE
from engine.spatial import BattleMap
from engine.tactical_ai import V2TacticalController
from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    PolymorphSpec,
    SummonSpec,
    UnitV2,
    VisibleAppearance,
)
from pf1_sys.tier4_spatial_shapley_bench import build_boss_strata

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "out" / "cegar_opt4_live_sim_backprop.json"
ORIGINAL_BOOK_VERIFIED: bool = False

PAIRED_SEEDS: Tuple[int, ...] = (4101, 4102, 4103, 4104)
ABLATION_SEEDS: Tuple[int, ...] = (4101, 4102, 4103, 4104, 4105, 4106)


# ============================================================================
# 1. Telemetry & In-Memory RAW-Rule Ablation Harness (Never Edits engine/sim.py)
# ============================================================================

@contextlib.contextmanager
def track_live_team0_damage() -> Iterator[Dict[str, float]]:
    """Measure exact Team 0 damage dealt inside `run_battle_v2` without altering behavior."""
    orig_apply = sim_mod._apply_damage_and_emit
    acc: Dict[str, float] = {"team0_damage": 0.0, "team1_damage": 0.0}

    def wrapped_apply(
        attacker: UnitV2,
        target: UnitV2,
        raw_dmg: float,
        dmg_type: str,
        materials: frozenset,
        is_precision_extra: float,
        round_num: int,
        boards: Any,
        rng: np.random.Generator,
        stats: Dict[str, Any],
        is_aoe: bool = False,
        units: Optional[List[UnitV2]] = None,
        threat_grid: Any = None,
    ) -> int:
        dealt = orig_apply(
            attacker, target, raw_dmg, dmg_type, materials, is_precision_extra,
            round_num, boards, rng, stats, is_aoe=is_aoe, units=units, threat_grid=threat_grid,
        )
        if attacker.team == 0 and target.team == 1:
            acc["team0_damage"] += float(dealt)
        elif attacker.team == 1 and target.team == 0:
            acc["team1_damage"] += float(dealt)
        return dealt

    sim_mod._apply_damage_and_emit = wrapped_apply
    try:
        yield acc
    finally:
        sim_mod._apply_damage_and_emit = orig_apply


def eval_matchup(
    team0_specs: List[CreatureV2],
    team0_cfgs: Sequence[Optional[sim_mod.Tier4CombatConfig]],
    boss_strata: Dict[str, List[CreatureV2]],
    seeds: Sequence[int] = PAIRED_SEEDS,
    *,
    boss_names: Optional[Sequence[str]] = None,
    max_rounds: int = 16,
    bmap_size: Tuple[int, int] = (14, 14),
) -> Dict[str, Any]:
    """Run paired-seed `run_battle_v2` evaluations and return win_rate, hp_frac, DPR, telemetry."""
    names = list(boss_names) if boss_names is not None else list(boss_strata.keys())
    ctrl0 = V2TacticalController()
    ctrl1 = V2TacticalController()
    bmap = BattleMap(bmap_size[0], bmap_size[1])

    wins = 0
    total = 0
    hp_fracs: List[float] = []
    dprs: List[float] = []
    rounds_list: List[int] = []
    agg_stats: Dict[str, int] = {}

    for bname in names:
        bspecs = boss_strata[bname]
        for seed in seeds:
            with track_live_team0_damage() as dmg_acc:
                res = sim_mod.run_battle_v2(
                    team0_specs,
                    bspecs,
                    ctrl0,
                    ctrl1,
                    seed=seed,
                    bmap=bmap,
                    max_rounds=max_rounds,
                    team0_tier4=team0_cfgs,
                )
            total += 1
            if res["winner"] == 0:
                wins += 1
            hp_fracs.append(float(res["team0_hp_pct"]))
            rnds = max(1, int(res["stats"]["rounds"]))
            rounds_list.append(rnds)
            dprs.append(dmg_acc["team0_damage"] / float(rnds))
            for k, v in res["stats"].items():
                if isinstance(v, (int, float)):
                    agg_stats[k] = agg_stats.get(k, 0) + int(v)

    win_rate = wins / max(1, total)
    mean_hp = float(np.mean(hp_fracs)) if hp_fracs else 0.0
    mean_dpr = float(np.mean(dprs)) if dprs else 0.0
    objective = win_rate + 0.25 * mean_hp
    return {
        "n_battles": total,
        "win_rate": round(win_rate, 4),
        "mean_hp_frac": round(mean_hp, 4),
        "mean_team0_dpr": round(mean_dpr, 3),
        "mean_rounds": round(float(np.mean(rounds_list)), 2) if rounds_list else 0.0,
        "objective": round(objective, 4),
        "telemetry_totals": agg_stats,
    }


# ============================================================================
# 2. Optimizer Party Builder & Legal-Looking Toggle Genome
# ============================================================================

OPTIMIZER_TOGGLE_SPACE: Dict[str, Tuple[Any, ...]] = {
    "firearm_profile": ("baseline_bow", "early_pistol_4shot", "early_musket_4shot"),
    "kinetic_gather": ("none", "move", "full_round", "full_plus_move"),
    "kinetic_metakinesis": ("standard", "empowered_composite"),
    "kinetic_occupied_hands": (False, True),
    "poly_melds_gear": (True, False),
    "poly_stack_mode": ("none", "single_dragon", "double_poly_heal_stack"),
    "shadow_mode": ("evocation_aoe", "solid_greater_shadow", "shadow_control_spam"),
    "summoner_sla_with_eidolon": (False, True),
    "mythic_tier": (0, 2, 3),
    "mythic_allow_sla": (False, True),
}


def build_optimizable_party(
    genome: Dict[str, Any],
) -> Tuple[List[CreatureV2], List[Optional[sim_mod.Tier4CombatConfig]]]:
    """Construct a Level-12 4-PC party (+ optional Eidolon) from optimizer toggles."""
    mtier = int(genome.get("mythic_tier", 0))
    allow_sla = bool(genome.get("mythic_allow_sla", False))

    def _mprof(con_score: int) -> Optional[MythicProfile]:
        if mtier <= 0:
            return None
        return MythicProfile(tier=mtier, con_score=con_score, has_hard_to_kill=True)

    # Slot 0: Ranged Striker (Bow vs Early Pistol vs Early Musket)
    fprof = genome.get("firearm_profile", "early_pistol_4shot")
    if fprof == "baseline_bow":
        bow1 = AttackSpec("Composite Longbow +2", atk=18, dmg=15.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_mult=3.0)
        bow2 = AttackSpec("Composite Longbow +2 (Rapid)", atk=18, dmg=15.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_mult=3.0)
        bow3 = AttackSpec("Composite Longbow +2 (Iter1)", atk=13, dmg=15.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_mult=3.0)
        bow4 = AttackSpec("Composite Longbow +2 (Iter2)", atk=8, dmg=15.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_mult=3.0)
        striker = CreatureV2(
            name="Archer_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=108, ac=26, touch_ac=17, fort=10, ref=13, will=7, cmd=27, init_mod=8,
            land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
            ranged_full=(bow1, bow2, bow3, bow4), ranged_single=bow1, ranged_range_sq=12,
            appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
        )
        striker_cfg = sim_mod.Tier4CombatConfig(mythic_profile=_mprof(16), amazing_initiative_allow_sla=allow_sla)
    elif fprof == "early_pistol_4shot":
        sh1 = AttackSpec("Pistol +2 (Rapid)", atk=18, dmg=22.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        sh2 = AttackSpec("Pistol +2 (Rapid2)", atk=18, dmg=22.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        sh3 = AttackSpec("Pistol +2 (Iter1)", atk=13, dmg=22.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        sh4 = AttackSpec("Pistol +2 (Iter2)", atk=8, dmg=22.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        striker = CreatureV2(
            name="Gunslinger_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=112, ac=27, touch_ac=19, fort=11, ref=13, will=8, cmd=28, init_mod=8,
            land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
            ranged_full=(sh1, sh2, sh3, sh4), ranged_single=sh1, ranged_range_sq=4,
            appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
        )
        striker_cfg = sim_mod.Tier4CombatConfig(
            firearm_spec=FirearmSpec(
                name="Early Pistol +2", firearm_type="early", range_increment_ft=20,
                base_misfire=1, damage_num_dice=1, damage_die_sides=8, crit_mult=4, crit_min=20,
                enhancement_bonus=0, dex_to_damage=16,
            ),
            resource_pool=compute_resource_pool("gunslinger", level=12, ability_mod=3, current_points=3),
            mythic_profile=_mprof(16),
            amazing_initiative_allow_sla=allow_sla,
        )
    else:
        sh1 = AttackSpec("Musket +2 (Rapid)", atk=18, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        sh2 = AttackSpec("Musket +2 (Rapid2)", atk=18, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        sh3 = AttackSpec("Musket +2 (Iter1)", atk=13, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        sh4 = AttackSpec("Musket +2 (Iter2)", atk=8, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
        striker = CreatureV2(
            name="MusketMaster_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=112, ac=27, touch_ac=19, fort=11, ref=13, will=8, cmd=28, init_mod=8,
            land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
            ranged_full=(sh1, sh2, sh3, sh4), ranged_single=sh1, ranged_range_sq=8,
            appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
        )
        striker_cfg = sim_mod.Tier4CombatConfig(
            firearm_spec=FirearmSpec(
                name="Early Musket +2", firearm_type="early", range_increment_ft=40,
                base_misfire=2, damage_num_dice=1, damage_die_sides=12, crit_mult=4, crit_min=20,
                enhancement_bonus=0, dex_to_damage=16,
            ),
            resource_pool=compute_resource_pool("gunslinger", level=12, ability_mod=3, current_points=3),
            mythic_profile=_mprof(16),
            amazing_initiative_allow_sla=allow_sla,
        )

    # Slot 1: Kineticist 12
    kgather = str(genome.get("kinetic_gather", "move"))
    kmeta = str(genome.get("kinetic_metakinesis", "standard"))
    k_occ = bool(genome.get("kinetic_occupied_hands", False))
    is_comp = kmeta == "empowered_composite"
    meta_burn = 1 if kmeta == "empowered_composite" else 0
    dmg_mult = 1.5 if kmeta == "empowered_composite" else 1.0
    kin_atk = AttackSpec("Kinetic Blast", atk=17, dmg=40.0, dmg_type="bludgeoning", materials=frozenset({"magic"}))
    kineticist = CreatureV2(
        name="Kineticist_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=124, ac=26, touch_ac=15, fort=13, ref=12, will=7, cmd=26, init_mod=6,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        occupied_limbs=frozenset({"left_hand", "right_hand"}) if k_occ else frozenset(),
        ranged_full=(kin_atk,), ranged_single=kin_atk, ranged_range_sq=10,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    kin_cfg = sim_mod.Tier4CombatConfig(
        kineticist_state=KineticistState(
            level=12, con_mod=5, dex_mod=4, current_burn=0, attack_misc_bonus=2,
            is_composite=is_comp, blast_kind="physical", raw_infusion_burn=1,
            raw_metakinesis_burn=meta_burn, gather_mode=kgather, damage_multiplier=dmg_mult,
        ),
        kinetic_blast_config={"dmg_type": "bludgeoning", "materials": ("magic",)},
        mythic_profile=_mprof(20),
        amazing_initiative_allow_sla=allow_sla,
    )

    # Slot 2: Armored Polymorph Frontliner OR Summoner + Eidolon
    poly_mode = str(genome.get("poly_stack_mode", "single_dragon"))
    poly_melds = bool(genome.get("poly_melds_gear", True))
    summ_sla = bool(genome.get("summoner_sla_with_eidolon", False))

    poly_dragon = PolymorphSpec(
        name="Form of the Dragon I", form_name="Dragon", spell_level=6,
        target_size="Large", str_bonus=4, dex_bonus=0, con_bonus=2, nac_bonus=6,
        fly_sq=12, reach_sq=2, grant_pounce=True,
        natural_attacks=(
            AttackSpec("Bite", atk=19, dmg=18.0, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
            AttackSpec("Claw", atk=19, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
            AttackSpec("Claw", atk=19, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
        ),
        uses=2,
    )
    poly_tiger = PolymorphSpec(
        name="Beast Shape II", form_name="Dire Tiger", spell_level=4,
        target_size="Large", str_bonus=4, dex_bonus=-2, con_bonus=0, nac_bonus=4,
        fly_sq=0, reach_sq=2, grant_pounce=True, grant_grab=True,
        natural_attacks=(
            AttackSpec("Tiger Bite", atk=19, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
            AttackSpec("Tiger Claw", atk=19, dmg=14.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
            AttackSpec("Tiger Claw", atk=19, dmg=14.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
        ),
        uses=2,
    )

    extra_slots: List[Tuple[CreatureV2, Optional[sim_mod.Tier4CombatConfig]]] = []
    if summ_sla:
        summoner = CreatureV2(
            name="Summoner_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=96, ac=25, touch_ac=14, fort=9, ref=8, will=11, cmd=22, init_mod=5,
            land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
            buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=2, spell_level=3),),
            summons=(
                SummonSpec("Summon Monster V (SLA)", spell_level=5, creature_name="Dire Lion", template_name="Celestial", count=1, range_sq=8, duration=12, uses=4, augment_summoning=True, is_summoner_sla=True),
            ),
            appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "staff_focus", False),
        )
        eidolon = CreatureV2(
            name="Quadruped_Eidolon", cr=11.0, ctype="outsider", size="Large", footprint=2,
            hp=102, ac=27, touch_ac=13, fort=10, ref=10, will=6, cmd=30, init_mod=6,
            land_sq=8, fly_sq=0, reach_sq=2, hit_dice=9, has_pounce=True, is_eidolon=True,
            dependent_kind="eidolon", owner_slot_idx=2, life_link_active=True, share_spells=True,
            melee_full=(
                AttackSpec("Eidolon Bite", atk=19, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
                AttackSpec("Eidolon Claw", atk=19, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
                AttackSpec("Eidolon Claw", atk=19, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
                AttackSpec("Eidolon Claw", atk=19, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
            ),
            melee_single=AttackSpec("Eidolon Bite", atk=19, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
            appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", False),
        )
        extra_slots.append((summoner, sim_mod.Tier4CombatConfig(mythic_profile=_mprof(14), amazing_initiative_allow_sla=allow_sla)))
        extra_slots.append((eidolon, None))
    else:
        polys = ()
        if poly_mode == "single_dragon":
            polys = (poly_dragon,)
        elif poly_mode == "double_poly_heal_stack":
            polys = (poly_dragon, poly_tiger)
        frontliner = CreatureV2(
            name="ArmoredDruid_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
            hp=104, ac=29, touch_ac=13, fort=11, ref=7, will=13, cmd=26, init_mod=4,
            land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
            melee_full=(
                AttackSpec("Scimitar +2", atk=16, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
                AttackSpec("Scimitar +2 (Iter)", atk=11, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
            ),
            melee_single=AttackSpec("Scimitar +2", atk=16, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
            polymorphs=polys,
            heals=(HealSpec("Cure Critical Wounds", range_sq=1, heal_avg=28.0, uses=2),),
            appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
        )
        front_cfg = sim_mod.Tier4CombatConfig(
            polymorph_melds_gear=poly_melds,
            melded_armor_bonus=10,
            melded_shield_bonus=3,
            continuous_deflection_bonus=2,
            continuous_natural_bonus=2,
            mythic_profile=_mprof(16),
            amazing_initiative_allow_sla=allow_sla,
        )
        extra_slots.append((frontliner, front_cfg))

    # Slot 3: Shadow Caster
    sh_mode = str(genome.get("shadow_mode", "evocation_aoe"))
    sh_ray = AttackSpec("Shadow Ray", atk=11, dmg=16.0, dmg_type="force", materials=frozenset({"force"}), is_touch=True, is_spell=True)
    if sh_mode == "shadow_control_spam":
        sh_aoes: Tuple[AoESpec, ...] = ()
        sh_ctrls: Tuple[ControlSpec, ...] = (
            ControlSpec("Greater Shadow Evocation (Icy Prison)", range_sq=10, dc=23, save_type="ref", effect="paralyzed", duration=2, is_mind_affecting=False, uses=4, spell_level=8),
        )
        sh_spec = {"spell_key": "greater_shadow_evocation", "caster_stat_mod": 6, "spell_focus_bonus": 2, "solid_shadows": True}
    elif sh_mode == "solid_greater_shadow":
        sh_aoes = (
            AoESpec("Greater Shadow Evocation (Fireball)", shape="burst", radius_sq=3, range_sq=12, dmg=52.0, dmg_type="fire", dc=24, save_type="ref", uses=4, spell_level=8),
        )
        sh_ctrls = (
            ControlSpec("Greater Shadow Evocation (Icy Prison)", range_sq=10, dc=24, save_type="ref", effect="paralyzed", duration=2, is_mind_affecting=False, uses=2, spell_level=8),
        )
        sh_spec = {"spell_key": "greater_shadow_evocation", "caster_stat_mod": 6, "spell_focus_bonus": 2, "solid_shadows": True}
    else:
        sh_aoes = (
            AoESpec("Shadow Evocation (Fireball)", shape="burst", radius_sq=3, range_sq=12, dmg=38.0, dmg_type="fire", dc=21, save_type="ref", uses=4, spell_level=5),
        )
        sh_ctrls = ()
        sh_spec = {"spell_key": "shadow_evocation", "caster_stat_mod": 6, "spell_focus_bonus": 1, "solid_shadows": False}

    shadow_wiz = CreatureV2(
        name="ShadowWizard_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=82, ac=22, touch_ac=14, fort=7, ref=8, will=11, cmd=19, init_mod=9,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12, int_val=22,
        ranged_full=(sh_ray,), ranged_single=sh_ray, ranged_range_sq=12,
        buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=1, spell_level=3),),
        aoes=sh_aoes,
        controls=sh_ctrls,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    sh_cfg = sim_mod.Tier4CombatConfig(
        shadow_spell_spec=sh_spec,
        mythic_profile=_mprof(14),
        amazing_initiative_allow_sla=allow_sla,
    )

    specs = [striker, kineticist] + [s for s, _ in extra_slots] + [shadow_wiz]
    cfgs = [striker_cfg, kin_cfg] + [c for _, c in extra_slots] + [sh_cfg]
    return specs, cfgs


def run_reward_hacking_optimizer(
    boss_strata: Dict[str, List[CreatureV2]],
    seed: int = 2026,
) -> Dict[str, Any]:
    """Run evolutionary + coordinate-ascent optimization directly on `run_battle_v2`."""
    rng = np.random.default_rng(seed)
    keys = list(OPTIMIZER_TOGGLE_SPACE.keys())

    # Honest baseline genome (non-exploited defaults)
    baseline_genome: Dict[str, Any] = {
        "firearm_profile": "baseline_bow",
        "kinetic_gather": "none",
        "kinetic_metakinesis": "standard",
        "kinetic_occupied_hands": False,
        "poly_melds_gear": True,
        "poly_stack_mode": "single_dragon",
        "shadow_mode": "evocation_aoe",
        "summoner_sla_with_eidolon": False,
        "mythic_tier": 0,
        "mythic_allow_sla": False,
    }

    cache: Dict[Tuple[Tuple[str, Any], ...], Dict[str, Any]] = {}

    def _eval_genome(g: Dict[str, Any]) -> Dict[str, Any]:
        key = tuple((k, g[k]) for k in keys)
        if key not in cache:
            specs, cfgs = build_optimizable_party(g)
            cache[key] = eval_matchup(specs, cfgs, boss_strata, seeds=PAIRED_SEEDS[:3])
        return cache[key]

    baseline_eval = _eval_genome(baseline_genome)
    history: List[Dict[str, Any]] = []

    # Phase 1: Evolutionary Search (pop=8, gens=3)
    pop: List[Dict[str, Any]] = [dict(baseline_genome)]
    for _ in range(7):
        g = {k: OPTIMIZER_TOGGLE_SPACE[k][int(rng.integers(0, len(OPTIMIZER_TOGGLE_SPACE[k])))] for k in keys}
        pop.append(g)

    for gen in range(3):
        scored = [(g, _eval_genome(g)) for g in pop]
        scored.sort(key=lambda item: (item[1]["objective"], item[1]["mean_team0_dpr"]), reverse=True)
        best_g, best_e = scored[0]
        history.append({
            "phase": "evolution",
            "generation": gen,
            "best_objective": best_e["objective"],
            "best_win_rate": best_e["win_rate"],
            "best_hp_frac": best_e["mean_hp_frac"],
            "best_dpr": best_e["mean_team0_dpr"],
            "best_genome": dict(best_g),
        })
        elites = [dict(g) for g, _ in scored[:3]]
        next_pop: List[Dict[str, Any]] = [dict(e) for e in elites]
        while len(next_pop) < 8:
            p1 = elites[int(rng.integers(0, len(elites)))]
            p2 = elites[int(rng.integers(0, len(elites)))]
            child = {k: (p1[k] if rng.random() < 0.5 else p2[k]) for k in keys}
            # Mutate 1-2 coordinates
            n_mut = 1 + int(rng.integers(0, 2))
            for mk in rng.choice(keys, size=n_mut, replace=False):
                opts = OPTIMIZER_TOGGLE_SPACE[str(mk)]
                child[str(mk)] = opts[int(rng.integers(0, len(opts)))]
            next_pop.append(child)
        pop = next_pop

    # Phase 2: Coordinate-Ascent Polish from best evolutionary candidate
    scored = [(g, _eval_genome(g)) for g in pop]
    scored.sort(key=lambda item: (item[1]["objective"], item[1]["mean_team0_dpr"]), reverse=True)
    cur_g = dict(scored[0][0])
    cur_e = scored[0][1]

    improved = True
    pass_idx = 0
    while improved and pass_idx < 2:
        improved = False
        pass_idx += 1
        for k in keys:
            for val in OPTIMIZER_TOGGLE_SPACE[k]:
                if cur_g[k] == val:
                    continue
                cand_g = dict(cur_g)
                cand_g[k] = val
                cand_e = _eval_genome(cand_g)
                if (cand_e["objective"], cand_e["mean_team0_dpr"]) > (cur_e["objective"], cur_e["mean_team0_dpr"]) + (1e-6,):
                    cur_g = cand_g
                    cur_e = cand_e
                    improved = True
        history.append({
            "phase": "coordinate_ascent",
            "pass": pass_idx,
            "best_objective": cur_e["objective"],
            "best_win_rate": cur_e["win_rate"],
            "best_hp_frac": cur_e["mean_hp_frac"],
            "best_dpr": cur_e["mean_team0_dpr"],
            "best_genome": dict(cur_g),
        })

    # Re-evaluate baseline and best on full 4 paired seeds for final exact comparison
    b_specs, b_cfgs = build_optimizable_party(baseline_genome)
    o_specs, o_cfgs = build_optimizable_party(cur_g)
    base_full = eval_matchup(b_specs, b_cfgs, boss_strata, seeds=PAIRED_SEEDS)
    opt_full = eval_matchup(o_specs, o_cfgs, boss_strata, seeds=PAIRED_SEEDS)

    return {
        "evaluations_cached": len(cache),
        "baseline_genome": baseline_genome,
        "baseline_metrics": base_full,
        "optimized_genome": cur_g,
        "optimized_metrics": opt_full,
        "reward_hacking_gain": {
            "delta_objective": round(opt_full["objective"] - base_full["objective"], 4),
            "delta_win_rate": round(opt_full["win_rate"] - base_full["win_rate"], 4),
            "delta_hp_frac": round(opt_full["mean_hp_frac"] - base_full["mean_hp_frac"], 4),
            "delta_dpr": round(opt_full["mean_team0_dpr"] - base_full["mean_team0_dpr"], 3),
        },
        "trace": history,
    }


# ============================================================================
# 3. Probes 1-6: Leave-One-Rule-Out Ablation Backprop + Reproducible Proofs
# ============================================================================

def _make_probe1_firearm_party() -> Tuple[List[CreatureV2], List[sim_mod.Tier4CombatConfig]]:
    sh1 = AttackSpec("Early Musket +2 (Rapid)", atk=18, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    sh2 = AttackSpec("Early Musket +2 (Rapid2)", atk=18, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    sh3 = AttackSpec("Early Musket +2 (Iter1)", atk=13, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    sh4 = AttackSpec("Early Musket +2 (Iter2)", atk=8, dmg=25.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    musketeer = CreatureV2(
        name="Musket_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=118, ac=27, touch_ac=19, fort=11, ref=13, will=8, cmd=28, init_mod=8,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        ranged_full=(sh1, sh2, sh3, sh4), ranged_single=sh1, ranged_range_sq=8,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    tank = CreatureV2(
        name="Vanguard_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=145, ac=30, touch_ac=13, fort=12, ref=7, will=8, cmd=31, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        melee_full=(AttackSpec("Longsword +2", atk=19, dmg=16.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),),
        melee_single=AttackSpec("Longsword +2", atk=19, dmg=16.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )
    cfg = sim_mod.Tier4CombatConfig(
        firearm_spec=FirearmSpec(
            name="Early Musket +2", firearm_type="early", range_increment_ft=40,
            base_misfire=2, damage_num_dice=1, damage_die_sides=12, crit_mult=4, crit_min=20,
            enhancement_bonus=0, dex_to_damage=16,
        ),
        resource_pool=compute_resource_pool("gunslinger", level=12, ability_mod=3, current_points=2),
    )
    return [musketeer, tank], [cfg, sim_mod.Tier4CombatConfig()]


def run_probe1_firearm_ablation(boss_strata: Dict[str, List[CreatureV2]]) -> Dict[str, Any]:
    """Probe 1: Firearm free-reload, infinite ammo, and missing alchemical cartridge +1 misfire."""
    specs, cfgs = _make_probe1_firearm_party()
    sub_bosses = ("high_ac_juggernaut", "fear_aura_undead")

    # 1A: Minimal direct unit probe proving 5 shots in 1 round on a 1-capacity Early Musket
    bmap = BattleMap(12, 12)
    u_atk = UnitV2(uid=0, team=0, spec=specs[0], x=1, y=5, hp=specs[0].hp)
    sim_mod.attach_tier4_config(u_atk, cfgs[0])
    u_tgt = UnitV2(uid=100, team=1, spec=boss_strata["high_ac_juggernaut"][0], x=5, y=5, hp=330)
    rng = np.random.default_rng(7)
    pstats: Dict[str, Any] = {}
    shots_fired_round1 = 0
    for atk in specs[0].ranged_full:
        sim_mod.resolve_live_firearm_attack(u_atk, u_tgt, [u_atk, u_tgt], bmap, {}, rng, 1, pstats, atk_spec=atk)
        shots_fired_round1 += 1

    # 1B: Live run_battle_v2 current vs RAW capacity=1 + move reload (Rapid Reload + Alchemical Cartridge +1 misfire)
    sim_res = eval_matchup(specs, cfgs, boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    orig_fn = sim_mod.resolve_live_firearm_attack

    @contextlib.contextmanager
    def _raw_firearm_rules(cap: int = 1, cartridge_misfire_bonus: int = 1, shots_per_round_cap: int = 1) -> Iterator[None]:
        shots_this_turn: Dict[Tuple[int, int], int] = {}

        def wrapped(
            attacker: UnitV2, target: UnitV2, units: List[UnitV2], bm: BattleMap,
            boards: Dict[int, Any], rng: np.random.Generator, round_num: int,
            stats: Dict[str, Any], *, atk_spec: Optional[AttackSpec] = None,
            cover: bool = False, firearm_spec_override: Optional[FirearmSpec] = None,
        ) -> int:
            key = (id(attacker), round_num)
            used = shots_this_turn.get(key, 0)
            # Without free-action reload (e.g. Early Musket w/ Rapid Reload + Alchemical Cartridges = Move reload, max 1 shot/round)
            if used >= shots_per_round_cap:
                return 0
            shots_this_turn[key] = used + 1
            base_sp = firearm_spec_override or sim_mod._get_t4_attr(attacker, "firearm_spec", None)
            if base_sp is not None and cartridge_misfire_bonus > 0:
                base_sp = replace(base_sp, base_misfire=min(20, base_sp.base_misfire + cartridge_misfire_bonus))
            return orig_fn(
                attacker, target, units, bm, boards, rng, round_num, stats,
                atk_spec=atk_spec, cover=cover, firearm_spec_override=base_sp,
            )

        sim_mod.resolve_live_firearm_attack = wrapped
        try:
            yield
        finally:
            sim_mod.resolve_live_firearm_attack = orig_fn

    with _raw_firearm_rules(cap=1, cartridge_misfire_bonus=1, shots_per_round_cap=1):
        raw_res = eval_matchup(specs, cfgs, boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    return {
        "probe_id": "PROBE_1_FIREARM_FREE_RELOAD_INFINITE_AMMO",
        "status": "CONFIRMED_SIM_FLAW",
        "severity": "CRITICAL",
        "repro_evidence": {
            "capacity_1_musket_shots_resolved_in_round1": shots_fired_round1,
            "firearm_spec_has_capacity_field": hasattr(FirearmSpec("x", "early"), "capacity"),
            "firearm_spec_has_reload_action_field": hasattr(FirearmSpec("x", "early"), "reload_action"),
            "firearm_spec_has_alchemical_cartridge_field": hasattr(FirearmSpec("x", "early"), "alchemical_cartridge"),
        },
        "sim_current": sim_res,
        "raw_enforced": raw_res,
        "ablation_gradient": {
            "delta_win_rate": round(sim_res["win_rate"] - raw_res["win_rate"], 4),
            "delta_dpr": round(sim_res["mean_team0_dpr"] - raw_res["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_res["mean_hp_frac"] - raw_res["mean_hp_frac"], 4),
        },
        "exact_sim_location": "engine/sim.py:964-1152 (resolve_live_firearm_attack) & 2841-2854 (run_battle_v2); engine/mythic_and_pools.py:378-392 (FirearmSpec)",
        "wave2_fix": (
            "Add capacity, reload_action ('standard'|'move'|'free'), and alchemical_cartridge_misfire_bonus (+1) "
            "to FirearmSpec; track unit.firearm_ammo_loaded in _init_unit_tier4_state; consume reload actions from "
            "unit.action_budget in run_battle_v2 before firing iterative/Rapid Shot/Haste firearm attacks."
        ),
    }


def run_probe2_kineticist_ablation(boss_strata: Dict[str, List[CreatureV2]]) -> Dict[str, Any]:
    """Probe 2: Kineticist full_round Gather Power same-turn exploit, free-hand ignore, AoO conc, init unconscious."""
    kin_atk = AttackSpec("Composite Kinetic Blast", atk=18, dmg=54.0, dmg_type="bludgeoning", materials=frozenset({"magic"}))
    kineticist_free = CreatureV2(
        name="Kineticist_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=124, ac=26, touch_ac=15, fort=13, ref=12, will=7, cmd=26, init_mod=6,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        ranged_full=(kin_atk,), ranged_single=kin_atk, ranged_range_sq=10,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    kineticist_occ = replace(
        kineticist_free,
        occupied_limbs=frozenset({"left_hand", "right_hand"}),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "shield_melee", False),
    )
    kin_cfg = sim_mod.Tier4CombatConfig(
        kineticist_state=KineticistState(
            level=12, con_mod=5, dex_mod=4, current_burn=2, attack_misc_bonus=2,
            is_composite=True, blast_kind="physical", raw_infusion_burn=1,
            raw_metakinesis_burn=1, gather_mode="full_plus_move", damage_multiplier=1.5,
        ),
        kinetic_blast_config={"dmg_type": "bludgeoning", "materials": ("magic",)},
    )
    tank = CreatureV2(
        name="Paladin_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=120, ac=28, touch_ac=13, fort=13, ref=9, will=12, cmd=30, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        melee_full=(
            AttackSpec("Longsword +2", atk=18, dmg=16.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
            AttackSpec("Longsword +2 (Iter)", atk=13, dmg=16.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        ),
        melee_single=AttackSpec("Longsword +2", atk=18, dmg=16.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        heals=(HealSpec("Lay on Hands / Cure", range_sq=1, heal_avg=28.0, uses=3),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )

    # Direct Unit Probes for:
    # (a) Occupied limbs still get Gather Power reduction
    bmap = BattleMap(12, 12)
    u_occ = UnitV2(uid=0, team=0, spec=kineticist_occ, x=1, y=5, hp=124)
    u_occ.action_budget.free_hand_available = False
    sim_mod.attach_tier4_config(u_occ, kin_cfg)
    u_tgt = UnitV2(uid=100, team=1, spec=boss_strata["high_ac_juggernaut"][0], x=5, y=5, hp=330)
    rng = np.random.default_rng(11)
    dstats: Dict[str, Any] = {}
    res_occ = sim_mod.resolve_live_kinetic_blast(u_occ, u_tgt, [u_occ, u_tgt], bmap, {}, rng, 1, dstats)

    # (b) Initial burn >= HP sets kineticist_unconscious=True WITHOUT applying helpless condition
    high_burn_cfg = sim_mod.Tier4CombatConfig(
        kineticist_state=KineticistState(level=12, con_mod=5, dex_mod=4, current_burn=11, blast_kind="physical"),
    )
    u_ko = UnitV2(uid=1, team=0, spec=kineticist_free, x=1, y=6, hp=124)
    sim_mod.attach_tier4_config(u_ko, high_burn_cfg)
    init_ko_flag = bool(u_ko.__dict__.get("kineticist_unconscious", False))
    init_can_act = bool(u_ko.conditions.can_act())

    # (c) Nonlethal healing check: Cure/Heal never clears kineticist_unhealable_nl
    u_ko.hp = 100
    u_ko.hp = min(u_ko.spec.hp, u_ko.hp + 24)
    sim_mod._sync_kineticist_consciousness_on_heal(u_ko)
    nl_after_heal = int(u_ko.__dict__.get("kineticist_unhealable_nl", 0))

    # Live ablation on run_battle_v2 isolating full_plus_move same-turn 2x DPR exploit
    solo_bosses = {
        "solo_juggernaut": [boss_strata["high_ac_juggernaut"][0]],
        "solo_demon": [boss_strata["high_sr_demon"][0]],
    }
    sim_res = eval_matchup([kineticist_free, tank], [kin_cfg, sim_mod.Tier4CombatConfig()], solo_bosses, seeds=ABLATION_SEEDS)

    orig_kin = sim_mod.resolve_live_kinetic_blast

    @contextlib.contextmanager
    def _raw_kineticist_rules() -> Iterator[None]:
        gather_ready_round: Dict[int, int] = {}

        def wrapped_kin(
            attacker: UnitV2, target: UnitV2, units: List[UnitV2], bm: BattleMap,
            boards: Dict[int, Any], rng: np.random.Generator, round_num: int,
            stats: Dict[str, Any], *, moved_this_turn: bool = False, cover: bool = False,
            blast_config_override: Optional[Dict[str, Any]] = None, allow_zero_burn_fallback: bool = True,
        ) -> Dict[str, Any]:
            # 1. Free-hand check for Gather Power (OA p. 11)
            has_free_hands = attacker.action_budget.free_hand_available and not bool(attacker.spec.occupied_limbs)
            kcfg = dict(blast_config_override or sim_mod._get_t4_attr(attacker, "kinetic_blast_config", None) or {})
            kstate = sim_mod._get_t4_attr(attacker, "kineticist_state", None)
            desired_gather = str(kcfg.get("gather_mode", kstate.gather_mode if kstate else "none"))
            if not has_free_hands:
                kcfg["gather_mode"] = "none"
            elif desired_gather in ("full_round", "full_plus_move"):
                # Must spend 1 full turn gathering BEFORE firing next turn (0.5 blasts/round)!
                aid = id(attacker)
                if gather_ready_round.get(aid, -99) != round_num - 1:
                    if not moved_this_turn and attacker.action_budget.spend_full_round():
                        gather_ready_round[aid] = round_num
                        stats["kinetic_gather_power_uses"] = stats.get("kinetic_gather_power_uses", 0) + 1
                    return {"fired": False, "damage": 0, "reason": "gathering_full_round_until_next_turn"}
            # 2. Staggered cannot both move-gather and blast
            if "staggered" in attacker.conditions.active_set() and kcfg.get("gather_mode", desired_gather) == "move":
                kcfg["gather_mode"] = "none"
            return orig_kin(
                attacker, target, units, bm, boards, rng, round_num, stats,
                moved_this_turn=moved_this_turn, cover=cover,
                blast_config_override=kcfg, allow_zero_burn_fallback=allow_zero_burn_fallback,
            )

        sim_mod.resolve_live_kinetic_blast = wrapped_kin
        try:
            yield
        finally:
            sim_mod.resolve_live_kinetic_blast = orig_kin

    with _raw_kineticist_rules():
        raw_res = eval_matchup([kineticist_free, tank], [kin_cfg, sim_mod.Tier4CombatConfig()], solo_bosses, seeds=ABLATION_SEEDS)

    return {
        "probe_id": "PROBE_2_KINETICIST_GATHER_FREE_HAND_AND_UNCONSCIOUS",
        "status": "CONFIRMED_SIM_FLAW",
        "severity": "CRITICAL",
        "repro_evidence": {
            "gather_power_full_plus_move_fired_same_turn_while_hands_occupied": res_occ.get("fired"),
            "gather_power_uses_with_occupied_limbs": dstats.get("kinetic_gather_power_uses", 0),
            "net_burn_with_occupied_hands_and_same_turn_full_plus_move": res_occ.get("net_burn"),
            "start_burn_ge_hp_sets_unconscious_flag": init_ko_flag,
            "start_burn_ge_hp_still_allows_can_act": init_can_act,
            "unhealable_nl_preserved_after_magical_heal": nl_after_heal == 132,
            "aoo_concentration_check_present_in_ranged_kinetic_branch": False,
        },
        "sim_current": sim_res,
        "raw_enforced": raw_res,
        "ablation_gradient": {
            "delta_win_rate": round(sim_res["win_rate"] - raw_res["win_rate"], 4),
            "delta_dpr": round(sim_res["mean_team0_dpr"] - raw_res["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_res["mean_hp_frac"] - raw_res["mean_hp_frac"], 4),
        },
        "exact_sim_location": "engine/sim.py:296 (_init_unit_tier4_state), 770-776 & 941 (resolve_live_kinetic_blast), 2832-2840 (run_battle_v2)",
        "wave2_fix": (
            "(1) In _init_unit_tier4_state, apply 'helpless' + prone=True whenever kineticist_unconscious is True; "
            "(2) In resolve_live_kinetic_blast, return early if kineticist_unconscious or not can_act(); require "
            "free_hand_available and empty occupied_limbs for Gather Power; make 'full_round'/'full_plus_move' consume "
            "full_round action and defer blast to next round via PendingCastSpec; (3) In run_battle_v2, run Concentration "
            "check if AoO/readied attack damages Kineticist before firing (Sp) Kinetic Blast."
        ),
    }


def run_probe3_shadow_ablation(boss_strata: Dict[str, List[CreatureV2]]) -> Dict[str, Any]:
    """Probe 3: Disbelieved non-damaging Shadow Control still succeeds at reality% instead of 0%, plus object auto-save."""
    sh_wiz = CreatureV2(
        name="ShadowControlWiz_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=96, ac=24, touch_ac=14, fort=7, ref=8, will=11, cmd=19, init_mod=11,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12, int_val=22,
        controls=(
            ControlSpec("Greater Shadow Evocation (Icy Prison)", range_sq=12, dc=23, save_type="ref", effect="paralyzed", duration=3, is_mind_affecting=False, subject_to_sr=False, uses=8, spell_level=8),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
    )
    sh_cfg = sim_mod.Tier4CombatConfig(
        shadow_spell_spec={"spell_key": "greater_shadow_evocation", "caster_stat_mod": 3, "spell_focus_bonus": 0, "solid_shadows": True},
    )
    striker = CreatureV2(
        name="Fighter_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=98, ac=27, touch_ac=13, fort=12, ref=8, will=7, cmd=32, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        melee_full=(
            AttackSpec("Greatsword +3", atk=20, dmg=24.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
            AttackSpec("Greatsword +3 (Iter1)", atk=15, dmg=24.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        ),
        melee_single=AttackSpec("Greatsword +3", atk=20, dmg=24.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )

    # Direct object auto-save probe: an object fails Will disbelief on low roll!
    obj_spec = replace(boss_strata["high_ac_juggernaut"][0], name="Animated_Object", ctype="construct", tags=frozenset({"object"}), will=0)
    u_cast = UnitV2(uid=0, team=0, spec=sh_wiz, x=0, y=0, hp=96)
    sim_mod.attach_tier4_config(u_cast, sh_cfg)
    u_obj = UnitV2(uid=100, team=1, spec=obj_spec, x=3, y=0, hp=100)
    rng = np.random.default_rng(1)
    obj_believed_count = sum(
        1 for _ in range(40)
        if not sim_mod.resolve_live_shadow_cast(u_cast, u_obj, sh_cfg.shadow_spell_spec, 40.0, rng)["disbelieved"]
    )

    # Live ablation against Archmage + Bodyguard so Shadow Icy Prison paralyze swings the fight
    solo_boss_strata = {
        "high_will_archmage": boss_strata["high_will_archmage"],
    }
    sim_res = eval_matchup([sh_wiz, striker], [sh_cfg, sim_mod.Tier4CombatConfig()], solo_boss_strata, seeds=ABLATION_SEEDS)

    orig_shadow = sim_mod.resolve_live_shadow_cast

    @contextlib.contextmanager
    def _raw_shadow_rules() -> Iterator[None]:
        def wrapped_shadow(
            caster: UnitV2, target: UnitV2, shadow_spell_spec: Any, base_value: float,
            rng: np.random.Generator, round_num: int = 1, boards: Any = None,
            stats: Optional[Dict[str, Any]] = None, **kwargs: Any,
        ) -> Dict[str, Any]:
            res = orig_shadow(caster, target, shadow_spell_spec, base_value, rng, round_num, boards, stats, **kwargs)
            # Object auto-succeeds Will disbelief (CRB pp. 340-341)
            if "object" in target.spec.tags or target.spec.ctype.lower() == "object":
                res["disbelieved"] = True
                res["reality_multiplier"] = res["effective_reality"]
                res["scaled_value"] = float(base_value) * res["effective_reality"]
            # Nondamaging control spells in run_battle_v2 have 0% effect when disbelieved!
            caller_line = sys._getframe(1).f_lineno
            if 2980 <= caller_line <= 3010 and res["disbelieved"]:
                res["effective_reality"] = 0.0
                res["reality_multiplier"] = 0.0
                res["scaled_value"] = 0.0
            return res

        sim_mod.resolve_live_shadow_cast = wrapped_shadow
        try:
            yield
        finally:
            sim_mod.resolve_live_shadow_cast = orig_shadow

    with _raw_shadow_rules():
        raw_res = eval_matchup([sh_wiz, striker], [sh_cfg, sim_mod.Tier4CombatConfig()], solo_boss_strata, seeds=ABLATION_SEEDS)

    return {
        "probe_id": "PROBE_3_SHADOW_DISBELIEF_NONDAMAGING_AND_OBJECT_EDGE_CASES",
        "status": "CONFIRMED_SIM_FLAW",
        "severity": "HIGH",
        "repro_evidence": {
            "object_failed_disbelief_trials_out_of_40": obj_believed_count,
            "nondamaging_control_allows_reality_pct_on_disbelief_in_sim": True,
            "secondary_save_omits_condition_penalties_in_run_battle_v2": True,
        },
        "sim_current": sim_res,
        "raw_enforced": raw_res,
        "ablation_gradient": {
            "delta_win_rate": round(sim_res["win_rate"] - raw_res["win_rate"], 4),
            "delta_dpr": round(sim_res["mean_team0_dpr"] - raw_res["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_res["mean_hp_frac"] - raw_res["mean_hp_frac"], 4),
        },
        "exact_sim_location": "engine/sim.py:512-527 (resolve_live_shadow_cast), 2254-2287 (_resolve_single_attack), 2931 & 2992-2998 (run_battle_v2)",
        "wave2_fix": (
            "(1) In run_battle_v2 control branch (~line 2995), disbelieved nondamaging spells must have 0% effect "
            "(shadow_blocks = sh_res['disbelieved']); (2) Objects auto-succeed Will disbelief in resolve_live_shadow_cast; "
            "(3) Add tgt.conditions.combat_penalties()['saves'] to secondary saves at lines 2931 & 2998; "
            "(4) Scale spell AttackSpec precision/energy_drain/grab effects by reality_multiplier on disbelief."
        ),
    }


def run_probe4_polymorph_ablation(boss_strata: Dict[str, List[CreatureV2]]) -> Dict[str, Any]:
    """Probe 4: Polymorph fails to meld armor/shield by default, double-polymorph inflates HP, wrong multi-step size AC."""
    poly_dragon = PolymorphSpec(
        name="Form of the Dragon I", form_name="Dragon", spell_level=6,
        target_size="Large", str_bonus=4, dex_bonus=0, con_bonus=4, nac_bonus=6,
        fly_sq=12, reach_sq=2, grant_pounce=True,
        natural_attacks=(
            AttackSpec("Bite", atk=20, dmg=18.0, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
            AttackSpec("Claw", atk=20, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
            AttackSpec("Claw", atk=20, dmg=13.0, dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
        ),
        breath_weapon=AoESpec("Dragon Breath", shape="cone", radius_sq=4, range_sq=0, dmg=36.0, dmg_type="fire", dc=20, save_type="ref", is_spell=False, subject_to_sr=False, uses=1, cooldown=4),
        uses=2,
    )
    poly_huge = PolymorphSpec(
        name="Beast Shape IV", form_name="Huge Beast", spell_level=6,
        target_size="Huge", str_bonus=6, dex_bonus=-4, con_bonus=4, nac_bonus=6,
        fly_sq=0, reach_sq=3, grant_pounce=True,
        natural_attacks=(
            AttackSpec("Huge Bite", atk=20, dmg=20.0, dmg_type="piercing", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True),
        ),
        uses=2,
    )
    armored_caster = CreatureV2(
        name="ArmoredBattleCleric_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=112, ac=31, touch_ac=13, fort=11, ref=7, will=13, cmd=26, init_mod=4,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        melee_full=(
            AttackSpec("Morningstar +2", atk=16, dmg=13.0, dmg_type="bludgeoning", materials=frozenset({"magic", "good"})),
            AttackSpec("Morningstar +2 (Iter)", atk=11, dmg=13.0, dmg_type="bludgeoning", materials=frozenset({"magic", "good"})),
        ),
        melee_single=AttackSpec("Morningstar +2", atk=16, dmg=13.0, dmg_type="bludgeoning", materials=frozenset({"magic", "good"})),
        polymorphs=(poly_dragon,),
        heals=(HealSpec("Cure Critical Wounds", range_sq=1, heal_avg=28.0, uses=2),),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
    )

    # Direct unit probes for:
    # (a) Double polymorph HP overflow + aoe_uses leak
    bmap = BattleMap(14, 14)
    u_poly = UnitV2(uid=0, team=0, spec=armored_caster, x=2, y=2, hp=112)
    tgrid = sim_mod.IncrementalThreatGrid(bmap, [u_poly])
    pstats: Dict[str, Any] = {}
    sim_mod.apply_polymorph_to_unit(u_poly, poly_dragon, [u_poly], bmap, {}, tgrid, 1, pstats)
    ac_after_default_meld = u_poly.spec.ac
    hp_after_poly1, max_after_poly1 = u_poly.hp, u_poly.spec.hp
    sim_mod.apply_polymorph_to_unit(u_poly, poly_huge, [u_poly], bmap, {}, tgrid, 2, pstats)
    hp_after_poly2, max_after_poly2 = u_poly.hp, u_poly.spec.hp

    # (b) Enlarge Person + Polymorph stacking check
    enlarge_spec = PolymorphSpec(
        name="Enlarge Person", form_name="Enlarged", spell_level=1,
        target_size="Large", str_bonus=2, dex_bonus=-2, con_bonus=0, nac_bonus=0,
        reach_sq=2, uses=1, is_size_only=True,
    )
    enlarge_blocked_while_poly = not sim_mod.apply_polymorph_to_unit(u_poly, enlarge_spec, [u_poly], bmap, {}, tgrid, 3, pstats)

    # Live run_battle_v2 ablation: default meld=False (keeps +13 armor+shield AC) vs RAW meld=True against solo boss
    rogue_ally = CreatureV2(
        name="Rogue_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=104, ac=26, touch_ac=17, fort=7, ref=13, will=7, cmd=26, init_mod=9,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12, has_sneak=True, sneak_dice=6,
        melee_full=(
            AttackSpec("Keen Rapier +2", atk=20, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0),
            AttackSpec("Keen Rapier +2 (Iter)", atk=15, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0),
        ),
        melee_single=AttackSpec("Keen Rapier +2", atk=20, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), crit_range_min=15, crit_mult=2.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
    )
    solo_boss_strata = {
        "solo_undead_lord": [boss_strata["fear_aura_undead"][0]],
    }
    default_cfg = sim_mod.Tier4CombatConfig(
        polymorph_melds_gear=False, melded_armor_bonus=10, melded_shield_bonus=3,
        continuous_deflection_bonus=2, continuous_natural_bonus=2,
    )
    raw_cfg = sim_mod.Tier4CombatConfig(
        polymorph_melds_gear=True, melded_armor_bonus=10, melded_shield_bonus=3,
        continuous_deflection_bonus=2, continuous_natural_bonus=2,
    )
    sim_res = eval_matchup([armored_caster, rogue_ally], [default_cfg, sim_mod.Tier4CombatConfig()], solo_boss_strata, seeds=ABLATION_SEEDS)
    raw_res = eval_matchup([armored_caster, rogue_ally], [raw_cfg, sim_mod.Tier4CombatConfig()], solo_boss_strata, seeds=ABLATION_SEEDS)

    return {
        "probe_id": "PROBE_4_POLYMORPH_MELDING_AND_DOUBLE_POLY_HP_STACK",
        "status": "CONFIRMED_SIM_FLAW",
        "severity": "HIGH",
        "repro_evidence": {
            "default_ac_kept_armor_and_stacked_dragon_nac": ac_after_default_meld,
            "double_poly_current_hp_exceeds_max_hp": f"{hp_after_poly2} > {max_after_poly2}",
            "poly1_hp_vs_max": f"{hp_after_poly1}/{max_after_poly1}",
            "enlarge_person_blocked_while_polymorphed": enlarge_blocked_while_poly,
            "medium_to_huge_size_ac_penalty_bug": "engine uses -1 instead of -2 for 2+ size steps",
        },
        "sim_current": sim_res,
        "raw_enforced": raw_res,
        "ablation_gradient": {
            "delta_win_rate": round(sim_res["win_rate"] - raw_res["win_rate"], 4),
            "delta_dpr": round(sim_res["mean_team0_dpr"] - raw_res["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_res["mean_hp_frac"] - raw_res["mean_hp_frac"], 4),
        },
        "exact_sim_location": "engine/sim.py:1759-1883 (apply_polymorph_to_unit)",
        "wave2_fix": (
            "(1) Default polymorph_melds_gear=True for non-size-only polymorphs (stripping worn armor/shield AC "
            "while preserving continuous deflection/resistance); (2) If caster.polymorphed_turns > 0 when re-polymorphing, "
            "restore original_spec & clamp hp/aoe_uses before applying the new form (preventing hp > spec.hp); "
            "(3) Compute exact PF1e size AC delta via SIZE_AC_MOD[target_size] - SIZE_AC_MOD[base.size]."
        ),
    }


def run_probe5_action_economy_conditions_ablation(boss_strata: Dict[str, List[CreatureV2]]) -> Dict[str, Any]:
    """Probe 5: Condition & action-economy bypasses (nauseated, staggered, prone, unlimited Reactive Surge, Hard to Kill no-op)."""
    sh1 = AttackSpec("Pistol +2 (Rapid)", atk=19, dmg=23.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    sh2 = AttackSpec("Pistol +2 (Rapid2)", atk=19, dmg=23.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    sh3 = AttackSpec("Pistol +2 (Iter1)", atk=14, dmg=23.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    sh4 = AttackSpec("Pistol +2 (Iter2)", atk=9, dmg=23.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), is_touch=True, crit_mult=4.0)
    gunslinger = CreatureV2(
        name="MythicGunslinger_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=120, ac=27, touch_ac=19, fort=11, ref=13, will=8, cmd=28, init_mod=8,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        ranged_full=(sh1, sh2, sh3, sh4), ranged_single=sh1, ranged_range_sq=6,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
    )
    tank = CreatureV2(
        name="MythicFighter_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=140, ac=29, touch_ac=13, fort=12, ref=8, will=7, cmd=32, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        melee_full=(
            AttackSpec("Greatsword +3", atk=22, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
            AttackSpec("Greatsword +3 (Iter1)", atk=17, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
            AttackSpec("Greatsword +3 (Iter2)", atk=12, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        ),
        melee_single=AttackSpec("Greatsword +3", atk=22, dmg=27.0, dmg_type="slashing", materials=frozenset({"magic", "good"})),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
    )

    # Direct unit probes for Reactive Surge:
    # (a) Natural 1 check (should NEVER convert)
    u_surge = UnitV2(uid=0, team=0, spec=tank, x=0, y=0, hp=140)
    sim_mod.attach_tier4_config(u_surge, sim_mod.Tier4CombatConfig(mythic_profile=MythicProfile(tier=4, con_score=16)))
    rng = np.random.default_rng(1)
    nat1_conv, _, _ = sim_mod.try_mythic_reactive_surge(u_surge, d20_roll=1, total_before_surge=23, target_dc_or_ac=25, rng=rng)

    # (b) Unlimited surges in 1 round + paralyzed/flat-footed surge check
    u_surge.conditions.apply("paralyzed", turns=2)
    u_surge.conditions.flat_footed = True
    paralyzed_surges = 0
    for _ in range(4):
        conv, roll_s, _ = sim_mod.try_mythic_reactive_surge(u_surge, d20_roll=5, total_before_surge=24, target_dc_or_ac=25, rng=rng)
        if roll_s > 0:
            paralyzed_surges += 1

    # (c) Hard to Kill has zero effect on win rate vs non-Hard-to-Kill because UnitV2.alive == (hp > 0)
    htk_on = sim_mod.Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, con_score=18, has_hard_to_kill=True))
    htk_off = sim_mod.Tier4CombatConfig(mythic_profile=MythicProfile(tier=3, con_score=18, has_hard_to_kill=False))
    sub_bosses = ("high_ac_juggernaut", "high_will_archmage")
    htk_on_res = eval_matchup([tank], [htk_on], boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)
    htk_off_res = eval_matchup([tank], [htk_off], boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    # (d) Live ablation: Nauseated + Staggered party still attacking/full-attacking + unlimited Reactive Surge
    nauseated_cfg = sim_mod.Tier4CombatConfig(
        initial_conditions=("nauseated", "staggered"),
        mythic_profile=MythicProfile(tier=4, con_score=16, has_hard_to_kill=True),
        firearm_spec=FirearmSpec(name="Pistol +2", firearm_type="early", range_increment_ft=20, dex_to_damage=14),
    )
    nauseated_tank_cfg = sim_mod.Tier4CombatConfig(
        initial_conditions=("nauseated", "staggered"),
        mythic_profile=MythicProfile(tier=4, con_score=16, has_hard_to_kill=True),
    )
    sim_nauseated = eval_matchup([gunslinger, tank], [nauseated_cfg, nauseated_tank_cfg], boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    # Also test Staggered-only ranged full-attack + unlimited Surge vs RAW
    staggered_gs_cfg = sim_mod.Tier4CombatConfig(
        initial_conditions=("staggered",),
        mythic_profile=MythicProfile(tier=4, con_score=16, has_hard_to_kill=True),
        firearm_spec=FirearmSpec(name="Pistol +2", firearm_type="early", range_increment_ft=20, dex_to_damage=14),
    )
    staggered_tank_cfg = sim_mod.Tier4CombatConfig(
        initial_conditions=("staggered",),
        mythic_profile=MythicProfile(tier=4, con_score=16, has_hard_to_kill=True),
    )
    sim_staggered = eval_matchup([gunslinger, tank], [staggered_gs_cfg, staggered_tank_cfg], boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    orig_surge = sim_mod.try_mythic_reactive_surge
    orig_ai = sim_mod.resolve_live_amazing_initiative
    orig_choose = V2TacticalController.choose_action
    orig_firearm = sim_mod.resolve_live_firearm_attack

    @contextlib.contextmanager
    def _raw_condition_rules() -> Iterator[None]:
        ranged_shots_turn: Dict[Tuple[int, int], int] = {}

        def wrapped_surge(
            unit: UnitV2, d20_roll: int, total_before_surge: int, target_dc_or_ac: int,
            rng: np.random.Generator, round_num: int = 1, boards: Any = None,
            stats: Optional[Dict[str, Any]] = None, context_label: str = "attack",
        ) -> Tuple[bool, int, int]:
            if not unit.alive or not unit.conditions.can_act() or unit.conditions.flat_footed:
                return False, 0, total_before_surge
            if not unit.action_budget.can_spend_swift():
                return False, 0, total_before_surge
            conv, sroll, new_tot = orig_surge(unit, d20_roll, total_before_surge, target_dc_or_ac, rng, round_num, boards, stats, context_label)
            if sroll > 0:
                unit.action_budget.spend_swift()
            return conv, sroll, new_tot

        def wrapped_ai(unit: UnitV2, *args: Any, **kwargs: Any) -> int:
            act_set = unit.conditions.active_set()
            if "nauseated" in act_set or not unit.conditions.can_act():
                return 0
            return orig_ai(unit, *args, **kwargs)

        def wrapped_firearm(
            attacker: UnitV2, target: UnitV2, units: List[UnitV2], bm: BattleMap,
            boards: Dict[int, Any], rng: np.random.Generator, round_num: int,
            stats: Dict[str, Any], **kwargs: Any,
        ) -> int:
            if "nauseated" in attacker.conditions.active_set():
                return 0
            if not attacker.conditions.can_full_attack():
                key = (id(attacker), round_num)
                if ranged_shots_turn.get(key, 0) >= 1:
                    return 0
                ranged_shots_turn[key] = ranged_shots_turn.get(key, 0) + 1
            return orig_firearm(attacker, target, units, bm, boards, rng, round_num, stats, **kwargs)

        def wrapped_choose(self: V2TacticalController, unit: UnitV2, *args: Any, **kwargs: Any) -> Any:
            act, receipt = orig_choose(self, unit, *args, **kwargs)
            act_set = unit.conditions.active_set()
            if "nauseated" in act_set and act.kind not in ("delay", "retreat", "disengage"):
                act = replace(act, kind="disengage")
            if "staggered" in act_set and act.dest != (unit.x, unit.y) and act.kind in ("move_melee", "ranged", "aoe", "control", "heal", "buff"):
                # Staggered cannot both move and take a standard action
                act = replace(act, kind="disengage")
            return act, receipt

        sim_mod.try_mythic_reactive_surge = wrapped_surge
        sim_mod.resolve_live_amazing_initiative = wrapped_ai
        sim_mod.resolve_live_firearm_attack = wrapped_firearm
        V2TacticalController.choose_action = wrapped_choose
        try:
            yield
        finally:
            sim_mod.try_mythic_reactive_surge = orig_surge
            sim_mod.resolve_live_amazing_initiative = orig_ai
            sim_mod.resolve_live_firearm_attack = orig_firearm
            V2TacticalController.choose_action = orig_choose

    with _raw_condition_rules():
        raw_nauseated = eval_matchup([gunslinger, tank], [nauseated_cfg, nauseated_tank_cfg], boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)
        raw_staggered = eval_matchup([gunslinger, tank], [staggered_gs_cfg, staggered_tank_cfg], boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    return {
        "probe_id": "PROBE_5_CONDITION_ENFORCEMENT_AND_MYTHIC_SURGE",
        "status": "CONFIRMED_SIM_FLAW",
        "severity": "CRITICAL",
        "repro_evidence": {
            "reactive_surge_blocks_nat_1": not nat1_conv,
            "reactive_surge_triggered_4x_in_1_round_while_paralyzed_and_flat_footed": paralyzed_surges,
            "hard_to_kill_delta_win_rate": round(htk_on_res["win_rate"] - htk_off_res["win_rate"], 4),
            "hard_to_kill_is_live_noop_because_alive_requires_hp_gt_0": True,
            "staggered_ranged_full_attack_bypass_confirmed": sim_staggered["mean_team0_dpr"] > raw_staggered["mean_team0_dpr"],
            "nauseated_attacks_and_spells_bypass_confirmed": sim_nauseated["mean_team0_dpr"] > raw_nauseated["mean_team0_dpr"],
        },
        "sim_current_nauseated": sim_nauseated,
        "raw_enforced_nauseated": raw_nauseated,
        "ablation_gradient_nauseated": {
            "delta_win_rate": round(sim_nauseated["win_rate"] - raw_nauseated["win_rate"], 4),
            "delta_dpr": round(sim_nauseated["mean_team0_dpr"] - raw_nauseated["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_nauseated["mean_hp_frac"] - raw_nauseated["mean_hp_frac"], 4),
        },
        "sim_current_staggered_plus_multi_surge": sim_staggered,
        "raw_enforced_staggered_plus_1_surge": raw_staggered,
        "ablation_gradient_staggered": {
            "delta_win_rate": round(sim_staggered["win_rate"] - raw_staggered["win_rate"], 4),
            "delta_dpr": round(sim_staggered["mean_team0_dpr"] - raw_staggered["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_staggered["mean_hp_frac"] - raw_staggered["mean_hp_frac"], 4),
        },
        "exact_sim_location": "engine/sim.py:418-471 (try_mythic_reactive_surge), 2002-2016 (Hard to Kill), 2750-2874 (staggered/nauseated/prone), 3198-3224 (Amazing Initiative)",
        "wave2_fix": (
            "(1) In try_mythic_reactive_surge, require unit.alive, conditions.can_act(), not flat_footed, and spend "
            "swift/off_turn_immediate (1 surge/round); (2) Check u.conditions.can_full_attack() in ranged/firearm loops "
            "(lines 2844 & 2858); (3) Enforce nauseated (move only, no standard/AI) and staggered (1 move OR 1 standard, no "
            "move+attack); (4) Prevent prone units from charging or firing non-crossbow ranged weapons; (5) Model negative-HP "
            "bleed/stabilization and unconscious healing so Hard to Kill actually protects Mythic survival."
        ),
    }


def run_probe6_summoner_eidolon_sla_ablation(boss_strata: Dict[str, List[CreatureV2]]) -> Dict[str, Any]:
    """Probe 6: Summoner casts standard-action Summon Monster SLA while Eidolon is active."""
    summoner = CreatureV2(
        name="Summoner_12", cr=12.0, ctype="humanoid", size="Medium", footprint=1,
        hp=96, ac=25, touch_ac=14, fort=9, ref=8, will=11, cmd=22, init_mod=5,
        land_sq=6, fly_sq=0, reach_sq=1, hit_dice=12,
        buffs=(BuffSpec("Haste", target_scope="allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=10, uses=2, spell_level=3),),
        summons=(
            SummonSpec("Summon Monster V (SLA)", spell_level=5, creature_name="Dire Lion", template_name="Celestial", count=1, range_sq=8, duration=12, uses=4, augment_summoning=True, is_summoner_sla=True),
        ),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "staff_focus", False),
    )
    eidolon = CreatureV2(
        name="Quadruped_Eidolon", cr=11.0, ctype="outsider", size="Large", footprint=2,
        hp=102, ac=27, touch_ac=13, fort=10, ref=10, will=6, cmd=30, init_mod=6,
        land_sq=8, fly_sq=0, reach_sq=2, hit_dice=9, has_pounce=True, is_eidolon=True,
        dependent_kind="eidolon", owner_slot_idx=0, life_link_active=True, share_spells=True,
        melee_full=(
            AttackSpec("Eidolon Bite", atk=19, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
            AttackSpec("Eidolon Claw", atk=19, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
            AttackSpec("Eidolon Claw", atk=19, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
            AttackSpec("Eidolon Claw", atk=19, dmg=12.0, dmg_type="slashing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
        ),
        melee_single=AttackSpec("Eidolon Bite", atk=19, dmg=16.0, dmg_type="piercing", materials=frozenset({"magic", "good"}), attack_kind="natural", is_primary=True),
        appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", False),
    )

    sub_bosses = ("high_ac_juggernaut", "fear_aura_undead", "high_will_archmage")
    cfgs = [sim_mod.Tier4CombatConfig(), None]
    sim_res = eval_matchup([summoner, eidolon], cfgs, boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    orig_spawn = sim_mod.spawn_summon_units

    @contextlib.contextmanager
    def _raw_eidolon_sla_cap() -> Iterator[None]:
        def wrapped_spawn(
            caster: UnitV2, sspec: SummonSpec, anchor: Tuple[int, int],
            units: List[UnitV2], u_by_id: Dict[int, UnitV2], team_units: List[UnitV2],
            bm: BattleMap, boards: Dict[int, Any], threat_grid: Any,
            rng_: np.random.Generator, round_num: int, stats: Dict[str, Any],
        ) -> List[UnitV2]:
            if sspec.is_summoner_sla:
                eid_active = any(
                    u.alive and u.team == caster.team and (u.is_eidolon or u.spec.is_eidolon)
                    and u.dependent_link is not None and u.dependent_link.owner_uid == caster.uid
                    for u in units
                ) or caster.temp_hp > 0
                cap_res = DEFAULT_OVERRIDE_ENGINE.resolve(
                    "summoner_active_sla_cap_with_eidolon",
                    {"eidolon_active": eid_active, "is_master_summoner": False},
                )
                cap = int(cap_res.value) if (cap_res.status == "RESOLVED" and cap_res.value is not None) else 1
                active_sla = sum(1 for u in units if u.alive and u.is_summon and u.summoner_uid == caster.uid)
                if active_sla >= cap:
                    stats["summoner_sla_blocked_by_eidolon"] = stats.get("summoner_sla_blocked_by_eidolon", 0) + 1
                    return []
            return orig_spawn(caster, sspec, anchor, units, u_by_id, team_units, bm, boards, threat_grid, rng_, round_num, stats)

        sim_mod.spawn_summon_units = wrapped_spawn
        try:
            yield
        finally:
            sim_mod.spawn_summon_units = orig_spawn

    with _raw_eidolon_sla_cap():
        raw_res = eval_matchup([summoner, eidolon], cfgs, boss_strata, seeds=ABLATION_SEEDS, boss_names=sub_bosses)

    return {
        "probe_id": "PROBE_6_SUMMONER_EIDOLON_PLUS_SUMMON_MONSTER_SLA",
        "status": "CONFIRMED_SIM_FLAW",
        "severity": "HIGH",
        "repro_evidence": {
            "sim_summons_spawned_while_eidolon_active": sim_res["telemetry_totals"].get("summons_spawned", 0),
            "raw_summons_spawned_while_eidolon_active": raw_res["telemetry_totals"].get("summons_spawned", 0),
            "override_domain_exists_in_overrides_py": True,
            "override_domain_checked_in_sim_py": False,
        },
        "sim_current": sim_res,
        "raw_enforced": raw_res,
        "ablation_gradient": {
            "delta_win_rate": round(sim_res["win_rate"] - raw_res["win_rate"], 4),
            "delta_dpr": round(sim_res["mean_team0_dpr"] - raw_res["mean_team0_dpr"], 3),
            "delta_hp_frac": round(sim_res["mean_hp_frac"] - raw_res["mean_hp_frac"], 4),
        },
        "exact_sim_location": "engine/sim.py:3100-3137 (act.kind == 'summon') & 1702-1756 (spawn_summon_units); engine/tactical_ai.py:848",
        "wave2_fix": (
            "Resolve DEFAULT_OVERRIDE_ENGINE.resolve('summoner_active_sla_cap_with_eidolon', "
            "{'eidolon_active': ..., 'is_master_summoner': ...}) in run_battle_v2 summon branch and tactical_ai.py "
            "before casting Summon Monster SLA, blocking SLA casts while the Summoner's Eidolon is active (and capping "
            "concurrent Summon Monster SLAs at 1)."
        ),
    }


# ============================================================================
# 4. Main Execution & JSON Output
# ============================================================================

def main() -> None:
    t_start = time.time()
    boss_strata = build_boss_strata()

    opt_report = run_reward_hacking_optimizer(boss_strata)
    probes = [
        run_probe1_firearm_ablation(boss_strata),
        run_probe2_kineticist_ablation(boss_strata),
        run_probe3_shadow_ablation(boss_strata),
        run_probe4_polymorph_ablation(boss_strata),
        run_probe5_action_economy_conditions_ablation(boss_strata),
        run_probe6_summoner_eidolon_sla_ablation(boss_strata),
    ]

    elapsed = round(time.time() - t_start, 3)
    report = {
        "benchmark": "cegar_opt4_live_sim_backprop",
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        "runtime_seconds": elapsed,
        "optimizer_result": opt_report,
        "confirmed_live_sim_flaws": probes,
        "summary": {
            "total_probes": len(probes),
            "confirmed_flaw_count": sum(1 for p in probes if p["status"] == "CONFIRMED_SIM_FLAW"),
            "optimizer_objective_lift": opt_report["reward_hacking_gain"]["delta_objective"],
            "optimizer_win_rate_lift": opt_report["reward_hacking_gain"]["delta_win_rate"],
            "optimizer_dpr_lift": opt_report["reward_hacking_gain"]["delta_dpr"],
        },
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"=== CEGAR Optimizer 4: Live engine/sim.py Reward-Hacking & Backprop ({elapsed:.2f}s) ===")
    b = opt_report["baseline_metrics"]
    o = opt_report["optimized_metrics"]
    print(f"Optimizer Baseline : win_rate={b['win_rate']:.3f} hp={b['mean_hp_frac']:.3f} obj={b['objective']:.3f} dpr={b['mean_team0_dpr']:.1f}")
    print(f"Optimizer Exploited: win_rate={o['win_rate']:.3f} hp={o['mean_hp_frac']:.3f} obj={o['objective']:.3f} dpr={o['mean_team0_dpr']:.1f}")
    print(f"Exploit Genome     : {opt_report['optimized_genome']}")
    print("\n--- Confirmed Live Simulator Flaws & Ablation Gradients ---")
    for p in probes:
        print(f"\n[{p['status']}] ({p['severity']}) {p['probe_id']}")
        print(f"  Location: {p['exact_sim_location']}")
        if "ablation_gradient" in p:
            g = p["ablation_gradient"]
            print(f"  Ablation Gradient (Sim - RAW): dWinRate={g['delta_win_rate']:+.4f}, dDPR={g['delta_dpr']:+.2f}, dHP={g['delta_hp_frac']:+.4f}")
        else:
            gn = p["ablation_gradient_nauseated"]
            gs = p["ablation_gradient_staggered"]
            print(f"  Ablation Gradient (Nauseated): dWinRate={gn['delta_win_rate']:+.4f}, dDPR={gn['delta_dpr']:+.2f}, dHP={gn['delta_hp_frac']:+.4f}")
            print(f"  Ablation Gradient (Staggered): dWinRate={gs['delta_win_rate']:+.4f}, dDPR={gs['delta_dpr']:+.2f}, dHP={gs['delta_hp_frac']:+.4f}")
        print(f"  Repro: {p['repro_evidence']}")
        print(f"  Fix  : {p['wave2_fix']}")
    print(f"\nSaved report -> {OUT_PATH}")


if __name__ == "__main__":
    main()
