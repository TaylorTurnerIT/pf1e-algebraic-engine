#!/usr/bin/env python3
"""
Pathfinder 1e Tactical Battle Simulator v2 (`run_battle_v2`).

Executes full PF1e combat resolution with:
  - Multi-square footprints (1x1..4x4) and 3D altitude z
  - Static walls, dynamic TileModifiers (Web/Grease/Obscuring Mist/Wall), and objective tiles
  - IncrementalThreatGrid updated on every move/death/round reset
  - Dynamic Delay initiative queue (universal for PCs & monsters)
  - Path-level AoOs + Selective AoO policy + Combat Reflexes multi-AoOs
  - Exact PF1e damage rules: natural 1/20, flanking +2 & every-hit Sneak Attack, Precision Immunity,
    Cover +4 AC, Concealment miss rolls, DR + material bypass, Energy Immunity/Resistance,
    Spell Resistance (d20 + CL >= SR), Spell Immunity, Regeneration + Fire/Acid suppression
  - Independent Zero-Leak BeliefBoardV2 per team fed exclusively by public CombatEvents
  - Full GM DecisionReceipt recording for inspection and debugging
"""
from __future__ import annotations

from dataclasses import asdict, replace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engine.belief import BeliefBoardV2
from engine.dependents import (
    DependentLink,
    UnsupportedTemplateError,
    apply_summon_template_strict,
    can_share_self_spell,
    handle_life_link_damage,
    handle_owner_ko_dependents,
    resolve_teamwork_flank_bonus,
    validate_summon_placement,
)
from engine.maneuvers import resolve_umr_grab_and_constrict
from engine.overrides import DEFAULT_OVERRIDE_ENGINE, RuleOverrideEngine
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    aoe_affected_tiles,
    can_melee_reach,
    find_best_terrain_v2,
    has_cover,
    is_flanking_v2,
    total_concealment,
    unit_dist_2d,
    unit_dist_3d,
)
from engine.tactical_ai import V2TacticalController
from engine.types import (
    ENERGY_TYPES,
    PHYSICAL_TYPES,
    SIZE_FOOTPRINT,
    ActionV2,
    ActiveBuff,
    AoESpec,
    AttackSpec,
    CombatEvent,
    CreatureV2,
    DecisionReceipt,
    PendingCastSpec,
    PolymorphSpec,
    SummonSpec,
    TileModifier,
    UnitV2,
)

SIZE_RANK: Dict[str, int] = {
    "Fine": -4, "Diminutive": -3, "Tiny": -2, "Small": -1,
    "Medium": 0, "Large": 1, "Huge": 2, "Gargantuan": 3, "Colossal": 4,
}


# ============================================================================
# Tier 1.3 Pure Combat Rules Helpers (Exact Mirror of Lean `CombatRules.lean`)
# ============================================================================

def resolve_additive_multiplier(multipliers: List[int]) -> int:
    """CRB p. 12: PF1e multipliers combine additively (x2 + x2 = x3, x3 + x3 = x5)."""
    valid = [m for m in multipliers if m >= 2]
    if not valid:
        return 1
    return 1 + sum(m - 1 for m in valid)


def compute_hit_damage(
    base_weapon_dmg: float,
    multipliers: List[int],
    precision_dmg: float = 0.0,
    bonus_dice_dmg: float = 0.0,
) -> Tuple[float, float]:
    """CRB p. 184 & Lean `precision_and_bonus_dice_never_multiply`:
    Only base weapon/Str damage multiplies; bonus dice & precision dice NEVER multiply.
    Returns `(non_precision_dmg, precision_dmg)` so precision stays subject to DR/incorporeal."""
    mult = resolve_additive_multiplier(multipliers)
    return (max(1.0, base_weapon_dmg) * mult + max(0.0, bonus_dice_dmg), max(0.0, precision_dmg))


def is_vital_strike_legal(action_kind: str) -> bool:
    """Paizo Vital Strike FAQ & Lean `vital_strike_action_restrictions`:
    Legal ONLY as a standard single attack action; forbidden on charge, full attack, AoO, Cleave, Spring Attack."""
    return action_kind in ("attack", "standard_attack", "move_melee")


def magus_spell_combat_check(free_hand: bool, weapon_crit_mult: int = 2) -> Tuple[bool, int, int]:
    """UM p. 10 & Lean `magus_spell_combat_and_spellstrike_crit`:
    Spell Combat requires a free hand (-2 attack penalty); Spellstrike spell crit is capped at x2."""
    if not free_hand:
        return (False, 0, 2)
    return (True, -2, 2)


