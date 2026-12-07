"""Tier 2.1: Generalized Dependent-Unit, Controller-Link & Fail-Loud Template Framework (`engine/dependents.py`).

Unifies all PF1e multi-body dependent classes under ONE typed `DependentLink` architecture:
- Summoner / Unchained Summoner / Master Summoner + Eidolon (`APG` pp. 54-62, `PZO1131` p. 25, `UM` p. 80)
- Synthesist Summoner fused temporary HP pool & Dismissal unfusing (`UM` p. 80)
- Druid / Ranger / Hunter + Animal Companion (`CRB` pp. 50-53, `ACG` p. 27 Hunter Tactics)
- Cavalier / Paladin Mount, Wizard / Witch Familiar (`CRB` pp. 50, 107)
- Necromancer `Animate Dead` HD-pool control (`CRB` p. 241: 4 x CL max controlled HD)
- `Leadership` Cohort (`CRB` p. 139)

Also provides:
- Fail-loud `Celestial` / `Fiendish` template resolver with exact Bestiary 1 pp. 294-295 HD breakpoints
  (DR, Energy Resistance, SR = CR + 5, Smite Evil/Good 1/day — never silently swallowed!).
- Strict legal-tile summon placement validator (`validate_summon_placement`, fixes `ExtremeRT-1 EG-04`).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

from engine.overrides import DEFAULT_OVERRIDE_ENGINE, RuleOverrideEngine
from engine.spatial import BattleMap, unit_dist_2d, unit_dist_3d


class UnsupportedTemplateError(ValueError):
    """Raised when fail-loud template resolution encounters an unknown or unparseable template (EG-07)."""


@dataclass
class DependentLink:
    """Typed controller-to-dependent lifecycle and sharing contract (Tier 2.1)."""
    kind: str                           # "eidolon" | "animal_companion" | "familiar" | "mount" | "cohort" | "summon" | "undead"
    owner_uid: int
    banish_on_owner_ko: bool = False    # True ONLY for Eidolon (PZO1131 p. 25); False for Companions/Familiars/Undead
    life_link_active: bool = False      # Summoner Life Link (APG p. 55): transfers lethal overflow to owner HP
    share_spells: bool = False          # CRB p. 50: allows owner's self-only buffs to target linked dependent
    shared_teamwork_feats: FrozenSet[str] = frozenset()  # e.g., {"pack_flanking", "outflank", "paired_opportunists", "precise_strike"}
    shared_slot_group: str = ""
    shared_wbl_group: str = ""
    hd_control_cost: int = 0            # For Animate Dead 4*CL HD cap

    def copy(self) -> "DependentLink":
        return DependentLink(
            kind=self.kind,
            owner_uid=self.owner_uid,
            banish_on_owner_ko=self.banish_on_owner_ko,
            life_link_active=self.life_link_active,
            share_spells=self.share_spells,
            shared_teamwork_feats=frozenset(self.shared_teamwork_feats),
            shared_slot_group=self.shared_slot_group,
            shared_wbl_group=self.shared_wbl_group,
            hd_control_cost=self.hd_control_cost,
        )


def can_share_self_spell(
    caster: Any,
    target: Any,
    bmap: Optional[BattleMap] = None,
    is_personal: Optional[bool] = None,
    spell_range: Optional[str] = None,
    same_class_spell: bool = True,
) -> bool:
    """CRB p. 50: A caster may cast a 'Target: You' spell on a linked companion/eidolon/familiar
    ONLY if target and caster are alive, `target.dependent_link.share_spells` is True,
    owner matches, spell is personal/companion-class, and target is within touch/5 ft."""
    if not getattr(caster, "alive", True) or getattr(caster, "hp", 1) <= 0:
        return False
    if not getattr(target, "alive", True) or getattr(target, "hp", 1) <= 0:
        return False
    if is_personal is False or not same_class_spell:
        return False
    if spell_range is not None and str(spell_range).strip().lower() not in ("", "personal", "you", "self"):
        return False
    if caster.uid == target.uid:
        return True
    link = getattr(target, "dependent_link", None)
    if link is None or link.owner_uid != caster.uid or not link.share_spells:
        return False
    return unit_dist_3d(caster, target) <= max(1, caster.spec.reach_sq)


def resolve_teamwork_flank_bonus(
    attacker: Any,
    target: Any,
    units: List[Any],
    bmap: BattleMap,
    standard_flanking: bool,
) -> Tuple[int, bool, float]:
    """Evaluate shared Hunter Tactics / Teamwork Feats (`Pack Flanking`, `Outflank`, `Precise Strike`).
    Returns `(flank_attack_bonus, has_outflank_crit_aoo, precise_strike_extra_dmg)`.
    Conditions are checked strictly: Pack Flanking requires adjacency to linked owner/companion AND both
    threatening `target`; Outflank grants +4 instead of +2 ONLY when flanking holds!"""
    link = getattr(attacker, "dependent_link", None)
    feats: Set[str] = {f.strip().lower().replace(" ", "_") for f in attacker.spec.feats}
    if link is not None:
        feats |= set(link.shared_teamwork_feats)

    # Find linked partner (either owner if attacker is companion, or companion if attacker is owner)
    partner = None
    for u in units:
        if not u.alive or u.uid == attacker.uid or u.team != attacker.team:
            continue
        ulink = getattr(u, "dependent_link", None)
        if link is not None and u.uid == link.owner_uid:
            partner = u
            break
        if ulink is not None and ulink.owner_uid == attacker.uid and ulink.shared_teamwork_feats:
            partner = u
            feats |= set(ulink.shared_teamwork_feats)
            break

    partner_feats: Set[str] = set()
    if partner is not None:
        partner_feats = {f.strip().lower().replace(" ", "_") for f in partner.spec.feats}
        plink = getattr(partner, "dependent_link", None)
        if plink is not None:
            partner_feats |= set(plink.shared_teamwork_feats)
        if link is not None:
            partner_feats |= set(link.shared_teamwork_feats)

    # Pack Flanking (ACG p. 153): counts as flanking while adjacent to linked partner & both threaten target
    pack_flank_active = False
    if (
        partner is not None
        and "pack_flanking" in feats
        and "pack_flanking" in partner_feats
        and unit_dist_2d(attacker, partner) <= 1
        and unit_dist_3d(partner, target) <= max(1, partner.spec.reach_sq)
        and unit_dist_3d(attacker, target) <= max(1, attacker.spec.reach_sq)
    ):
        pack_flank_active = True

    is_flanking = standard_flanking or pack_flank_active
    if not is_flanking:
        return (0, False, 0.0)

    has_outflank = "outflank" in feats and (partner is not None and "outflank" in partner_feats)
    has_precise = "precise_strike" in feats and (partner is not None and "precise_strike" in partner_feats)
    atk_bonus = 4 if has_outflank else 2
    precise_dmg = 3.5 if has_precise else 0.0  # +1d6 precision damage (APG p. 166)
    return (atk_bonus, has_outflank, precise_dmg)


def handle_life_link_damage(
    target: Any,
    incoming_dmg: int,
    units: List[Any],
    stats: Dict[str, Any],
    owner_hp_floor: int = 8,
) -> int:
    """Summoner Life Link (APG p. 55): transfers lethal overflow damage from Eidolon to Summoner HP.
    Tracked explicitly in `stats['life_link_hp_transferred']` (never double-counted as free EHP!)."""
    if incoming_dmg <= 0:
        return 0
    link = getattr(target, "dependent_link", None)
    if link is None or not link.life_link_active:
        return incoming_dmg
    if target.hp - incoming_dmg > 0:
        return incoming_dmg
    owner = next((u for u in units if u.uid == link.owner_uid and u.alive), None)
    if owner is None or owner.hp <= owner_hp_floor:
        return incoming_dmg
    needed = incoming_dmg - (target.hp - 1)
    transfer = min(needed, owner.hp - owner_hp_floor)
    if transfer > 0:
        owner.hp -= transfer
        incoming_dmg -= transfer
        stats["life_link_hp_transferred"] = stats.get("life_link_hp_transferred", 0) + transfer
    return incoming_dmg


def handle_owner_ko_dependents(
    downed_owner: Any,
    units: List[Any],
    threat_grid: Any,
    stats: Dict[str, Any],
) -> List[int]:
    """PZO1131 p. 25 & Lean `dependent_ko_lifecycle_split`:
    If a Summoner falls unconscious/killed (hp <= 0), linked Eidolons banish immediately.
    Animal Companions, Familiars, Mounts, Cohorts, and Undead persist independently!"""
    banished_uids: List[int] = []
    if downed_owner.alive:
        return banished_uids
    for u in units:
        if not u.alive:
            continue
        link = getattr(u, "dependent_link", None)
        if link is not None and link.owner_uid == downed_owner.uid and link.banish_on_owner_ko:
            u.hp = 0
            if threat_grid is not None:
                threat_grid.update_unit(u)
            banished_uids.append(u.uid)
            stats["eidolons_banished_on_ko"] = stats.get("eidolons_banished_on_ko", 0) + 1
    return banished_uids


def apply_synthesist_dismissal(target: Any, will_roll: int, dc: int, stats: Dict[str, Any]) -> bool:
    """UM p. 80 & Synthesist FAQ: Dismissal/Banishment against a fused Synthesist strips fused
    temporary HP and weakens physical stats back to unfused baseline on failed Will save."""
    if getattr(target, "temp_hp", 0) <= 0:
        return False
    if will_roll >= dc:
        return False
    target.temp_hp = 0
    if getattr(target, "unfused_spec", None) is not None:
        target.spec = target.unfused_spec
    else:
        target.spec = replace(target.spec, ac=max(10, target.spec.ac - 6))
    stats["synthesist_dismissals"] = stats.get("synthesist_dismissals", 0) + 1
    return True


def _is_bloody_or_burning_undead(unit: Any) -> bool:
    """Bestiary p. 251: Bloody and Burning skeletons count as 2x HD for Animate Dead control."""
    link = getattr(unit, "dependent_link", None)
    if getattr(unit, "is_bloody", False) or getattr(unit, "is_burning", False):
        return True
    if link is not None and (getattr(link, "is_bloody", False) or getattr(link, "is_burning", False)):
        return True
    tmpl = str(getattr(unit, "template", "") or (getattr(link, "template", "") if link is not None else "")).lower()
    if "bloody" in tmpl or "burning" in tmpl:
        return True
    spec = getattr(unit, "spec", None)
    names = " ".join(
        [
            str(getattr(unit, "name", "") or ""),
            str(getattr(spec, "name", "") or ""),
        ]
    ).lower()
    if "bloody" in names or "burning" in names:
        return True
    tags = {str(t).lower() for t in (getattr(spec, "tags", ()) or ())}
    return any(("bloody" in t or "burning" in t) for t in tags)


def check_animate_dead_pool(
    caster_level: int,
    controlled_units: List[Any],
    new_hd: int,
    desecrate_active: bool = False,
    new_template: str = "",
    is_bloody_or_burning: bool = False,
) -> Tuple[bool, int, int]:
    """CRB p. 241 & Bestiary p. 251: Animate Dead controls up to 4 x CL total HD
    (single cast limit: 2 x CL, or 4 x CL in Desecrate; Bloody/Burning skeletons count 2x HD)."""
    if caster_level < 1 or new_hd < 1:
        return (False, 0, 0)
    undead_costs: List[int] = []
    for u in controlled_units:
        if u.alive and getattr(u, "dependent_link", None) is not None and u.dependent_link.kind == "undead":
            cost = int(u.dependent_link.hd_control_cost)
            if cost < 0:
                return (False, sum(undead_costs) + cost + new_hd, 4 * caster_level)
            if _is_bloody_or_burning_undead(u) and not getattr(u.dependent_link, "hd_cost_doubled", False):
                cost *= 2
            undead_costs.append(cost)
    new_tmpl_low = (new_template or "").strip().lower()
    new_is_variant = bool(is_bloody_or_burning) or ("bloody" in new_tmpl_low) or ("burning" in new_tmpl_low)
    eff_new_hd = (2 * new_hd) if new_is_variant else new_hd
    single_cap = (4 if desecrate_active else 2) * caster_level
    total_cap = 4 * caster_level
    used_hd = sum(undead_costs)
    legal = (eff_new_hd <= single_cap) and (used_hd + eff_new_hd <= total_cap)
    return (legal, used_hd + eff_new_hd, total_cap)


def validate_summoner_eidolon_sla_concurrency(
    owner_uid: int,
    units: List[Any],
    is_master_summoner: bool = False,
    incoming_is_sla: bool = False,
    override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
) -> Tuple[bool, str, int]:
    """APG p. 57 / UM p. 80: Enforce Summoner Eidolon + Summon Monster SLA mutual exclusion and SLA cap."""
    eidolon_active = any(
        u.alive
        and (
            (
                (getattr(u, "is_eidolon", False) or getattr(getattr(u, "spec", None), "is_eidolon", False))
                and getattr(u, "dependent_link", None) is not None
                and u.dependent_link.owner_uid == owner_uid
            )
            or (getattr(u, "uid", -1) == owner_uid and getattr(u, "temp_hp", 0) > 0)
        )
        for u in units
    )
    cap_res = override_engine.resolve(
        "summoner_active_sla_cap_with_eidolon",
        {"eidolon_active": eidolon_active, "is_master_summoner": is_master_summoner},
    )
    sla_cap = int(cap_res.value) if (cap_res.status == "RESOLVED" and cap_res.value is not None) else 1
    active_sla = 0
    for u in units:
        if not u.alive:
            continue
        link = getattr(u, "dependent_link", None)
        is_link_summon = link is not None and link.kind == "summon" and link.owner_uid == owner_uid
        is_flag_summon = getattr(u, "is_summon", False) and (
            getattr(u, "summoner_uid", -1) == owner_uid
            or (link is not None and link.owner_uid == owner_uid)
        )
        if is_link_summon or is_flag_summon:
            active_sla += 1
    if incoming_is_sla:
        legal = active_sla < sla_cap
    else:
        legal = active_sla <= sla_cap
    if not legal:
        reason = "eidolon_blocks_summoner_sla" if (eidolon_active and sla_cap == 0) else "summoner_sla_cap_reached"
        return (False, reason, sla_cap)
    return (True, "ok", sla_cap)


def validate_single_companion_stacking(
    owner_uid: int,
    units: List[Any],
    is_pack_lord: bool = False,
    incoming_kind: str = "",
) -> Tuple[bool, str]:
    """CRB pp. 51, 82 / UM p. 40: At most 1 Animal Companion (unless Pack Lord) and at most 1 Familiar."""
    companion_count = sum(
        1
        for u in units
        if u.alive
        and getattr(u, "dependent_link", None) is not None
        and u.dependent_link.owner_uid == owner_uid
        and u.dependent_link.kind == "animal_companion"
    )
    if incoming_kind == "animal_companion":
        companion_count += 1
    if not is_pack_lord and companion_count > 1:
        return (False, "multiple_animal_companions_disallowed")

    familiar_count = sum(
        1
        for u in units
        if u.alive
        and getattr(u, "dependent_link", None) is not None
        and u.dependent_link.owner_uid == owner_uid
        and u.dependent_link.kind == "familiar"
    )
    if incoming_kind == "familiar":
        familiar_count += 1
    if familiar_count > 1:
        return (False, "multiple_familiars_disallowed")
    return (True, "ok")


def validate_cohort_level_cap(pc_level: int, cohort_level: int) -> Tuple[bool, str]:
    """CRB pp. 130, 139: Leadership requires PC level >= 7 and cohort level <= PC level - 2."""
    if pc_level < 1 or cohort_level < 1:
        return (False, "invalid_level")
    if pc_level < 7:
        return (False, f"leadership_requires_pc_level_7_got_{pc_level}")
    if cohort_level > pc_level - 2:
        return (False, f"cohort_level_{cohort_level}_exceeds_cap_{pc_level - 2}")
    return (True, "ok")


def validate_shared_wbl_and_slots(
    owner_uid: int,
    units: List[Any],
    total_wbl_cap_gp: float,
    item_costs_by_uid: Optional[Dict[int, Sequence[float]]] = None,
    slot_usage_by_group: Optional[Dict[str, Dict[str, int]]] = None,
) -> Tuple[bool, str]:
    """CRB p. 399: Validate combined WBL across owner + all accounted UIDs, non-negative costs, and shared slots."""
    if total_wbl_cap_gp < 0:
        return (False, "negative_wbl_cap")
    owner_groups: Set[str] = set()
    for u in units:
        link = getattr(u, "dependent_link", None)
        uid = getattr(u, "uid", None)
        if uid == owner_uid and link is not None:
            if link.shared_wbl_group:
                owner_groups.add(link.shared_wbl_group)
            if link.shared_slot_group:
                owner_groups.add(link.shared_slot_group)
        if link is not None and link.owner_uid == owner_uid and uid is not None:
            if link.shared_wbl_group:
                owner_groups.add(link.shared_wbl_group)
            if link.shared_slot_group:
                owner_groups.add(link.shared_slot_group)

    if item_costs_by_uid:
        total_gp = 0.0
        for _uid, costs in item_costs_by_uid.items():
            if any(c < 0 for c in costs):
                return (False, "negative_item_cost_disallowed")
            total_gp += sum(float(c) for c in costs)
        if total_gp > total_wbl_cap_gp:
            return (False, f"shared_wbl_exceeded:{total_gp}>{total_wbl_cap_gp}")

    if slot_usage_by_group:
        for grp, slot_counts in slot_usage_by_group.items():
            if owner_groups and grp not in owner_groups:
                continue
            for slot_name, cnt in slot_counts.items():
                sn = str(slot_name).strip().lower()
                if sn in ("slotless", "none", "ioun", ""):
                    continue
                cap = 2 if sn == "ring" else 1
                if cnt > cap:
                    return (False, f"shared_slot_conflict:{grp}:{slot_name}")
    return (True, "ok")


def apply_summon_template_strict(spec: Any, template_name: str, actual_hd: int = 0) -> Any:
    """Fail-loud Bestiary 1 pp. 294-295 Celestial & Fiendish template engine (fixes ExtremeRT-1 EG-07).
    Never silently swallows unsupported templates! Computes exact HD-breakpoint DR, Energy Resistance,
    SR = CR + 5, alignment tags, and Smite Evil / Smite Good 1/day (+HD damage)."""
    t = (template_name or "").strip().lower()
    if not t:
        return spec
    if t not in ("celestial", "fiendish"):
        raise UnsupportedTemplateError(f"Unsupported summon template '{template_name}' (supported: Celestial, Fiendish).")

    hd = actual_hd if actual_hd > 0 else (spec.hit_dice if spec.hit_dice > 0 else max(1, int(round(spec.hp / 8.5))))
    # Bestiary 1 pp. 294-295 exact HD breakpoints
    if hd <= 4:
        dr_amt = 0
        eres_amt = 5
    elif hd <= 10:
        dr_amt = 5
        eres_amt = 10
    else:
        dr_amt = 10
        eres_amt = 15

    sr_val = max(spec.sr, int(round(spec.cr)) + 5) if hd >= 5 else spec.sr
    if t == "celestial":
        dr_bypass = frozenset({"evil"}) if dr_amt > 0 else spec.dr_bypass
        res_map = dict(spec.energy_resist)
        for et in ("acid", "cold", "electricity"):
            res_map[et] = max(res_map.get(et, 0), eres_amt)
        extra_tags = frozenset({"celestial", "smite_evil_ready", f"smite_hd_{hd}"})
        is_evil = False
        prefix = "Celestial"
    else:
        dr_bypass = frozenset({"good"}) if dr_amt > 0 else spec.dr_bypass
        res_map = dict(spec.energy_resist)
        for et in ("cold", "fire"):
            res_map[et] = max(res_map.get(et, 0), eres_amt)
        extra_tags = frozenset({"fiendish", "smite_good_ready", f"smite_hd_{hd}"})
        is_evil = True
        prefix = "Fiendish"

    existing_entries = list(getattr(spec, "dr_entries", ()) or ())
    if not existing_entries and spec.dr_amount > 0:
        existing_entries.append((int(spec.dr_amount), frozenset(spec.dr_bypass), bool(getattr(spec, "dr_bypass_all", False))))
    if dr_amt > 0:
        new_entry = (int(dr_amt), frozenset(dr_bypass), False)
        if new_entry not in existing_entries:
            existing_entries.append(new_entry)

    extra_kwargs: Dict[str, Any] = {}
    if hasattr(spec, "dr_entries"):
        extra_kwargs["dr_entries"] = tuple(existing_entries)

    return replace(
        spec,
        name=f"{prefix} {spec.name}" if not spec.name.startswith(prefix) else spec.name,
        dr_amount=max(spec.dr_amount, dr_amt),
        dr_bypass=dr_bypass if dr_amt >= spec.dr_amount and dr_amt > 0 else spec.dr_bypass,
        energy_resist=tuple(sorted(res_map.items())),
        sr=sr_val,
        is_evil=is_evil,
        hit_dice=hd,
        tags=spec.tags | extra_tags,
        **extra_kwargs,
    )


def validate_summon_placement(
    bmap: BattleMap,
    units: List[Any],
    caster: Any,
    anchor: Tuple[int, int],
    footprint: int,
    count: int,
    range_sq: int,
) -> List[Tuple[int, int]]:
    """CRB pp. 316, 323 (fixes ExtremeRT-1 EG-04): Validate legal unoccupied squares within spell
    range BEFORE resolving the cast. Returns empty list if no legal unoccupied tile exists."""
    occ: Set[Tuple[int, int]] = set()
    for x in units:
        if x.alive and x.z == 0:
            occ.update(x.footprint_tiles())

    positions: List[Tuple[int, int]] = []
    for _ in range(max(1, count)):
        chosen: Optional[Tuple[int, int]] = None
        for rad in range(0, min(6, max(1, range_sq)) + 1):
            for dx in range(-rad, rad + 1):
                for dy in range(-rad, rad + 1):
                    if max(abs(dx), abs(dy)) != rad:
                        continue
                    ax = anchor[0] + dx
                    ay = anchor[1] + dy
                    if ax < 0 or ay < 0 or ax + footprint > bmap.width or ay + footprint > bmap.height:
                        continue
                    if max(abs(ax - caster.x), abs(ay - caster.y)) > range_sq:
                        continue
                    if bmap.footprint_blocked(ax, ay, footprint):
                        continue
                    tiles = {(ax + ix, ay + iy) for ix in range(footprint) for iy in range(footprint)}
                    if not (tiles & occ):
                        chosen = (ax, ay)
                        occ |= tiles
                        break
                if chosen is not None:
                    break
            if chosen is not None:
                break
        if chosen is None:
            break
        positions.append(chosen)
    return positions
