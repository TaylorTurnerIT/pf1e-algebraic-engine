"""PF1e Condition State Machine (`engine/conditions.py`).

Executable combat-engine mirror of the machine-checked Lean 4 condition lattice
(`formal/PF1e/CharacterLegality.lean`) and Rules-IR `conditions_luna.json`
(Core Rulebook Appendix 2, pp. 565-569).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Set, Tuple

FEAR_LADDER: Tuple[str, ...] = ("none", "shaken", "frightened", "panicked")
FATIGUE_LADDER: Tuple[str, ...] = ("none", "fatigued", "exhausted")
GRAPPLE_LADDER: Tuple[str, ...] = ("none", "grappled", "pinned")

# Direct CRB pp. 565-569 combat penalties (attack, damage, ac, saves, speed_mult, denies_dex, blocks_aoo, blocks_full_attack, blocks_actions)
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
    """Per-unit live PF1e condition ledger with turn durations & escalation lattices."""

    durations: Dict[str, int] = field(default_factory=dict)
    flat_footed: bool = False  # True in Round 1 before unit has acted (CRB p. 178)

    def apply(self, condition: str, turns: int = 2, immune_fear: bool = False, immune_mind: bool = False) -> str:
        c = condition.strip().lower()
        if c in ("shaken", "frightened", "panicked") and (immune_fear or immune_mind):
            return "immune"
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
        """Penalties from distinct conditions stack (CRB p. 208)."""
        atk = dmg = ac = saves = 0
        for c in self.active_set():
            eff = CONDITION_EFFECTS.get(c, {})
            atk += int(eff.get("attack", 0))
            dmg += int(eff.get("damage", 0))
            ac += int(eff.get("ac", 0))
            saves += int(eff.get("saves", 0))
        return {"attack": atk, "damage": dmg, "ac": ac, "saves": saves}

    def copy(self) -> "ConditionTracker":
        return ConditionTracker(durations=dict(self.durations), flat_footed=self.flat_footed)