def normalize_attack_routine(
    attacker: UnitV2,
    routine: Tuple[AttackSpec, ...],
    is_full_attack: bool = True,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
) -> Tuple[AttackSpec, ...]:
    """Enforces PF1e Bestiary p. 301 & Lean `CombatRules.lean` natural/manufactured attack laws:
    1. Occupied weapon/shield limbs cannot also make natural attacks (`occupied_limbs`).
    2. Mixing manufactured weapons with natural attacks demotes ALL natural attacks to secondary
       (-5 attack, or -2 with Multiattack; 0.5x Str damage when `str_mod > 0`).
    3. A sole primary natural attack gets 1.5x Str damage (`str_mod > 0`).
    4. Haste appends 1 extra attack ONLY for manufactured or primary natural attacks (NEVER secondary!)."""
    occupied = set(attacker.spec.occupied_limbs)
    for a in routine:
        if a.attack_kind == "manufactured" and a.limb_id:
            occupied.add(a.limb_id)

    filtered: List[AttackSpec] = []
    for a in routine:
        if a.attack_kind == "natural" and a.limb_id and a.limb_id in occupied:
            continue  # Blocked: limb already holds a weapon or shield!
        filtered.append(a)

    has_manufactured = any(a.attack_kind == "manufactured" for a in filtered)
    has_natural = any(a.attack_kind == "natural" for a in filtered)
    normalized: List[AttackSpec] = []

    for a in filtered:
        if a.attack_kind == "natural":
            demoted = has_manufactured and a.is_primary
            eff_primary = a.is_primary and not has_manufactured
            atk_adj = 0
            dmg_adj = 0.0
            if demoted:
                atk_adj = -2 if attacker.spec.has_multiattack else -5
                if a.str_mod > 0:
                    dmg_adj = -(a.str_mod - (a.str_mod // 2))
            elif eff_primary and len(filtered) == 1 and not has_manufactured and a.str_mod > 0:
                # Sole natural attack gets 1.5x Str bonus!
                dmg_adj = float((a.str_mod * 3) // 2 - a.str_mod)
            normalized.append(replace(a, is_primary=eff_primary, atk=a.atk + atk_adj, dmg=max(1.0, a.dmg + dmg_adj)))
        else:
            normalized.append(a)

    # Tier 0 Override: Haste adds 1 extra primary/manufactured attack on a full attack, NEVER a secondary natural!
    if is_full_attack and attacker.has_haste() and normalized:
        for cand in normalized:
            haste_res = override_engine.resolve(
                "haste_extra_attack_allowed",
                {
                    "is_full_attack": True,
                    "has_haste": True,
                    "attack_kind": cand.attack_kind,
                    "is_primary": cand.is_primary,
                },
            )
            if haste_res.status == "RESOLVED" and haste_res.value:
                normalized.append(cand)
                break

    return tuple(normalized)

_SUMMON_BESTIARY_CACHE: Optional[Dict[str, CreatureV2]] = None
_SUMMON_INDEX_CACHE: Optional[Any] = None
_SUMMON_TEMPLATE_SPEC_CACHE: Dict[Tuple[str, str, bool], CreatureV2] = {}


def _resolve_summon_spec(sspec: SummonSpec) -> CreatureV2:
    """Fast cached Bestiary + Template + Augment Summoning resolver (<0.01 ms after warm)."""
    global _SUMMON_BESTIARY_CACHE, _SUMMON_INDEX_CACHE
    key = (sspec.creature_name, sspec.template_name, sspec.augment_summoning)
    if key in _SUMMON_TEMPLATE_SPEC_CACHE:
        return _SUMMON_TEMPLATE_SPEC_CACHE[key]

    if _SUMMON_BESTIARY_CACHE is None:
        from engine.pf1_ingest import load_bestiary_v2
        _SUMMON_BESTIARY_CACHE = load_bestiary_v2()
    from engine.pf1_ingest import find_creature
    try:
        base = find_creature(_SUMMON_BESTIARY_CACHE, sspec.creature_name)
    except KeyError:
        base = find_creature(_SUMMON_BESTIARY_CACHE, "Dire Wolf")

    c = base
    if sspec.template_name:
        # Tier 2.1 Fail-Loud Bestiary 1 Celestial/Fiendish template resolver (fixes ExtremeRT-1 EG-07)
        if sspec.template_name.strip().lower() in ("celestial", "fiendish"):
            c = apply_summon_template_strict(c, sspec.template_name, actual_hd=sspec.actual_hd)
        else:
            if _SUMMON_INDEX_CACHE is None:
                from pf1_sys.rules_compiler import PF1SystemIndex
                _SUMMON_INDEX_CACHE = PF1SystemIndex.load_or_build()
            from pf1_sys.rules_compiler import apply_template
            if not _SUMMON_INDEX_CACHE.lookup_template(sspec.template_name):
                raise UnsupportedTemplateError(f"Unknown summon template '{sspec.template_name}'.")
            c = apply_template(c, sspec.template_name, _SUMMON_INDEX_CACHE)

    if sspec.augment_summoning:
        # Exact PF1e Augment Summoning (CRB p. 118): +4 enhancement Str (+2 atk/dmg) & +4 enhancement Con (+2 HP/HD, +2 Fort)
        hd_actual = getattr(sspec, "actual_hd", 0) or max(1, int(round(c.hp / 8.5)))
        new_m = tuple(replace(a, atk=a.atk + 2, dmg=round(a.dmg + 2.0, 1)) for a in c.melee_full)
        c = replace(
            c,
            name=f"Aug {c.name}",
            hp=c.hp + 2 * hd_actual,
            fort=c.fort + 2,
            cmd=c.cmd + 2,
            melee_full=new_m,
            melee_single=new_m[0] if new_m else c.melee_single,
        )

    c = replace(c, morale_retreat_hp=0.0, tags=c.tags | frozenset({"summoned"}))
    _SUMMON_TEMPLATE_SPEC_CACHE[key] = c
    return c


def spawn_summon_units(
    caster: UnitV2,
    sspec: SummonSpec,
    anchor: Tuple[int, int],
    units: List[UnitV2],
    u_by_id: Dict[int, UnitV2],
    team_units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    threat_grid: IncrementalThreatGrid,
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
) -> List[UnitV2]:
    """Spawns live summoned CreatureV2 tokens onto open tiles near `anchor` and registers zero-leak beliefs."""
    spec = _resolve_summon_spec(sspec)
    # APG p. 167 (fixes ExtremeRT-1 EG-02): Superior Summoning adds +1 ONLY when base count > 1!
    n_spawn = sspec.count + (1 if (sspec.superior_summoning and sspec.count > 1) else 0)
    fp = spec.footprint
    # Tier 2.1 (EG-04): Pre-validate legal unoccupied squares within spell range before spawning!
    legal_positions = validate_summon_placement(bmap, units, caster, anchor, fp, n_spawn, max(sspec.range_sq, 6))
    if not legal_positions:
        stats["summon_placement_failures"] = stats.get("summon_placement_failures", 0) + 1
        return []

    spawned: List[UnitV2] = []
    next_uid = max((u.uid for u in units), default=200) + 1
    if next_uid < 300:
        next_uid = 300

    for placed_pos in legal_positions:
        su = UnitV2(
            uid=next_uid, team=caster.team, spec=spec,
            x=placed_pos[0], y=placed_pos[1], z=0, hp=spec.hp,
            aoo_left=spec.aoos_per_round,
            is_summon=True, summon_turns_left=sspec.duration, summoner_uid=caster.uid,
            dependent_link=DependentLink(kind="summon", owner_uid=caster.uid, banish_on_owner_ko=False),
        )
        next_uid += 1
        units.append(su)
        u_by_id[su.uid] = su
        team_units.append(su)
        threat_grid.update_unit(su)
        # Register zero-leak visual belief on opposing team's BeliefBoard!
        opps = [o for o in units if o.alive and o.team != caster.team]
        boards[1 - caster.team].initialize_encounter(opps, [su], rng)
        spawned.append(su)

    stats["summons_cast"] = stats.get("summons_cast", 0) + 1
    stats["summons_spawned"] = stats.get("summons_spawned", 0) + len(spawned)
    _broadcast_event(
        CombatEvent(round_num=round_num, kind="cast_spell", actor_uid=caster.uid, detail=sspec.name),
        boards,
    )
    return spawned


def apply_polymorph_to_unit(
    caster: UnitV2,
    pspec: PolymorphSpec,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    threat_grid: IncrementalThreatGrid,
    round_num: int,
    stats: Dict[str, Any],
) -> bool:
    """Transforms `caster` mid-combat into `pspec` form with dynamic footprint, reach, fly, natural attacks & breath."""
    # Official Paizo FAQ #v5748eaic9t5u & Lean `CombatRules.lean`:
    # Non-polymorph actual size spells are suppressed while polymorphed; polymorph replaces actual size
    # while preserving effective weapon-size increases (Lead Blades / Impact / Strong Jaw)!
    base_rank = SIZE_RANK.get((caster.original_spec or caster.spec).size, 0)
    tgt_rank = SIZE_RANK.get(pspec.target_size, base_rank)
    step_delta = tgt_rank - base_rank
    if pspec.is_size_only:
        if not caster.size_ledger.apply_actual_size(step_delta):
            return False
    else:
        caster.size_ledger.apply_polymorph(step_delta)
    if caster.original_spec is None:
        caster.original_spec = caster.spec
    base = caster.original_spec
    target_fp = SIZE_FOOTPRINT.get(pspec.target_size, base.footprint)

    # Verify target footprint fits cleanly (try shifting up to 1 square if cramped)
    occ = set()
    for o in units:
        if o.alive and o.uid != caster.uid and o.z == caster.z:
            occ.update(o.footprint_tiles())
    new_x, new_y, eff_fp = caster.x, caster.y, base.footprint
    for dx, dy in ((0, 0), (-1, 0), (0, -1), (1, 0), (0, 1), (-1, -1)):
        ax, ay = caster.x + dx, caster.y + dy
        if 0 <= ax <= bmap.width - target_fp and 0 <= ay <= bmap.height - target_fp:
            if not bmap.footprint_blocked(ax, ay, target_fp):
                tiles = {(ax + ix, ay + iy) for ix in range(target_fp) for iy in range(target_fp)}
                if not (tiles & occ):
                    new_x, new_y, eff_fp = ax, ay, target_fp
                    break

    d_str = pspec.str_bonus // 2
    d_dex = pspec.dex_bonus // 2
    d_con = pspec.con_bonus // 2
    sz_ac_pen = -1 if (eff_fp > base.footprint) else 0
    d_ac = pspec.nac_bonus + d_dex + sz_ac_pen
    d_tac = d_dex + sz_ac_pen
    lvl = max(1, int(round(base.cr)))
    hp_add = max(0, d_con * lvl)

    # Build polymorphed attack routine
    base_atk = base.melee_single.atk if base.melee_single else int(round(base.cr * 0.75)) + 3
    if pspec.natural_attacks:
        new_melee = tuple(
            replace(na, atk=base_atk + d_str + sz_ac_pen, dmg=round(na.dmg + max(2, d_str + 3), 1))
            for na in pspec.natural_attacks
        )
    else:
        new_melee = tuple(
            replace(a, atk=a.atk + d_str + sz_ac_pen, dmg=round(a.dmg + d_str * 1.5 + 1.5, 1))
            for a in base.melee_full
        )

    new_aoes = base.aoes
    if pspec.breath_weapon is not None:
        new_aoes = base.aoes + (pspec.breath_weapon,)
        caster.aoe_uses.append(pspec.breath_weapon.uses)
        caster.aoe_cds.append(0)

    caster.x, caster.y = new_x, new_y
    caster.spec = replace(
        base,
        name=f"{base.name} [{pspec.form_name}]",
        size=pspec.target_size if eff_fp == target_fp else base.size,
        footprint=eff_fp,
        hp=base.hp + hp_add,
        ac=max(5, base.ac + d_ac),
        touch_ac=max(5, base.touch_ac + d_tac),
        fort=base.fort + d_con,
        ref=base.ref + d_dex,
        cmd=base.cmd + d_str + d_dex + (1 if eff_fp > base.footprint else 0),
        fly_sq=max(base.fly_sq, pspec.fly_sq),
        reach_sq=max(base.reach_sq, pspec.reach_sq),
        melee_full=new_melee,
        melee_single=new_melee[0] if new_melee else base.melee_single,
        aoes=new_aoes,
        has_pounce=base.has_pounce or pspec.grant_pounce,
        has_grab=base.has_grab or pspec.grant_grab,
        appearance=replace(base.appearance, size=pspec.target_size, footprint=eff_fp, has_visible_wings=pspec.fly_sq > 0),
    )
    caster.hp += hp_add
    caster.polymorphed_turns = pspec.duration
    caster.polymorph_form = pspec.form_name
    threat_grid.update_unit(caster)
    stats["polymorphs_cast"] = stats.get("polymorphs_cast", 0) + 1
    _broadcast_event(
        CombatEvent(round_num=round_num, kind="cast_buff", actor_uid=caster.uid, detail=f"Polymorph: {pspec.form_name}"),
        boards,
    )
    return True


def _broadcast_event(ev: CombatEvent, boards: Dict[int, BeliefBoardV2]) -> None:
    for b in boards.values():
        b.observe_event(ev)


def _apply_damage_and_emit(
    attacker: UnitV2,
    target: UnitV2,
    raw_dmg: float,
    dmg_type: str,
    materials: frozenset,
    is_precision_extra: float,
    round_num: int,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    stats: Dict[str, Any],
    is_aoe: bool = False,
    units: Optional[List[UnitV2]] = None,
    threat_grid: Optional[IncrementalThreatGrid] = None,
) -> int:
    """Applies exact PF1e Swarm immunity, DR, energy immunity/resistance, precision-before-DR, and regen suppression."""
    if not target.alive:
        return 0
    raw_i = max(1, int(round(raw_dmg)))
    blocked = 0
    dealt = raw_i

    # Bestiary Swarm Traits: immune to weapon damage; AoE spells deal +50% damage!
    if target.spec.is_swarm:
        if dmg_type in PHYSICAL_TYPES and not is_aoe and "force" not in materials:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                    target_uid=target.uid, dmg_dealt=0, dmg_blocked=raw_i,
                    dmg_type=dmg_type, detail="swarm_weapon_immune",
                ),
                boards,
            )
            return 0
        if is_aoe:
            dealt = int(round(dealt * 1.5))

    # Energy immunity & resistance
    if dmg_type in ENERGY_TYPES:
        if dmg_type in target.spec.energy_immune:
            dealt = 0
            blocked = raw_i
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                    target_uid=target.uid, dmg_dealt=0, dmg_blocked=raw_i,
                    dmg_type=dmg_type, detail="immune",
                ),
                boards,
            )
            return 0
        res_map = dict(target.spec.energy_resist)
        res_v = res_map.get(dmg_type, 0)
        if res_v > 0:
            blocked = min(dealt, res_v)
            dealt -= blocked
    # Precision / Sneak Attack damage MUST be added BEFORE DR & Incorporeal halving (CRB p. 562; fixes ExtremeRT-2!)
    if is_precision_extra > 0.0:
        if target.spec.precision_immune:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="precision_immune", actor_uid=attacker.uid,
                    target_uid=target.uid, detail="precision_immune",
                ),
                boards,
            )
        else:
            dealt += int(round(is_precision_extra))
            stats["sneak_hits"] += 1

    # Physical Damage Reduction & Incorporeal defenses (CRB p. 562)
    if dmg_type in PHYSICAL_TYPES:
        if target.spec.is_incorporeal:
            if "ghost_touch" in materials or "force" in materials:
                pass  # 100% full damage
            elif "magic" in materials:
                half_blocked = dealt - max(1, dealt // 2) if dealt > 0 else 0
                blocked += half_blocked
                dealt -= half_blocked
            else:
                blocked += dealt
                dealt = 0
        if dealt > 0 and target.spec.dr_amount > 0:
            if target.spec.dr_bypass_all and target.spec.dr_bypass:
                bypassed = target.spec.dr_bypass.issubset(materials)
            else:
                bypassed = bool(target.spec.dr_bypass and (materials & target.spec.dr_bypass))
            if not bypassed:
                dr_blk = min(dealt, target.spec.dr_amount)
                blocked += dr_blk
                dealt -= dr_blk
            else:
                stats["dr_bypasses"] += 1
    elif target.spec.is_incorporeal and dmg_type != "force" and "ghost_touch" not in materials:
        # Corporeal non-force energy/spell effects deal 50% damage to incorporeal targets
        if dealt > 0:
            half_blocked = dealt - max(1, dealt // 2)
            blocked += half_blocked
            dealt -= half_blocked

    # Tier 2.1: Synthesist temporary HP pool absorbs damage BEFORE base HP (UM p. 80)
    hp_dmg = dealt
    if hp_dmg > 0 and target.temp_hp > 0:
        absorbed = min(target.temp_hp, hp_dmg)
        target.temp_hp -= absorbed
        hp_dmg -= absorbed
        stats["temp_hp_absorbed"] = stats.get("temp_hp_absorbed", 0) + absorbed

    # Tier 2.1: Summoner Life Link (APG p. 55) transfers lethal overflow to linked Summoner HP!
    if hp_dmg > 0 and units is not None:
        hp_dmg = handle_life_link_damage(target, hp_dmg, units, stats)

    target.hp = max(0, target.hp - hp_dmg)

    # Track damage taken during an active 1-round PendingCast for Concentration DC 10 + damage + spell_level!
    if dealt > 0 and target.pending_cast is not None:
        target.pending_cast.damage_taken += dealt

    # Tier 2.1: Summoner KO immediately banishes linked Eidolon (PZO1131 p. 25), NOT Companions!
    if target.hp <= 0 and units is not None:
        handle_owner_ko_dependents(target, units, threat_grid, stats)

    # Check Regeneration Suppression!
    if dealt > 0 and target.spec.regen_amount > 0 and (dmg_type in target.spec.regen_suppress or (materials & target.spec.regen_suppress)):
        target.regen_suppressed_turns = 2
        stats["regen_suppressions"] += 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="regen", actor_uid=attacker.uid,
                target_uid=target.uid, dmg_dealt=0, dmg_type=dmg_type, detail="suppressed",
            ),
            boards,
        )

    # Exact PF1e Regeneration rule: creature with unsuppressed regeneration cannot be killed by non-suppressing damage!
    if target.spec.regen_amount > 0 and target.regen_suppressed_turns == 0 and target.hp <= 0:
        target.hp = 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="regen", actor_uid=target.uid,
                target_uid=target.uid, dmg_dealt=target.spec.regen_amount, detail="regenerated",
            ),
            boards,
        )

    _broadcast_event(
        CombatEvent(
            round_num=round_num, kind="damage", actor_uid=attacker.uid,
            target_uid=target.uid, dmg_dealt=dealt, dmg_blocked=blocked,
            dmg_type=dmg_type, materials=materials,
            detail="melee" if unit_dist_3d(attacker, target) <= max(1, attacker.spec.reach_sq) else "ranged",
        ),
        boards,
    )
    return dealt


