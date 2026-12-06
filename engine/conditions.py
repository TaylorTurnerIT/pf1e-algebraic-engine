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

# Direct CRB pp. 565-569 combat penalties
CONDITION_EFFECTS: Dict[str, Dict[str, object]] = {
    "blinded": {"ac": -2, "denies_dex": True, "speed_mult": 0.5, "miss_chance": 0.50},
    "cowering": {"ac": -2, "denies_dex": True, "blocks_actions": True, "blocks_aoo": True},
    "dazed": {"blocks_actions": True, "blocks_aoo": True},
    "dazzled": {"attack": -1},
    "deafened": {"init": -4, "asf_pct": 20},
    "entangled": {"attack": -2, "dex_pen": -4, "speed_mult": 0.5},
    "exhausted": {"str_pen": -6, "dex_pen": -6, "speed_mult": 0.5},
    "fatigued": {"str_pen": -2, "dex_pen": -2},
    "flat_footed": {"denies_dex": True, "blocks_aoo": True},
    "frightened": {"attack": -2, "saves": -2, "must_flee": True},
    "grappled": {"attack": -2, "dex_pen": -4, "speed_mult": 0.0, "blocks_aoo": True},
    "helpless": {"denies_dex": True, "blocks_actions": True, "blocks_aoo": True, "melee_ac_vs": -4},
    "nauseated": {"blocks_full_attack": True, "blocks_standard": True, "blocks_aoo": True},
    "panicked": {"attack": -2, "saves": -2, "must_flee": True, "blocks_aoo": True},
    "paralyzed": {"denies_dex": True, "blocks_actions": True, "blocks_aoo": True, "speed_mult": 0.0},
    "pinned": {"ac": -4, "denies_dex": True, "speed_mult": 0.0, "blocks_aoo": True, "blocks_full_attack": True},
    "prone": {"melee_attack": -4, "melee_ac": -4, "ranged_ac": 4},
    "shaken": {"attack": -2, "saves": -2},
    "sickened": {"attack": -2, "damage": -2, "saves": -2},
    "staggered": {"blocks_full_attack": True},
    "stunned": {"ac": -2, "denies_dex": True, "blocks_actions": True, "blocks_aoo": True},
}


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


def escalate_grapple(current: str, incoming: str) -> str:
    if current == "none":
        return incoming
    if incoming == "none":
        return current
    return "pinned"


