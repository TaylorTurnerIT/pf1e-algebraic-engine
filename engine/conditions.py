"""PF1e Condition, Immunity, Suppression & Drain State Machine (`engine/conditions.py`).

Executable combat-engine mirror of the machine-checked Lean 4 condition lattice
(`formal/PF1e/CharacterLegality.lean`) and Tier 0 `RuleOverride` engine (`engine/overrides.py`).
Covers Core Rulebook Appendix 2 (pp. 565-569), Energy Drain & Negative Levels (p. 562),
Ability Damage/Drain (p. 555), Afflictions (pp. 557-560), and tag-driven ward overrides
(`Protection from Evil`, `Freedom of Movement`, `Death Ward`, `See Invisibility`, `Antimagic Field`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from engine.overrides import DEFAULT_OVERRIDE_ENGINE, RuleOverrideEngine

FEAR_LADDER: Tuple[str, ...] = ("none", "shaken", "frightened", "panicked")
FATIGUE_LADDER: Tuple[str, ...] = ("none", "fatigued", "exhausted")
GRAPPLE_LADDER: Tuple[str, ...] = ("none", "grappled", "pinned")

_TRACK_FOR_CONDITION: Dict[str, str] = {
    "shaken": "fear",
    "frightened": "fear",
    "panicked": "fear",
    "fatigued": "fatigue",
    "exhausted": "fatigue",
    "grappled": "grapple",
    "pinned": "grapple",
}

_TRACK_LADDERS: Dict[str, Tuple[str, ...]] = {
    "fear": FEAR_LADDER,
    "fatigue": FATIGUE_LADDER,
    "grapple": GRAPPLE_LADDER,
}

# Direct CRB pp. 565-569 combat penalties
CONDITION_EFFECTS: Dict[str, Dict[str, object]] = {
    "blinded": {"ac": -2, "denies_dex": True, "speed_mult": 0.5, "miss_chance": 0.50, "blocks_aoo": True},
    "confused": {"blocks_aoo": True, "d100_table": True},
    "cowering": {"ac": -2, "denies_dex": True, "blocks_actions": True, "blocks_aoo": True},
    "dazed": {"blocks_actions": True, "blocks_aoo": True},
    "dazzled": {"attack": -1},
    "deafened": {"init": -4, "asf_pct": 20},
    "disarmed": {"attack": -4},
    "entangled": {"attack": -2, "dex_pen": -4, "speed_mult": 0.5},
    "exhausted": {"str_pen": -6, "dex_pen": -6, "speed_mult": 0.5},
    "fascinated": {"blocks_aoo": True, "perception_pen": -4},
    "fatigued": {"str_pen": -2, "dex_pen": -2},
    "flat_footed": {"denies_dex": True, "blocks_aoo": True},
    "frightened": {"attack": -2, "saves": -2, "skills": -2, "must_flee": True},
    "grappled": {"attack": -2, "dex_pen": -4, "speed_mult": 0.0, "blocks_aoo": True},
    "helpless": {
        "denies_dex": True,
        "effective_dex_zero": True,
        "blocks_actions": True,
        "blocks_aoo": True,
        "melee_ac_vs": -4,
        "melee_ac": -4,
    },
    "nauseated": {"blocks_full_attack": True, "blocks_standard": True, "blocks_aoo": True},
    "panicked": {"attack": -2, "saves": -2, "skills": -2, "must_flee": True, "blocks_aoo": True},
    "paralyzed": {
        "denies_dex": True,
        "effective_str_zero": True,
        "effective_dex_zero": True,
        "blocks_actions": True,
        "blocks_aoo": True,
        "speed_mult": 0.0,
        "melee_ac_vs": -4,
        "melee_ac": -4,
    },
    "pinned": {"ac": -4, "denies_dex": True, "speed_mult": 0.0, "blocks_aoo": True, "blocks_full_attack": True},
    "prone": {"melee_attack": -4, "melee_ac": -4, "ranged_ac": 4},
    "shaken": {"attack": -2, "saves": -2, "skills": -2},
    "sickened": {"attack": -2, "damage": -2, "saves": -2, "skills": -2},
    "staggered": {"blocks_full_attack": True},
    "stunned": {"ac": -2, "denies_dex": True, "blocks_actions": True, "blocks_aoo": True, "drops_held_items": True},
    "sundered_gear": {"attack": -2, "damage": -2, "ac": -2},
}


@dataclass
class ConditionInstance:
    """One source-tracked condition instance for duration-preserving escalation (CRB pp. 208, 565-568)."""
    name: str
    source: str = ""
    turns: int = 2
    allow_escalation: bool = True


@dataclass
class ActiveAffliction:
    """Tracked poison, disease, or curse (CRB pp. 557-560)."""
    name: str
    kind: str = "poison"               # "poison" | "disease" | "curse"
    save_type: str = "fort"
    dc: int = 15
    onset_left: int = 0
    frequency_turns: int = 1
    turns_until_tick: int = 1
    effect_ability: str = "con"        # "str" | "dex" | "con" | "int" | "wis" | "cha"
    ability_dmg: int = 2
    saves_needed: int = 1
    saves_made: int = 0
    max_ticks: int = 6
    ticks_done: int = 0
    effect_kind: str = "ability_damage"  # "ability_damage" | "ability_drain" | "hp_damage" | "condition"
    ability_drain: int = 0
    hp_dmg: int = 0
    condition_effect: str = ""
    condition_turns: int = 1


def escalate_fear(current: str, incoming: str) -> str:
    """CRB p. 565 & Lean `PF1e.escalateFear`: Shaken + Shaken -> Frightened -> Panicked."""
    if current == "none":
        return incoming
    if incoming == "none":
        return current
    if current == "shaken" and incoming == "shaken":
        return "frightened"
    if {current, incoming} == {"shaken", "frightened"}:
        return "panicked"
    return "panicked"


def escalate_fatigue(current: str, incoming: str) -> str:
    """CRB p. 567 & Lean `PF1e.escalateFatigue`: Fatigued + Fatigued -> Exhausted."""
    if current == "none":
        return incoming
    if incoming == "none":
        return current
    return "exhausted"


# Bestiary 1 p. 309: Undead are immune to physical ability damage (Str/Dex/Con), NOT mental (Int/Wis/Cha).
_UNDEAD_TRAIT_IMMUNITIES: Tuple[str, ...] = (
    "mind_affecting",
    "bleed",
    "death",
    "disease",
    "paralysis",
    "paralyzed",
    "poison",
    "sleep",
    "stun",
    "stunned",
    "nonlethal",
    "energy_drain",
    "negative_level",
    "negative_levels",
    "ability_damage_str",
    "ability_damage_dex",
    "ability_damage_con",
    "ability_drain",
    "fatigued",
    "exhausted",
    "fort_non_object",
)

# Bestiary 1 p. 307: Constructs are immune to ALL ability damage, ability drain, and necromancy effects.
_CONSTRUCT_TRAIT_IMMUNITIES: Tuple[str, ...] = (
    "mind_affecting",
    "bleed",
    "death",
    "disease",
    "necromancy",
    "paralysis",
    "paralyzed",
    "poison",
    "sleep",
    "stun",
    "stunned",
    "nonlethal",
    "energy_drain",
    "negative_level",
    "negative_levels",
    "ability_damage",
    "ability_drain",
    "fatigued",
    "exhausted",
    "nauseated",
    "sickened",
    "fort_non_object",
)

# Bestiary 1 p. 308: Plant traits.
_PLANT_TRAIT_IMMUNITIES: Tuple[str, ...] = (
    "mind_affecting",
    "paralysis",
    "paralyzed",
    "poison",
    "polymorph",
    "sleep",
    "stun",
    "stunned",
)

# Bestiary 1 p. 308: Elemental traits.
_ELEMENTAL_TRAIT_IMMUNITIES: Tuple[str, ...] = (
    "bleed",
    "paralysis",
    "paralyzed",
    "poison",
    "sleep",
    "stun",
    "stunned",
    "flanking",
    "critical_hits",
    "precision",
)

# Bestiary 1 p. 309: Vermin traits (mindless).
_VERMIN_TRAIT_IMMUNITIES: Tuple[str, ...] = (
    "mind_affecting",
)

# Bestiary 1 p. 308: Ooze traits (sightless, gaze/blind/trip/flank/crit immune).
_OOZE_TRAIT_IMMUNITIES: Tuple[str, ...] = (
    "mind_affecting",
    "paralysis",
    "paralyzed",
    "poison",
    "sleep",
    "stun",
    "stunned",
    "polymorph",
    "gaze",
    "sight",
    "visual",
    "blind",
    "blinded",
    "trip",
    "flanking",
    "critical_hits",
    "precision",
)

_IMMUNITY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "paralysis": ("paralysis", "paralyzed"),
    "paralyzed": ("paralysis", "paralyzed"),
    "energy_drain": ("energy_drain", "negative_level", "negative_levels"),
    "negative_level": ("energy_drain", "negative_level", "negative_levels"),
    "negative_levels": ("energy_drain", "negative_level", "negative_levels"),
    "mind_affecting": ("mind_affecting", "fear", "compulsion"),
    "stun": ("stun", "stunned"),
    "stunned": ("stun", "stunned"),
    "sleep": ("sleep", "asleep"),
    "blind": ("blind", "blinded", "sight", "visual"),
    "blinded": ("blind", "blinded", "sight", "visual"),
    "sight": ("blind", "blinded", "sight", "visual", "gaze"),
    "gaze": ("gaze",),
    "poisons": ("poison",),
    "diseases": ("disease",),
}


def _normalize_immunity_set(tokens: Set[str], ctype: str = "") -> Set[str]:
    """Normalize condition/affliction immunity tokens and expand creature-type traits."""
    out: Set[str] = set()
    for raw in tokens:
        tok = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        if not tok:
            continue
        if tok == "undead_traits":
            out.update(_UNDEAD_TRAIT_IMMUNITIES)
        elif tok == "construct_traits":
            out.update(_CONSTRUCT_TRAIT_IMMUNITIES)
        elif tok == "plant_traits":
            out.update(_PLANT_TRAIT_IMMUNITIES)
        elif tok == "elemental_traits":
            out.update(_ELEMENTAL_TRAIT_IMMUNITIES)
        elif tok == "vermin_traits":
            out.update(_VERMIN_TRAIT_IMMUNITIES)
        elif tok == "ooze_traits":
            out.update(_OOZE_TRAIT_IMMUNITIES)
        else:
            out.add(tok)
            out.update(_IMMUNITY_ALIASES.get(tok, ()))
    ct = (ctype or "").strip().lower()
    if ct == "undead":
        out.update(_UNDEAD_TRAIT_IMMUNITIES)
    elif ct == "construct":
        out.update(_CONSTRUCT_TRAIT_IMMUNITIES)
    elif ct == "plant":
        out.update(_PLANT_TRAIT_IMMUNITIES)
    elif ct == "elemental" or "elemental" in ct:
        out.update(_ELEMENTAL_TRAIT_IMMUNITIES)
    elif ct == "vermin":
        out.update(_VERMIN_TRAIT_IMMUNITIES)
    elif ct == "ooze":
        out.update(_OOZE_TRAIT_IMMUNITIES)
    # Expand aliases for any trait-added tokens (e.g. mind_affecting -> fear, compulsion)
    expanded: Set[str] = set(out)
    for tok in out:
        expanded.update(_IMMUNITY_ALIASES.get(tok, ()))
    return expanded


def escalate_grapple(current: str, incoming: str, is_maintain: bool = False) -> str:
    """CRB p. 199: Applying 'grappled' twice without a maintain/pin action stays 'grappled'."""
    if current == "none":
        return incoming
    if incoming == "none":
        return current
    if current == "pinned" or incoming == "pinned" or is_maintain:
        return "pinned"
    return "grappled"


class _SyncedDurationDict(dict):
    """Dict view of `ConditionTracker.durations` that keeps `ConditionTracker.instances` in sync."""

    def __init__(self, tracker: "ConditionTracker", initial: Optional[Dict[str, int]] = None) -> None:
        super().__init__(initial or {})
        self._tracker = tracker
        self._syncing = False

    def _raw_replace(self, mapping: Dict[str, int]) -> None:
        self._syncing = True
        try:
            super().clear()
            super().update(mapping)
        finally:
            self._syncing = False

    def __setitem__(self, key: str, value: int) -> None:
        if self._syncing:
            super().__setitem__(key, value)
            return
        k = str(key).strip().lower()
        v = int(value)
        if v <= 0:
            self._tracker.remove(k)
        else:
            self._tracker._set_direct_duration(k, v)

    def __delitem__(self, key: str) -> None:
        if self._syncing:
            super().__delitem__(key)
            return
        k = str(key).strip().lower()
        if k not in self:
            raise KeyError(key)
        self._tracker.remove(k)

    def pop(self, key: str, *args: Any) -> Any:
        if self._syncing:
            return super().pop(key, *args)
        k = str(key).strip().lower()
        if k in self:
            val = self[k]
            self._tracker.remove(k)
            return val
        if args:
            return args[0]
        raise KeyError(key)

    def clear(self) -> None:
        if self._syncing:
            super().clear()
            return
        self._tracker.instances.clear()
        self._raw_replace({})


@dataclass
class ConditionTracker:
    """Per-unit live PF1e condition, immunity, suppression, negative-level & drain ledger."""

    durations: Dict[str, int] = field(default_factory=dict)
    instances: List[ConditionInstance] = field(default_factory=list)
    flat_footed: bool = False          # True in Round 1 before unit has acted (CRB p. 178)
    immunities: Set[str] = field(default_factory=set)
    ctype: str = ""
    negative_levels: int = 0           # CRB p. 562: -1 all checks/attacks/saves/CMB/CMD/skills/CL, -5 HP per level
    ability_damage: Dict[str, int] = field(default_factory=dict)
    ability_drain: Dict[str, int] = field(default_factory=dict)
    afflictions: List[ActiveAffliction] = field(default_factory=list)
    affliction_hp_damage_taken: int = 0
    _anon_seq: int = field(default=0, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.immunities = _normalize_immunity_set(set(self.immunities), ctype=self.ctype)
        init_durs = dict(self.durations) if self.durations else {}
        self.durations = _SyncedDurationDict(self)
        if not self.instances and init_durs:
            for k, v in init_durs.items():
                if int(v) > 0:
                    self._anon_seq += 1
                    self.instances.append(
                        ConditionInstance(
                            name=str(k).strip().lower(),
                            source=f"_init_{self._anon_seq}",
                            turns=int(v),
                            allow_escalation=True,
                        )
                    )
        self._sync_durations()

    def _next_anon_source(self) -> str:
        self._anon_seq += 1
        return f"_anon_{self._anon_seq}"

    def _set_direct_duration(self, cond: str, turns: int) -> None:
        self.instances = [i for i in self.instances if i.name != cond]
        self.instances.append(
            ConditionInstance(name=cond, source=self._next_anon_source(), turns=int(turns), allow_escalation=True)
        )
        self._sync_durations()

    def remove(self, condition: str) -> None:
        """Remove all instances matching `condition` (or effective track tier) and recompute durations."""
        c = condition.strip().lower()
        if c == "flat_footed":
            self.flat_footed = False
            return
        track = _TRACK_FOR_CONDITION.get(c)
        if track is not None:
            # Remove exact-name instances; if `c` is the current escalated tier above all raw names
            # (e.g. removing "frightened" when composed of two "shaken" instances), clear the track.
            had_exact = any(i.name == c for i in self.instances)
            if had_exact:
                self.instances = [i for i in self.instances if i.name != c]
            else:
                ladder = set(_TRACK_LADDERS[track])
                self.instances = [i for i in self.instances if i.name not in ladder]
        else:
            self.instances = [i for i in self.instances if i.name != c]
        self._sync_durations()

    def _resolve_track_state(self, track: str) -> Tuple[str, int]:
        """Compute `(effective_tier, effective_remaining_turns)` for fear, fatigue, or grapple."""
        ladder = _TRACK_LADDERS[track]
        active = [i for i in self.instances if i.turns > 0 and _TRACK_FOR_CONDITION.get(i.name) == track]
        if not active:
            return ("none", 0)

        highest_idx = max(ladder.index(i.name) for i in active)

        if track == "fear":
            # CRB pp. 37, 565: Non-escalating fear (e.g. Dirge of Doom, allow_escalation=False)
            # applies shaken to an unaffected target and cannot worsen an existing fear condition,
            # whereas an escalating fear source applied over Dirge of Doom escalates to frightened.
            eff = "none"
            for inst in active:
                if eff == "none":
                    eff = inst.name
                elif inst.allow_escalation:
                    eff = escalate_fear(eff, inst.name)
                elif ladder.index(inst.name) > ladder.index(eff):
                    eff = inst.name
            eff_idx = max(highest_idx, ladder.index(eff))
        elif track == "fatigue":
            eff = "none"
            for inst in active:
                if eff == "none":
                    eff = inst.name
                elif inst.allow_escalation:
                    eff = escalate_fatigue(eff, inst.name)
                elif ladder.index(inst.name) > ladder.index(eff):
                    eff = inst.name
            eff_idx = max(highest_idx, ladder.index(eff))
        else:
            # Grapple: pinned overrides grappled; two plain grappled do not escalate without maintain/pin
            eff_idx = highest_idx

        final_name = ladder[eff_idx]
        direct_matches = [i.turns for i in active if i.name == final_name]
        if direct_matches:
            # Underlying condition at this tier keeps its full remaining duration (e.g. exhausted(10)+fatigued(1)->10, pinned(5)+grappled(1)->5)
            return (final_name, max(direct_matches))
        # Escalated solely from overlapping lower-tier instances (e.g. shaken(10)+shaken(1) -> frightened during overlap,
        # or dirge(10, non-esc)+cause_fear(1, esc) -> frightened for overlap duration 1).
        # Underlying longer instance stays in `self.instances`.
        sorted_all = sorted((i.turns for i in active), reverse=True)
        if eff_idx == 3 and all(i.name == "shaken" for i in active) and len(sorted_all) >= 3:
            overlap_turns = sorted_all[2]
        else:
            overlap_turns = sorted_all[1] if len(sorted_all) >= 2 else sorted_all[0]
        return (final_name, overlap_turns)

    def _sync_durations(self) -> None:
        self.instances = [i for i in self.instances if i.turns > 0]
        out: Dict[str, int] = {}
        for track in ("fear", "fatigue", "grapple"):
            tier, dur = self._resolve_track_state(track)
            if tier != "none" and dur > 0:
                out[tier] = dur
        for inst in self.instances:
            if inst.name in _TRACK_FOR_CONDITION:
                continue
            out[inst.name] = max(out.get(inst.name, 0), inst.turns)
        if isinstance(self.durations, _SyncedDurationDict):
            self.durations._raw_replace(out)
        else:
            self.durations = _SyncedDurationDict(self, out)

    def track_max_duration(self, track: str) -> int:
        """Return longest remaining duration across all active instances on `track` ('fear'|'fatigue'|'grapple')."""
        t = track.strip().lower()
        return max(
            (i.turns for i in self.instances if i.turns > 0 and _TRACK_FOR_CONDITION.get(i.name) == t),
            default=0,
        )

    def sync_creature_immunities(self, immunities: Optional[Set[str]] = None, ctype: str = "") -> None:
        """Merge creature-type traits and explicit condition immunities into this tracker."""
        if ctype:
            self.ctype = ctype.strip().lower()
        merged = set(self.immunities)
        if immunities:
            merged.update(immunities)
        self.immunities = _normalize_immunity_set(merged, ctype=self.ctype)

    def _effective_immunities(self) -> Set[str]:
        return _normalize_immunity_set(self.immunities, ctype=self.ctype)

    def _ward_active(
        self,
        ward_name: str,
        active_wards: Optional[Set[str]],
        in_antimagic_field: bool,
        override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
    ) -> bool:
        if not active_wards or ward_name not in active_wards:
            return False
        res = override_engine.resolve(
            "magic_effect_active",
            {"in_antimagic_field": in_antimagic_field, "is_magical": True, "is_artifact_or_deity": False},
        )
        return bool(res.value)

    def apply(
        self,
        condition: str,
        turns: int = 2,
        immune_fear: bool = False,
        immune_mind: bool = False,
        active_wards: Optional[Set[str]] = None,
        in_antimagic_field: bool = False,
        is_magical: bool = True,
        is_compulsion: bool = False,
        override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
        is_maintain: bool = False,
        source: str = "",
        allow_escalation: bool = True,
    ) -> str:
        c = condition.strip().lower()
        eff_imm = self._effective_immunities()
        # Direct intrinsic immunities
        if c in eff_imm or any(alias in eff_imm for alias in _IMMUNITY_ALIASES.get(c, ())):
            return "immune"
        if c in ("shaken", "frightened", "panicked", "cowering") and (
            immune_fear or immune_mind or "fear" in eff_imm or "mind_affecting" in eff_imm
        ):
            return "immune"
        if c in ("confused", "fascinated") and (immune_mind or "mind_affecting" in eff_imm or c in eff_imm):
            return "immune"
        if is_compulsion and (immune_mind or "mind_affecting" in eff_imm or "compulsion" in eff_imm):
            return "immune"

        # Tier 0 Override: Antimagic Field suppresses incoming magical conditions (CRB p. 244)
        if is_magical and in_antimagic_field:
            amf_res = override_engine.resolve(
                "magic_effect_active",
                {"in_antimagic_field": True, "is_magical": True, "is_artifact_or_deity": False},
            )
            if amf_res.status == "RESOLVED" and not amf_res.value:
                return "suppressed_antimagic"

        # Tier 0 Override: Protection from Evil suppresses ongoing mental control/compulsion (CRB p. 327)
        if is_compulsion and self._ward_active("protection_from_evil", active_wards, in_antimagic_field, override_engine):
            return "suppressed_pfe"

        # Tier 0 Override: Freedom of Movement blocks grappled/pinned/paralyzed/web/entangled (CRB p. 286)
        has_fom = self._ward_active("freedom_of_movement", active_wards, in_antimagic_field, override_engine)
        fom_res = override_engine.resolve(
            "movement_impediment_applies",
            {"target_has_fom": has_fom, "effect_tag": c},
        )
        if fom_res.status == "RESOLVED" and not fom_res.value:
            return "immune_fom"

        if c == "flat_footed":
            self.flat_footed = True
            return "flat_footed"

        dur = max(1, int(turns))
        src_norm = str(source).strip()
        track = _TRACK_FOR_CONDITION.get(c)

        if track is not None:
            ladder = _TRACK_LADDERS[track]
            # Handle grapple maintain -> pin upgrade
            effective_incoming = c
            if track == "grapple" and is_maintain and self.grapple_level() in ("grappled", "pinned"):
                effective_incoming = "pinned"

            if src_norm:
                # Same-source non-escalation (CRB p. 208): refresh duration, upgrade only if incoming tier is higher
                existing = next(
                    (i for i in self.instances if i.turns > 0 and _TRACK_FOR_CONDITION.get(i.name) == track and i.source == src_norm),
                    None,
                )
                if existing is not None:
                    if ladder.index(effective_incoming) > ladder.index(existing.name):
                        existing.name = effective_incoming
                    existing.turns = max(existing.turns, dur)
                    existing.allow_escalation = existing.allow_escalation or bool(allow_escalation)
                else:
                    self.instances.append(
                        ConditionInstance(
                            name=effective_incoming,
                            source=src_norm,
                            turns=dur,
                            allow_escalation=bool(allow_escalation),
                        )
                    )
            else:
                self.instances.append(
                    ConditionInstance(
                        name=effective_incoming,
                        source=self._next_anon_source(),
                        turns=dur,
                        allow_escalation=bool(allow_escalation),
                    )
                )
            self._sync_durations()
            tier, _ = self._resolve_track_state(track)
            return tier

        # Non-track condition: deduplicate by explicit source or merge anonymous instances
        if src_norm:
            existing_nt = next(
                (i for i in self.instances if i.turns > 0 and i.name == c and i.source == src_norm),
                None,
            )
            if existing_nt is not None:
                existing_nt.turns = max(existing_nt.turns, dur)
            else:
                self.instances.append(ConditionInstance(name=c, source=src_norm, turns=dur, allow_escalation=bool(allow_escalation)))
        else:
            existing_anon = next(
                (i for i in self.instances if i.turns > 0 and i.name == c and i.source.startswith("_anon_")),
                None,
            )
            if existing_anon is not None:
                existing_anon.turns = max(existing_anon.turns, dur)
            else:
                self.instances.append(ConditionInstance(name=c, source=self._next_anon_source(), turns=dur, allow_escalation=bool(allow_escalation)))
        self._sync_durations()
        return c

    def add_condition(self, condition: str, **kwargs: Any) -> str:
        """Alias for `apply` supporting optional condition/immunity checks."""
        return self.apply(condition, **kwargs)

    def apply_negative_levels(
        self,
        count: int,
        active_wards: Optional[Set[str]] = None,
        in_antimagic_field: bool = False,
        is_magical: bool = True,
        override_engine: RuleOverrideEngine = DEFAULT_OVERRIDE_ENGINE,
    ) -> int:
        """Apply negative levels respecting Death Ward (CRB p. 265) & Antimagic Field (CRB p. 244)."""
        if count <= 0:
            return 0
        eff_imm = self._effective_immunities()
        if eff_imm & {"energy_drain", "negative_level", "negative_levels"}:
            return 0
        if is_magical and in_antimagic_field:
            amf_res = override_engine.resolve(
                "magic_effect_active",
                {"in_antimagic_field": True, "is_magical": True, "is_artifact_or_deity": False},
            )
            if amf_res.status == "RESOLVED" and not amf_res.value:
                return 0
        has_dw = self._ward_active("death_ward", active_wards, in_antimagic_field, override_engine)
        dw_res = override_engine.resolve(
            "negative_energy_or_death_applies",
            {"target_has_death_ward": has_dw, "effect_tag": "energy_drain"},
        )
        if dw_res.status == "RESOLVED" and not dw_res.value:
            return 0
        self.negative_levels += count
        return count

    def apply_ability_damage(self, ability: str, amount: int) -> int:
        ab = ability.strip().lower()
        eff_imm = self._effective_immunities()
        if amount <= 0 or f"ability_damage_{ab}" in eff_imm or "ability_damage" in eff_imm:
            return 0
        self.ability_damage[ab] = self.ability_damage.get(ab, 0) + amount
        return amount

    def apply_ability_drain(self, ability: str, amount: int) -> int:
        ab = ability.strip().lower()
        eff_imm = self._effective_immunities()
        if amount <= 0 or f"ability_drain_{ab}" in eff_imm or "ability_drain" in eff_imm:
            return 0
        self.ability_drain[ab] = self.ability_drain.get(ab, 0) + amount
        return amount

    def ability_penalty(self, ability: str, base_score: Optional[int] = None) -> int:
        """CRB p. 555: Every 2 points of ability damage imposes a -1 penalty; drain lowers the score directly."""
        ab = ability.strip().lower()
        dmg = self.ability_damage.get(ab, 0)
        drain = self.ability_drain.get(ab, 0)
        dmg_pen = -(dmg // 2)
        if base_score is not None:
            base_mod = (int(base_score) - 10) // 2
            drained_score = max(0, int(base_score) - drain)
            drained_mod = (drained_score - 10) // 2
            drain_pen = drained_mod - base_mod
        else:
            drain_pen = -(drain // 2)
        return dmg_pen + drain_pen

    def effective_ability_score(self, ability: str, base_score: int) -> int:
        """Effective score accounting for ability drain and Helpless (Dex 0) / Paralyzed (Str 0, Dex 0)."""
        ab = ability.strip().lower()
        act = self.active_set()
        if ab == "dex" and (act & {"helpless", "paralyzed"}):
            return 0
        if ab == "str" and ("paralyzed" in act):
            return 0
        return max(0, int(base_score) - self.ability_drain.get(ab, 0))

    def effective_dex_zero(self) -> bool:
        return bool(self.active_set() & {"helpless", "paralyzed"})

    def effective_str_zero(self) -> bool:
        return "paralyzed" in self.active_set()

    def con_hp_penalty_per_hd(self) -> int:
        """CRB p. 555: Every 2 points of Con damage or drain imposes -1 HP per Hit Die."""
        return (self.ability_damage.get("con", 0) // 2) + (self.ability_drain.get("con", 0) // 2)

    def con_hp_penalty(self, hit_dice: int) -> int:
        """CRB p. 555: Total HP loss from Con damage/drain (`-1 HP/HD per 2 Con loss`)."""
        return max(0, int(hit_dice)) * self.con_hp_penalty_per_hd()

    def negative_level_hp_penalty(self) -> int:
        """CRB p. 562: Each negative level reduces current and max HP by 5."""
        return 5 * self.negative_levels

    def total_hp_penalty(self, hit_dice: int) -> int:
        """Combined HP loss from negative levels and Con damage/drain."""
        return self.negative_level_hp_penalty() + self.con_hp_penalty(hit_dice)

    def is_dead_from_negative_levels(self, hit_dice: int) -> bool:
        """CRB p. 562: A creature dies when negative levels equal or exceed its total Hit Dice."""
        return hit_dice > 0 and self.negative_levels >= hit_dice

    def add_affliction(self, aff: ActiveAffliction) -> bool:
        kind_norm = aff.kind.strip().lower().replace("-", "_").replace(" ", "_")
        eff_imm = self._effective_immunities()
        if kind_norm in eff_imm or any(a in eff_imm for a in _IMMUNITY_ALIASES.get(kind_norm, ())):
            return False
        # CRB p. 558: Multiple doses of the same poison stack (+2 DC, +50% base duration) instead of duplicate ticks
        if kind_norm == "poison":
            norm_name = aff.name.strip().lower()
            for existing in self.afflictions:
                if existing.kind.strip().lower() == "poison" and existing.name.strip().lower() == norm_name:
                    existing.dc += 2
                    existing.max_ticks += max(1, int(aff.max_ticks) // 2)
                    return True
        self.afflictions.append(aff)
        return True

    def tick_afflictions(self, save_mods: Dict[str, int], rng: Any) -> List[Tuple[str, bool, int]]:
        """Advance poisons/diseases/curses by 1 round; returns list of (name, saved, dmg_applied).

        CRB pp. 557-560:
        - Triggers first save immediately on onset expiry (no extra frequency wait).
        - Uses structured save penalties (`fort`/`ref`/`will`) so Con damage worsens Fort saves.
        - Supports ability damage, ability drain, HP damage, and condition effects.
        """
        events: List[Tuple[str, bool, int]] = []
        remaining: List[ActiveAffliction] = []
        for aff in self.afflictions:
            trigger_now = False
            if aff.onset_left > 0:
                aff.onset_left -= 1
                if aff.onset_left > 0:
                    remaining.append(aff)
                    continue
                # Onset just expired: trigger first save immediately!
                trigger_now = True
            else:
                aff.turns_until_tick -= 1
                if aff.turns_until_tick > 0:
                    remaining.append(aff)
                    continue
                trigger_now = True

            if not trigger_now:
                remaining.append(aff)
                continue

            aff.turns_until_tick = max(1, aff.frequency_turns)
            aff.ticks_done += 1
            pens = self.combat_penalties()
            save_key = aff.save_type.strip().lower()
            save_pen = pens.get(save_key, pens["saves"])
            mod = save_mods.get(save_key, 0) + save_pen
            d20 = int(rng.integers(1, 21))
            passed = (d20 == 20) or ((d20 != 1) and (d20 + mod >= aff.dc))
            if passed:
                aff.saves_made += 1
                events.append((aff.name, True, 0))
                if aff.saves_made < aff.saves_needed and aff.ticks_done < aff.max_ticks:
                    remaining.append(aff)
            else:
                aff.saves_made = 0
                applied = 0
                ek = (aff.effect_kind or "ability_damage").strip().lower()
                if ek == "ability_drain" or aff.ability_drain > 0:
                    drain_amt = aff.ability_drain if aff.ability_drain > 0 else aff.ability_dmg
                    applied += self.apply_ability_drain(aff.effect_ability, drain_amt)
                elif ek == "ability_damage" and aff.ability_dmg > 0:
                    applied += self.apply_ability_damage(aff.effect_ability, aff.ability_dmg)
                if ek == "hp_damage" or aff.hp_dmg > 0:
                    hp_loss = aff.hp_dmg if aff.hp_dmg > 0 else aff.ability_dmg
                    if hp_loss > 0:
                        self.affliction_hp_damage_taken += hp_loss
                        applied += hp_loss
                if aff.condition_effect:
                    res_c = self.apply(
                        aff.condition_effect,
                        turns=max(1, aff.condition_turns),
                        is_magical=(aff.kind.strip().lower() == "curse"),
                        source=f"affliction:{aff.name}",
                    )
                    if res_c not in ("immune", "immune_fom", "suppressed_antimagic", "suppressed_pfe") and applied == 0:
                        applied = 1
                events.append((aff.name, False, applied))
                if aff.ticks_done < aff.max_ticks:
                    remaining.append(aff)
        self.afflictions = remaining
        return events

    def clear_flat_footed(self) -> None:
        self.flat_footed = False

    def tick(self) -> None:
        for inst in self.instances:
            inst.turns -= 1
        self._sync_durations()

    def active_set(self) -> Set[str]:
        s = {k for k, v in self.durations.items() if v > 0}
        if self.flat_footed:
            s.add("flat_footed")
        return s

    def fear_level(self) -> str:
        tier, _ = self._resolve_track_state("fear")
        return tier

    def fatigue_level(self) -> str:
        tier, _ = self._resolve_track_state("fatigue")
        return tier

    def grapple_level(self) -> str:
        tier, _ = self._resolve_track_state("grapple")
        return tier

    def is_denied_dex_to_ac(self, has_uncanny_dodge: bool = False) -> bool:
        """Exact mirror of Lean 4 `PF1e.isDeniedDexToAC` (CRB p. 566 + Uncanny Dodge)."""
        act = self.active_set()
        if act & {"blinded", "cowering", "helpless", "paralyzed", "pinned", "stunned"}:
            return True
        if "flat_footed" in act and not has_uncanny_dodge:
            return True
        return False

    def can_take_aoo(self, has_combat_reflexes: bool = False, has_uncanny_dodge: bool = False) -> bool:
        act = self.active_set()
        if act & {
            "blinded",
            "confused",
            "cowering",
            "dazed",
            "fascinated",
            "grappled",
            "helpless",
            "nauseated",
            "panicked",
            "paralyzed",
            "pinned",
            "stunned",
        }:
            return False
        if "flat_footed" in act and not (has_combat_reflexes or has_uncanny_dodge):
            return False
        return True

    def can_full_attack(self) -> bool:
        act = self.active_set()
        return not bool(act & {"cowering", "dazed", "helpless", "nauseated", "paralyzed", "pinned", "staggered", "stunned"})

    def can_act(self) -> bool:
        act = self.active_set()
        return not bool(act & {"cowering", "dazed", "helpless", "paralyzed", "stunned"})

    def speed_multiplier(self) -> float:
        mult = 1.0
        for c in self.active_set():
            eff = CONDITION_EFFECTS.get(c)
            if eff and "speed_mult" in eff:
                mult = min(mult, float(eff["speed_mult"]))
        return mult

    def combat_penalties(
        self,
        *,
        base_str: Optional[int] = None,
        base_dex: Optional[int] = None,
        hit_dice: int = 0,
    ) -> Dict[str, int]:
        """Penalties from distinct conditions, ability damage/drain, and negative levels (CRB pp. 208, 555, 562, 565-569)."""
        act = self.active_set()
        atk = dmg = ac = saves = init = skills = 0
        dex_pen_total = str_pen_total = 0
        grappled_atk_pen = 0
        for c in act:
            eff = CONDITION_EFFECTS.get(c, {})
            c_atk = int(eff.get("attack", 0))
            atk += c_atk
            if c == "grappled":
                grappled_atk_pen += c_atk
            dmg += int(eff.get("damage", 0))
            ac += int(eff.get("ac", 0))
            saves += int(eff.get("saves", 0))
            init += int(eff.get("init", 0))
            skills += int(eff.get("skills", 0))
            dex_pen_total += int(eff.get("dex_pen", 0))
            str_pen_total += int(eff.get("str_pen", 0))

        is_dex_zero = bool(act & {"helpless", "paralyzed"})
        is_str_zero = "paralyzed" in act

        # Dex modifier delta: Helpless/Paralyzed sets effective Dex to 0 (-5 mod)
        if is_dex_zero:
            base_dex_mod = ((int(base_dex) - 10) // 2) if base_dex is not None else 0
            dex_delta = -5 - base_dex_mod
        else:
            dex_mod_delta = int(dex_pen_total / 2) if dex_pen_total < 0 else (dex_pen_total // 2)
            dex_delta = dex_mod_delta + self.ability_penalty("dex", base_score=base_dex)

        # Str modifier delta: Paralyzed sets effective Str to 0 (-5 mod)
        if is_str_zero:
            base_str_mod = ((int(base_str) - 10) // 2) if base_str is not None else 0
            str_delta = -5 - base_str_mod
        else:
            str_mod_delta = int(str_pen_total / 2) if str_pen_total < 0 else (str_pen_total // 2)
            str_delta = str_mod_delta + self.ability_penalty("str", base_score=base_str)

        ac += dex_delta
        init += dex_delta
        atk += str_delta
        dmg += str_delta

        # Negative levels (CRB p. 562): -1 to attacks, saves, CMB, CMD, skill checks, effective CL
        neg = max(0, int(self.negative_levels))
        if neg > 0:
            atk -= neg
            saves -= neg
            skills -= neg

        fort = saves + self.ability_penalty("con")
        ref = saves + dex_delta
        will = saves + self.ability_penalty("wis")
        cmb = atk
        grapple_cmb = atk - grappled_atk_pen  # CRB p. 567: grappled -2 attack does not apply to grapple checks

        # CRB p. 199: Penalties to AC (including Dex/Str penalties, blinded/pinned/stunned, prone, negative levels) apply to CMD
        prone_cmd_pen = -4 if ("prone" in act and not is_dex_zero) else 0
        cmd = ac + str_delta - neg + prone_cmd_pen
        cl = -neg

        # CRB p. 567: Helpless/Paralyzed -4 melee AC does not double-stack with Prone -4 melee AC
        melee_ac_extra = -4 if (is_dex_zero or "prone" in act) else 0
        ranged_ac_extra = 4 if "prone" in act else 0
        melee_ac = ac + melee_ac_extra
        ranged_ac = ac + ranged_ac_extra

        hp_per_hd = self.con_hp_penalty_per_hd()
        hp_penalty = self.total_hp_penalty(hit_dice) if hit_dice > 0 else self.negative_level_hp_penalty()

        return {
            "attack": atk,
            "damage": dmg,
            "ac": ac,
            "saves": saves,
            "init": init,
            "fort": fort,
            "ref": ref,
            "will": will,
            "cmb": cmb,
            "grapple_cmb": grapple_cmb,
            "cmd": cmd,
            "skills": skills,
            "cl": cl,
            "melee_ac": melee_ac,
            "ranged_ac": ranged_ac,
            "hp_per_hd": hp_per_hd,
            "hp_penalty": hp_penalty,
        }

    def copy(self) -> "ConditionTracker":
        return ConditionTracker(
            durations=dict(self.durations),
            instances=[ConditionInstance(**vars(i)) for i in self.instances],
            flat_footed=self.flat_footed,
            immunities=set(self.immunities),
            ctype=self.ctype,
            negative_levels=self.negative_levels,
            ability_damage=dict(self.ability_damage),
            ability_drain=dict(self.ability_drain),
            afflictions=[ActiveAffliction(**vars(a)) for a in self.afflictions],
            affliction_hp_damage_taken=self.affliction_hp_damage_taken,
        )