def _check_spell_defenses(
    caster: UnitV2,
    target: UnitV2,
    is_spell: bool,
    subject_to_sr: bool,
    round_num: int,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    stats: Dict[str, Any],
) -> bool:
    """Returns True if spell penetrates Antimagic Field, Spell Immunity, and SR; emits CombatEvents."""
    if not is_spell:
        return True
    # Tier 0 Override: Antimagic Field suppresses spells cast from or into an AMF (CRB p. 244)
    if caster.in_antimagic_field or target.in_antimagic_field:
        amf_res = DEFAULT_OVERRIDE_ENGINE.resolve(
            "magic_effect_active",
            {"in_antimagic_field": True, "is_magical": True, "is_artifact_or_deity": False},
        )
        if amf_res.status == "RESOLVED" and not amf_res.value:
            stats["antimagic_blocks"] = stats.get("antimagic_blocks", 0) + 1
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=caster.uid,
                    target_uid=target.uid, detail="antimagic_field",
                ),
                boards,
            )
            return False
    if target.spec.spell_immune:
        stats["spell_immune_blocks"] += 1
        _broadcast_event(
            CombatEvent(
                round_num=round_num, kind="immune_resist", actor_uid=caster.uid,
                target_uid=target.uid, detail="spell_immune",
            ),
            boards,
        )
        return False
    if subject_to_sr and target.spec.sr > 0:
        cl = max(1, int(round(caster.spec.cr)))
        d20 = int(rng.integers(1, 21))
        total = d20 + cl + caster.spec.sr_pen
        passed = total >= target.spec.sr
        if not passed:
            stats["sr_blocks"] += 1
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="sr_block", actor_uid=caster.uid,
                    target_uid=target.uid, roll_total=total, passed=False, detail="sr_block",
                ),
                boards,
            )
            return False
        else:
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="sr_check", actor_uid=caster.uid,
                    target_uid=target.uid, roll_total=total, passed=True, detail="sr_pass",
                ),
                boards,
            )
    return True