@dataclass
class ConditionTracker:
    """Per-unit live PF1e condition, immunity, suppression, negative-level & drain ledger."""

    durations: Dict[str, int] = field(default_factory=dict)
    flat_footed: bool = False          # True in Round 1 before unit has acted (CRB p. 178)
    immunities: Set[str] = field(default_factory=set)
    negative_levels: int = 0           # CRB p. 562: -1 all checks/attacks/saves/CMD, -5 HP per level
    ability_damage: Dict[str, int] = field(default_factory=dict)
    ability_drain: Dict[str, int] = field(default_factory=dict)
    afflictions: List[ActiveAffliction] = field(default_factory=list)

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
    ) -> str:
        c = condition.strip().lower()
        # Direct intrinsic immunities
        if c in self.immunities:
            return "immune"
        if c in ("shaken", "frightened", "panicked") and (immune_fear or immune_mind or "fear" in self.immunities or "mind_affecting" in self.immunities):
            return "immune"
        if is_compulsion and (immune_mind or "mind_affecting" in self.immunities or "compulsion" in self.immunities):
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
        if c in ("shaken", "frightened", "panicked"):
            cur = self.fear_level()
            nxt = escalate_fear(cur, c)
            for fl in ("shaken", "frightened", "panicked"):
                self.durations.pop(fl, None)
            self.durations[nxt] = max(turns, self.durations.get(nxt, 0))
            return nxt
        if c in ("fatigued", "exhausted"):
            cur = self.fatigue_level()
            nxt = escalate_fatigue(cur, c)
            for fl in ("fatigued", "exhausted"):
                self.durations.pop(fl, None)
            self.durations[nxt] = max(turns, self.durations.get(nxt, 0))
            return nxt
        if c in ("grappled", "pinned"):
            cur = self.grapple_level()
            nxt = escalate_grapple(cur, c)
            for gl in ("grappled", "pinned"):
                self.durations.pop(gl, None)
            self.durations[nxt] = max(turns, self.durations.get(nxt, 0))
            return nxt
        self.durations[c] = max(turns, self.durations.get(c, 0))
        return c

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
        if "energy_drain" in self.immunities or "negative_level" in self.immunities:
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
        if amount <= 0 or f"ability_damage_{ab}" in self.immunities or "ability_damage" in self.immunities:
            return 0
        self.ability_damage[ab] = self.ability_damage.get(ab, 0) + amount
        return amount

    def apply_ability_drain(self, ability: str, amount: int) -> int:
        ab = ability.strip().lower()
        if amount <= 0 or f"ability_drain_{ab}" in self.immunities or "ability_drain" in self.immunities:
            return 0
        self.ability_drain[ab] = self.ability_drain.get(ab, 0) + amount
        return amount

    def ability_penalty(self, ability: str) -> int:
        """CRB p. 555: Every 2 points of ability damage or drain imposes a -1 penalty on linked checks."""
        ab = ability.strip().lower()
        total_loss = self.ability_damage.get(ab, 0) + self.ability_drain.get(ab, 0)
        return -(total_loss // 2)

    def negative_level_hp_penalty(self) -> int:
        """CRB p. 562: Each negative level reduces current and max HP by 5."""
        return 5 * self.negative_levels

    def is_dead_from_negative_levels(self, hit_dice: int) -> bool:
        """CRB p. 562: A creature dies when negative levels equal or exceed its total Hit Dice."""
        return hit_dice > 0 and self.negative_levels >= hit_dice

    def add_affliction(self, aff: ActiveAffliction) -> bool:
        if aff.kind in self.immunities:
            return False
        self.afflictions.append(aff)
        return True

    def tick_afflictions(self, save_mods: Dict[str, int], rng: Any) -> List[Tuple[str, bool, int]]:
        """Advance poisons/diseases/curses by 1 round; returns list of (name, saved, dmg_applied)."""
        events: List[Tuple[str, bool, int]] = []
        remaining: List[ActiveAffliction] = []
        for aff in self.afflictions:
            if aff.onset_left > 0:
                aff.onset_left -= 1
                remaining.append(aff)
                continue
            aff.turns_until_tick -= 1
            if aff.turns_until_tick > 0:
                remaining.append(aff)
                continue
            aff.turns_until_tick = max(1, aff.frequency_turns)
            aff.ticks_done += 1
            mod = save_mods.get(aff.save_type, 0) + self.combat_penalties()["saves"]
            d20 = int(rng.integers(1, 21))
            passed = (d20 == 20) or ((d20 != 1) and (d20 + mod >= aff.dc))
            if passed:
                aff.saves_made += 1
                events.append((aff.name, True, 0))
                if aff.saves_made < aff.saves_needed and aff.ticks_done < aff.max_ticks:
                    remaining.append(aff)
            else:
                aff.saves_made = 0
                applied = self.apply_ability_damage(aff.effect_ability, aff.ability_dmg)
                events.append((aff.name, False, applied))
                if aff.ticks_done < aff.max_ticks:
                    remaining.append(aff)
        self.afflictions = remaining
        return events

    def clear_flat_footed(self) -> None:
        self.flat_footed = False

    def tick(self) -> None:
        expired = []
        for k, rem in self.durations.items():
            if rem <= 1:
                expired.append(k)
            else:
                self.durations[k] = rem - 1
        for k in expired:
            del self.durations[k]

    def active_set(self) -> Set[str]:
        s = {k for k, v in self.durations.items() if v > 0}
        if self.flat_footed:
            s.add("flat_footed")
        return s

    def fear_level(self) -> str:
        for lvl in ("panicked", "frightened", "shaken"):
            if self.durations.get(lvl, 0) > 0:
                return lvl
        return "none"

    def fatigue_level(self) -> str:
        for lvl in ("exhausted", "fatigued"):
            if self.durations.get(lvl, 0) > 0:
                return lvl
        return "none"

    def grapple_level(self) -> str:
        for lvl in ("pinned", "grappled"):
            if self.durations.get(lvl, 0) > 0:
                return lvl
        return "none"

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
        if act & {"cowering", "dazed", "grappled", "helpless", "nauseated", "panicked", "paralyzed", "pinned", "stunned"}:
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

    def combat_penalties(self) -> Dict[str, int]:
        """Penalties from distinct conditions and negative levels stack additively (CRB pp. 208, 562)."""
        atk = dmg = ac = saves = 0
        for c in self.active_set():
            eff = CONDITION_EFFECTS.get(c, {})
            atk += int(eff.get("attack", 0))
            dmg += int(eff.get("damage", 0))
            ac += int(eff.get("ac", 0))
            saves += int(eff.get("saves", 0))
        if self.negative_levels > 0:
            atk -= self.negative_levels
            saves -= self.negative_levels
        atk += self.ability_penalty("str")
        dmg += self.ability_penalty("str")
        ac += self.ability_penalty("dex")
        return {"attack": atk, "damage": dmg, "ac": ac, "saves": saves}

    def copy(self) -> "ConditionTracker":
        return ConditionTracker(
            durations=dict(self.durations),
            flat_footed=self.flat_footed,
            immunities=set(self.immunities),
            negative_levels=self.negative_levels,
            ability_damage=dict(self.ability_damage),
            ability_drain=dict(self.ability_drain),
            afflictions=[ActiveAffliction(**vars(a)) for a in self.afflictions],
        )
