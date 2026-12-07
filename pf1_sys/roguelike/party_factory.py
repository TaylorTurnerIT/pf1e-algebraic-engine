#!/usr/bin/env python3
"""Multi-Tier PF1e Party Factory (3-8 Players, Levels 4-12, 1PP & EitR 2021).

Supports:
  - 4 distinct optimization tiers: `undertuned`, `standard`, `optimized`, `verified_carry`
  - 4 Z3+Lean verified carry archetypes grounded in `builds/entries/*.json`
    (`cave_ooze_druid`, `spring_heeled_reaper`, `valet_vivisectionist`, `metamagic_wizard`)
    honestly scaled across Levels 4..12 with their real online milestones and companions
  - 13 named party presets spanning 3 to 8 players (balanced, undertuned, disproportionate
    1-carry / 2-carry mixes, and all-verified ceiling teams)
  - Official PF1e CRB p. 397 party-size APL adjustment (`3 PCs = APL-1`, `4-5 = APL`,
    `6-7 = APL+1`, `8 = APL+2`)
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine.types import (
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    PolymorphSpec,
    SummonSpec,
    TerrainSpec,
    UnitV2,
    VisibleAppearance,
    infer_buff_duration_minutes,
)
from pf1_sys.builder_optimizer import CLASS_PROFILES, WBL_GP, build_hero_v3
from pf1_sys.campaign_runner import HERO_PRESTIGE_UPGRADES
from pf1_sys.feats_prestige import PRESTIGE_CLASSES, build_prestige_hero, compile_multiclass_hero
from pf1_sys.roguelike.models import PartyMemberConfig
from pf1_sys.rules_compiler import PF1SystemIndex

VERIFIED_CARRY_ARCHETYPES: Tuple[str, ...] = (
    "cave_ooze_druid",
    "spring_heeled_reaper",
    "valet_vivisectionist",
    "metamagic_wizard",
)


def compute_effective_apl(party_level: int, party_size: int) -> float:
    """Official PF1e CRB p. 397 APL adjustment for party sizes 3-8."""
    lvl = float(party_level)
    if party_size <= 3:
        return max(1.0, lvl - 1.0)
    if party_size <= 5:
        return lvl
    if party_size <= 7:
        return lvl + 1.0
    return lvl + 2.0


CORE_ROLE_PILLARS: Tuple[str, ...] = ("tank", "frontliner", "support", "controller")

_CLASS_DEFAULT_ROLE: Dict[str, str] = {
    "Paladin": "tank",
    "Fighter": "frontliner",
    "Barbarian": "frontliner",
    "Monk": "frontliner",
    "Rogue": "flanker",
    "Ranger": "ranged",
    "Inquisitor": "support",
    "Cleric": "support",
    "Alchemist": "support",
    "Wizard": "controller",
    "Witch": "controller",
    "Magus": "frontliner",
    "Druid": "tank",
}


def infer_member_role(m: PartyMemberConfig) -> str:
    if m.role:
        return m.role.strip().lower()
    if m.carry_archetype == "cave_ooze_druid":
        return "tank"
    if m.carry_archetype == "spring_heeled_reaper":
        return "frontliner"
    if m.carry_archetype == "valet_vivisectionist":
        return "flanker"
    if m.carry_archetype == "metamagic_wizard":
        return "controller"
    return _CLASS_DEFAULT_ROLE.get(m.class_name, "frontliner")


def compute_role_coverage(members: Sequence[PartyMemberConfig]) -> Tuple[List[str], float]:
    """Measure coverage of the 4 core PF1e tactical pillars: tank, frontliner, support, controller."""
    roles = {infer_member_role(m) for m in members}
    covered: List[str] = []
    if "tank" in roles:
        covered.append("tank")
    if roles & {"frontliner", "flanker", "ranged"}:
        covered.append("frontliner")
    if "support" in roles:
        covered.append("support")
    if "controller" in roles:
        covered.append("controller")
    return covered, round(len(covered) / 4.0, 2)


def _member(idx: int, cls: str, tier: str, carry: str = "", label: str = "", role: str = "") -> PartyMemberConfig:
    return PartyMemberConfig(
        slot_idx=idx,
        class_name=cls,
        tier=tier,
        carry_archetype=carry,
        label=label or (f"{carry} ({tier})" if carry else f"{cls} ({tier})"),
        role=role,
    )


PARTY_PRESETS: Dict[str, Dict[str, Any]] = {
    "balanced_3": {
        "profile": "balanced",
        "desc": "Tight 3-PC balanced trio (APL-1): Paladin, Inquisitor, Wizard.",
        "members": (
            _member(0, "Paladin", "optimized", label="Paladin [Opt]"),
            _member(1, "Inquisitor", "optimized", label="Inquisitor [Opt]"),
            _member(2, "Wizard", "optimized", label="Wizard [Opt]"),
        ),
    },
    "balanced_4": {
        "profile": "balanced",
        "desc": "Classic 4-PC balanced party: Fighter, Rogue, Cleric, Wizard (optimized).",
        "members": (
            _member(0, "Fighter", "optimized", label="Fighter [Opt]"),
            _member(1, "Rogue", "optimized", label="Rogue [Opt]"),
            _member(2, "Cleric", "optimized", label="Cleric [Opt]"),
            _member(3, "Wizard", "optimized", label="Wizard [Opt]"),
        ),
    },
    "balanced_6": {
        "profile": "balanced",
        "desc": "Large 6-PC balanced squad (APL+1): Fighter, Barbarian, Rogue, Ranger, Cleric, Wizard.",
        "members": (
            _member(0, "Fighter", "optimized", label="Fighter [Opt]"),
            _member(1, "Barbarian", "optimized", label="Barbarian [Opt]"),
            _member(2, "Rogue", "optimized", label="Rogue [Opt]"),
            _member(3, "Ranger", "optimized", label="Ranger [Opt]"),
            _member(4, "Cleric", "optimized", label="Cleric [Opt]"),
            _member(5, "Wizard", "optimized", label="Wizard [Opt]"),
        ),
    },
    "balanced_8": {
        "profile": "balanced",
        "desc": "Full 8-PC expedition (APL+2): 4 front/ranged + 4 casters/support.",
        "members": (
            _member(0, "Fighter", "optimized", label="Fighter [Opt]"),
            _member(1, "Paladin", "optimized", label="Paladin [Opt]"),
            _member(2, "Barbarian", "optimized", label="Barbarian [Opt]"),
            _member(3, "Rogue", "optimized", label="Rogue [Opt]"),
            _member(4, "Ranger", "optimized", label="Ranger [Opt]"),
            _member(5, "Cleric", "optimized", label="Cleric [Opt]"),
            _member(6, "Wizard", "optimized", label="Wizard [Opt]"),
            _member(7, "Witch", "optimized", label="Witch [Opt]"),
        ),
    },
    "standard_4": {
        "profile": "standard",
        "desc": "Average table 4-PC party (~85% WBL, solid feats, no prestige cheese).",
        "members": (
            _member(0, "Fighter", "standard", label="Fighter [Std]"),
            _member(1, "Rogue", "standard", label="Rogue [Std]"),
            _member(2, "Cleric", "standard", label="Cleric [Std]"),
            _member(3, "Wizard", "standard", label="Wizard [Std]"),
        ),
    },
    "undertuned_4": {
        "profile": "undertuned",
        "desc": "Below-average 4-PC party (15-pt unoptimized spread, ~55% WBL, flavor feats).",
        "members": (
            _member(0, "Fighter", "undertuned", label="Fighter [Low]"),
            _member(1, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(2, "Cleric", "undertuned", label="Cleric [Low]"),
            _member(3, "Wizard", "undertuned", label="Wizard [Low]"),
        ),
    },
    "undertuned_6": {
        "profile": "undertuned",
        "desc": "6 undertuned PCs (tests whether 6-body action economy rescues weak builds).",
        "members": (
            _member(0, "Fighter", "undertuned", label="Fighter [Low]"),
            _member(1, "Barbarian", "undertuned", label="Barbarian [Low]"),
            _member(2, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(3, "Ranger", "undertuned", label="Ranger [Low]"),
            _member(4, "Cleric", "undertuned", label="Cleric [Low]"),
            _member(5, "Wizard", "undertuned", label="Wizard [Low]"),
        ),
    },
    "disprop_1carry_4_ooze": {
        "profile": "disproportionate",
        "desc": "Disproportionate 4-PC: 1 Cave Ooze Druid Carry + 3 Undertuned allies.",
        "members": (
            _member(0, "Druid", "verified_carry", carry="cave_ooze_druid", label="Cave Ooze Druid [Carry]"),
            _member(1, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(2, "Cleric", "undertuned", label="Cleric [Low]"),
            _member(3, "Wizard", "undertuned", label="Wizard [Low]"),
        ),
    },
    "disprop_1carry_4_reaper": {
        "profile": "disproportionate",
        "desc": "Disproportionate 4-PC: 1 Spring-Heeled Reach Reaper Carry + 3 Undertuned allies.",
        "members": (
            _member(0, "Fighter", "verified_carry", carry="spring_heeled_reaper", label="Spring-Heeled Reaper [Carry]"),
            _member(1, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(2, "Cleric", "undertuned", label="Cleric [Low]"),
            _member(3, "Wizard", "undertuned", label="Wizard [Low]"),
        ),
    },
    "disprop_1carry_6_ooze": {
        "profile": "disproportionate",
        "desc": "Disproportionate 6-PC: 1 Cave Ooze Druid Carry + 5 Undertuned allies (APL+1).",
        "members": (
            _member(0, "Druid", "verified_carry", carry="cave_ooze_druid", label="Cave Ooze Druid [Carry]"),
            _member(1, "Fighter", "undertuned", label="Fighter [Low]"),
            _member(2, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(3, "Ranger", "undertuned", label="Ranger [Low]"),
            _member(4, "Cleric", "undertuned", label="Cleric [Low]"),
            _member(5, "Wizard", "undertuned", label="Wizard [Low]"),
        ),
    },
    "disprop_2carry_5": {
        "profile": "disproportionate",
        "desc": "Disproportionate 5-PC: 2 Carries (Cave Ooze Druid + Metamagic Wizard) + 3 Undertuned.",
        "members": (
            _member(0, "Druid", "verified_carry", carry="cave_ooze_druid", label="Cave Ooze Druid [Carry]"),
            _member(1, "Wizard", "verified_carry", carry="metamagic_wizard", label="Metamagic Wizard [Carry]"),
            _member(2, "Fighter", "undertuned", label="Fighter [Low]"),
            _member(3, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(4, "Cleric", "undertuned", label="Cleric [Low]"),
        ),
    },
    "disprop_2carry_8": {
        "profile": "disproportionate",
        "desc": "Disproportionate 8-PC: 2 Carries (Spring-Heeled Reaper + Valet Vivisectionist) + 6 Undertuned.",
        "members": (
            _member(0, "Fighter", "verified_carry", carry="spring_heeled_reaper", label="Spring-Heeled Reaper [Carry]"),
            _member(1, "Alchemist", "verified_carry", carry="valet_vivisectionist", label="Valet Vivisectionist [Carry]"),
            _member(2, "Paladin", "undertuned", label="Paladin [Low]"),
            _member(3, "Barbarian", "undertuned", label="Barbarian [Low]"),
            _member(4, "Rogue", "undertuned", label="Rogue [Low]"),
            _member(5, "Ranger", "undertuned", label="Ranger [Low]"),
            _member(6, "Cleric", "undertuned", label="Cleric [Low]"),
            _member(7, "Wizard", "undertuned", label="Wizard [Low]"),
        ),
    },
    "all_verified_4": {
        "profile": "all_verified",
        "desc": "4 Z3+Lean Verified Carries: Ooze Druid, Spring-Heeled Reaper, Vivisectionist, Metamagic Wizard.",
        "members": (
            _member(0, "Druid", "verified_carry", carry="cave_ooze_druid", label="Cave Ooze Druid [Carry]", role="tank"),
            _member(1, "Fighter", "verified_carry", carry="spring_heeled_reaper", label="Spring-Heeled Reaper [Carry]", role="frontliner"),
            _member(2, "Alchemist", "verified_carry", carry="valet_vivisectionist", label="Valet Vivisectionist [Carry]", role="flanker"),
            _member(3, "Wizard", "verified_carry", carry="metamagic_wizard", label="Metamagic Wizard [Carry]", role="controller"),
        ),
    },
    "role_balanced_4": {
        "profile": "role_balanced",
        "desc": "Role-balanced 4-PC tactical doctrine: Dedicated Tank (Paladin), Frontliner (Fighter), Support (Cleric), Controller (Wizard).",
        "members": (
            _member(0, "Paladin", "optimized", label="Paladin [Tank]", role="tank"),
            _member(1, "Fighter", "optimized", label="Fighter [Frontliner]", role="frontliner"),
            _member(2, "Cleric", "optimized", label="Cleric [Support]", role="support"),
            _member(3, "Wizard", "optimized", label="Wizard [Controller]", role="controller"),
        ),
    },
    "role_balanced_5": {
        "profile": "role_balanced",
        "desc": "Role-balanced 5-PC tactical doctrine: Tank (Paladin), Frontliner (Barbarian), Flanker (Rogue), Support (Cleric), Controller (Wizard).",
        "members": (
            _member(0, "Paladin", "optimized", label="Paladin [Tank]", role="tank"),
            _member(1, "Barbarian", "optimized", label="Barbarian [Frontliner]", role="frontliner"),
            _member(2, "Rogue", "optimized", label="Rogue [Flanker]", role="flanker"),
            _member(3, "Cleric", "optimized", label="Cleric [Support]", role="support"),
            _member(4, "Wizard", "optimized", label="Wizard [Controller]", role="controller"),
        ),
    },
    "role_balanced_6": {
        "profile": "role_balanced",
        "desc": "Role-balanced 6-PC full doctrine: Tank (Paladin), Frontliner (Fighter), Flanker (Rogue), Ranged (Ranger), Support (Cleric), Controller (Wizard).",
        "members": (
            _member(0, "Paladin", "optimized", label="Paladin [Tank]", role="tank"),
            _member(1, "Fighter", "optimized", label="Fighter [Frontliner]", role="frontliner"),
            _member(2, "Rogue", "optimized", label="Rogue [Flanker]", role="flanker"),
            _member(3, "Ranger", "optimized", label="Ranger [Ranged]", role="ranged"),
            _member(4, "Cleric", "optimized", label="Cleric [Support]", role="support"),
            _member(5, "Wizard", "optimized", label="Wizard [Controller]", role="controller"),
        ),
    },
    "role_skewed_all_martial_4": {
        "profile": "role_skewed",
        "desc": "Role-skewed 4-PC all-martial squad (no arcane Controller, minimal Support): Fighter, Barbarian, Paladin, Ranger.",
        "members": (
            _member(0, "Paladin", "optimized", label="Paladin [Tank]", role="tank"),
            _member(1, "Fighter", "optimized", label="Fighter [Frontliner]", role="frontliner"),
            _member(2, "Barbarian", "optimized", label="Barbarian [Frontliner]", role="frontliner"),
            _member(3, "Ranger", "optimized", label="Ranger [Ranged]", role="ranged"),
        ),
    },
    "role_skewed_no_frontline_4": {
        "profile": "role_skewed",
        "desc": "Role-skewed 4-PC no-tank / no-frontline backline squad: Wizard, Witch, Alchemist, Ranger.",
        "members": (
            _member(0, "Wizard", "optimized", label="Wizard [Controller]", role="controller"),
            _member(1, "Witch", "optimized", label="Witch [Controller]", role="controller"),
            _member(2, "Alchemist", "optimized", label="Alchemist [Support]", role="support"),
            _member(3, "Ranger", "optimized", label="Ranger [Ranged]", role="ranged"),
        ),
    },
}


def parse_custom_party_spec(spec_str: str) -> Tuple[PartyMemberConfig, ...]:
    """Parse CLI string like `carry:cave_ooze_druid,optimized:Paladin:tank,undertuned:Cleric:support`."""
    tokens = [t.strip() for t in spec_str.split(",") if t.strip()]
    if not (3 <= len(tokens) <= 8):
        raise ValueError(f"Custom party must have 3-8 members, got {len(tokens)}")
    out: List[PartyMemberConfig] = []
    for idx, tok in enumerate(tokens):
        parts = [p.strip() for p in tok.split(":")]
        if len(parts) == 1:
            tier_raw, cls_raw, role_raw = "optimized", parts[0], ""
        elif len(parts) == 2:
            tier_raw, cls_raw, role_raw = parts[0], parts[1], ""
        else:
            tier_raw, cls_raw, role_raw = parts[0], parts[1], parts[2].lower()
        tl = tier_raw.lower()
        cr = cls_raw
        if tl in ("carry", "verified_carry", "verified"):
            arch = cr.lower()
            if arch not in VERIFIED_CARRY_ARCHETYPES:
                raise ValueError(f"Unknown verified carry archetype {cr!r}; expected one of {VERIFIED_CARRY_ARCHETYPES}")
            cls_map = {
                "cave_ooze_druid": "Druid",
                "spring_heeled_reaper": "Fighter",
                "valet_vivisectionist": "Alchemist",
                "metamagic_wizard": "Wizard",
            }
            out.append(_member(idx, cls_map[arch], "verified_carry", carry=arch, label=f"{arch} [Carry]", role=role_raw))
        else:
            if tl not in ("undertuned", "standard", "optimized"):
                raise ValueError(f"Unknown tier {tier_raw!r}; expected undertuned|standard|optimized|carry")
            if cr not in CLASS_PROFILES and cr not in PRESTIGE_CLASSES:
                raise ValueError(f"Unknown class {cr!r}; available: {sorted(CLASS_PROFILES.keys())}")
            role_tag = f"/{role_raw.title()}" if role_raw else ""
            out.append(_member(idx, cr, tl, label=f"{cr} [{tl[:3].title()}{role_tag}]", role=role_raw))
    return tuple(out)


def _with_eitr_and_dispel(
    spec: CreatureV2,
    level: int,
    ruleset: str,
    *,
    is_martial: bool = False,
    can_dispel: bool = False,
) -> CreatureV2:
    """Attach generalized EitR 2021 flags and Dispel Magic (Lv 6+ casters) cleanly."""
    eitr = (ruleset == "eitr_2021")
    feats = list(spec.feats)
    tags = set(spec.tags)
    ctrls = list(spec.controls)

    if can_dispel and level >= 6 and not any(c.effect == "dispel" for c in ctrls):
        is_greater = level >= 11
        ctrls.append(
            ControlSpec(
                name="Greater Dispel Magic" if is_greater else "Dispel Magic",
                range_sq=20,
                dc=0,
                save_type="none",
                effect="dispel",
                duration=0,
                is_spell=True,
                subject_to_sr=False,
                is_mind_affecting=False,
                uses=1 if level < 10 else 2,
                spell_level=6 if is_greater else 3,
            )
        )

    # Ensure buffs carry realistic PF1e duration_minutes
    new_buffs_list = [
        replace(
            b,
            duration_minutes=(
                b.duration_minutes
                if b.duration_minutes > 0.0
                else infer_buff_duration_minutes(b.name, max(1, level), b.duration)
            ),
        )
        for b in spec.buffs
    ]
    if spec.appearance.armor_class_visual == "robes" and not any("mage armor" in b.name.lower() for b in new_buffs_list):
        new_buffs_list.append(
            BuffSpec(
                name="Mage Armor",
                target_scope="self",
                ac_bonus=4,
                duration=30,
                uses=1,
                spell_level=1,
                bonus_type="armor",
                duration_minutes=float(60 * max(1, level)),
            )
        )
    new_buffs = tuple(new_buffs_list)

    extra: Dict[str, Any] = {
        "controls": tuple(ctrls),
        "buffs": new_buffs,
    }
    if eitr:
        if "Dodge" not in feats and is_martial:
            feats.append("Dodge")
            tags.add("dodge")
        if is_martial and "Powerful Maneuvers" not in feats and level >= 5:
            feats.append("Powerful Maneuvers")
        extra["use_elephant_in_the_room"] = True
        extra["uses_risky_strike"] = bool(is_martial and spec.melee_single is not None)
        extra["feats"] = tuple(feats)
        extra["tags"] = frozenset(tags)
    return replace(spec, **extra)


def _build_undertuned_hero(cls_name: str, level: int, index: PF1SystemIndex, label: str, ruleset: str) -> CreatureV2:
    """Below-average table PC: 15-pt suboptimal spread, ~55% WBL, flavor feats, no prestige."""
    base_cls = cls_name if cls_name in CLASS_PROFILES else "Fighter"
    w_enh = 0 if level < 6 else (1 if level < 10 else 2)
    a_enh = 0 if level < 7 else 1
    h = build_hero_v3(
        base_cls, level, index,
        weapon_enh=w_enh, armor_enh=a_enh,
    )
    # Apply realistic suboptimal 15-pt / unoptimized table penalties (-2 atk, -2 AC, -15% HP, -1 saves, lower spells)
    melee_full = tuple(
        replace(a, atk=max(1, a.atk - 2), dmg=max(2.0, round(a.dmg * 0.80, 1)))
        for a in h.melee_full
    )
    ranged_full = tuple(
        replace(a, atk=max(1, a.atk - 2), dmg=max(2.0, round(a.dmg * 0.85, 1)))
        for a in h.ranged_full
    )
    aoes = tuple(replace(a, dc=max(11, a.dc - 2), uses=max(1, a.uses - 1) if a.uses > 0 else a.uses) for a in h.aoes[:2])
    ctrls = tuple(replace(c, dc=max(11, c.dc - 2), uses=max(1, c.uses - 1)) for c in h.controls[:2])
    buffs = tuple(replace(b, uses=1) for b in h.buffs[:2])
    heals = tuple(replace(hl, uses=max(1, hl.uses - 1)) for hl in h.heals[:2])

    spec = replace(
        h,
        name=label,
        hp=max(12, int(round(h.hp * 0.84))),
        ac=max(12, h.ac - 2),
        touch_ac=max(10, h.touch_ac - 1),
        fort=h.fort - 1,
        ref=h.ref - 1,
        will=h.will - 1,
        cmd=max(12, h.cmd - 2),
        init_mod=h.init_mod - 1,
        melee_full=melee_full,
        melee_single=melee_full[0] if melee_full else None,
        ranged_full=ranged_full,
        ranged_single=ranged_full[0] if ranged_full else None,
        aoes=aoes,
        controls=ctrls,
        buffs=buffs,
        heals=heals,
        summons=(),
        polymorphs=(),
        feats=("Toughness", "Alertness", "Skill Focus"),
        tags=h.tags | frozenset({"tier_undertuned"}),
    )
    return _with_eitr_and_dispel(spec, level, ruleset, is_martial=False, can_dispel=False)


def _build_standard_hero(cls_name: str, level: int, index: PF1SystemIndex, label: str, ruleset: str) -> CreatureV2:
    """Average table PC: 20-pt sensible build, ~85% WBL, core feats, no prestige cheese."""
    base_cls = cls_name if cls_name in CLASS_PROFILES else "Fighter"
    budget = int(WBL_GP.get(level, 16000) * 0.85)
    h, _ = compile_multiclass_hero(
        [(base_cls, level)], index=index, optimize_wbl=True, optimize_feats=True, budget_gp_override=budget
    )
    prof = CLASS_PROFILES[base_cls]
    is_m = prof["role"] in ("melee", "flanker", "hybrid")
    can_d = base_cls in ("Wizard", "Cleric", "Witch", "Inquisitor")
    spec = replace(h, name=label, tags=h.tags | frozenset({"tier_standard"}))
    return _with_eitr_and_dispel(spec, level, ruleset, is_martial=is_m, can_dispel=can_d)


def _build_optimized_hero(
    cls_name: str, level: int, index: PF1SystemIndex, label: str, ruleset: str, enable_prestige: bool
) -> CreatureV2:
    """Well-balanced optimized PC: full WBL knapsack, Feat-DAG, Prestige unlock at Lv 8+."""
    if cls_name in PRESTIGE_CLASSES and level >= PRESTIGE_CLASSES[cls_name]["min_total_level"]:
        h, _ = build_prestige_hero(cls_name, level=level, index=index, optimize_wbl=True, optimize_feats=True)
    elif enable_prestige and level >= 8 and cls_name in HERO_PRESTIGE_UPGRADES:
        pr = HERO_PRESTIGE_UPGRADES[cls_name]
        if level >= PRESTIGE_CLASSES[pr]["min_total_level"]:
            h, _ = build_prestige_hero(pr, level=level, index=index, optimize_wbl=True, optimize_feats=True)
        else:
            h, _ = compile_multiclass_hero([(cls_name, level)], index=index, optimize_wbl=True, optimize_feats=True)
    else:
        base_c = cls_name if cls_name in CLASS_PROFILES else "Fighter"
        h, _ = compile_multiclass_hero([(base_c, level)], index=index, optimize_wbl=True, optimize_feats=True)
    base_k = cls_name if cls_name in CLASS_PROFILES else "Fighter"
    prof = CLASS_PROFILES[base_k]
    is_m = prof["role"] in ("melee", "flanker", "hybrid")
    can_d = base_k in ("Wizard", "Cleric", "Witch", "Inquisitor", "Magus")
    spec = replace(h, name=label, tags=h.tags | frozenset({"tier_optimized"}))
    return _with_eitr_and_dispel(spec, level, ruleset, is_martial=is_m, can_dispel=can_d)


def _build_cave_ooze_druid_carry(
    level: int, label: str, ruleset: str, owner_slot_idx: int
) -> Tuple[CreatureV2, Optional[CreatureV2]]:
    """Z3+Lean verified Half-Orc Unchained Monk 1 / Cave Druid (L-1) + Boon Companion Animal Companion!

    Honest progression matching `builds/entries/druid12_cave_ooze_shaper.json`:
      - Lv 4-6: Pre-ooze Cave Druid + Full-HD Companion (eliminates early trough)
      - Lv 7-9: Wild Shape + Natural Spell online (Large Earth Elemental / Giant form + Vital Strike at Lv 9)
      - Lv 10-12: Carnivorous Crystal Ooze 24/7 (AC 30 / Touch 22, Saves +18/+14/+19, 14d8/28d8 Vital Strike!)
    """
    druid_lvl = max(1, level - 1)
    bab = 1 + int(druid_lvl * 0.75)
    str_val = 19 + (1 if level >= 8 else 0) + (2 if level >= 7 else 0)
    dex_val = 14
    con_val = 14 + (2 if level >= 9 else 0)
    wis_val = 15 + (1 if level >= 4 else 0) + (1 if level >= 12 else 0) + (2 if level >= 6 else 0) + (2 if level >= 10 else 0)
    str_m = (str_val - 10) // 2
    dex_m = (dex_val - 10) // 2
    con_m = (con_val - 10) // 2
    wis_m = (wis_val - 10) // 2

    # Half-Orc Sacred Tattoo + Fate's Favored = +2 luck to all saves; Cloak scales by WBL!
    cloak = 1 if level < 6 else (2 if level < 9 else (3 if level < 11 else 4))
    luck = 2
    fort = 2 + (2 + druid_lvl // 2) + con_m + cloak + luck
    ref = 2 + (druid_lvl // 3) + dex_m + cloak + luck
    will = 0 + (2 + druid_lvl // 2) + wis_m + cloak + luck

    # Passive constant-effect gear (strict RAW melded-item rules: Bracers + Monk's Robe + Ring + Ioun)
    bracers = 0 if level < 5 else (1 if level < 7 else (2 if level < 9 else (3 if level < 11 else 4)))
    ring_def = 0 if level < 6 else (1 if level < 10 else 2)
    robe_ac = 1 if level >= 10 else 0
    ioun_ac = 1 if level >= 9 else 0
    dodge_ac = 1  # Unchained Monk 1 bonus feat Dodge

    is_ooze_online = level >= 10
    is_ws_online = level >= 7

    if is_ooze_online:
        # Carnivorous Crystal Ooze (Medium, 7d8 slam = 31.5 base avg, +1.5x Str, Corrosive +1d6, Vital Strike -> 14d8!)
        ctype = "ooze"
        size = "Medium"
        fp = 1
        reach_sq = 1
        nac_form = 4  # Ooze Shape + Barkskin baseline
        aomf = 1 if level < 11 else 2
        pa_pen = -(1 + bab // 4)
        pa_dmg = int(round(3 * (1 + bab // 4)))  # 1.5x sole natural attack
        slam_atk = bab + str_m + aomf + 1 + pa_pen  # Weapon Focus (Slam) at Lv 11
        slam_base_dmg = 31.5 + int(str_m * 1.5) + aomf + pa_dmg  # 7d8 = 31.5
        # Strong Jaw (1 min/lv) doubles 7d8 -> 14d8 base (28d8 with Vital Strike!)
        melee_single = AttackSpec(
            name="Carnivorous Crystal Slam (7d8)",
            atk=slam_atk,
            dmg=round(slam_base_dmg, 1),
            dmg_type="bludgeoning",
            materials=frozenset({"magic", "cold_iron", "silver"}),
            attack_kind="natural",
            is_primary=True,
            bonus_dice_dmg=3.5,  # Corrosive +1d6 acid
            str_mod=str_m,
            crit_mult=2.0,
        )
        melee_full = (melee_single,)
        ac = 10 + dex_m + wis_m + bracers + ring_def + robe_ac + ioun_ac + dodge_ac + nac_form
        touch_ac = 10 + dex_m + wis_m + ring_def + robe_ac + ioun_ac + dodge_ac
        prec_imm = True
        cond_imm = frozenset({"prone", "trip", "flanking", "paralysis", "sleep", "stun", "polymorph", "critical_hits"})
        app = VisibleAppearance("Medium", 1, "ooze", "amorphous", "natural_claws", False)
    elif is_ws_online:
        # Large Wild Shape (Earth Elemental / Dire Bear) + Natural Spell!
        ctype = "elemental"
        size = "Large"
        fp = 2
        reach_sq = 2
        nac_form = 4
        pa_pen = -(1 + bab // 4)
        pa_dmg = 2 * (1 + bab // 4)
        atk_b = bab + str_m + 2 + pa_pen
        slam = AttackSpec("Wild Shape Slam", atk=atk_b, dmg=round(9.0 + str_m + 2 + pa_dmg, 1), dmg_type="bludgeoning", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True, str_mod=str_m)
        melee_full = (slam, slam)
        melee_single = slam
        ac = 10 + dex_m + wis_m + bracers + ring_def + dodge_ac + nac_form - 1  # Large -1
        touch_ac = 10 + dex_m + wis_m + ring_def + dodge_ac - 1
        prec_imm = False
        cond_imm = frozenset()
        app = VisibleAppearance("Large", 2, "beast", "natural_scales", "natural_claws", False)
    else:
        # Levels 4-6: Half-Orc Unchained Monk 1 / Cave Druid 3-5 unarmored martial + caster
        ctype = "humanoid"
        size = "Medium"
        fp = 1
        reach_sq = 1
        atk_b = bab + str_m + (1 if level >= 5 else 0)
        strike = AttackSpec("Flurry Unarmed / Shillelagh", atk=atk_b, dmg=round(6.5 + str_m, 1), dmg_type="bludgeoning", materials=frozenset({"magic"}), attack_kind="natural", is_primary=True, str_mod=str_m)
        melee_full = (strike, strike)
        melee_single = strike
        ac = 10 + dex_m + wis_m + bracers + ring_def + dodge_ac + 1
        touch_ac = 10 + dex_m + wis_m + ring_def + dodge_ac
        prec_imm = False
        cond_imm = frozenset()
        app = VisibleAppearance("Medium", 1, "humanoid", "none", "natural_claws", False)

    hp = 10 + con_m + int(druid_lvl * (4.5 + con_m)) + level  # Toughness/favored class HP
    feats = ["Improved Initiative", "Dodge", "Boon Companion"]
    if level >= 5:
        feats.append("Power Attack")
    if level >= 7:
        feats.append("Natural Spell")
    if level >= 9:
        feats.append("Vital Strike")
    if level >= 11:
        feats.append("Weapon Focus")

    dc_base = 10 + wis_m
    aoes: List[AoESpec] = [
        AoESpec("Call Lightning / Flame Strike" if level >= 9 else "Flaming Sphere Burst", "burst", 2, 12,
                dmg=round(3.5 * min(12, druid_lvl), 1), dmg_type="fire", dc=dc_base + (5 if level >= 9 else 2),
                save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=5 if level >= 9 else 2)
    ]
    ctrls: List[ControlSpec] = [
        ControlSpec("Tar Pool / Sleet Control" if level >= 10 else "Hold Animal / Entangle Bind", 12, dc_base + min(6, (druid_lvl + 1) // 2),
                    "ref", "entangled" if level < 10 else "staggered", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=min(6, (druid_lvl + 1) // 2))
    ]
    heals: List[HealSpec] = [
        HealSpec("Cure Serious Wounds" if level >= 7 else "Cure Moderate Wounds", 1,
                 13.5 + min(15, druid_lvl) if level >= 7 else 9.0 + min(10, druid_lvl), False, 0, uses=2)
    ]
    buffs: List[BuffSpec] = [
        BuffSpec("Barkskin", "self", ac_bonus=min(5, 2 + druid_lvl // 3), duration=20, uses=2, spell_level=2,
                 bonus_type="natural_armor", duration_minutes=float(10 * druid_lvl)),
    ]
    if level >= 8:
        buffs.append(
            BuffSpec("Strong Jaw", "self", atk_bonus=1, extra_attack=False, duration=10, uses=2, spell_level=4,
                     bonus_type="untyped", duration_minutes=float(druid_lvl))
        )
    terrains: List[TerrainSpec] = [
        TerrainSpec("Wall of Thorns" if level >= 9 else "Entangle", "burst", 2, 12, difficult=True, dc=dc_base + 3, duration=5, uses=1, spell_level=5 if level >= 9 else 1)
    ]

    spec = CreatureV2(
        name=label, cr=float(level), ctype=ctype, size=size, footprint=fp,
        hp=hp, ac=ac, touch_ac=touch_ac, fort=fort, ref=ref, will=will,
        cmd=10 + bab + str_m + dex_m + wis_m + ring_def + dodge_ac,
        init_mod=dex_m + 6,  # Improved Initiative + Reactionary
        land_sq=6 if not is_ooze_online else 4, fly_sq=0, reach_sq=reach_sq,
        melee_full=melee_full, melee_single=melee_single,
        aoes=tuple(aoes), controls=tuple(ctrls), heals=tuple(heals),
        buffs=tuple(buffs), terrains=tuple(terrains),
        precision_immune=prec_imm,
        has_vital_strike=(level >= 9),
        aoos_per_round=1,
        perception_mod=level + wis_m + 3,
        int_val=10, wis_val=wis_val, int_tier=3,
        knowledge_bonuses=(("dungeoneering", level + 3), ("nature", level + 3)),
        dom_arch=1, arch_w=(0.25, 0.70, 0.0, 0.0, 0.05, 0.0),
        appearance=app,
        feats=tuple(feats),
        tags=frozenset({"tier_verified_carry", "cave_ooze_druid", "ooze" if is_ooze_online else "druid", "dodge"}),
        hit_dice=level,
        condition_immunities=cond_imm,
        str_val=str_val, dex_val=dex_val, bab=bab,
    )
    spec = _with_eitr_and_dispel(spec, level, ruleset, is_martial=True, can_dispel=(level >= 6))

    # Full-HD Animal Companion (Big Cat / Wolf via Boon Companion — provides permanent +2 flanking & Trip/Pounce!)
    comp_hd = max(3, int(level * 0.85))
    comp_str = 14 + (level // 2)
    comp_dex = 16 + (level // 4)
    comp_con = 14 + (level // 4)
    c_sm = (comp_str - 10) // 2
    c_dm = (comp_dex - 10) // 2
    c_cm = (comp_con - 10) // 2
    c_bab = int(comp_hd * 0.75)
    c_size = "Large" if level >= 7 else "Medium"
    c_fp = 2 if level >= 7 else 1
    c_bite = AttackSpec("Companion Bite", atk=c_bab + c_sm + 1, dmg=round(4.5 + c_sm + (2.0 if level >= 7 else 0.0), 1), dmg_type="piercing", materials=frozenset({"magic"}) if level >= 6 else frozenset(), has_trip=True, attack_kind="natural", is_primary=True)
    c_claw = AttackSpec("Companion Claw", atk=c_bab + c_sm + 1, dmg=round(3.5 + c_sm, 1), dmg_type="slashing", materials=frozenset({"magic"}) if level >= 6 else frozenset(), attack_kind="natural", is_primary=True)
    comp_spec = CreatureV2(
        name=f"{label} Companion", cr=max(2.0, float(level - 2)), ctype="animal", size=c_size, footprint=c_fp,
        hp=max(24, int(comp_hd * (4.5 + c_cm)) + 4),
        ac=10 + c_dm + 4 + (level // 2) + (2 if level >= 7 else 0) - (1 if c_size == "Large" else 0),
        touch_ac=10 + c_dm + (1 if level >= 7 else 0),
        fort=2 + comp_hd // 2 + c_cm, ref=2 + comp_hd // 2 + c_dm, will=comp_hd // 3 + 2,
        cmd=10 + c_bab + c_sm + c_dm + 2, init_mod=c_dm, land_sq=8, fly_sq=0, reach_sq=1,
        melee_full=(c_bite, c_claw, c_claw) if level >= 7 else (c_bite, c_claw),
        melee_single=c_bite,
        has_pounce=(level >= 7), has_trip=True, aoos_per_round=1,
        perception_mod=level + 2, int_val=2, wis_val=12, int_tier=2,
        dom_arch=4, arch_w=(0.0, 0.35, 0.0, 0.0, 0.65, 0.0),
        appearance=VisibleAppearance(c_size, c_fp, "beast", "natural_scales", "natural_claws", False),
        feats=("Weapon Focus", "Improved Natural Attack") if level >= 7 else ("Weapon Focus",),
        tags=frozenset({"animal_companion", "pack_flanker", "quadruped"}),
        hit_dice=comp_hd,
        dependent_kind="animal_companion",
        owner_slot_idx=owner_slot_idx,
        share_spells=True,
    )
    return spec, comp_spec


def _build_spring_heeled_reaper_carry(level: int, label: str, ruleset: str) -> CreatureV2:
    """Z3+Lean verified Spring-Heeled Reach Reaper (Fighter 4..12, 1PP & EitR 2021)."""
    eitr = (ruleset == "eitr_2021")
    bab = level
    str_val = 19 + (1 if level >= 4 else 0) + (1 if level >= 8 else 0) + (1 if level >= 12 else 0) + (2 if level >= 6 else 0) + (2 if level >= 10 else 0)
    dex_val = 15 + (2 if level >= 8 else 0)
    con_val = 14 + (2 if level >= 10 else 0)
    str_m = (str_val - 10) // 2
    dex_m = (dex_val - 10) // 2
    con_m = (con_val - 10) // 2

    w_enh = 1 if level < 7 else (2 if level < 10 else 3)
    w_train = max(0, (level - 1) // 4)  # Fighter Weapon Training (+1 Lv5, +2 Lv9) + Gloves of Dueling (+2 Lv10+)
    if level >= 10:
        w_train += 2
    wf_bon = 1 + (1 if level >= 8 else 0)
    ws_bon = (2 if level >= 4 else 0) + (2 if level >= 12 else 0)
    pa_pen = -(1 + bab // 4)
    pa_dmg = 3 * (1 + bab // 4)
    fauchard_atk = bab + str_m + w_enh + w_train + wf_bon + pa_pen
    fauchard_dmg = 5.5 + int(str_m * 1.5) + w_enh + w_train + ws_bon + pa_dmg
    crit_min = 15 if level >= 8 else 18  # Keen Fauchard 15-20/x2!
    mats = frozenset({"magic", "cold_iron", "silver"}) if w_enh >= 3 else frozenset({"magic", "cold_iron"})

    iters: List[AttackSpec] = []
    for k in range(1 + (bab - 1) // 5):
        iters.append(
            AttackSpec(
                name="Keen Fauchard (+Reach)" if crit_min == 15 else "Fauchard (+Reach)",
                atk=fauchard_atk - 5 * k,
                dmg=round(fauchard_dmg, 1),
                dmg_type="slashing",
                materials=mats,
                crit_mult=2.0,
                crit_range_min=crit_min,
                limb_id="both_hands",
                str_mod=str_m,
            )
        )
    a_enh = 1 if level < 6 else (2 if level < 9 else 3)
    cloak = 1 if level < 6 else (2 if level < 9 else (3 if level < 11 else 4))
    ac = 10 + 9 + a_enh + min(3, dex_m) + 1 + (1 if level >= 7 else 0) + (2 if level >= 10 else 0)  # Full Plate + Armor Training + Dodge + Ring/Amulet
    touch_ac = 10 + min(3, dex_m) + 1 + (1 if level >= 7 else 0) + (1 if level >= 10 else 0)

    feats = ["Dodge", "Mobility", "Spring Attack", "Combat Reflexes", "Power Attack", "Weapon Focus"]
    if level >= 6:
        feats.extend(["Spring-Heeled Style", "Weapon Specialization"])
    if level >= 8:
        feats.extend(["Spring-Heeled Reaping", "Greater Weapon Focus"])
    if level >= 10:
        feats.append("Vital Strike")
    if level >= 11:
        feats.append("Improved Vital Strike")
    if eitr:
        feats.extend(["Savage Charge", "Deft Maneuvers", "Powerful Maneuvers"])

    spec = CreatureV2(
        name=label, cr=float(level), ctype="humanoid", size="Medium", footprint=1,
        hp=10 + con_m + int((level - 1) * (5.5 + con_m)) + level,
        ac=ac, touch_ac=touch_ac,
        fort=2 + level // 2 + con_m + cloak,
        ref=level // 3 + dex_m + cloak + 1,
        will=level // 3 + 2 + cloak + (2 if level >= 6 else 0),
        cmd=10 + bab + str_m + dex_m + 2,
        init_mod=dex_m + 4,
        land_sq=6, fly_sq=0, reach_sq=2, min_reach_sq=2,
        melee_full=tuple(iters), melee_single=iters[0],
        ranged_full=(AttackSpec("Composite Longbow", atk=bab + dex_m + 1, dmg=round(4.5 + str_m, 1), dmg_type="piercing", materials=frozenset({"magic"})),),
        ranged_single=AttackSpec("Composite Longbow", atk=bab + dex_m + 1, dmg=round(4.5 + str_m, 1), dmg_type="piercing", materials=frozenset({"magic"})),
        ranged_range_sq=16,
        aoos_per_round=1 + max(1, dex_m),
        acrobatics_mod=level + dex_m,
        perception_mod=level + 2,
        int_val=10, wis_val=12, int_tier=3,
        knowledge_bonuses=(("dungeoneering", level),),
        dom_arch=1, arch_w=(0.0, 0.70, 0.0, 0.0, 0.30, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
        feats=tuple(feats),
        tags=frozenset({"tier_verified_carry", "spring_heeled_reaper", "spring_attack", "spring_heeled_reaping" if level >= 8 else "spring_style", "combat_reflexes", "dodge"}),
        hit_dice=level,
        has_vital_strike=(level >= 10),
        str_val=str_val, dex_val=dex_val, bab=bab,
        use_elephant_in_the_room=eitr,
        has_savage_charge=eitr,
        uses_risky_strike=False,  # Power Attack already folded into base Fauchard numbers to avoid double-counting!
    )
    return spec


def _build_valet_vivisectionist_carry(level: int, label: str, ruleset: str) -> CreatureV2:
    """Z3+Lean verified Valet Crafter Vivisectionist Alchemist (4..12, 1PP & EitR 2021)."""
    eitr = (ruleset == "eitr_2021")
    bab = int(level * 0.75)
    # Craft-amplified WBL (~1.5x at Lv 8+, ~1.9x at Lv 12) + Mutagen (+4/+6 Str or Dex, +2/+4 NA, -2 mental)
    str_val = 16 + (2 if level >= 6 else 0) + (4 if level >= 9 else 2)
    dex_val = 16 + (2 if level >= 8 else 0)
    con_val = 14 + (2 if level >= 9 else 0)
    int_val = 16 + (2 if level >= 7 else 0)
    str_m = (str_val - 10) // 2
    dex_m = (dex_val - 10) // 2
    con_m = (con_val - 10) // 2
    int_m = (int_val - 10) // 2

    sneak_dice = (level + 1) // 2
    aomf = 1 if level < 8 else 2
    claw_atk = bab + str_m + aomf + (1 if level >= 6 else 0)
    claw_dmg = 4.5 + str_m + aomf
    bite = AttackSpec("Feral Bite", atk=claw_atk, dmg=round(5.5 + str_m + aomf, 1), dmg_type="piercing", materials=frozenset({"magic", "cold_iron"}), attack_kind="natural", is_primary=True)
    claw = AttackSpec("Feral Claw", atk=claw_atk, dmg=round(claw_dmg, 1), dmg_type="slashing", materials=frozenset({"magic", "cold_iron"}), attack_kind="natural", is_primary=True)
    melee_full = (bite, claw, claw)

    cloak = 1 if level < 6 else (2 if level < 9 else (3 if level < 11 else 4))
    ac = 10 + 6 + (1 if level < 7 else 3) + min(5, dex_m) + (2 if level >= 6 else 1) + (2 if level >= 10 else 0)
    touch_ac = 10 + min(5, dex_m) + (1 if level >= 7 else 0) + (1 if level >= 10 else 0)

    buffs: List[BuffSpec] = [
        BuffSpec("Shield", "self", ac_bonus=4, duration=10, uses=2, spell_level=1, bonus_type="shield", duration_minutes=float(level)),
        BuffSpec("Barkskin", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)),
        BuffSpec("Mutagen (10 min/lvl)", "self", ac_bonus=2 if level < 12 else 4, atk_bonus=2, duration=20, uses=1, spell_level=1, bonus_type="alchemical", duration_minutes=float(10 * level)),
    ]
    if level >= 7:
        buffs.append(BuffSpec("Displacement", "self", concealment=0.50, duration=min(12, level), uses=2, spell_level=3, duration_minutes=round(0.1 * level, 2)))
    if level >= 8:
        buffs.append(BuffSpec("Haste", "self", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))

    heals = (HealSpec("Cure Serious Extract" if level >= 7 else "Cure Moderate Extract", 1, 13.5 + level if level >= 7 else 9.0 + level, False, 0, uses=2),)
    polys = ()
    if level >= 7:
        polys = (
            PolymorphSpec(
                name="Beast Shape II (Dire Tiger)", form_name="Dire Tiger", spell_level=4,
                target_size="Large", str_bonus=4, dex_bonus=-2, nac_bonus=4, reach_sq=2,
                grant_pounce=True, grant_grab=True,
                natural_attacks=(
                    AttackSpec("Tiger Bite", atk=claw_atk + 2, dmg=round(9.0 + str_m + 2, 1), dmg_type="piercing", materials=frozenset({"magic"}), has_grab=True, attack_kind="natural"),
                    AttackSpec("Tiger Claw", atk=claw_atk + 2, dmg=round(7.0 + str_m + 2, 1), dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural"),
                    AttackSpec("Tiger Claw", atk=claw_atk + 2, dmg=round(7.0 + str_m + 2, 1), dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural"),
                ),
                duration=level, uses=1,
            ),
        )

    feats = ["Improved Initiative", "Weapon Focus", "Master Craftsman", "Craft Wondrous Item"]
    if level >= 7:
        feats.append("Power Attack")
    if eitr:
        feats.extend(["Dodge", "Deft Maneuvers"])

    return CreatureV2(
        name=label, cr=float(level), ctype="humanoid", size="Medium", footprint=1,
        hp=8 + con_m + int((level - 1) * (4.5 + con_m)) + level,
        ac=ac, touch_ac=touch_ac,
        fort=2 + level // 2 + con_m + cloak,
        ref=2 + level // 2 + dex_m + cloak,
        will=level // 3 + 1 + cloak,
        cmd=10 + bab + str_m + dex_m + 2,
        init_mod=dex_m + 4,
        land_sq=6, fly_sq=0, reach_sq=1,
        melee_full=melee_full, melee_single=bite,
        heals=heals, buffs=tuple(buffs), polymorphs=polys,
        has_sneak=True, sneak_dice=sneak_dice,
        aoos_per_round=1, acrobatics_mod=level + dex_m, perception_mod=level + 3,
        int_val=int_val, wis_val=10, int_tier=4,
        knowledge_bonuses=(("arcana", level + int_m), ("nature", level + int_m)),
        dom_arch=4, arch_w=(0.25, 0.25, 0.0, 0.0, 0.50, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "natural_claws", False),
        feats=tuple(feats),
        tags=frozenset({"tier_verified_carry", "valet_vivisectionist", "pack_flanker", "dodge" if eitr else "alchemist"}),
        hit_dice=level,
        str_val=str_val, dex_val=dex_val, bab=bab,
        use_elephant_in_the_room=eitr,
        uses_risky_strike=eitr,
    )


def _build_metamagic_wizard_carry(level: int, label: str, ruleset: str) -> CreatureV2:
    """Z3+Lean verified Dual-Trait Metamagic Compressor Wizard (4..12)."""
    bab = level // 2
    dex_val = 14 + (2 if level >= 8 else 0)
    con_val = 14 + (2 if level >= 10 else 0)
    int_val = 19 + (1 if level >= 4 else 0) + (1 if level >= 8 else 0) + (1 if level >= 12 else 0) + (2 if level >= 5 else 0) + (2 if level >= 9 else 0) + (2 if level >= 12 else 0)
    dex_m = (dex_val - 10) // 2
    con_m = (con_val - 10) // 2
    int_m = (int_val - 10) // 2
    cloak = 1 if level < 6 else (2 if level < 9 else (3 if level < 11 else 4))

    # Dual-trait (Magical Lineage + Wayang Spellhunter) Fireball compression (-2 slot cost)!
    fb_dice = min(10, level)
    evok_bonus = max(1, level // 2)  # Evoker Intense Spells
    if level >= 10:
        # Empowered Maximized Fireball (6th slot): 10*6 + 50% of 10d6 (17.5) + Intense Spells!
        fb_dmg = round(60.0 + 17.5 + evok_bonus, 1)
        fb_name = "Empowered Maximized Fireball"
        fb_slv = 5
    elif level >= 6:
        # Empowered Fireball (3rd slot via -2 dual-trait compression!): 1.5 * Nd6 + Intense Spells!
        fb_dmg = round(fb_dice * 3.5 * 1.5 + evok_bonus, 1)
        fb_name = "Empowered Fireball"
        fb_slv = 3
    else:
        fb_dmg = round(min(5, level) * 3.5 + evok_bonus, 1)
        fb_name = "Compressed Burning Hands"
        fb_slv = 1

    dc_base = 10 + int_m + 2  # Spell Focus + Greater Spell Focus (Evocation/Conjuration)
    aoes: List[AoESpec] = [
        AoESpec(fb_name, "burst", 3 if level >= 6 else 2, 16, dmg=fb_dmg, dmg_type="fire",
                dc=dc_base + fb_slv, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True,
                uses=3 if level >= 6 else 2, spell_level=fb_slv),
    ]
    if level >= 9:
        aoes.append(
            AoESpec("Cone of Cold", "cone", 6, 6, dmg=round(min(15, level) * 3.5 + evok_bonus, 1), dmg_type="cold",
                    dc=dc_base + 5, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=5)
        )
    ctrls: List[ControlSpec] = [
        ControlSpec("Glitterdust", 12, dc_base + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=2),
        ControlSpec("Slow", 12, dc_base + 3, "will", "staggered", duration=3, is_spell=True, subject_to_sr=True, uses=2 if level >= 6 else 0, spell_level=3),
    ]
    ctrls = [c for c in ctrls if c.uses > 0]
    if level >= 6:
        ctrls.append(
            ControlSpec("Greater Dispel Magic" if level >= 11 else "Dispel Magic", 20, 0, "none", "dispel",
                        duration=0, is_spell=True, subject_to_sr=False, uses=2 if level >= 10 else 1, spell_level=6 if level >= 11 else 3)
        )
    buffs: List[BuffSpec] = [
        BuffSpec("Mage Armor", "self", ac_bonus=4, duration=30, uses=1, spell_level=1, bonus_type="armor", duration_minutes=float(60 * level)),
        BuffSpec("Mirror Image", "self", mirror_images=min(8, 3 + level // 3), duration=10, uses=2, spell_level=2, duration_minutes=float(level)),
    ]
    if level >= 5:
        buffs.append(BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
    terrains = (
        TerrainSpec("Wall of Stone" if level >= 9 else "Web", "wall" if level >= 9 else "burst", 1 if level >= 9 else 2, 14,
                    difficult=(level < 9), blocks_move=(level >= 9), blocks_los=(level >= 9), dc=dc_base + 2, duration=5, uses=1, spell_level=5 if level >= 9 else 2),
    )

    spec = CreatureV2(
        name=label, cr=float(level), ctype="humanoid", size="Medium", footprint=1,
        hp=6 + con_m + int((level - 1) * (3.5 + con_m)) + level,
        ac=10 + dex_m + (1 if level >= 6 else 0) + (2 if level >= 10 else 0),
        touch_ac=10 + dex_m + (1 if level >= 6 else 0) + (1 if level >= 10 else 0),
        fort=level // 3 + con_m + cloak,
        ref=level // 3 + dex_m + cloak,
        will=2 + level // 2 + 1 + cloak,
        cmd=10 + bab + dex_m,
        init_mod=dex_m + 6 + (level // 2),  # Improved Init + Familiar + Reactionary
        land_sq=6, fly_sq=12 if level >= 9 else 0, reach_sq=1,
        melee_full=(AttackSpec("Quarterstaff", atk=bab - 1, dmg=2.5, dmg_type="bludgeoning"),),
        melee_single=AttackSpec("Quarterstaff", atk=bab - 1, dmg=2.5, dmg_type="bludgeoning"),
        ranged_full=(
            AttackSpec("Acid Splash", atk=bab + dex_m, dmg=3.5, dmg_type="acid", is_touch=True, is_spell=True),
            AttackSpec("Ray of Frost", atk=bab + dex_m, dmg=3.5, dmg_type="cold", is_touch=True, is_spell=True),
        ),
        ranged_single=AttackSpec("Acid Splash", atk=bab + dex_m, dmg=3.5, dmg_type="acid", is_touch=True, is_spell=True),
        ranged_range_sq=14,
        aoes=tuple(aoes), controls=tuple(ctrls), buffs=tuple(buffs), terrains=terrains,
        sr_pen=4 if level >= 9 else (2 if level >= 5 else 0),
        aoos_per_round=1, perception_mod=level + 2,
        int_val=int_val, wis_val=12, int_tier=5,
        knowledge_bonuses=(("arcana", level + int_m + 3), ("planes", level + int_m + 3), ("dungeoneering", level + int_m + 2), ("religion", level + int_m + 2), ("nature", level + int_m + 2)),
        dom_arch=0, arch_w=(0.85, 0.0, 0.0, 0.15, 0.0, 0.0),
        appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
        feats=("Improved Initiative", "Spell Focus", "Empower Spell", "Spell Penetration", "Maximize Spell"),
        tags=frozenset({"tier_verified_carry", "metamagic_wizard"}),
        hit_dice=level,
        dex_val=dex_val, bab=bab,
        use_elephant_in_the_room=(ruleset == "eitr_2021"),
    )
    return spec


def _apply_role_specialization(spec: CreatureV2, role: str, level: int, ruleset: str) -> CreatureV2:
    """Tune dedicated tactical roles cleanly (Tank = AC/saves/reach/trip lockdown; Support = team buffs/heals/dispel)."""
    rl = (role or "").strip().lower()
    if rl == "tank" and "cave_ooze_druid" not in spec.tags:
        # Dedicated Tank: Heavy Shield (+2..+4 AC), Combat Reflexes, Improved Trip / Lockdown, higher CMD/HP!
        shield_bon = 2 if level < 6 else (3 if level < 10 else 4)
        feats = list(spec.feats)
        if not any("improved trip" in f.lower() for f in feats):
            feats.append("Improved Trip")
        if not any("combat reflexes" in f.lower() for f in feats):
            feats.append("Combat Reflexes")
        heals = list(spec.heals)
        if "paladin" in spec.name.lower() and not heals:
            # Authentic PF1e Paladin Lay on Hands (CRB p. 61: 1d6 per 2 levels, 1/2 lvl + Cha uses)
            loh_dice = max(1, level // 2)
            heals.append(
                HealSpec("Lay on Hands", range_sq=1, heal_avg=round(loh_dice * 3.5, 1), is_aoe_allies=False, radius_sq=0, uses=max(2, level // 2 + 2))
            )
        ranged_full = spec.ranged_full
        ranged_single = spec.ranged_single
        ranged_range_sq = spec.ranged_range_sq
        if ranged_single is None:
            # Standard martial backup Composite Longbow for flyers (CRB gear)
            bow_atk = max(level, (spec.melee_single.atk - 2) if spec.melee_single else level)
            bow = AttackSpec("Composite Longbow", atk=bow_atk, dmg=round(4.5 + max(2, level // 3), 1), dmg_type="piercing", materials=frozenset({"magic"}) if level >= 6 else frozenset())
            ranged_full = (bow,)
            ranged_single = bow
            ranged_range_sq = 16
        return replace(
            spec,
            ac=spec.ac + shield_bon,
            hp=int(round(spec.hp * 1.12)),
            cmd=spec.cmd + 2,
            aoos_per_round=max(3, spec.aoos_per_round),
            heals=tuple(heals),
            ranged_full=ranged_full,
            ranged_single=ranged_single,
            ranged_range_sq=ranged_range_sq,
            feats=tuple(feats),
            tags=spec.tags | frozenset({"role_tank", "combat_reflexes"}),
            uses_defensive_stance=(ruleset == "eitr_2021"),
            dom_arch=1,
            arch_w=(0.10, 0.85, 0.0, 0.0, 0.05, 0.0),
        )
    if rl == "support":
        # Dedicated Support: Team-wide Bless/Prayer/Haste aura, stronger Channel/Cure healing, Dispel Magic & Freedom of Movement!
        buffs = list(spec.buffs)
        if not any("bless" in b.name.lower() for b in buffs):
            buffs.append(BuffSpec("Bless", "allies", atk_bonus=1, duration=10, uses=2, spell_level=1, bonus_type="morale", duration_minutes=float(level)))
        if level >= 6 and not any("prayer" in b.name.lower() or "good hope" in b.name.lower() for b in buffs):
            buffs.append(BuffSpec("Prayer", "allies", atk_bonus=1, ac_bonus=1, duration=level, uses=2, spell_level=3, bonus_type="luck", duration_minutes=round(0.1 * level, 2)))
        if level >= 7 and not any("haste" in b.name.lower() or "blessing of fervor" in b.name.lower() for b in buffs):
            buffs.append(BuffSpec("Blessing of Fervor", "allies", ac_bonus=2, touch_ac_bonus=2, atk_bonus=2, extra_attack=True, duration=level, uses=1, spell_level=4, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)))
        heals = list(spec.heals)
        if not any("channel" in h.name.lower() for h in heals):
            heals.append(HealSpec("Channel Positive Energy", 6, round(((level + 1) // 2) * 3.5, 1), is_aoe_allies=True, radius_sq=6, uses=3))
        wards = set(spec.initial_wards)
        if level >= 8:
            wards.add("freedom_of_movement")
        return replace(
            spec,
            buffs=tuple(buffs),
            heals=tuple(heals),
            initial_wards=frozenset(wards),
            tags=spec.tags | frozenset({"role_support"}),
            dom_arch=0,
            arch_w=(0.75, 0.15, 0.0, 0.0, 0.0, 0.10),
        )
    return spec


def build_party_for_level(
    members: Sequence[PartyMemberConfig],
    level: int,
    index: PF1SystemIndex,
    *,
    ruleset: str = "paizo_1pp",
    enable_prestige: bool = True,
) -> Tuple[List[CreatureV2], List[int]]:
    """Compile a 3-8 player party at `level` (4..12), returning `(all_specs, core_slot_indices)`.

    Note: `all_specs` may include linked class-feature dependents (such as Cave Druid's
    Animal Companion with `owner_slot_idx` wired) appended after core player slots, while
    `core_slot_indices` identifies exact player indices for APL & spotlight metrics.
    """
    core_specs: List[CreatureV2] = []
    companion_specs: List[CreatureV2] = []

    for m in members:
        if m.tier == "verified_carry":
            arch = m.carry_archetype
            if arch == "cave_ooze_druid":
                h, comp = _build_cave_ooze_druid_carry(level, m.label, ruleset, owner_slot_idx=len(core_specs))
                core_specs.append(h)
                if comp is not None:
                    companion_specs.append(comp)
            elif arch == "spring_heeled_reaper":
                core_specs.append(_build_spring_heeled_reaper_carry(level, m.label, ruleset))
            elif arch == "valet_vivisectionist":
                core_specs.append(_build_valet_vivisectionist_carry(level, m.label, ruleset))
            elif arch == "metamagic_wizard":
                core_specs.append(_build_metamagic_wizard_carry(level, m.label, ruleset))
            else:
                h = _build_optimized_hero(m.class_name, level, index, m.label, ruleset, enable_prestige)
                core_specs.append(_apply_role_specialization(h, m.role, level, ruleset))
        elif m.tier == "undertuned":
            core_specs.append(_build_undertuned_hero(m.class_name, level, index, m.label, ruleset))
        elif m.tier == "standard":
            h = _build_standard_hero(m.class_name, level, index, m.label, ruleset)
            core_specs.append(_apply_role_specialization(h, m.role, level, ruleset))
        else:
            h = _build_optimized_hero(m.class_name, level, index, m.label, ruleset, enable_prestige)
            core_specs.append(_apply_role_specialization(h, m.role, level, ruleset))

    core_indices = list(range(len(core_specs)))
    return core_specs + companion_specs, core_indices