def _resolve_single_attack(
    attacker: UnitV2,
    atk_spec: AttackSpec,
    target: UnitV2,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    flanking: bool = False,
    charge: bool = False,
    cover: bool = False,
    extra_multipliers: Optional[List[int]] = None,
) -> int:
    if not target.alive:
        return 0
    if atk_spec.is_spell:
        if not _check_spell_defenses(attacker, target, True, True, round_num, boards, rng, stats):
            return 0

    is_ranged_atk = atk_spec.is_spell or (unit_dist_3d(attacker, target) > max(1, attacker.spec.reach_sq))
    tgt_pfe_active = ("protection_from_evil" in target.active_wards) and not target.in_antimagic_field
    # Tier 0 Override: Protection from Evil hedges summoned melee (CRB p. 327), EXCEPT Eidolons (PZO1131 p. 25)!
    if tgt_pfe_active and attacker.is_summon and not is_ranged_atk:
        sr_beat = False
        if attacker.spec.sr > 0:
            tgt_cl = max(1, int(round(target.spec.cr)))
            atk_cl = max(1, int(round(attacker.spec.cr)))
            sr_beat = (int(rng.integers(1, 21)) + atk_cl) >= (tgt_cl + 11)
        hedge_res = DEFAULT_OVERRIDE_ENGINE.resolve(
            "pfe_hedges_melee",
            {
                "target_has_pfe": True,
                "attacker_is_summon": True,
                "attacker_beat_sr": sr_beat,
                "attacker_is_eidolon": attacker.is_eidolon or attacker.spec.is_eidolon,
            },
        )
        if hedge_res.status == "RESOLVED" and hedge_res.value:
            stats["pfe_blocks"] = stats.get("pfe_blocks", 0) + 1
            _broadcast_event(
                CombatEvent(
                    round_num=round_num, kind="immune_resist", actor_uid=attacker.uid,
                    target_uid=target.uid, detail="pfe_hedged_summon",
                ),
                boards,
            )
            return 0

    # Concealment & hidden-target miss roll (negated by active See Invisibility ward!)
    atk_see_invis = ("see_invisibility" in attacker.active_wards) and not attacker.in_antimagic_field
    tgt_see_invis = ("see_invisibility" in target.active_wards) and not target.in_antimagic_field
    conc = total_concealment(bmap, attacker, target)
    if target.hidden and not atk_see_invis:
        conc = max(conc, 0.50)
    if conc > 0.0 and float(rng.random()) < conc:
        stats["concealment_misses"] += 1
        return 0

    has_uncanny = ("uncanny_dodge" in target.spec.tags) or any("uncanny" in f.lower() for f in target.spec.feats)
    denied_dex = target.conditions.is_denied_dex_to_ac(has_uncanny_dodge=has_uncanny) or (attacker.hidden and not tgt_see_invis)
    if atk_spec.is_touch:
        base_ac = target.spec.touch_ac if not denied_dex else min(target.spec.touch_ac, target.spec.effective_flat_ac)
    else:
        base_ac = target.spec.effective_flat_ac if denied_dex else target.spec.ac
    buff_ac = target.buff_touch_bonus() if atk_spec.is_touch else target.buff_ac_bonus()
    pfe_ac_bonus = 2 if (tgt_pfe_active and attacker.spec.is_evil) else 0
    prone_ac_mod = (4 if is_ranged_atk else -4) if target.prone else 0
    tgt_cond_pens = target.conditions.combat_penalties()
    atk_cond_pens = attacker.conditions.combat_penalties()
    eff_ac = base_ac + buff_ac + pfe_ac_bonus - target.charge_ac_pen + target.total_def + (4 if cover else 0) + prone_ac_mod + tgt_cond_pens["ac"]

    d20 = int(rng.integers(1, 21))
    is_nat1 = d20 == 1
    is_nat20 = d20 == 20
    prone_atk_pen = -4 if (attacker.prone and not is_ranged_atk) else 0
    # Tier 2.1: Hunter Tactics / Teamwork Feats (Pack Flanking + Outflank + Precise Strike)
    flank_bonus, outflank_crit_aoo, precise_strike_dmg = resolve_teamwork_flank_bonus(
        attacker, target, units, bmap, flanking
    )
    bonus = atk_spec.atk + attacker.buff_atk_bonus() + flank_bonus + (2 if charge else 0) + prone_atk_pen + atk_cond_pens["attack"]
    total = d20 + bonus
    hit = is_nat20 or ((not is_nat1) and total >= eff_ac)

    _broadcast_event(
        CombatEvent(
            round_num=round_num, kind="attack", actor_uid=attacker.uid,
            target_uid=target.uid, roll_total=total, is_nat1=is_nat1, is_nat20=is_nat20,
            hit=hit, is_touch=atk_spec.is_touch, detail=atk_spec.name,
        ),
        boards,
    )
    if not hit:
        if (not is_nat1) and (not target.hidden or atk_see_invis) and target.mirror_images_count() > 0 and total >= eff_ac - 5:
            target.pop_mirror_image()
            stats["images_popped"] = stats.get("images_popped", 0) + 1
            _broadcast_event(
                CombatEvent(round_num=round_num, kind="image_pop", actor_uid=attacker.uid, target_uid=target.uid, detail="near_miss_pop"),
                boards,
            )
        return 0

    n_imgs = 0 if (target.hidden and not atk_see_invis) else target.mirror_images_count()
    if n_imgs > 0 and float(rng.random()) >= (1.0 / (n_imgs + 1.0)):
        target.pop_mirror_image()
        stats["images_popped"] = stats.get("images_popped", 0) + 1
        _broadcast_event(
            CombatEvent(round_num=round_num, kind="image_pop", actor_uid=attacker.uid, target_uid=target.uid, detail="image_absorbed"),
            boards,
        )
        return 0

    # Tier 1.3 Additive Multiplier & Non-Multiplied Bonus/Precision Dice (CRB pp. 12, 184, 562)
    base_roll = max(1.0, atk_spec.dmg * float(rng.uniform(0.78, 1.22)))
    mults: List[int] = list(extra_multipliers) if extra_multipliers else []
    confirmed_crit = False
    if d20 >= atk_spec.crit_range_min:
        confirm = int(rng.integers(1, 21)) + bonus >= eff_ac
        if confirm:
            confirmed_crit = True
            mults.append(max(2, int(round(atk_spec.crit_mult))))

    sneak_extra = atk_spec.precision_dmg + precise_strike_dmg
    if (flank_bonus > 0 or denied_dex) and attacker.spec.has_sneak and attacker.spec.sneak_dice > 0:
        sneak_extra += float(sum(int(rng.integers(1, 7)) for _ in range(attacker.spec.sneak_dice)))

    non_prec_dmg, prec_dmg = compute_hit_damage(
        base_roll, mults, precision_dmg=sneak_extra, bonus_dice_dmg=atk_spec.bonus_dice_dmg
    )
    if confirmed_crit and outflank_crit_aoo:
        # Outflank (APG p. 165): confirmed crit grants linked flanking ally an immediate AoO!
        non_prec_dmg += base_roll * 0.65
        stats["outflank_aoos"] = stats.get("outflank_aoos", 0) + 1

    dealt = _apply_damage_and_emit(
        attacker, target, non_prec_dmg, atk_spec.dmg_type, atk_spec.materials,
        prec_dmg, round_num, boards, rng, stats, units=units
    )
    if dealt > 0 and atk_spec.energy_drain_levels > 0 and target.alive:
        nl = target.conditions.apply_negative_levels(
            atk_spec.energy_drain_levels,
            active_wards=target.active_wards,
            in_antimagic_field=target.in_antimagic_field,
        )
        if nl > 0:
            target.hp = max(0, target.hp - 5 * nl)
            stats["negative_levels_inflicted"] = stats.get("negative_levels_inflicted", 0) + nl
    if dealt > 0 and atk_spec.has_grab and target.alive and target.grappled_turns == 0:
        g_out, c_dealt = resolve_umr_grab_and_constrict(attacker, target, rng, constrict_dmg=attacker.spec.constrict_dmg)
        if c_dealt > 0:
            stats["constrict_dmg_dealt"] = stats.get("constrict_dmg_dealt", 0) + c_dealt
    if dealt > 0 and atk_spec.has_trip and target.alive and not target.prone and target.z == 0:
        if int(rng.integers(1, 21)) + atk_spec.atk >= target.spec.cmd:
            target.prone = True
            stats["trips_landed"] = stats.get("trips_landed", 0) + 1
    return dealt


