"""Tier 2.2: Parameterized Combat Maneuver & Universal Monster Rules Engine (`engine/maneuvers.py`).

Implements:
1. All 9 Core Rulebook Combat Maneuvers (CRB pp. 198-201) via ONE parameterized CMB/CMD engine:
   `grapple`, `escape_grapple`, `trip`, `bull_rush`, `disarm`, `sunder`, `dirty_trick`, `steal`,
   `reposition`, and `feint` (with AoO provocation, Improved Maneuver feats, and Tier 0 overrides).
2. Universal Monster Rules (Bestiary 1 pp. 298-305):
   `grab`, `constrict`, `swallow_whole` (including cut-free escape at `max_hp // 10`),
   `trample`, `engulf`, and `gaze` (including averting eyes 50% skip / 20% concealment).
3. Canonical UMR metadata table exportable into Rules-IR v2.3 (`universal_monster_rules.json`).
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engine.overrides import DEFAULT_OVERRIDE_ENGINE, RuleOverrideEngine
from engine.spatial import BattleMap


MANEUVER_ACTION_ORDER: Tuple[str, ...] = (
    "trip",
    "grapple",
    "bull_rush",
    "disarm",
    "dirty_trick",
    "escape_grapple",
    "hamstring",
)

MANEUVER_IMPROVED_FEAT: Dict[str, str] = {
    "grapple": "improved grapple",
    "trip": "improved trip",
    "bull_rush": "improved bull rush",
    "disarm": "improved disarm",
    "sunder": "improved sunder",
    "dirty_trick": "improved dirty trick",
    "steal": "improved steal",
    "reposition": "improved reposition",
    "overrun": "improved overrun",
    "feint": "improved feint",
}

MANEUVER_GREATER_FEAT: Dict[str, str] = {
    "grapple": "greater grapple",
    "trip": "greater trip",
    "bull_rush": "greater bull rush",
    "disarm": "greater disarm",
    "sunder": "greater sunder",
    "dirty_trick": "greater dirty trick",
    "steal": "greater steal",
    "reposition": "greater reposition",
    "overrun": "greater overrun",
}

SIZE_CMB_MOD: Dict[str, int] = {
    "Fine": -8,
    "Diminutive": -4,
    "Tiny": -2,
    "Small": -1,
    "Medium": 0,
    "Large": 1,
    "Huge": 2,
    "Gargantuan": 4,
    "Colossal": 8,
}

TINY_OR_SMALLER_SIZES = frozenset({"Fine", "Diminutive", "Tiny"})

EITR_MANEUVER_CONSOLIDATED_FEAT: Dict[str, str] = {
    "disarm": "deft maneuvers",
    "trip": "deft maneuvers",
    "feint": "deft maneuvers",
    "bull_rush": "powerful maneuvers",
    "overrun": "powerful maneuvers",
    "sunder": "powerful maneuvers",
    "hamstring": "powerful maneuvers",
    "grapple": "unarmed combatant",
}

EITR_FINESSE_WEAPON_KEYWORDS: Tuple[str, ...] = (
    "rapier", "dagger", "shortsword", "short sword", "kukri", "elven curve",
    "spiked chain", "whip", "unarmed", "punch", "kick", "claw", "bite",
    "slam", "wing", "tail", "gore", "tentacle", "talon", "sting", "sap",
    "starknife", "kama", "nunchaku", "sai", "siangham", "handaxe",
    "light hammer", "light mace", "light pick", "sickle", "finesse", "agile",
)

EITR_MAGICAL_FLIGHT_TAGS = frozenset({
    "magical_flight", "magic_flight", "supernatural_flight",
    "spell_flight", "fly_spell", "overland_flight", "air_walk",
})

WEAPON_ELIGIBLE_MANEUVERS = frozenset({"trip", "disarm", "sunder"})

SIZE_ORDER: Dict[str, int] = {
    "Fine": 0,
    "Diminutive": 1,
    "Tiny": 2,
    "Small": 3,
    "Medium": 4,
    "Large": 5,
    "Huge": 6,
    "Gargantuan": 7,
    "Colossal": 8,
}


def compute_effective_maneuver_cmb(
    base_cmb: int,
    maneuver_name: str,
    *,
    general_attack_bonus: int = 0,
    weapon_specific_bonus: int = 0,
    weapon_has_maneuver_quality: bool = False,
    uses_weapon_for_maneuver: bool = True,
    weapon_maneuver_traits: Optional[List[str]] = None,
    use_elephant_in_the_room: bool = False,
    is_finesse_weapon: bool = False,
    has_agile_combatant: bool = False,
    dex_mod: int = 0,
    str_mod: int = 0,
    eitr_feat_cmb_bonus: int = 0,
    feat_cmb_bonus: int = 0,
) -> Dict[str, Any]:
    """Compute effective CMB for a combat maneuver under PF1e CRB p. 198 / Paizo FAQ.

    Always adds `general_attack_bonus` (morale, competence, haste, flanking) and
    `feat_cmb_bonus` (Improved/Greater Maneuver +2/+2 per CRB pp. 126-128).
    Adds `weapon_specific_bonus` (enhancement, masterwork, Weapon Focus, Weapon Training)
    ONLY when `uses_weapon_for_maneuver=True` and either `maneuver_name` is in
    (`trip`, `disarm`, `sunder`) or the weapon has a matching maneuver quality.
    When `use_elephant_in_the_room=True`, applies EitR 2021 finesse/Agile Combatant Dex-to-CMB
    and consolidated maneuver feat bonuses without affecting 1PP defaults.
    """
    m = maneuver_name.strip().lower()
    if weapon_maneuver_traits is not None:
        normalized_traits = {t.strip().lower() for t in weapon_maneuver_traits if t.strip()}
        trait_matches = m in normalized_traits
    else:
        trait_matches = bool(weapon_has_maneuver_quality)
    eligible = bool(uses_weapon_for_maneuver) and ((m in WEAPON_ELIGIBLE_MANEUVERS) or trait_matches)
    applied_weapon = int(weapon_specific_bonus) if eligible else 0
    rejected_weapon = 0 if eligible else int(weapon_specific_bonus)
    dex_to_cmb_applies = bool(use_elephant_in_the_room) and (
        bool(has_agile_combatant) or (bool(is_finesse_weapon) and m in WEAPON_ELIGIBLE_MANEUVERS)
    )
    dex_bonus_delta = max(0, int(dex_mod) - int(str_mod)) if dex_to_cmb_applies else 0
    feat_bonus = int(feat_cmb_bonus) + (int(eitr_feat_cmb_bonus) if use_elephant_in_the_room else 0)
    effective_cmb = (
        int(base_cmb) + int(general_attack_bonus) + applied_weapon + dex_bonus_delta + feat_bonus
    )
    if not uses_weapon_for_maneuver:
        reason = f"weapon_not_used_for_{m}"
    elif m in WEAPON_ELIGIBLE_MANEUVERS:
        reason = "weapon_maneuver_eligible"
    elif trait_matches:
        reason = "weapon_has_maneuver_quality"
    elif rejected_weapon != 0:
        reason = f"weapon_bonus_rejected_for_{m}"
    else:
        reason = "no_weapon_bonus_supplied"
    return {
        "maneuver": m,
        "base_cmb": int(base_cmb),
        "general_attack_bonus": int(general_attack_bonus),
        "weapon_specific_bonus": int(weapon_specific_bonus),
        "weapon_has_maneuver_quality": bool(weapon_has_maneuver_quality),
        "effective_cmb": effective_cmb,
        "weapon_bonus_applied": applied_weapon,
        "weapon_bonus_rejected": rejected_weapon,
        "dex_to_cmb_applies": dex_to_cmb_applies,
        "dex_bonus_delta": dex_bonus_delta,
        "eitr_feat_cmb_bonus": feat_bonus,
        "reason": reason,
    }


@dataclass(frozen=True)
class ManeuverOutcome:
    maneuver: str
    success: bool
    provoked_aoo: bool
    roll_total: int
    target_dc: int
    margin: int
    detail: str
    pushed_squares: int = 0
    duration_rounds: int = 0
    damage_dealt: int = 0


def maneuver_margin_steps(margin: int) -> int:
    """CRB pp. 198-201 & Lean `maneuver_margin_scaling_nonneg`: 1 base step + 1 per 5 points over CMD."""
    if margin < 0:
        return 0
    return 1 + (margin // 5)


def _attacker_has_eitr_finesse_weapon(attacker: Any) -> bool:
    tags_l = {str(t).lower() for t in getattr(attacker.spec, "tags", ())}
    if tags_l & {"finesse", "finesse_weapon", "agile_weapon"}:
        return True
    ms = getattr(attacker.spec, "melee_single", None)
    if ms is None:
        return False
    if getattr(ms, "attack_kind", "") == "natural":
        return True
    nm = ms.name.lower()
    return any(kw in nm for kw in EITR_FINESSE_WEAPON_KEYWORDS)


def _is_hamstring_immune(target: Any) -> bool:
    tgt_ctype = str(getattr(target.spec, "ctype", "")).strip().lower()
    tgt_tags = {str(t).lower() for t in getattr(target.spec, "tags", ())}
    if bool(getattr(target.spec, "precision_immune", False)):
        return True
    if bool(getattr(target.spec, "is_incorporeal", False)) or bool(getattr(target.spec, "is_swarm", False)):
        return True
    if tgt_ctype in ("ooze", "construct", "undead") or "elemental" in tgt_ctype:
        return True
    if tgt_tags & {
        "ooze", "construct", "undead", "elemental", "incorporeal", "crit_immune",
        "ooze_traits", "construct_traits", "undead_traits", "elemental_traits",
    }:
        return True
    if target.conditions.immunities & {"critical_hits", "crit_immune", "precision", "precision_damage"}:
        return True
    fly_sq = int(getattr(target.spec, "fly_sq", 0))
    has_magic_flight_tag = bool(tgt_tags & EITR_MAGICAL_FLIGHT_TAGS)
    has_magic_flight_buff = any(
        any(k in ab.name.lower() for k in ("fly", "overland flight", "air walk"))
        for ab in getattr(target, "active_buffs", ())
    )
    return ((fly_sq > 0) and has_magic_flight_tag) or (
        (fly_sq > 0 or getattr(target, "z", 0) > 0) and has_magic_flight_buff
    )


def attacker_has_improved_maneuver(
    attacker: Any,
    maneuver: str,
    free_rider: bool = False,
    use_elephant_in_the_room: bool = False,
) -> bool:
    if free_rider:
        return True
    m = maneuver.strip().lower()
    feats_l = [str(f).lower() for f in attacker.spec.feats]
    req = MANEUVER_IMPROVED_FEAT.get(m, "")
    if req and any(req in f for f in feats_l):
        return True
    if use_elephant_in_the_room:
        eitr_req = EITR_MANEUVER_CONSOLIDATED_FEAT.get(m, "")
        if eitr_req and any(eitr_req in f for f in feats_l):
            return True
    return False


def _compute_raw_cmb(attacker: Any) -> Tuple[int, int, int, bool]:
    """Compute raw CMB = BAB + ability_mod + size_cmb_mod (CRB p. 198).

    Tiny, Diminutive, and Fine creatures use Dexterity in place of Strength for CMB.
    Falls back to legacy `melee_single.atk` (with size-sign adjustment) ONLY when `spec.bab` is None.
    Returns `(raw_cmb, str_mod, dex_mod, used_dex_by_size)`.
    """
    size_str = str(getattr(attacker.spec, "size", "Medium") or "Medium")
    size_cmb = SIZE_CMB_MOD.get(size_str, 0)
    str_val = getattr(attacker.spec, "str_val", None)
    dex_val = getattr(attacker.spec, "dex_val", None)
    atk_tags_l = {str(t).lower() for t in getattr(attacker.spec, "tags", ())}
    str_mod = (
        ((int(str_val) - 10) // 2)
        if str_val is not None
        else (int(attacker.spec.melee_single.str_mod) if attacker.spec.melee_single is not None else 0)
    )
    if "atk_uses_dex" in atk_tags_l and dex_val is None:
        dex_mod = str_mod
    elif dex_val is not None:
        dex_mod = (int(dex_val) - 10) // 2
    else:
        dex_mod = str_mod

    uses_tiny_dex = size_str in TINY_OR_SMALLER_SIZES
    spec_bab = getattr(attacker.spec, "bab", None)
    if spec_bab is not None:
        ab_mod = dex_mod if uses_tiny_dex else str_mod
        return (int(spec_bab) + ab_mod + size_cmb, str_mod, dex_mod, uses_tiny_dex)

    # Legacy fixture fallback when `spec.bab` is not populated (e.g., CR-only statblocks)
    if attacker.spec.melee_single is not None:
        # melee_single.atk includes size_ac_mod (= -size_cmb); convert sign to +size_cmb.
        base = int(attacker.spec.melee_single.atk) + (2 * size_cmb)
        if uses_tiny_dex:
            base += dex_mod - str_mod
        return (base, str_mod, dex_mod, uses_tiny_dex)
    return (int(round(attacker.spec.cr)) + (dex_mod if uses_tiny_dex else str_mod) + size_cmb, str_mod, dex_mod, uses_tiny_dex)


def _grapple_exempt_attack_penalty(attacker: Any, maneuver: str) -> int:
    """CRB p. 567: Grappled -2 attack penalty does NOT apply to grapple or escape_grapple checks."""
    atk_pen = int(attacker.conditions.combat_penalties()["attack"])
    if maneuver in ("grapple", "escape_grapple") and ("grappled" in attacker.conditions.active_set()):
        atk_pen += 2
    return atk_pen


def resolve_combat_maneuver(
    attacker: Any,
    target: Any,
    maneuver: str,
    rng: np.random.Generator,
    bmap: Optional[BattleMap] = None,
    units: Optional[List[Any]] = None,
    cmb_bonus: int = 0,
    free_rider: bool = False,
    dirty_trick_condition: str = "blinded",
    sunder_dmg: float = 12.0,
    item_hardness: int = 5,
    item_hp: int = 10,
    bluff_mod: Optional[int] = None,
    sense_motive_mod: int = 0,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
    weapon_specific_bonus: int = 0,
    weapon_has_maneuver_quality: bool = False,
    weapon_maneuver_traits: Optional[List[str]] = None,
    is_maintain: bool = False,
    use_elephant_in_the_room: bool = False,
    is_finesse_weapon: Optional[bool] = None,
    is_aoo: bool = False,
    uses_weapon_for_maneuver: bool = True,
) -> ManeuverOutcome:
    """Execute any of the PF1e Combat Maneuvers (including Overrun and optional EitR Hamstring) with CRB pp. 198-201 rules and Tier 0 overrides."""
    m = maneuver.strip().lower()
    provokes = not attacker_has_improved_maneuver(
        attacker, m, free_rider=free_rider, use_elephant_in_the_room=use_elephant_in_the_room
    )

    # Feint uses Bluff vs max(10 + BAB + Wis, 10 + Sense Motive), does NOT provoke AoO (CRB p. 195, 201)
    if m == "feint":
        tgt_int = getattr(target.spec, "int_val", 10)
        is_mindless = bool(getattr(target.spec, "is_mindless", False)) or (
            tgt_int is not None and int(tgt_int) <= 0
        )
        if is_mindless:
            return ManeuverOutcome("feint", False, False, 0, 0, 0, "feint_immune_mindless")
        tgt_ctype = str(getattr(target.spec, "ctype", "humanoid")).strip().lower()
        feint_pen = 0
        if tgt_int is not None and int(tgt_int) in (1, 2):
            feint_pen = -8
        elif tgt_ctype != "humanoid":
            feint_pen = -4
        b_mod = (bluff_mod if bluff_mod is not None else max(0, int(round(attacker.spec.cr)) + 4)) + feint_pen
        tgt_bab = (
            int(target.spec.bab)
            if getattr(target.spec, "bab", None) is not None
            else max(1, int(round(target.spec.cr * 0.75)))
        )
        tgt_wis = ((target.spec.wis_val or 10) - 10) // 2
        dc = max(10 + tgt_bab + tgt_wis, 10 + sense_motive_mod)
        d20 = int(rng.integers(1, 21))
        total = d20 + b_mod
        ok = total >= dc
        if ok:
            # CRB p. 201: Feint denies Dex to AC against attacker's next melee attack only (NOT full flat-footed!)
            target.__dict__["feinted_by_uid"] = getattr(attacker, "uid", 0)
        return ManeuverOutcome("feint", ok, False, total, dc, total - dc, "feint_denied_dex" if ok else "feint_failed")

    # Escape Grapple (CRB p. 199): Freedom of Movement escapes automatically!
    if m == "escape_grapple":
        has_fom = ("freedom_of_movement" in attacker.active_wards) and not attacker.in_antimagic_field
        fom_res = override_engine.resolve("movement_impediment_applies", {"target_has_fom": has_fom, "effect_tag": "grappled"})
        if fom_res.status == "RESOLVED" and not fom_res.value:
            attacker.grappled_turns = 0
            attacker.conditions.durations.pop("grappled", None)
            attacker.conditions.durations.pop("pinned", None)
            target.grappled_turns = 0
            target.conditions.durations.pop("grappled", None)
            return ManeuverOutcome("escape_grapple", True, False, 99, 0, 99, "escaped_via_freedom_of_movement")
        raw_esc_cmb, _, _, _ = _compute_raw_cmb(attacker)
        atk_cmb = raw_esc_cmb + cmb_bonus + _grapple_exempt_attack_penalty(attacker, "escape_grapple")
        dc = target.spec.cmd + target.conditions.combat_penalties()["ac"]
        d20 = int(rng.integers(1, 21))
        total = d20 + atk_cmb
        ok = (d20 == 20) or ((d20 != 1) and total >= dc)
        if ok:
            attacker.grappled_turns = 0
            attacker.conditions.durations.pop("grappled", None)
            attacker.conditions.durations.pop("pinned", None)
            target.grappled_turns = 0
            target.conditions.durations.pop("grappled", None)
        return ManeuverOutcome("escape_grapple", ok, False, total, dc, total - dc, "escaped" if ok else "still_grappled")

    # Standard CMB vs CMD check (CRB p. 198): BAB + ability_mod (Dex if Tiny or smaller) + size_cmb_mod
    raw_cmb, str_mod, dex_mod, used_tiny_dex = _compute_raw_cmb(attacker)
    atk_feats_l = [str(f).lower() for f in getattr(attacker.spec, "feats", ())]
    atk_tags_l = {str(t).lower() for t in getattr(attacker.spec, "tags", ())}
    tgt_feats_l = [str(f).lower() for f in getattr(target.spec, "feats", ())]

    # CRB pp. 126-128: Improved Maneuver (+2 CMB / +2 CMD) and Greater Maneuver (+2 CMB) apply in Paizo 1PP;
    # EitR 2021 consolidated feats (Deft/Powerful Maneuvers, Unarmed Combatant) replace Improved Maneuver +2/+2.
    feat_cmb_bonus = 0
    feat_cmd_bonus = 0
    eitr_feat_cmb_bonus = 0
    eitr_feat_cmd_bonus = 0
    imp_req = MANEUVER_IMPROVED_FEAT.get(m, "")
    grt_req = MANEUVER_GREATER_FEAT.get(m, "")
    has_1pp_imp_atk = bool(imp_req) and any(imp_req in f for f in atk_feats_l)
    has_1pp_grt_atk = bool(grt_req) and any(grt_req in f for f in atk_feats_l)
    has_1pp_imp_tgt = bool(imp_req) and any(imp_req in f for f in tgt_feats_l)

    has_agile_combatant = False
    eff_finesse = False
    if use_elephant_in_the_room:
        has_eitr_imp_atk = False
        has_eitr_imp_tgt = False
        if m in ("disarm", "trip") and any("deft maneuvers" in f for f in atk_feats_l):
            has_eitr_imp_atk = True
        if m in ("bull_rush", "overrun", "sunder", "hamstring") and any("powerful maneuvers" in f for f in atk_feats_l):
            has_eitr_imp_atk = True
        if m == "grapple" and any("unarmed combatant" in f for f in atk_feats_l):
            has_eitr_imp_atk = True
        if has_eitr_imp_atk or has_1pp_imp_atk:
            eitr_feat_cmb_bonus += 2
        if has_1pp_grt_atk or (m == "hamstring" and any("greater hamstring" in f for f in atk_feats_l)):
            eitr_feat_cmb_bonus += 2
        if m in ("disarm", "trip") and any("deft maneuvers" in f for f in tgt_feats_l):
            has_eitr_imp_tgt = True
        if m in ("bull_rush", "overrun", "sunder", "hamstring") and any("powerful maneuvers" in f for f in tgt_feats_l):
            has_eitr_imp_tgt = True
        if m == "grapple" and any("unarmed combatant" in f for f in tgt_feats_l):
            has_eitr_imp_tgt = True
        if has_eitr_imp_tgt or has_1pp_imp_tgt:
            eitr_feat_cmd_bonus += 2
        has_agile_combatant = (
            any("agile combatant" in f or "agile maneuvers" in f for f in atk_feats_l)
            or ("agile_combatant" in atk_tags_l)
        )
        eff_finesse = _attacker_has_eitr_finesse_weapon(attacker) if is_finesse_weapon is None else bool(is_finesse_weapon)
    else:
        if has_1pp_imp_atk:
            feat_cmb_bonus += 2
        if has_1pp_grt_atk:
            feat_cmb_bonus += 2
        if has_1pp_imp_tgt:
            feat_cmd_bonus += 2

    # Avoid double-adding Dex delta if Tiny/Dim/Fine already used Dex for raw CMB
    eff_str_for_delta = dex_mod if used_tiny_dex else str_mod

    cmb_info = compute_effective_maneuver_cmb(
        raw_cmb,
        m,
        general_attack_bonus=cmb_bonus,
        weapon_specific_bonus=weapon_specific_bonus,
        weapon_has_maneuver_quality=weapon_has_maneuver_quality,
        weapon_maneuver_traits=weapon_maneuver_traits,
        use_elephant_in_the_room=use_elephant_in_the_room,
        is_finesse_weapon=eff_finesse,
        has_agile_combatant=has_agile_combatant,
        dex_mod=dex_mod,
        str_mod=eff_str_for_delta,
        eitr_feat_cmb_bonus=eitr_feat_cmb_bonus,
        feat_cmb_bonus=feat_cmb_bonus,
        uses_weapon_for_maneuver=uses_weapon_for_maneuver,
    )
    base_cmb = cmb_info["effective_cmb"]
    atk_pen_eff = _grapple_exempt_attack_penalty(attacker, m)
    tgt_pens = target.conditions.combat_penalties()

    # Grapple free-hand penalty (CRB p. 199): -4 without TWO free hands unless attacker has Grab
    # Also +5 circumstance bonus when maintaining a grapple (is_maintain=True)
    grapple_hand_pen = 0
    grapple_maintain_bonus = 0
    if m == "grapple":
        has_grab = bool(getattr(attacker.spec, "has_grab", False)) or free_rider
        budget = getattr(attacker, "action_budget", None)
        free_hand_avail = bool(getattr(budget, "free_hand_available", True)) if budget is not None else True
        occ_limbs = {str(x).lower() for x in getattr(attacker.spec, "occupied_limbs", ())}
        occ_hands = {x for x in occ_limbs if "hand" in x}
        if not has_grab and ((not free_hand_avail) or ("both_hands" in occ_limbs) or (len(occ_hands) >= 1)):
            grapple_hand_pen = -4
        if is_maintain:
            grapple_maintain_bonus = 5

    # Disarm unarmed penalty (CRB p. 199): -4 when attempting disarm while unarmed
    disarm_unarmed_pen = 0
    is_unarmed_disarm = False
    if m == "disarm":
        ms = getattr(attacker.spec, "melee_single", None)
        is_unarmed_disarm = (
            (not uses_weapon_for_maneuver)
            or (ms is None)
            or (getattr(ms, "attack_kind", "manufactured") != "manufactured")
            or ("unarmed" in str(getattr(ms, "name", "")).lower())
        )
        if is_unarmed_disarm:
            disarm_unarmed_pen = -4

    # Trip stability bonus (CRB p. 199): +2 CMD per extra leg beyond 2 (+4 for quadrupeds)
    trip_stability_bonus = 0
    if m == "trip":
        tgt_tags = {str(t).lower() for t in getattr(target.spec, "tags", ())}
        legs = getattr(target.spec, "legs", None)
        if legs is not None and int(legs) > 2:
            trip_stability_bonus = 2 * (int(legs) - 2)
        elif "quadruped" in tgt_tags or "4_legs" in tgt_tags:
            trip_stability_bonus = 4

    dc = max(5, target.spec.cmd + tgt_pens["ac"] + trip_stability_bonus + feat_cmd_bonus + eitr_feat_cmd_bonus)
    d20 = int(rng.integers(1, 21))
    total = d20 + base_cmb + atk_pen_eff + grapple_hand_pen + grapple_maintain_bonus + disarm_unarmed_pen
    ok = (d20 == 20) or ((d20 != 1) and total >= dc)
    margin = total - dc

    # Bestiary 1 p. 301: Incorporeal creatures cannot be tripped, grappled, or physically manipulated
    if bool(getattr(target.spec, "is_incorporeal", False)):
        return ManeuverOutcome(m, False, provokes, total, dc, margin, "immune_incorporeal")

    if m == "grapple":
        if not ok:
            return ManeuverOutcome("grapple", False, provokes, total, dc, margin, "grapple_failed")
        applied = target.conditions.apply(
            "grappled", turns=2, active_wards=target.active_wards,
            in_antimagic_field=target.in_antimagic_field, is_magical=False,
            override_engine=override_engine,
            is_maintain=is_maintain,
        )
        if applied == "immune_fom":
            return ManeuverOutcome("grapple", False, provokes, total, dc, margin, "blocked_by_freedom_of_movement")
        target.grappled_turns = max(target.grappled_turns, 2)
        # CRB p. 199: Both grappler and target gain the grappled condition
        attacker.conditions.apply(
            "grappled", turns=2, active_wards=attacker.active_wards,
            in_antimagic_field=attacker.in_antimagic_field, is_magical=False,
            override_engine=override_engine,
            is_maintain=False,
        )
        attacker.grappled_turns = max(attacker.grappled_turns, 2)
        return ManeuverOutcome("grapple", True, provokes, total, dc, margin, f"applied_{applied}", duration_rounds=2)

    if m == "trip":
        atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
        tgt_sz = SIZE_ORDER.get(getattr(target.spec, "size", "Medium"), 4)
        if tgt_sz - atk_sz > 1:
            return ManeuverOutcome("trip", False, provokes, total, dc, margin, "trip_target_too_large")
        tgt_tags = {str(t).lower() for t in getattr(target.spec, "tags", ())}
        tgt_ctype = str(getattr(target.spec, "ctype", "")).strip().lower()
        fly_sq = int(getattr(target.spec, "fly_sq", 0))
        land_sq = int(getattr(target.spec, "land_sq", 0))
        is_flying = (target.z > 0) or ("flying" in tgt_tags) or (fly_sq > 0 and land_sq == 0 and not getattr(target, "prone", False))
        is_legless_or_ooze = (tgt_ctype == "ooze") or ("trip_immune" in tgt_tags) or ("legless" in tgt_tags) or (getattr(target.spec, "legs", None) == 0)
        if is_flying or is_legless_or_ooze:
            return ManeuverOutcome("trip", False, provokes, total, dc, margin, "immune_flying_or_legless")
        if ok:
            target.prone = True
            target.conditions.apply("prone", turns=2, is_magical=False)
            return ManeuverOutcome("trip", True, provokes, total, dc, margin, "tripped_prone")
        # CRB p. 201: Failing a trip attempt by 10 or more knocks the attacker prone
        if margin <= -10:
            has_trip_wpn = bool(weapon_has_maneuver_quality) or (
                weapon_maneuver_traits is not None and any(str(t).strip().lower() == "trip" for t in weapon_maneuver_traits)
            )
            if has_trip_wpn:
                return ManeuverOutcome("trip", False, provokes, total, dc, margin, "trip_failed_drop_weapon")
            attacker.prone = True
            attacker.conditions.apply("prone", turns=2, is_magical=False)
            return ManeuverOutcome("trip", False, provokes, total, dc, margin, "trip_failed_attacker_prone")
        return ManeuverOutcome("trip", False, provokes, total, dc, margin, "trip_failed")

    if m in ("bull_rush", "reposition"):
        atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
        tgt_sz = SIZE_ORDER.get(getattr(target.spec, "size", "Medium"), 4)
        if tgt_sz - atk_sz > 1:
            return ManeuverOutcome(m, False, provokes, total, dc, margin, f"{m}_target_too_large", pushed_squares=0)
        if not ok:
            return ManeuverOutcome(m, False, provokes, total, dc, margin, f"{m}_failed")
        steps = maneuver_margin_steps(margin)
        pushed = 0
        if bmap is not None:
            dx = 1 if target.x > attacker.x else (-1 if target.x < attacker.x else 0)
            dy = 1 if target.y > attacker.y else (-1 if target.y < attacker.y else 0)
            if dx == 0 and dy == 0:
                dx = 1
            occ = set()
            for u in (units or []):
                if u.alive and u.uid != target.uid and u.z == target.z:
                    occ.update(u.footprint_tiles())
            for _ in range(steps):
                nx, ny = target.x + dx, target.y + dy
                fp = target.spec.footprint
                if nx < 0 or ny < 0 or nx + fp > bmap.width or ny + fp > bmap.height:
                    break
                if bmap.footprint_blocked(nx, ny, fp):
                    break
                if {(nx + ix, ny + iy) for ix in range(fp) for iy in range(fp)} & occ:
                    break
                target.x, target.y = nx, ny
                pushed += 1
        else:
            pushed = steps
        return ManeuverOutcome(m, True, provokes, total, dc, margin, f"{m}_moved_{pushed}_sq", pushed_squares=pushed)

    if m == "disarm":
        if ok:
            target.conditions.apply("disarmed", turns=2, is_magical=False)
            return ManeuverOutcome("disarm", True, provokes, total, dc, margin, "disarmed_weapon", duration_rounds=2)
        # CRB p. 199: Failing a disarm check by 10 or more drops the attacker's own weapon
        if margin <= -10 and not is_unarmed_disarm:
            attacker.conditions.apply("disarmed", turns=2, is_magical=False)
            attacker.disarmed_turns = max(getattr(attacker, "disarmed_turns", 0), 2)
            return ManeuverOutcome("disarm", False, provokes, total, dc, margin, "disarm_failed_self_dropped", duration_rounds=0)
        return ManeuverOutcome("disarm", False, provokes, total, dc, margin, "disarm_failed", duration_rounds=0)

    if m == "sunder":
        if not ok:
            return ManeuverOutcome("sunder", False, provokes, total, dc, margin, "sunder_failed")
        # CRB p. 154: Adamantine weapons bypass hardness < 20
        ms_sunder = getattr(attacker.spec, "melee_single", None)
        sunder_mats = {str(x).strip().lower() for x in getattr(ms_sunder, "materials", ())} if ms_sunder is not None else set()
        eff_hardness = 0 if ("adamantine" in sunder_mats and int(item_hardness) < 20) else int(item_hardness)
        net_dmg = max(0, int(round(sunder_dmg)) - eff_hardness)
        # CRB p. 175: Broken when remaining HP is at or below half full HP (remaining_hp <= item_hp // 2)
        remaining_hp = max(0, int(item_hp) - net_dmg)
        broken = (int(item_hp) > 0) and (remaining_hp <= (int(item_hp) // 2))
        destroyed = net_dmg >= int(item_hp)
        state = "destroyed" if destroyed else ("broken" if broken else "damaged")
        if broken:
            target.conditions.apply("sundered_gear", turns=99, is_magical=False)
        return ManeuverOutcome("sunder", True, provokes, total, dc, margin, f"sunder_{state}", damage_dealt=net_dmg)

    if m == "dirty_trick":
        if not ok:
            return ManeuverOutcome("dirty_trick", False, provokes, total, dc, margin, "dirty_trick_failed")
        dur = maneuver_margin_steps(margin)
        cond = dirty_trick_condition if dirty_trick_condition in ("blinded", "dazzled", "deafened", "entangled", "shaken", "sickened") else "blinded"
        applied = target.conditions.apply(cond, turns=dur, active_wards=target.active_wards, in_antimagic_field=target.in_antimagic_field, is_magical=False)
        if applied in ("immune", "immune_fom", "suppressed_antimagic", "suppressed_pfe"):
            return ManeuverOutcome("dirty_trick", False, provokes, total, dc, margin, f"dirty_trick_{applied}", duration_rounds=0)
        return ManeuverOutcome("dirty_trick", True, provokes, total, dc, margin, f"dirty_trick_{applied}", duration_rounds=dur)

    if m == "steal":
        return ManeuverOutcome("steal", ok, provokes, total, dc, margin, "stole_item" if ok else "steal_failed")

    if m == "hamstring" and use_elephant_in_the_room:
        atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
        tgt_sz = SIZE_ORDER.get(getattr(target.spec, "size", "Medium"), 4)
        max_size_diff = 2 if any("scorpion stance" in f for f in atk_feats_l) else 1
        if tgt_sz - atk_sz > max_size_diff:
            return ManeuverOutcome("hamstring", False, provokes, total, dc, margin, "hamstring_target_too_large")
        if _is_hamstring_immune(target):
            return ManeuverOutcome("hamstring", False, provokes, total, dc, margin, "immune_crit_or_magical_flight")
        if not ok:
            return ManeuverOutcome("hamstring", False, provokes, total, dc, margin, "hamstring_failed")
        dur = maneuver_margin_steps(margin)
        applied = target.conditions.apply(
            "entangled",
            turns=dur,
            active_wards=target.active_wards,
            in_antimagic_field=target.in_antimagic_field,
            is_magical=False,
            override_engine=override_engine,
        )
        if applied in ("immune", "immune_fom", "suppressed_antimagic", "suppressed_pfe"):
            return ManeuverOutcome("hamstring", False, provokes, total, dc, margin, f"hamstring_{applied}", duration_rounds=0)
        has_greater_hamstring = (
            any("greater hamstring" in f for f in atk_feats_l)
            or ("greater_hamstring" in atk_tags_l)
        )
        if has_greater_hamstring:
            target.__dict__["hamstrung_blocks_5ft_step"] = True
            if is_aoo:
                target.__dict__["hamstrung_aoo_stop_turn"] = True
        detail = "hamstrung_entangled_greater" if has_greater_hamstring else "hamstrung_entangled"
        return ManeuverOutcome("hamstring", True, provokes, total, dc, margin, detail, duration_rounds=dur)

    if m == "overrun":
        atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
        tgt_sz = SIZE_ORDER.get(getattr(target.spec, "size", "Medium"), 4)
        max_size_diff = 2 if (use_elephant_in_the_room and any("scorpion stance" in f for f in atk_feats_l)) else 1
        if tgt_sz - atk_sz > max_size_diff:
            return ManeuverOutcome("overrun", False, provokes, total, dc, margin, "overrun_target_too_large")
        if not ok:
            return ManeuverOutcome("overrun", False, provokes, total, dc, margin, "overrun_failed")
        if margin >= 5:
            target.prone = True
            target.conditions.apply("prone", turns=2, is_magical=False)
        return ManeuverOutcome(
            "overrun", True, provokes, total, dc, margin,
            "overrun_knocked_prone" if margin >= 5 else "overrun_passed_through",
        )

    return ManeuverOutcome(m, False, provokes, total, dc, margin, f"unknown_maneuver_{m}")


# ============================================================================
# Tier 2.2: Universal Monster Rules (Bestiary 1 pp. 298-305)
# ============================================================================

def _apply_umr_damage(
    attacker: Any,
    target: Any,
    raw_dmg: float,
    rng: np.random.Generator,
    *,
    dmg_type: str = "bludgeoning",
    is_aoe: bool = False,
) -> int:
    """Route UMR damage cleanly through `engine.sim._apply_damage_and_emit` (DR/ER/Incorporeal/Swarm/Temp HP)."""
    if raw_dmg <= 0.0 or not target.alive:
        return 0
    from engine.sim import _apply_damage_and_emit

    ms = getattr(attacker.spec, "melee_single", None)
    mats = getattr(ms, "materials", frozenset()) if ms is not None else frozenset()
    stats: Dict[str, Any] = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
    return _apply_damage_and_emit(
        attacker,
        target,
        raw_dmg,
        dmg_type,
        mats,
        0.0,
        1,
        {},
        rng,
        stats,
        is_aoe=is_aoe,
        is_spell=False,
    )


def resolve_umr_grab_and_constrict(
    attacker: Any,
    target: Any,
    rng: np.random.Generator,
    constrict_dmg: float = 0.0,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
    max_size_diff: int = 0,
) -> Tuple[ManeuverOutcome, int]:
    """Bestiary 1 pp. 299, 301: Grab grants free +4 CMB grapple on hit against same-size or smaller targets;
    Constrict deals automatic bludgeoning damage routed through DR/Incorporeal/Temp HP (blocked by FoM!)."""
    atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
    tgt_sz = SIZE_ORDER.get(getattr(target.spec, "size", "Medium"), 4)
    if tgt_sz - atk_sz > int(max_size_diff):
        return (ManeuverOutcome("grapple", False, False, 0, 0, 0, "grab_target_too_large"), 0)
    out = resolve_combat_maneuver(attacker, target, "grapple", rng, cmb_bonus=4, free_rider=True, override_engine=override_engine)
    c_dealt = 0
    if out.success and constrict_dmg > 0 and target.alive:
        c_dealt = _apply_umr_damage(attacker, target, float(constrict_dmg), rng, dmg_type="bludgeoning")
    return (out, c_dealt)


def resolve_umr_swallow_whole(
    attacker: Any,
    target: Any,
    rng: np.random.Generator,
    swallow_dmg: float = 16.0,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
    dmg_type: str = "bludgeoning",
) -> Dict[str, Any]:
    """Bestiary 1 p. 304: Requires target already grappled and at least one size smaller than attacker.
    Swallowed target takes roundly damage (routed through DR/ER/Temp HP) and can cut free at max_hp // 10."""
    atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
    tgt_sz = SIZE_ORDER.get(getattr(target.spec, "size", "Medium"), 4)
    if tgt_sz >= atk_sz:
        return {"swallowed": False, "reason": "target_too_large_for_swallow_whole", "damage": 0, "cut_free_hp": 0}
    if target.grappled_turns <= 0 and target.conditions.grapple_level() == "none":
        return {"swallowed": False, "reason": "target_not_grappled", "damage": 0, "cut_free_hp": 0}
    out = resolve_combat_maneuver(attacker, target, "grapple", rng, cmb_bonus=0, free_rider=True, override_engine=override_engine)
    if not out.success:
        return {"swallowed": False, "reason": out.detail, "damage": 0, "cut_free_hp": 0}
    dmg = _apply_umr_damage(attacker, target, float(swallow_dmg), rng, dmg_type=dmg_type)
    target.conditions.apply("swallowed", turns=4, active_wards=target.active_wards, in_antimagic_field=target.in_antimagic_field, is_magical=False)
    cut_hp = max(1, attacker.spec.hp // 10)
    return {"swallowed": True, "reason": "swallowed_whole", "damage": dmg, "cut_free_hp": cut_hp}


def resolve_umr_trample(
    attacker: Any,
    targets: List[Any],
    rng: np.random.Generator,
    trample_dmg: float,
    dc: int,
) -> List[Dict[str, Any]]:
    """Bestiary 1 p. 305: Full-round movement over strictly smaller creatures; Reflex half (floor + Evasion)."""
    from engine.sim import apply_reflex_evasion_multiplier

    atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
    results: List[Dict[str, Any]] = []
    for t in targets:
        if not t.alive:
            continue
        tgt_sz = SIZE_ORDER.get(getattr(t.spec, "size", "Medium"), 4)
        if tgt_sz >= atk_sz:
            results.append({"target_uid": t.uid, "saved": False, "damage": 0, "reason": "target_too_large_for_trample"})
            continue
        if bool(getattr(t.spec, "is_incorporeal", False)):
            results.append({"target_uid": t.uid, "saved": False, "damage": 0, "reason": "immune_incorporeal"})
            continue
        d20 = int(rng.integers(1, 21))
        sv = d20 + t.spec.ref + t.conditions.combat_penalties()["ref"]
        passed = (d20 == 20) or ((d20 != 1) and sv >= dc)
        mult = apply_reflex_evasion_multiplier(t, passed, half_on_save=True)
        pre_mit = math.floor(float(trample_dmg) * mult)
        dmg = _apply_umr_damage(attacker, t, float(pre_mit), rng, dmg_type="bludgeoning", is_aoe=True) if pre_mit > 0 else 0
        results.append({"target_uid": t.uid, "saved": passed, "damage": dmg})
    return results


def resolve_umr_engulf(
    attacker: Any,
    targets: List[Any],
    rng: np.random.Generator,
    dc: int,
    engulf_dmg: float = 10.0,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
    dmg_type: str = "acid",
) -> List[Dict[str, Any]]:
    """Bestiary 1 p. 300: Standard action move over strictly smaller targets; Reflex negates or pinned + damage."""
    atk_sz = SIZE_ORDER.get(getattr(attacker.spec, "size", "Medium"), 4)
    results: List[Dict[str, Any]] = []
    for t in targets:
        if not t.alive:
            continue
        tgt_sz = SIZE_ORDER.get(getattr(t.spec, "size", "Medium"), 4)
        if tgt_sz >= atk_sz:
            results.append({"target_uid": t.uid, "engulfed": False, "reason": "target_too_large_for_engulf", "damage": 0})
            continue
        if bool(getattr(t.spec, "is_incorporeal", False)):
            results.append({"target_uid": t.uid, "engulfed": False, "reason": "immune_incorporeal", "damage": 0})
            continue
        has_fom = ("freedom_of_movement" in t.active_wards) and not t.in_antimagic_field
        fom_res = override_engine.resolve("movement_impediment_applies", {"target_has_fom": has_fom, "effect_tag": "pinned"})
        if fom_res.status == "RESOLVED" and not fom_res.value:
            results.append({"target_uid": t.uid, "engulfed": False, "reason": "immune_fom", "damage": 0})
            continue
        d20 = int(rng.integers(1, 21))
        sv = d20 + t.spec.ref + t.conditions.combat_penalties()["ref"]
        passed = (d20 == 20) or ((d20 != 1) and sv >= dc)
        if passed:
            results.append({"target_uid": t.uid, "engulfed": False, "reason": "reflex_saved", "damage": 0})
        else:
            dmg = _apply_umr_damage(attacker, t, float(engulf_dmg), rng, dmg_type=dmg_type)
            t.grappled_turns = max(t.grappled_turns, 2)
            t.conditions.apply("pinned", turns=2, is_magical=False)
            results.append({"target_uid": t.uid, "engulfed": True, "reason": "engulfed", "damage": dmg})
    return results


def resolve_umr_gaze(
    attacker: Any,
    target: Any,
    rng: np.random.Generator,
    dc: int,
    save_type: str = "fort",
    effect_condition: str = "paralyzed",
    averting_eyes: bool = False,
    blindfolded: bool = False,
    is_compulsion: bool = False,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
) -> Dict[str, Any]:
    """Bestiary 1 p. 300: Passive gaze within 30 ft; blindfolded/sightless avoids gaze (50% concealment),
    averting eyes gives 50% chance to skip save (20% concealment)."""
    eff_imm = target.conditions._effective_immunities()
    if eff_imm & {"gaze", "sight", "visual"}:
        return {"affected": False, "reason": "immune_gaze", "concealment_penalty": 0.0}
    if blindfolded or "blinded" in target.conditions.active_set():
        return {"affected": False, "reason": "blinded_or_blindfolded", "concealment_penalty": 0.50}
    if averting_eyes and float(rng.random()) < 0.50:
        return {"affected": False, "reason": "averted_eyes", "concealment_penalty": 0.20}
    st = save_type.strip().lower()
    if st == "fort":
        mod = target.spec.fort
        sv_pen = target.conditions.combat_penalties()["fort"]
    elif st == "ref":
        mod = target.spec.ref
        sv_pen = target.conditions.combat_penalties()["ref"]
    else:
        mod = target.spec.will
        sv_pen = target.conditions.combat_penalties()["will"]
    d20 = int(rng.integers(1, 21))
    sv = d20 + mod + sv_pen
    passed = (d20 == 20) or ((d20 != 1) and sv >= dc)
    if passed:
        return {"affected": False, "reason": "saved", "concealment_penalty": 0.20 if averting_eyes else 0.0}
    eff_compulsion = bool(is_compulsion) or (effect_condition.strip().lower() in ("confused", "dominated", "charmed", "fascinated"))
    applied = target.conditions.apply(
        effect_condition, turns=3, active_wards=target.active_wards,
        in_antimagic_field=target.in_antimagic_field, is_magical=True,
        is_compulsion=eff_compulsion,
        override_engine=override_engine,
    )
    return {
        "affected": applied not in ("immune", "immune_fom", "suppressed_antimagic", "suppressed_pfe"),
        "reason": applied,
        "concealment_penalty": 0.20 if averting_eyes else 0.0,
    }


UNIVERSAL_MONSTER_RULES_IR: List[Dict[str, Any]] = [
    {"id": "umr:grab", "name": "Grab", "source": "Bestiary 1 p. 301", "original_book_verified": False, "mechanic": "Free +4 CMB grapple check on melee hit; blocked by Freedom of Movement."},
    {"id": "umr:constrict", "name": "Constrict", "source": "Bestiary 1 p. 299", "original_book_verified": False, "mechanic": "Automatic bludgeoning damage on successful grapple check."},
    {"id": "umr:swallow_whole", "name": "Swallow Whole", "source": "Bestiary 1 p. 304", "original_book_verified": False, "mechanic": "Swallows already-grappled smaller foe; deals roundly damage; cut free at 10% max HP."},
    {"id": "umr:trample", "name": "Trample", "source": "Bestiary 1 p. 305", "original_book_verified": False, "mechanic": "Full-round move over smaller targets; Reflex half DC 10 + HD/2 + Str or AoO at -4."},
    {"id": "umr:engulf", "name": "Engulf", "source": "Bestiary 1 p. 300", "original_book_verified": False, "mechanic": "Standard-action move over smaller targets; Reflex negates or pinned + damage; Freedom of Movement bypasses pin."},
    {"id": "umr:gaze", "name": "Gaze", "source": "Bestiary 1 p. 300", "original_book_verified": False, "mechanic": "30-ft passive save; averting eyes gives 50% save skip (20% concealment); blindfolded skips save (50% concealment)."},
    {"id": "umr:pounce", "name": "Pounce", "source": "Bestiary 1 p. 302", "original_book_verified": False, "mechanic": "Tier-0 Feat/UMR override: full attack at the end of a Charge."},
    {"id": "umr:energy_drain", "name": "Energy Drain", "source": "Bestiary 1 p. 300", "original_book_verified": False, "mechanic": "Inflicts negative levels (-1 all rolls, -5 HP/lvl, death at HD); blocked by Death Ward."},
    {"id": "umr:swarm_traits", "name": "Swarm Traits", "source": "Bestiary 1 p. 315", "original_book_verified": False, "mechanic": "Weapon damage immunity; +50% damage from AoE spells."},
    {"id": "umr:incorporeal", "name": "Incorporeal", "source": "Bestiary 1 p. 301", "original_book_verified": False, "mechanic": "Immune to nonmagical attacks; 50% damage from magic weapons/spells; 100% from Force or Ghost Touch."},
]