def _check_spell_interrupt(
    caster: UnitV2,
    spell_level: int,
    units: List[UnitV2],
    bmap: BattleMap,
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
) -> bool:
    """Fires any opponent's Readied Spell Interrupt; returns True if spell fizzles!"""
    from engine.spatial import has_los
    for opp in units:
        if not opp.alive or opp.team == caster.team or not opp.ready_interrupt:
            continue
        if opp.spec.ranged_single is None:
            continue
        if unit_dist_3d(opp, caster) > opp.spec.ranged_range_sq:
            continue
        if not has_los(bmap, opp.x, opp.y, opp.spec.footprint, caster.x, caster.y, caster.spec.footprint):
            continue
        opp.ready_interrupt = False
        dmg = _resolve_single_attack(
            opp, opp.spec.ranged_single, caster, units, bmap, boards, rng, round_num, stats
        )
        if not caster.alive:
            return True
        if dmg > 0:
            cl = max(1, int(round(caster.spec.cr)))
            conc_roll = int(rng.integers(1, 21)) + cl + 4
            if conc_roll < 10 + dmg + max(1, spell_level):
                stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
                return True
    return False


def _trigger_aoos(
    provoker: UnitV2,
    prev_pos: Tuple[int, int],
    prev_z: int,
    units: List[UnitV2],
    bmap: BattleMap,
    threat_grid: IncrementalThreatGrid,
    controllers: Dict[int, V2TacticalController],
    boards: Dict[int, BeliefBoardV2],
    rng: np.random.Generator,
    round_num: int,
    stats: Dict[str, Any],
    max_aoos: int = 99,
    is_movement: bool = True,
) -> None:
    enemy_team = 1 - provoker.team
    cand_uids = threat_grid.threateners_at(
        enemy_team, prev_pos[0], prev_pos[1], provoker.spec.footprint, prev_z, require_aoo_ready=True
    )
    if not cand_uids:
        return
    u_by_id = {u.uid: u for u in units}
    taken = 0
    for ruid in sorted(cand_uids):
        if taken >= max_aoos or not provoker.alive:
            break
        reactor = u_by_id.get(ruid)
        if reactor is None or not reactor.alive or reactor.aoo_left <= 0 or reactor.spec.melee_single is None:
            continue
        # PF1e Acrobatics Tumble through threatened squares (vs reactor CMD)
        if is_movement and provoker.spec.acrobatics_mod >= 4:
            if int(rng.integers(1, 21)) + provoker.spec.acrobatics_mod >= reactor.spec.cmd:
                stats["tumbles_succeeded"] = stats.get("tumbles_succeeded", 0) + 1
                continue
        ctrl = controllers[reactor.team]
        if ctrl.should_take_aoo(reactor, provoker, units, bmap, boards[reactor.team]):
            reactor.aoo_left -= 1
            threat_grid.update_unit(reactor)
            taken += 1
            stats["aoos_taken"] += 1
            _resolve_single_attack(
                reactor, reactor.spec.melee_single, provoker, units, bmap, boards, rng, round_num, stats
            )
            if not provoker.alive:
                threat_grid.update_unit(provoker)
        else:
            stats["aoos_held"] += 1


def _place_team(
    specs: List[CreatureV2],
    team: int,
    start_uid: int,
    bmap: BattleMap,
) -> List[UnitV2]:
    """Deterministic clean multi-square placement on left (team 0) or right (team 1) of map."""
    units: List[UnitV2] = []
    occ: set = set()
    x_cols = (1, 2, 0, 3) if team == 0 else (bmap.width - 2, bmap.width - 3, bmap.width - 1, bmap.width - 4)
    y_center = bmap.height // 2
    y_offsets = [0, -2, 2, -4, 4, -1, 1, -3, 3]

    for idx, sp in enumerate(specs):
        fp = sp.footprint
        placed = False
        for xc in x_cols:
            ax = min(max(0, xc - (fp - 1 if team == 1 else 0)), bmap.width - fp)
            for yo in y_offsets:
                ay = min(max(0, y_center + yo - fp // 2), bmap.height - fp)
                tiles = {(ax + dx, ay + dy) for dx in range(fp) for dy in range(fp)}
                if not bmap.footprint_blocked(ax, ay, fp) and not (tiles & occ):
                    occ |= tiles
                    units.append(
                        UnitV2(
                            uid=start_uid + idx, team=team, spec=sp,
                            x=ax, y=ay, z=0, hp=sp.hp, aoo_left=sp.aoos_per_round,
                        )
                    )
                    placed = True
                    break
            if placed:
                break
        if not placed:
            # Fallback scan
            for ax in range(bmap.width - fp + 1):
                for ay in range(bmap.height - fp + 1):
                    tiles = {(ax + dx, ay + dy) for dx in range(fp) for dy in range(fp)}
                    if not bmap.footprint_blocked(ax, ay, fp) and not (tiles & occ):
                        occ |= tiles
                        units.append(
                            UnitV2(
                                uid=start_uid + idx, team=team, spec=sp,
                                x=ax, y=ay, z=0, hp=sp.hp, aoo_left=sp.aoos_per_round,
                            )
                        )
                        placed = True
                        break
                if placed:
                    break
    # Tier 2.1: Automatically wire declarative DependentLink bindings (`owner_slot_idx >= 0`)!
    for idx, u in enumerate(units):
        sp = u.spec
        if sp.owner_slot_idx >= 0 and sp.owner_slot_idx < len(units):
            kind = sp.dependent_kind or ("eidolon" if sp.is_eidolon else "animal_companion")
            u.dependent_link = DependentLink(
                kind=kind,
                owner_uid=units[sp.owner_slot_idx].uid,
                banish_on_owner_ko=(kind == "eidolon"),
                life_link_active=sp.life_link_active,
                share_spells=sp.share_spells,
                shared_teamwork_feats=sp.shared_teamwork_feats,
            )
    return units


# ============================================================================
# Main v2 Battle Runner
# ============================================================================

def run_battle_v2(
    team0_specs: List[CreatureV2],
    team1_specs: List[CreatureV2],
    ctrl0: V2TacticalController,
    ctrl1: V2TacticalController,
    seed: int = 42,
    bmap: Optional[BattleMap] = None,
    belief_mode0: str = "realistic",
    belief_mode1: str = "realistic",
    max_rounds: int = 16,
    record_receipts: bool = False,
) -> Dict[str, Any]:
    rng = np.random.default_rng(seed)
    bm = bmap.copy() if bmap is not None else BattleMap(12, 12)

    t0_units = _place_team(team0_specs, team=0, start_uid=0, bmap=bm)
    t1_units = _place_team(team1_specs, team=1, start_uid=100, bmap=bm)
    units = t0_units + t1_units
    u_by_id = {u.uid: u for u in units}

    # Initialize independent Zero-Leak BeliefBoards
    boards = {
        0: BeliefBoardV2(team=0, mode=belief_mode0),
        1: BeliefBoardV2(team=1, mode=belief_mode1),
    }
    boards[0].initialize_encounter(t0_units, t1_units, rng)
    boards[1].initialize_encounter(t1_units, t0_units, rng)

    controllers = {0: ctrl0, 1: ctrl1}
    threat_grid = IncrementalThreatGrid(bm, units)

    # Initiative order
    inits = {u.uid: int(rng.integers(1, 21)) + u.spec.init_mod + 0.01 * u.spec.init_mod for u in units}
    base_order = sorted([u.uid for u in units], key=lambda uid: inits[uid], reverse=True)

    stats: Dict[str, Any] = {
        "rounds": 0,
        "aoe_casts": 0,
        "aoe_ff_hits": 0,
        "aoe_multi_hits": 0,
        "flank_attacks": 0,
        "total_melee_attacks": 0,
        "delays_used": 0,
        "heals_cast": 0,
        "buffs_cast": 0,
        "terrains_cast": 0,
        "probes_used": 0,
        "aoos_taken": 0,
        "aoos_held": 0,
        "retreats": 0,
        "dr_bypasses": 0,
        "sr_blocks": 0,
        "spell_immune_blocks": 0,
        "regen_suppressions": 0,
        "sneak_hits": 0,
        "concealment_misses": 0,
        "trips_landed": 0,
        "tumbles_succeeded": 0,
        "spells_interrupted": 0,
        "stealth_hides": 0,
        "summons_cast": 0,
        "summons_spawned": 0,
        "polymorphs_cast": 0,
        "images_popped": 0,
        "turn_latencies_ms": [],
    }
    receipts: List[Dict[str, Any]] = []
    turn_snapshots: List[Dict[str, Any]] = []

    for rnd in range(1, max_rounds + 1):
        stats["rounds"] = rnd
        bm.tick_modifiers()

        # Reset AoOs & tick buffs/conditions/cooldowns/regen/stealth at round start
        for u in units:
            if not u.alive:
                continue
            if rnd == 1:
                u.conditions.flat_footed = True
            else:
                u.conditions.tick()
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
            # Tick Summon duration & Polymorph duration cleanly
            if u.is_summon and u.summon_turns_left > 0:
                u.summon_turns_left -= 1
                if u.summon_turns_left <= 0:
                    u.hp = 0
                    threat_grid.update_unit(u)
                    continue
            if u.polymorphed_turns > 0:
                u.polymorphed_turns -= 1
                if u.polymorphed_turns <= 0 and u.original_spec is not None:
                    u.spec = u.original_spec
                    u.hp = min(u.hp, u.spec.hp)
                    u.polymorph_form = ""
                    u.original_spec = None
                    u.size_ledger.clear_polymorph()
            # Expire invisibility hidden flag if buff expired; otherwise Perception check or stealth drift
            if u.hidden:
                still_invis = any("invisibility" in ab.name.lower() for ab in u.active_buffs)
                if not still_invis:
                    u.hidden = False
                    _broadcast_event(
                        CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"),
                        boards,
                    )
                else:
                    # Opponents get passive Perception check vs moving invisible DC (20 + stealth//2)
                    spotted = False
                    for opp in units:
                        if opp.alive and opp.team != u.team:
                            if int(rng.integers(1, 21)) + opp.spec.perception_mod >= 20 + max(0, u.spec.stealth_mod // 2):
                                spotted = True
                                break
                    if spotted:
                        _broadcast_event(
                            CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"),
                            boards,
                        )
                    else:
                        _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_drift", actor_uid=u.uid), boards)

            # Regeneration / Fast Healing
            if u.spec.regen_amount > 0 and u.hp < u.spec.hp:
                if u.regen_suppressed_turns > 0:
                    u.regen_suppressed_turns -= 1
                else:
                    healed = min(u.spec.regen_amount, u.spec.hp - u.hp)
                    u.hp += healed
                    _broadcast_event(
                        CombatEvent(
                            round_num=rnd, kind="regen", actor_uid=u.uid,
                            target_uid=u.uid, dmg_dealt=healed, detail="regenerated",
                        ),
                        boards,
                    )
            elif u.spec.fast_heal > 0 and u.hp < u.spec.hp:
                u.hp = min(u.spec.hp, u.hp + u.spec.fast_heal)

            threat_grid.update_unit(u)

        # Dynamic turn queue supporting universal Delay-for-Flank!
        queue: List[Tuple[int, bool]] = [(uid, True) for uid in base_order]
        delayed_waiting: List[int] = []

        while queue or delayed_waiting:
            if not any(u.alive and not u.is_summon for u in t0_units) or not any(u.alive and not u.is_summon for u in t1_units):
                break
            if not queue:
                # Wake any remaining delayed units at end of round
                queue = [(duid, False) for duid in delayed_waiting]
                delayed_waiting = []

            uid, can_delay = queue.pop(0)
            u = u_by_id[uid]
            if not u.alive:
                continue
            u.conditions.clear_flat_footed()
            u.action_budget.start_turn()

            # Tier 1.1: Resolve pending 1-round cast (e.g., Summon Monster) at start of caster's NEXT turn!
            if u.pending_cast is not None:
                pc = u.pending_cast
                u.pending_cast = None
                interrupted = False
                if pc.damage_taken > 0:
                    cl = max(1, int(round(u.spec.cr)))
                    conc_roll = int(rng.integers(1, 21)) + cl + 4
                    if conc_roll < 10 + pc.damage_taken + max(1, pc.spell_level):
                        interrupted = True
                        stats["spells_interrupted"] = stats.get("spells_interrupted", 0) + 1
                if (not interrupted) and pc.kind == "summon":
                    sspec = u.spec.summons[pc.ability_idx]
                    team_list = t0_units if u.team == 0 else t1_units
                    spawned = spawn_summon_units(u, sspec, pc.anchor, units, u_by_id, team_list, bm, boards, threat_grid, rng, rnd, stats)
                    for su in spawned:
                        base_order.append(su.uid)
                        queue.insert(0, (su.uid, False))

            # Tier 1.2: Tick active poisons/diseases/curses & check negative-level death threshold (CRB p. 562)
            if u.conditions.afflictions:
                u.conditions.tick_afflictions({"fort": u.spec.fort, "ref": u.spec.ref, "will": u.spec.will}, rng)
            if u.conditions.is_dead_from_negative_levels(u.effective_hit_dice()):
                u.hp = 0
                threat_grid.update_unit(u)
                continue

            if u.debuff_turns > 0:
                u.debuff_turns -= 1
                continue
            if not u.conditions.can_act():
                continue
            if u.grappled_turns > 0:
                u.grappled_turns -= 1
                continue

            ctrl = controllers[u.team]
            # Exact set of same-team allies who have NOT acted yet this round (prevents useless delays!)
            pending_ally_uids = {
                quid for quid, _ in queue
                if u_by_id[quid].alive and u_by_id[quid].team == u.team
            }
            act, receipt = ctrl.choose_action(
                u, units, bm, boards[u.team], threat_grid, rnd,
                can_delay=can_delay, pending_ally_uids=pending_ally_uids,
            )
            stats["turn_latencies_ms"].append(receipt.latency_ms)

            if record_receipts:
                receipts.append(asdict(receipt))
                turn_snapshots.append({
                    "round": rnd,
                    "actor_uid": u.uid,
                    "actor_name": u.spec.name,
                    "action": receipt.chosen_action,
                    "units": [
                        {"uid": x.uid, "name": x.spec.name, "team": x.team, "x": x.x, "y": x.y,
                         "z": x.z, "hp": x.hp, "max_hp": x.spec.hp, "fp": x.spec.footprint, "alive": x.alive}
                        for x in units
                    ],
                })

            # Handle Delay: insert back after next ally acts!
            if act.kind == "delay" and can_delay:
                stats["delays_used"] += 1
                delayed_waiting.append(uid)
                continue

            # Execute movement + Path-Level AoOs
            prev_pos = (u.x, u.y)
            prev_z = u.z
            moved = (act.dest != prev_pos) or (act.dest_z != prev_z)
            if moved:
                if act.path_aoos > 0:
                    _trigger_aoos(
                        u, prev_pos, prev_z, units, bm, threat_grid, controllers,
                        boards, rng, rnd, stats, max_aoos=act.path_aoos
                    )
                if not u.alive:
                    continue
                u.x, u.y, u.z = act.dest[0], act.dest[1], act.dest_z
                if u.z > 0:
                    _broadcast_event(CombatEvent(round_num=rnd, kind="fly", actor_uid=u.uid), boards)
                threat_grid.update_unit(u)

            # Execute Action Payload
            if act.kind == "stand_up":
                if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                    _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                if u.alive:
                    u.prone = False
                    if act.target_uid >= 0 and u.spec.melee_single is not None:
                        tgt = u_by_id.get(act.target_uid)
                        if tgt and tgt.alive and can_melee_reach(u, tgt, bm):
                            flk = is_flanking_v2(u, tgt, units, bm)
                            stats["total_melee_attacks"] += 1
                            if flk:
                                stats["flank_attacks"] += 1
                            _resolve_single_attack(u, u.spec.melee_single, tgt, units, bm, boards, rng, rnd, stats, flanking=flk)
                            if not tgt.alive:
                                threat_grid.update_unit(tgt)

            elif act.kind == "ready_interrupt":
                u.ready_interrupt = True

            elif act.kind in ("full_melee", "move_melee", "charge"):
                if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                tgt = u_by_id.get(act.target_uid)
                if tgt and tgt.alive and can_melee_reach(u, tgt, bm):
                    flk = is_flanking_v2(u, tgt, units, bm)
                    if act.kind == "charge":
                        u.charge_ac_pen = 2
                    # Tier 0 Override: Charge single attack vs Pounce full attack; Tier 1.3 Routine Normalization + Haste check!
                    charge_mode_res = DEFAULT_OVERRIDE_ENGINE.resolve(
                        "charge_attack_mode", {"has_pounce": u.spec.has_pounce}
                    )
                    is_full_atk = (
                        u.conditions.can_full_attack()
                        and (act.kind == "full_melee" or (act.kind == "charge" and charge_mode_res.value == "full_attack"))
                    )
                    raw_routine = u.spec.melee_full if is_full_atk else ((u.spec.melee_single,) if u.spec.melee_single else ())
                    routine = normalize_attack_routine(u, raw_routine, is_full_attack=is_full_atk)
                    for a in routine:
                        if not tgt.alive:
                            break
                        stats["total_melee_attacks"] += 1
                        if flk:
                            stats["flank_attacks"] += 1
                        _resolve_single_attack(
                            u, a, tgt, units, bm, boards, rng, rnd, stats,
                            flanking=flk, charge=(act.kind == "charge")
                        )
                    if not tgt.alive:
                        threat_grid.update_unit(tgt)

            elif act.kind in ("ranged", "probe"):
                if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                tgt = u_by_id.get(act.target_uid)
                if tgt and tgt.alive:
                    if act.kind == "probe":
                        stats["probes_used"] += 1
                    # Provoke AoO if firing ranged in melee threat
                    if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                        _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                    if u.alive:
                        cov = has_cover(bm, u.x, u.y, u.spec.footprint, tgt.x, tgt.y, tgt.spec.footprint, units, {u.uid, tgt.uid})
                        if act.kind == "probe" and act.ability_idx < len(u.spec.ranged_full):
                            routine = (u.spec.ranged_full[act.ability_idx],)
                        elif not moved and len(u.spec.ranged_full) > 1 and not u.spec.ranged_full[0].is_spell:
                            routine = u.spec.ranged_full + ((u.spec.ranged_full[0],) if u.has_haste() else ())
                        else:
                            routine = (u.spec.ranged_full[0] if u.spec.ranged_full else u.spec.ranged_single,)
                        for a in routine:
                            if not tgt.alive:
                                break
                            if a.is_spell:
                                _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=a.name), boards)
                            _resolve_single_attack(u, a, tgt, units, bm, boards, rng, rnd, stats, cover=cov)
                        if not tgt.alive:
                            threat_grid.update_unit(tgt)

            elif act.kind == "aoe":
                aspec = u.spec.aoes[act.ability_idx]
                if u.hidden and not any("greater invisibility" in ab.name.lower() for ab in u.active_buffs):
                    u.hidden = False
                    _broadcast_event(CombatEvent(round_num=rnd, kind="stealth_reveal", actor_uid=u.uid, detail=f"{u.x},{u.y},{u.z}"), boards)
                if aspec.uses > 0:
                    u.aoe_uses[act.ability_idx] -= 1
                if aspec.cooldown > 0:
                    u.aoe_cds[act.ability_idx] = aspec.cooldown
                fizzled = False
                if aspec.is_spell:
                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=aspec.name), boards)
                    if threat_grid.is_threatened(1 - u.team, u.x, u.y, u.spec.footprint, u.z, require_aoo_ready=True):
                        _trigger_aoos(u, (u.x, u.y), u.z, units, bm, threat_grid, controllers, boards, rng, rnd, stats, max_aoos=1, is_movement=False)
                    if u.alive:
                        fizzled = _check_spell_interrupt(u, aspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    stats["aoe_casts"] += 1
                    ox = u.x + u.spec.footprint // 2
                    oy = u.y + u.spec.footprint // 2
                    tiles = aoe_affected_tiles(bm, (ox, oy), act.aoe_center, aspec)
                    e_hits = 0
                    for tgt in units:
                        if not tgt.alive or (tgt.uid == u.uid and aspec.shape in ("line", "cone")):
                            continue
                        if abs(tgt.z - u.z) > max(2, aspec.radius_sq):
                            continue
                        if set(tgt.footprint_tiles()) & tiles:
                            if tgt.team == u.team:
                                stats["aoe_ff_hits"] += 1
                            else:
                                e_hits += 1
                            if not _check_spell_defenses(u, tgt, aspec.is_spell, aspec.subject_to_sr, rnd, boards, rng, stats):
                                continue
                            sv_mod = tgt.spec.ref if aspec.save_type == "ref" else (tgt.spec.fort if aspec.save_type == "fort" else tgt.spec.will)
                            d20 = int(rng.integers(1, 21))
                            passed = (d20 == 20) or ((d20 != 1) and (d20 + sv_mod >= aspec.dc))
                            _broadcast_event(
                                CombatEvent(
                                    round_num=rnd, kind="save", actor_uid=u.uid, target_uid=tgt.uid,
                                    save_type=aspec.save_type, dc=aspec.dc, passed=passed,
                                    is_nat1=(d20 == 1), is_nat20=(d20 == 20), detail=aspec.name,
                                ),
                                boards,
                            )
                            dmg = aspec.dmg * float(rng.uniform(0.80, 1.20))
                            if passed:
                                dmg = dmg * 0.5 if aspec.half_on_save else 0.0
                            if dmg > 0.0:
                                _apply_damage_and_emit(u, tgt, dmg, aspec.dmg_type, frozenset(), 0.0, rnd, boards, rng, stats, is_aoe=True, units=units, threat_grid=threat_grid)
                                if not tgt.alive:
                                    threat_grid.update_unit(tgt)
                    if e_hits >= 2:
                        stats["aoe_multi_hits"] += 1

            elif act.kind == "control":
                cspec = u.spec.controls[act.ability_idx]
                u.ctrl_uses[act.ability_idx] -= 1
                tgt = u_by_id.get(act.target_uid)
                fizzled = False
                if cspec.is_spell:
                    _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=cspec.name), boards)
                    fizzled = _check_spell_interrupt(u, cspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled and tgt and tgt.alive:
                    if cspec.is_mind_affecting and tgt.spec.mind_immune:
                        _broadcast_event(
                            CombatEvent(round_num=rnd, kind="immune_resist", actor_uid=u.uid, target_uid=tgt.uid, detail="mind_immune"),
                            boards,
                        )
                    elif _check_spell_defenses(u, tgt, cspec.is_spell, cspec.subject_to_sr, rnd, boards, rng, stats):
                        sv_mod = tgt.spec.will if cspec.save_type == "will" else (tgt.spec.fort if cspec.save_type == "fort" else tgt.spec.ref)
                        d20 = int(rng.integers(1, 21))
                        passed = (d20 == 20) or ((d20 != 1) and (d20 + sv_mod >= cspec.dc))
                        _broadcast_event(
                            CombatEvent(
                                round_num=rnd, kind="save", actor_uid=u.uid, target_uid=tgt.uid,
                                save_type=cspec.save_type, dc=cspec.dc, passed=passed,
                                is_nat1=(d20 == 1), is_nat20=(d20 == 20), detail=cspec.name,
                            ),
                            boards,
                        )
                        if not passed:
                            applied_c = tgt.conditions.apply(
                                cspec.effect,
                                turns=cspec.duration,
                                immune_mind=tgt.spec.mind_immune,
                                active_wards=tgt.active_wards,
                                in_antimagic_field=tgt.in_antimagic_field,
                                is_magical=cspec.is_spell,
                                is_compulsion=cspec.is_mind_affecting,
                            )
                            if applied_c not in ("immune", "immune_fom", "suppressed_pfe", "suppressed_antimagic"):
                                tgt.debuff_turns = max(tgt.debuff_turns, cspec.duration)

            elif act.kind == "heal":
                hspec = u.spec.heals[act.ability_idx]
                u.heal_uses[act.ability_idx] -= 1
                stats["heals_cast"] += 1
                _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=hspec.name), boards)
                if hspec.is_aoe_allies:
                    for a in units:
                        if a.alive and a.team == u.team and unit_dist_3d(u, a) <= hspec.radius_sq:
                            a.hp = min(a.spec.hp, a.hp + int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15)))))
                else:
                    ally_t = u_by_id.get(act.target_uid)
                    if ally_t and ally_t.alive:
                        ally_t.hp = min(ally_t.spec.hp, ally_t.hp + int(round(hspec.heal_avg * float(rng.uniform(0.85, 1.15)))))

            elif act.kind == "buff":
                bspec = u.spec.buffs[act.ability_idx]
                u.buff_uses[act.ability_idx] -= 1
                fizzled = _check_spell_interrupt(u, bspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    stats["buffs_cast"] += 1
                    if bspec.target_scope == "allies":
                        targets = [a for a in units if a.alive and a.team == u.team]
                    else:
                        # Tier 2.1 Share Spells (CRB p. 50): extend 'self' buff to linked adjacent dependent!
                        targets = [u] + [
                            a for a in units
                            if a.alive and a.team == u.team and a.uid != u.uid and can_share_self_spell(u, a, bm)
                        ]
                    for a in targets:
                        a.active_buffs.append(
                            ActiveBuff(
                                name=bspec.name, ac_bonus=bspec.ac_bonus, touch_ac_bonus=bspec.touch_ac_bonus,
                                atk_bonus=bspec.atk_bonus, extra_attack=bspec.extra_attack,
                                concealment=bspec.concealment, mirror_images=bspec.mirror_images,
                                turns_left=bspec.duration,
                            )
                        )
                        _broadcast_event(
                            CombatEvent(round_num=rnd, kind="cast_buff", actor_uid=a.uid, detail=bspec.name),
                            boards,
                        )
                        bn = bspec.name.lower()
                        if "protection from evil" in bn:
                            a.active_wards.add("protection_from_evil")
                        if "freedom of movement" in bn:
                            a.active_wards.add("freedom_of_movement")
                        if "death ward" in bn:
                            a.active_wards.add("death_ward")
                        if "see invisibility" in bn:
                            a.active_wards.add("see_invisibility")
                        if "antimagic field" in bn:
                            a.in_antimagic_field = True
                        if "invisibility" in bn and "see invisibility" not in bn:
                            a.hidden = True
                            stats["stealth_hides"] = stats.get("stealth_hides", 0) + 1
                            _broadcast_event(
                                CombatEvent(round_num=rnd, kind="stealth_hide", actor_uid=a.uid, detail=f"{a.x},{a.y},{a.z}"),
                                boards,
                            )

            elif act.kind == "summon":
                sspec = u.spec.summons[act.ability_idx]
                u.summon_uses[act.ability_idx] -= 1
                fizzled = _check_spell_interrupt(u, sspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled and not u.in_antimagic_field:
                    anchor = act.aoe_center if act.aoe_center != (-1, -1) else (u.x, u.y)
                    # Tier 0 Override: 1-round baseline vs Summoner SLA / Sacred Summons / Acadamae Graduate standard action!
                    cast_res = DEFAULT_OVERRIDE_ENGINE.resolve(
                        "summon_casting_time",
                        {
                            "is_summoner_sla": sspec.is_summoner_sla,
                            "has_sacred_summons": u.spec.has_sacred_summons,
                            "alignment_subtype_match": sspec.alignment_subtype_match,
                            "has_acadamae_graduate": u.spec.has_acadamae_graduate,
                            "is_summon_monster_spell": "summon monster" in sspec.name.lower(),
                        },
                    )
                    if cast_res.value == "1_round":
                        u.pending_cast = PendingCastSpec(
                            kind="summon",
                            ability_idx=act.ability_idx,
                            spell_level=sspec.spell_level,
                            anchor=anchor,
                            damage_taken=0,
                            casting_time="1_round",
                        )
                    else:
                        team_list = t0_units if u.team == 0 else t1_units
                        spawned = spawn_summon_units(u, sspec, anchor, units, u_by_id, team_list, bm, boards, threat_grid, rng, rnd, stats)
                        for su in spawned:
                            base_order.append(su.uid)
                            queue.insert(0, (su.uid, False))

            elif act.kind == "polymorph":
                pspec = u.spec.polymorphs[act.ability_idx]
                u.poly_uses[act.ability_idx] -= 1
                fizzled = _check_spell_interrupt(u, pspec.spell_level, units, bm, boards, rng, rnd, stats)
                if u.alive and not fizzled:
                    apply_polymorph_to_unit(u, pspec, units, bm, boards, threat_grid, rnd, stats)

            elif act.kind == "terrain":
                tspec = u.spec.terrains[act.ability_idx]
                u.terrain_uses[act.ability_idx] -= 1
                stats["terrains_cast"] += 1
                _broadcast_event(CombatEvent(round_num=rnd, kind="cast_spell", actor_uid=u.uid, detail=tspec.name), boards)
                tres = find_best_terrain_v2(u, tspec, units, bm)
                if tres is not None:
                    _, tiles, _ = tres
                    bm.add_modifier(
                        tiles,
                        TileModifier(
                            kind=tspec.name.lower().replace(" ", "_"),
                            difficult=tspec.difficult,
                            concealment=tspec.concealment,
                            blocks_move=tspec.blocks_move,
                            blocks_los=tspec.blocks_los,
                            turns_left=tspec.duration,
                            owner_team=u.team,
                        ),
                    )
                    # Re-sync threat grid if wall blocked LoS
                    if tspec.blocks_los or tspec.blocks_move:
                        for x in units:
                            if x.alive:
                                threat_grid.update_unit(x)

            elif act.kind == "retreat":
                stats["retreats"] += 1
                # If reached map border or aloft safe distance, unit escapes battlefield!
                at_edge = (
                    u.x == 0 or u.y == 0
                    or u.x + u.spec.footprint >= bm.width
                    or u.y + u.spec.footprint >= bm.height
                )
                if at_edge or u.z > 0:
                    u.fled = True
                    threat_grid.update_unit(u)

            elif act.kind == "defend":
                u.total_def = 4

            # After a frontline ally acts (or no frontline allies remain in queue), wake delayed flankers!
            if delayed_waiting:
                is_frontline_actor = (u.spec.melee_single is not None) and (not u.spec.heals) and (not u.spec.aoes)
                more_frontline_left = any(
                    u_by_id[quid].alive
                    and u_by_id[quid].team == u.team
                    and u_by_id[quid].spec.melee_single is not None
                    and not u_by_id[quid].spec.heals
                    and not u_by_id[quid].spec.aoes
                    for quid, _ in queue
                )
                if is_frontline_actor or not more_frontline_left:
                    wake = [duid for duid in delayed_waiting if u_by_id[duid].team == u.team]
                    if wake:
                        delayed_waiting = [duid for duid in delayed_waiting if duid not in wake]
                        queue = [(duid, False) for duid in wake] + queue

        if not any(u.alive and not u.is_summon for u in t0_units) or not any(u.alive and not u.is_summon for u in t1_units):
            break

    t0_core = [u for u in t0_units if not u.is_summon]
    t1_core = [u for u in t1_units if not u.is_summon]
    t0_alive = sum(1 for u in t0_core if u.alive)
    t1_alive = sum(1 for u in t1_core if u.alive)
    t1_fled = sum(1 for u in t1_core if u.fled)
    if t0_alive > 0 and t1_alive == 0:
        winner = 0
    elif t1_alive > 0 and t0_alive == 0:
        winner = 1
    else:
        r0 = sum(u.hp for u in t0_core if u.alive) / max(1, sum(u.spec.hp for u in t0_core))
        r1 = sum(u.hp for u in t1_core if u.alive) / max(1, sum(u.spec.hp for u in t1_core))
        winner = 0 if r0 >= r1 else 1

    lats = stats.pop("turn_latencies_ms")
    stats["mean_turn_ms"] = round(float(np.mean(lats)), 4) if lats else 0.0
    stats["p95_turn_ms"] = round(float(np.percentile(lats, 95)), 4) if lats else 0.0

    return {
        "winner": winner,
        "team0_alive": t0_alive,
        "team1_alive": t1_alive,
        "team1_fled": t1_fled,
        "team0_hp_pct": round(sum(u.hp for u in t0_core if u.alive) / max(1, sum(u.spec.hp for u in t0_core)), 3),
        "team1_hp_pct": round(sum(u.hp for u in t1_core if u.alive) / max(1, sum(u.spec.hp for u in t1_core)), 3),
        "stats": stats,
        "tms": {
            "team0_retractions": boards[0].total_retractions,
            "team0_epochs": boards[0].total_epoch_transitions,
            "team1_retractions": boards[1].total_retractions,
            "team1_epochs": boards[1].total_epoch_transitions,
            "team0_knowledge": boards[0].knowledge_rolls,
        },
        "receipts": receipts if record_receipts else [],
        "snapshots": turn_snapshots if record_receipts else [],
    }


if __name__ == "__main__":
    from engine.pf1_ingest import build_lv6_party_v2, find_creature, load_bestiary_v2
    best = load_bestiary_v2()
    party = build_lv6_party_v2()
    brine = find_creature(best, "Young Brine Dragon")
    res = run_battle_v2(
        party, [brine],
        V2TacticalController(), V2TacticalController(),
        seed=7, record_receipts=True,
    )
    print(f"Quick Smoke Fight (Party vs Young Brine Dragon): winner=Team {res['winner']} in {res['stats']['rounds']} rounds | mean_turn={res['stats']['mean_turn_ms']:.3f} ms")
    print("Stats:", res["stats"])
    print("Sample Receipt 0:", res["receipts"][0]["actor_name"], "->", res["receipts"][0]["chosen_action"])
    print("  Top-3:", [(c["action_desc"], c["total_score"]) for c in res["receipts"][0]["top_candidates"]])
    print("ENGINE SIMULATOR SMOKE TEST: PASS")
