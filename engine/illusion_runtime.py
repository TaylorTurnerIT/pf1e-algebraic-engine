#!/usr/bin/env python3
"""
PF1e Creative Magic, Figments, Concentration & Information Asymmetry Tactical Runtime
(`engine/illusion_runtime.py`).

Closes the combat-simulator gap for multi-round concentration, sensory counters,
zero-leak disbelief, hidden spellcasting, and creative illusion play:
  - `IllusoryEffect` / `IllusionBoard`: tracks figments & glamers (`Silent Image`,
    `Minor Image`, `Major Image`, `Illusory Wall`, `Hallucinatory Terrain`,
    `Invisibility Field`, `Greater Invisibility`, `Mirror Image`, `Displacement`).
  - Multi-round Concentration & Action Economy: enforces standard-action concentration
    vs swift-action concentration via `Effortless Trickery` + `Extended Illusions`
    (`+level // 2` autopilot rounds) directly on `UnitV2.action_budget`.
  - Zero-Leak Disbelief & Interaction (CRB p. 212): no free Will save on sight;
    creatures lose LOS / reroute around undisbelieved opaque figments or spend explicit
    interaction actions (`study_illusion`, `attack_figment`, `move_through`), with
    `+4` circumstance bonus on communicated proof from disbelieving allies.
  - Exact Sensory Bypasses & Counters: `True Seeing` (120 ft; foiled by `Mind Blank`
    on warded creatures' glamers/invisibility), `See Invisibility` (beats invisibility,
    not figments/displacement; foiled by `Mind Blank`), `Blindsight` (beats visual
    illusions, not foiled by `Mind Blank`), `Tremorsense` (ground-contact only;
    defeated by flight/hovering), and `Scent` (beats `Silent Image`/`Minor Image`,
    defeated by `Major Image` thermal + smell).
  - `Conceal Spell` (Ultimate Intrigue): opposed `Bluff vs Sense Motive` and
    `Sleight of Hand vs Perception` hiding casting tells from enemy `BeliefBoardV2`,
    suppressing Spellcraft identification, and preventing spell-triggered AoOs and
    counterspells.
  - `Threatening Illusion` (+2 flanking & Sneak Attack) + `Shadow Gambit` (snap
    ignored figment into `1d6 / spell level` real damage, Will half).
  - `Fleeting Spell` (+0 metamagic swift-action dismissal for one-way ambush walls
    or vanishing fake bridges over real pits).
  - Pre-Combat Scouting (`Gloves of Reconnaissance` + `Stealth vs Perception`)
    granting a Surprise Round and pre-staged illusion placement.
  - Live deterministic multi-round encounter simulator (`run_illusion_encounter` and
    `run_illusion_benchmark`) built directly on `UnitV2`, `BattleMap`,
    `IncrementalThreatGrid`, `BeliefBoardV2`, `engine/shadow_magic.py`, and
    `builds/custom/custom_01_gnome_illusionist_tactician.json`.

Note: `original_book_verified: false` (rules modeled from PRD/AoN-aligned PF1e mechanics).
"""
from __future__ import annotations

import sys

# Guard against `engine/types.py` shadowing stdlib `types` when executed directly as a script
if __name__ == "__main__" and sys.path and sys.path[0].replace("\\", "/").rstrip("/").endswith("/engine"):
    _eng_dir = sys.path.pop(0)
    _root_dir = _eng_dir.rsplit("/", 1)[0] if "/" in _eng_dir else "."
    if _root_dir not in sys.path:
        sys.path.insert(0, _root_dir)

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple, Union

import numpy as np

from engine.belief import BeliefBoardV2
from engine.overrides import RuleOverrideEngine, ScopedRule, SpecificityTier
from engine.shadow_magic import (
    compute_shadow_dc,
    effective_reality_fraction,
    evaluate_shadow_cast,
    get_shadow_spell,
)
from engine.sim import (
    SIZE_AC_MOD,
    _apply_damage_and_emit,
    apply_reflex_evasion_multiplier,
    resolve_live_shadow_cast,
)
from engine.spatial import (
    BattleMap,
    IncrementalThreatGrid,
    _opposite_side,
    can_melee_reach,
    dijkstra_move_map,
    footprint_dist_2d,
    has_los,
    is_flanking_v2,
    unit_dist_2d,
    unit_dist_3d,
)
from engine.types import (
    ActiveBuff,
    AoESpec,
    AttackSpec,
    CombatEvent,
    CreatureV2,
    HealSpec,
    TileModifier,
    UnitV2,
    VisibleAppearance,
)

ORIGINAL_BOOK_VERIFIED: bool = False
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GNOME_BUILD_PATH = (
    REPO_ROOT / "builds" / "custom" / "custom_01_gnome_illusionist_tactician.json"
)
DEFAULT_BENCHMARK_OUT_PATH = REPO_ROOT / "out" / "pf1_illusion_combat_benchmark.json"


# ============================================================================
# 1. Illusion Spell Catalog & Specific-Overrides-General Precedence Engine
# ============================================================================

@dataclass(frozen=True)
class IllusionSpellTemplate:
    """Canonical PF1e template for a figment or glamer spell/ability."""

    spell_name: str
    subschool: str                           # "figment" | "glamer"
    base_spell_level: int
    requires_concentration: bool
    default_kind: str                        # "wall"|"pit"|"bridge_over_pit"|"fake_creature"|"terrain"|"invisibility"|"mirror_image"|"displacement"
    sensory_modalities: FrozenSet[str]
    blocks_los_default: bool = False
    blocks_move_default: bool = False
    concealment_default: float = 0.0
    is_mind_affecting: bool = False          # CRB p. 212: Figments & Glamers are NOT mind-affecting
    dismissible: bool = True
    duration_kind: str = "concentration"     # "concentration"|"permanent"|"rounds_per_level"|"minutes_per_level"|"hours_per_level"
    base_linger_rounds: int = 0
    citation: str = ""
    original_book_verified: bool = False


ILLUSION_SPELL_CATALOG: Dict[str, IllusionSpellTemplate] = {
    "silent image": IllusionSpellTemplate(
        spell_name="Silent Image",
        subschool="figment",
        base_spell_level=1,
        requires_concentration=True,
        default_kind="wall",
        sensory_modalities=frozenset({"visual"}),
        blocks_los_default=True,
        blocks_move_default=True,
        dismissible=True,
        duration_kind="concentration",
        base_linger_rounds=0,
        citation="CRB p. 343",
    ),
    "minor image": IllusionSpellTemplate(
        spell_name="Minor Image",
        subschool="figment",
        base_spell_level=2,
        requires_concentration=True,
        default_kind="wall",
        sensory_modalities=frozenset({"visual", "auditory"}),
        blocks_los_default=True,
        blocks_move_default=True,
        dismissible=True,
        duration_kind="concentration",
        base_linger_rounds=2,
        citation="CRB p. 313",
    ),
    "major image": IllusionSpellTemplate(
        spell_name="Major Image",
        subschool="figment",
        base_spell_level=3,
        requires_concentration=True,
        default_kind="fake_creature",
        sensory_modalities=frozenset({"visual", "auditory", "olfactory", "thermal"}),
        blocks_los_default=True,
        blocks_move_default=True,
        dismissible=True,
        duration_kind="concentration",
        base_linger_rounds=3,
        citation="CRB p. 308",
    ),
    "illusory wall": IllusionSpellTemplate(
        spell_name="Illusory Wall",
        subschool="figment",
        base_spell_level=4,
        requires_concentration=False,
        default_kind="wall",
        sensory_modalities=frozenset({"visual"}),
        blocks_los_default=True,
        blocks_move_default=True,
        dismissible=False,
        duration_kind="permanent",
        citation="CRB p. 300",
    ),
    "hallucinatory terrain": IllusionSpellTemplate(
        spell_name="Hallucinatory Terrain",
        subschool="glamer",
        base_spell_level=4,
        requires_concentration=False,
        default_kind="terrain",
        sensory_modalities=frozenset({"visual", "auditory", "olfactory", "tactile_terrain"}),
        blocks_los_default=False,
        blocks_move_default=True,
        dismissible=False,
        duration_kind="hours_per_level",
        citation="CRB p. 292",
    ),
    "invisibility field": IllusionSpellTemplate(
        spell_name="Invisibility Field",
        subschool="glamer",
        base_spell_level=4,
        requires_concentration=False,
        default_kind="invisibility",
        sensory_modalities=frozenset({"visual"}),
        concealment_default=0.50,
        dismissible=True,
        duration_kind="rounds_per_level",
        citation="CRB p. 81 (Wizard Illusionist 8th-level Su)",
    ),
    "greater invisibility": IllusionSpellTemplate(
        spell_name="Greater Invisibility",
        subschool="glamer",
        base_spell_level=4,
        requires_concentration=False,
        default_kind="invisibility",
        sensory_modalities=frozenset({"visual"}),
        concealment_default=0.50,
        dismissible=True,
        duration_kind="rounds_per_level",
        citation="CRB p. 301",
    ),
    "mirror image": IllusionSpellTemplate(
        spell_name="Mirror Image",
        subschool="figment",
        base_spell_level=2,
        requires_concentration=False,
        default_kind="mirror_image",
        sensory_modalities=frozenset({"visual"}),
        dismissible=True,
        duration_kind="minutes_per_level",
        citation="CRB p. 314",
    ),
    "displacement": IllusionSpellTemplate(
        spell_name="Displacement",
        subschool="glamer",
        base_spell_level=3,
        requires_concentration=False,
        default_kind="displacement",
        sensory_modalities=frozenset({"visual"}),
        concealment_default=0.50,
        dismissible=True,
        duration_kind="rounds_per_level",
        citation="CRB p. 272",
    ),
}


def get_illusion_template(spell_name: str) -> IllusionSpellTemplate:
    """Resolve canonical `IllusionSpellTemplate` by name (case-insensitive)."""
    key = spell_name.strip().lower()
    if key not in ILLUSION_SPELL_CATALOG:
        raise ValueError(
            f"Unknown illusion spell {spell_name!r}. Supported: {sorted(ILLUSION_SPELL_CATALOG)}"
        )
    return ILLUSION_SPELL_CATALOG[key]


def build_illusion_override_engine() -> RuleOverrideEngine:
    """Build defeasible Tier-0 override precedence rules for illusion action economy & counters."""
    eng = RuleOverrideEngine()

    # 1. Concentration action economy (CRB p. 206 -> Effortless Trickery)
    eng.register(ScopedRule(
        rule_id="CRB_CONCENTRATION_STANDARD",
        domain="illusion_concentration_action",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value="standard",
        citation="CRB p. 206",
    ))
    eng.register(ScopedRule(
        rule_id="EFFORTLESS_TRICKERY_SWIFT",
        domain="illusion_concentration_action",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(
            ctx.get("has_effortless_trickery", False)
            and ctx.get("is_illusion_spell", True)
            and not ctx.get("swift_concentration_already_used", False)
        ),
        value="swift",
        citation="Gnomes of Golarion / Inner Sea Races (Effortless Trickery)",
    ))

    # 2. Spell dismissal action economy (CRB p. 206 -> Fleeting Spell)
    eng.register(ScopedRule(
        rule_id="CRB_DISMISS_STANDARD",
        domain="illusion_dismiss_action",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value="standard",
        citation="CRB p. 206",
    ))
    eng.register(ScopedRule(
        rule_id="FLEETING_SPELL_SWIFT_DISMISS",
        domain="illusion_dismiss_action",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(ctx.get("is_fleeting", False)),
        value="swift",
        citation="Ultimate Intrigue p. 150 (Fleeting Spell)",
    ))

    # 3. True Seeing vs Illusion vs Mind Blank (CRB pp. 313, 363 + Paizo FAQ)
    eng.register(ScopedRule(
        rule_id="CRB_NORMAL_SIGHT_NO_AUTO_PIERCE",
        domain="true_seeing_pierces",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="CRB p. 212",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_TRUE_SEEING_PIERCES_120FT",
        domain="true_seeing_pierces",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(
            ctx.get("observer_has_true_seeing", False)
            and ctx.get("in_true_seeing_range", False)
        ),
        value=True,
        citation="CRB p. 363 (True Seeing)",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_MIND_BLANK_FOILS_TRUE_SEEING",
        domain="true_seeing_pierces",
        tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
        scope_fn=lambda ctx: bool(
            ctx.get("observer_has_true_seeing", False)
            and ctx.get("subject_protected_by_mind_blank", False)
        ),
        value=False,
        citation="CRB p. 313 (Mind Blank) & Paizo FAQ",
    ))

    # 4. See Invisibility vs Glamer/Invisibility vs Mind Blank (CRB pp. 272, 313, 339)
    eng.register(ScopedRule(
        rule_id="CRB_SEE_INVIS_DEFAULT_FALSE",
        domain="see_invisibility_pierces",
        tier=SpecificityTier.CORE_GENERAL,
        scope_fn=lambda ctx: True,
        value=False,
        citation="CRB p. 339",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_SEE_INVIS_PIERCES_INVISIBILITY",
        domain="see_invisibility_pierces",
        tier=SpecificityTier.FEAT_OR_SPELL_EXCEPTION,
        scope_fn=lambda ctx: bool(
            ctx.get("observer_has_see_invisibility", False)
            and ctx.get("effect_kind", "") == "invisibility"
        ),
        value=True,
        citation="CRB p. 339 (See Invisibility — invisibility only, not Displacement/figments)",
    ))
    eng.register(ScopedRule(
        rule_id="CRB_MIND_BLANK_FOILS_SEE_INVIS",
        domain="see_invisibility_pierces",
        tier=SpecificityTier.EXPLICIT_PROHIBITION_OR_ERRATA,
        scope_fn=lambda ctx: bool(
            ctx.get("observer_has_see_invisibility", False)
            and ctx.get("subject_protected_by_mind_blank", False)
        ),
        value=False,
        citation="CRB p. 313 (Mind Blank)",
    ))

    return eng


ILLUSION_OVERRIDE_ENGINE: RuleOverrideEngine = build_illusion_override_engine()


# ============================================================================
# 2. Core Runtime Dataclasses
# ============================================================================

def observer_key(observer: Union[UnitV2, int, str]) -> str:
    """Canonical string key for an observer across `disbelieved_by` and `communicated_proof_by`."""
    if isinstance(observer, str):
        return observer
    if isinstance(observer, UnitV2):
        return str(observer.uid)
    return str(int(observer))


@dataclass(frozen=True)
class SensoryProfile:
    """Observer sensory capabilities and social/perception skill modifiers."""

    true_seeing: bool = False
    true_seeing_range_sq: int = 24           # 120 ft (CRB p. 363)
    see_invisibility: bool = False
    blindsight_sq: int = 0                   # e.g. 6 = 30 ft, 12 = 60 ft
    blindsense_sq: int = 0
    tremorsense_sq: int = 0                  # ground-contact vibration detection
    scent: bool = False
    scent_range_sq: int = 6                  # 30 ft standard (Bestiary p. 304)
    is_mindless: bool = False
    perception_mod: int = 8
    sense_motive_mod: int = 4
    spellcraft_mod: int = 0


@dataclass
class IllusionCasterProfile:
    """Creative-illusion caster capabilities loaded from build JSON or constructed directly."""

    name: str = "Smoke & Shadow Tactician"
    wizard_level: int = 12
    caster_level: int = 12
    int_mod: int = 7
    spell_focus_illusion: int = 1
    gnome_magic_illusion_dc: int = 1
    bluff_mod: int = 26
    sleight_of_hand_mod: int = 17
    stealth_mod: int = 18
    perception_mod: int = 19
    has_effortless_trickery: bool = True
    has_extended_illusions: bool = True
    has_threatening_illusion: bool = True
    has_magical_lineage_silent_image: bool = True
    has_shadow_gambit: bool = True
    has_conceal_spell: bool = True
    has_solid_shadows: bool = True
    has_fleeting_spell: bool = True
    has_gloves_of_reconnaissance: bool = True
    gloves_rounds_left: int = 10
    persistent_rod_charges: int = 3
    silent_rod_charges: int = 3
    extend_rod_charges: int = 3
    invisibility_field_rounds_left: int = 12
    mind_blank_active: bool = False
    original_book_verified: bool = False

    @property
    def extended_illusions_rounds(self) -> int:
        if not self.has_extended_illusions or self.wizard_level <= 0:
            return 0
        return max(1, self.wizard_level // 2)

    def illusion_dc(self, base_spell_level: int, extra_bonus: int = 0) -> int:
        """CRB DC = 10 + spell_level + Int_mod + Spell Focus + Gnome Magic."""
        return (
            10
            + int(base_spell_level)
            + int(self.int_mod)
            + int(self.spell_focus_illusion)
            + int(self.gnome_magic_illusion_dc)
            + int(extra_bonus)
        )

    def effective_slot_level(
        self,
        spell_name: str,
        threatening: bool = False,
        fleeting: bool = False,
        solid_shadows: bool = False,
    ) -> int:
        """Compute exact spell slot level accounting for Magical Lineage (Silent Image)."""
        skey = spell_name.strip().lower()
        if skey in ILLUSION_SPELL_CATALOG:
            base = ILLUSION_SPELL_CATALOG[skey].base_spell_level
        else:
            base = get_shadow_spell(skey).spell_level
        adj = (1 if threatening else 0) + (0 if fleeting else 0) + (1 if solid_shadows else 0)
        if skey == "silent image" and self.has_magical_lineage_silent_image and adj > 0:
            adj = max(0, adj - 1)
        return base + adj


@dataclass
class IllusoryEffect:
    """Live battlefield illusion (figment or glamer) with zero-leak per-observer disbelief."""

    effect_id: str
    spell_name: str
    subschool: str                           # "figment" | "glamer"
    spell_level: int                         # Base spell level (DC & Shadow Gambit 1d6/lvl)
    slot_level: int                          # Effective slot spent (Magical Lineage aware)
    caster_uid: int
    caster_team: int
    dc: int
    cells: FrozenSet[Tuple[int, int]]
    z: int = 0
    target_uid: Optional[int] = None
    kind: str = "wall"                       # "wall"|"pit"|"bridge_over_pit"|"fake_creature"|"terrain"|"invisibility"|"mirror_image"|"displacement"
    blocks_los: bool = False
    blocks_perceived_move: bool = False
    concealment: float = 0.0
    threatening_illusion: bool = False
    threatening_square: Optional[Tuple[int, int]] = None
    threatening_target_uid: Optional[int] = None
    threatened_save_rolled_by: Set[str] = field(default_factory=set)
    fleeting: bool = False
    persistent_rod: bool = False
    requires_concentration: bool = False
    is_concentrating: bool = False
    concentration_maintained_this_round: bool = False
    extended_rounds_max: int = 0
    extended_rounds_remaining: int = 0
    fixed_rounds_remaining: Optional[int] = None
    sensory_modalities: FrozenSet[str] = field(default_factory=lambda: frozenset({"visual"}))
    shadow_gambit_ready: bool = False
    disbelieved_by: Set[str] = field(default_factory=set)
    communicated_proof_by: Set[str] = field(default_factory=set)
    interacted_by: Set[str] = field(default_factory=set)
    concealed_cast: bool = False
    mirror_images_remaining: int = 0
    real_pit_cells: FrozenSet[Tuple[int, int]] = frozenset()
    pit_depth_ft: int = 20
    caster_mind_blank_shield: bool = False   # Optional house-rule flag; strict RAW uses target unit Mind Blank
    created_round: int = 1
    active: bool = True

    def is_on_autopilot(self) -> bool:
        """True when concentration ended and Wizard `Extended Illusions` sustains it."""
        return (
            self.active
            and self.requires_concentration
            and (not self.is_concentrating)
            and self.extended_rounds_remaining > 0
        )

    def min_dist_to_point(self, x: int, y: int, z: int = 0, footprint: int = 1) -> int:
        """3D Chebyshev distance from an observer footprint to the nearest illusion cell."""
        if not self.cells:
            return abs(self.z - z)
        best_2d = min(
            footprint_dist_2d(x, y, footprint, cx, cy, 1)
            for cx, cy in self.cells
        )
        return max(best_2d, abs(self.z - z))


@dataclass(frozen=True)
class SensoryCheckResult:
    """Outcome of checking an observer's special senses against an active `IllusoryEffect`."""

    bypassed: bool
    reason: str
    foiled_by_mind_blank: bool = False
    pinpointed_only: bool = False            # e.g. Tremorsense / Scent pinpoints square but 50% miss stays
    provides_evidence: bool = False          # e.g. Tremorsense/Scent sensory cue without auto-disbelieving visual figment
    sense_triggered: str = ""
    citation: str = ""


@dataclass(frozen=True)
class DisbeliefResult:
    """Outcome of an explicit interaction or communicated-proof Will disbelief save."""

    effect_id: str
    observer_key: str
    interaction_kind: str
    action_spent: str                        # "move"|"standard"|"attack"|"move_through"|"communicated_free"|"none"
    action_succeeded: bool
    rolled: bool
    d20_rolls: Tuple[int, ...] = ()
    will_mod: int = 0
    proof_bonus: int = 0
    dc: int = 0
    disbelieved: bool = False
    auto_proof: bool = False
    reason: str = ""


@dataclass(frozen=True)
class ConcentrationResult:
    """Outcome of maintaining or testing concentration on an active illusion."""

    effect_id: str
    maintained: bool
    action_used: str                         # "swift"|"standard"|"none"
    shifted_to_autopilot: bool = False
    extended_rounds_remaining: int = 0
    expired: bool = False
    concentration_roll: Optional[int] = None
    concentration_dc: Optional[int] = None
    reason: str = ""


@dataclass(frozen=True)
class ConcealSpellResult:
    """Outcome of `Conceal Spell` DC 15 + ranks + Cha vs max(Perception, Sense Motive, Spellcraft) + spell_level."""

    spell_name: str
    caster_uid: int
    bluff_roll: int
    sleight_roll: int
    observer_checks: Dict[str, Dict[str, Any]]
    concealed_from: FrozenSet[str]
    spotted_by: FrozenSet[str]
    fully_concealed: bool
    spellcraft_suppressed_for: FrozenSet[str]
    aoo_prevented_for: FrozenSet[str]
    counterspell_prevented_for: FrozenSet[str]
    belief_event_suppressed: bool
    conceal_dc: int = 0
    base_casting_time: str = "standard"
    effective_casting_time: str = "full_round"
    casting_time_increased: bool = True


@dataclass(frozen=True)
class ShadowGambitResult:
    """Outcome of snapping an active figment with `Shadow Gambit` (Inner Sea Magic p. 12)."""

    effect_id: str
    succeeded: bool
    target_uid: int
    damage_type: str
    spell_level: int
    raw_damage: int
    final_damage: int
    will_roll: int = 0
    will_total: int = 0
    dc: int = 0
    save_passed: bool = False
    figment_ended: bool = False
    reason: str = ""
    save_type: str = "ref"
    disbelieved_half: bool = False
    sr_blocked: bool = False
    touch_hit: Optional[bool] = None


@dataclass(frozen=True)
class FleetingDismissResult:
    """Outcome of dismissing an illusion (`Fleeting Spell` swift vs CRB standard)."""

    effect_id: str
    dismissed: bool
    action_used: str                         # "swift"|"standard"|"none"
    pit_victims: Tuple[Dict[str, Any], ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class ScoutingResult:
    """Outcome of pre-combat `Gloves of Reconnaissance` + `Stealth vs Perception` scouting."""

    used_gloves: bool
    gloves_rounds_remaining: int
    party_stealth_roll: int
    max_enemy_perception_roll: int
    surprise_round_granted: bool
    pre_staged_allowed: bool
    enemy_positions_mapped: bool
    detail: str


# ============================================================================
# 3. IllusionBoard — Zero-Leak Battlefield Illusion State Machine
# ============================================================================

class IllusionBoard:
    """Manages active figments, glamers, concentration, sensory counters, and zero-leak views."""

    def __init__(self) -> None:
        self.effects: Dict[str, IllusoryEffect] = {}
        self.caster_concentration: Dict[int, str] = {}           # caster_uid -> effect_id
        self.swift_concentration_used_round: Dict[Tuple[int, int], bool] = {}
        self._synced_glamers: Dict[str, Tuple[UnitV2, ActiveBuff]] = {}
        self._seq: int = 0
        self.event_log: List[str] = []

    def _next_id(self, spell_name: str) -> str:
        self._seq += 1
        slug = spell_name.strip().lower().replace(" ", "_")
        return f"ill_{self._seq}_{slug}"

    def active_effects(self) -> List[IllusoryEffect]:
        return [e for e in self.effects.values() if e.active]

    def get(self, effect_id: str) -> Optional[IllusoryEffect]:
        return self.effects.get(effect_id)

    # ------------------------------------------------------------------
    # Creating Illusions (Zero-Leak: NEVER grants free Will saves on cast)
    # ------------------------------------------------------------------

    def add_illusion(
        self,
        caster: UnitV2,
        spell_name: str,
        cells: Iterable[Tuple[int, int]],
        dc: int,
        *,
        kind: Optional[str] = None,
        z: int = 0,
        target_uid: Optional[int] = None,
        blocks_los: Optional[bool] = None,
        blocks_perceived_move: Optional[bool] = None,
        concealment: Optional[float] = None,
        threatening_illusion: bool = False,
        threatening_square: Optional[Tuple[int, int]] = None,
        threatening_target_uid: Optional[int] = None,
        metamagic_reducer: int = 0,
        fleeting: bool = False,
        persistent_rod: bool = False,
        extended_illusions_rounds: int = 0,
        caster_level: int = 12,
        slot_level: Optional[int] = None,
        concealed_cast: bool = False,
        real_pit_cells: Iterable[Tuple[int, int]] = (),
        pit_depth_ft: int = 20,
        briefed_allies: Sequence[Union[UnitV2, int, str]] = (),
        rng: Optional[np.random.Generator] = None,
        round_num: int = 1,
        effect_id: Optional[str] = None,
        mirror_images_override: Optional[int] = None,
        fixed_rounds_override: Optional[int] = None,
        caster_mind_blank_shield: bool = False,
    ) -> IllusoryEffect:
        """Place a new illusion onto the battlefield.

        Zero-leak invariant (CRB p. 212): No enemy automatically rolls a Will save
        on placement. Only `caster` and explicitly `briefed_allies` start aware that
        the figment is illusory.
        """
        tmpl = get_illusion_template(spell_name)
        eff_id = effect_id or self._next_id(tmpl.spell_name)
        eff_kind = kind or tmpl.default_kind

        # Round-9 (R9-09 #2, CRB p. 206): Casting ANY new spell interrupts active concentration on a prior spell
        # (shifting the prior spell to Extended Illusions autopilot if eligible, or ending it).
        if caster.uid in self.caster_concentration:
            prev_id = self.caster_concentration[caster.uid]
            if prev_id != eff_id:
                self.stop_concentration(caster.uid, prev_id)

        # Compute fixed duration (Fleeting Spell halves non-concentration durations per UI p. 150)
        fixed_rounds: Optional[int] = fixed_rounds_override
        if fixed_rounds is None and not tmpl.requires_concentration:
            if tmpl.duration_kind == "permanent":
                fixed_rounds = None
            elif tmpl.duration_kind == "rounds_per_level":
                fixed_rounds = max(1, caster_level // 2 if fleeting else caster_level)
            elif tmpl.duration_kind == "minutes_per_level":
                raw_r = 10 * max(1, caster_level)
                fixed_rounds = max(1, raw_r // 2 if fleeting else raw_r)
            elif tmpl.duration_kind == "hours_per_level":
                raw_r = 1200 * max(1, caster_level)
                fixed_rounds = max(1, raw_r // 2 if fleeting else raw_r)

        # Mirror Image count: 1d4 + floor(CL / 3), cap 8 (CRB p. 314)
        mi_count = 0
        if eff_kind == "mirror_image":
            if mirror_images_override is not None:
                mi_count = max(1, min(8, int(mirror_images_override)))
            else:
                gen = rng if rng is not None else np.random.default_rng(42)
                mi_count = min(8, int(gen.integers(1, 5)) + max(0, caster_level // 3))

        # Informed allies & caster know their own figment is illusory
        known_set: Set[str] = {observer_key(caster)}
        for ally in briefed_allies:
            known_set.add(observer_key(ally))

        caster_feats_l = {str(f).strip().lower() for f in getattr(caster.spec, "feats", ())}
        caster_tags_l = {str(t).strip().lower() for t in getattr(caster.spec, "tags", ())}
        eff_threatening = bool(threatening_illusion) and (tmpl.subschool == "figment") and ("threatening illusion" in caster_feats_l)
        # Ultimate Campaign p. 59: Magical Lineage / Wayang Spellhunter reduces metamagic slot cost by 1 (min +0)
        eff_reducer = max(0, int(metamagic_reducer))
        if eff_reducer == 0:
            s_slug = tmpl.spell_name.strip().lower().replace(" ", "_")
            if (
                f"magical_lineage_{s_slug}" in caster_tags_l
                or f"wayang_spellhunter_{s_slug}" in caster_tags_l
                or f"magical lineage ({tmpl.spell_name.strip().lower()})" in caster_feats_l
                or "magical lineage" in caster_feats_l
            ):
                eff_reducer = 1
        min_threat_slot = tmpl.base_spell_level + max(0, 1 - eff_reducer)
        if slot_level is not None and eff_threatening and int(slot_level) < min_threat_slot:
            # Threatening Illusion (+1 metamagic) requires paying the net slot adjustment (after reducers)
            eff_threatening = False
        eff_slot = int(slot_level) if slot_level is not None else (
            tmpl.base_spell_level + (max(0, 1 - eff_reducer) if eff_threatening else 0)
        )
        eff_blocks_los = tmpl.blocks_los_default if blocks_los is None else bool(blocks_los)
        eff_blocks_move = tmpl.blocks_move_default if blocks_perceived_move is None else bool(blocks_perceived_move)
        eff_conc = tmpl.concealment_default if concealment is None else float(concealment)

        if eff_kind == "fake_creature":
            # A creature figment occupies a square visually, does not usually seal a whole room's LOS
            if blocks_los is None:
                eff_blocks_los = False
            if blocks_perceived_move is None:
                eff_blocks_move = True
        elif eff_kind == "bridge_over_pit":
            # Fake bridge looks walkable, hides real pit underneath!
            if blocks_los is None:
                eff_blocks_los = False
            if blocks_perceived_move is None:
                eff_blocks_move = False

        shadow_ready = (tmpl.subschool == "figment") and (eff_kind not in ("mirror_image",))

        cells_fset = frozenset((int(x), int(y)) for x, y in cells)
        eff_threat_sq: Optional[Tuple[int, int]] = None
        if eff_threatening:
            if threatening_square is not None:
                eff_threat_sq = (int(threatening_square[0]), int(threatening_square[1]))
            elif cells_fset:
                eff_threat_sq = min(cells_fset)

        effect = IllusoryEffect(
            effect_id=eff_id,
            spell_name=tmpl.spell_name,
            subschool=tmpl.subschool,
            spell_level=tmpl.base_spell_level,
            slot_level=eff_slot,
            caster_uid=caster.uid,
            caster_team=caster.team,
            dc=int(dc),
            cells=cells_fset,
            z=int(z),
            target_uid=target_uid if target_uid is not None else (
                caster.uid if eff_kind in ("invisibility", "mirror_image", "displacement") else None
            ),
            kind=eff_kind,
            blocks_los=eff_blocks_los,
            blocks_perceived_move=eff_blocks_move,
            concealment=eff_conc,
            threatening_illusion=eff_threatening,
            threatening_square=eff_threat_sq,
            threatening_target_uid=threatening_target_uid,
            fleeting=bool(fleeting),
            persistent_rod=bool(persistent_rod),
            requires_concentration=tmpl.requires_concentration,
            is_concentrating=tmpl.requires_concentration,
            concentration_maintained_this_round=tmpl.requires_concentration,
            extended_rounds_max=(
                (tmpl.base_linger_rounds + max(0, int(extended_illusions_rounds)))
                if tmpl.requires_concentration
                else 0
            ),
            extended_rounds_remaining=0,
            fixed_rounds_remaining=fixed_rounds,
            sensory_modalities=tmpl.sensory_modalities,
            shadow_gambit_ready=shadow_ready,
            disbelieved_by=known_set,
            communicated_proof_by=set(),
            interacted_by=set(),
            concealed_cast=bool(concealed_cast),
            mirror_images_remaining=mi_count,
            real_pit_cells=frozenset((int(x), int(y)) for x, y in real_pit_cells),
            pit_depth_ft=int(pit_depth_ft),
            caster_mind_blank_shield=bool(caster_mind_blank_shield),
            created_round=int(round_num),
            active=True,
        )
        self.effects[eff_id] = effect
        if tmpl.requires_concentration:
            self.caster_concentration[caster.uid] = eff_id

        # Sync creature-targeted glamer/figment onto UnitV2 state when applicable
        if (target_uid is None or target_uid == caster.uid) and eff_kind in ("invisibility", "mirror_image", "displacement"):
            self._sync_unit_glamer_state(caster, effect)

        self.event_log.append(
            f"R{round_num}: Caster#{caster.uid} created {effect.spell_name} ({eff_kind}) "
            f"id={eff_id} DC={effect.dc} fleeting={effect.fleeting} threatening={effect.threatening_illusion}"
        )
        return effect

    def _sync_unit_glamer_state(self, target: UnitV2, effect: IllusoryEffect) -> None:
        if not effect.active:
            self._cleanup_unit_glamer_state(effect, target=target)
            return
        buff: Optional[ActiveBuff] = None
        if effect.kind == "invisibility":
            target.hidden = True
            buff = ActiveBuff(
                name=effect.spell_name,
                concealment=0.50,
                turns_left=effect.fixed_rounds_remaining or 12,
            )
            target.active_buffs.append(buff)
        elif effect.kind == "displacement":
            buff = ActiveBuff(
                name="Displacement",
                concealment=0.50,
                turns_left=effect.fixed_rounds_remaining or 12,
            )
            target.active_buffs.append(buff)
        elif effect.kind == "mirror_image":
            buff = ActiveBuff(
                name="Mirror Image",
                mirror_images=effect.mirror_images_remaining,
                turns_left=effect.fixed_rounds_remaining or 60,
            )
            target.active_buffs.append(buff)
        if buff is not None:
            self._synced_glamers[effect.effect_id] = (target, buff)

    def _cleanup_unit_glamer_state(
        self, effect: IllusoryEffect, target: Optional[UnitV2] = None
    ) -> None:
        """Remove synced ActiveBuff and clear `target.hidden` when a glamer is dismissed or expires."""
        synced = self._synced_glamers.pop(effect.effect_id, None)
        unit = synced[0] if synced is not None else target
        if unit is None:
            return
        if synced is not None:
            _, buff_obj = synced
            unit.active_buffs = [b for b in unit.active_buffs if b is not buff_obj]
        else:
            expected_names = {
                effect.spell_name,
                "Displacement" if effect.kind == "displacement" else "",
                "Mirror Image" if effect.kind == "mirror_image" else "",
            }
            removed = False
            kept: List[ActiveBuff] = []
            for b in unit.active_buffs:
                if (not removed) and b.name in expected_names:
                    removed = True
                    continue
                kept.append(b)
            unit.active_buffs = kept
        if effect.kind == "invisibility":
            still_invisible = any(
                e.active and e.effect_id != effect.effect_id and e.kind == "invisibility" and e.target_uid == unit.uid
                for e in self.effects.values()
            )
            if not still_invisible:
                unit.hidden = False

    # ------------------------------------------------------------------
    # Sensory Counters & Overrides (True Seeing, Mind Blank, Blindsight, Tremorsense, Scent)
    # ------------------------------------------------------------------

    def _subject_has_mind_blank(
        self,
        effect: IllusoryEffect,
        target_unit: Optional[UnitV2] = None,
        caster_unit: Optional[UnitV2] = None,
    ) -> bool:
        """Check whether `Mind Blank` protects the subject of this illusion from divinations."""
        # Creature-targeted illusions/glamers (`Invisibility Field`, `Displacement`, `Mirror Image`)
        if effect.kind in ("invisibility", "displacement", "mirror_image"):
            if target_unit is not None and "mind_blank" in target_unit.active_wards:
                return True
            if (
                caster_unit is not None
                and effect.target_uid == caster_unit.uid
                and "mind_blank" in caster_unit.active_wards
            ):
                return True
        # Optional caster shield flag if explicitly enabled for area figments
        if (
            effect.caster_mind_blank_shield
            and caster_unit is not None
            and "mind_blank" in caster_unit.active_wards
        ):
            return True
        return False

    def evaluate_senses(
        self,
        observer: UnitV2,
        effect: IllusoryEffect,
        senses: Optional[SensoryProfile],
        *,
        target_unit: Optional[UnitV2] = None,
        caster_unit: Optional[UnitV2] = None,
        bmap: Optional[BattleMap] = None,
    ) -> SensoryCheckResult:
        """Evaluate whether `observer`'s special senses bypass or detect `effect`."""
        if not effect.active or senses is None:
            return SensoryCheckResult(bypassed=False, reason="no_special_senses")

        # Distance from observer to effect (or target unit for creature-targeted glamers)
        if target_unit is not None and effect.kind in ("invisibility", "displacement", "mirror_image"):
            dist_3d = unit_dist_3d(observer, target_unit)
            dist_2d = unit_dist_2d(observer, target_unit)
            eff_z = target_unit.z
        else:
            dist_3d = effect.min_dist_to_point(
                observer.x, observer.y, observer.z, footprint=observer.spec.footprint
            )
            dist_2d = effect.min_dist_to_point(
                observer.x, observer.y, effect.z, footprint=observer.spec.footprint
            )
            eff_z = effect.z

        # 0. Mindless immunity to mind-affecting illusions (phantasms/patterns, CRB p. 212 / Bestiary pp. 307-309)
        is_obs_mindless = bool(senses.is_mindless or getattr(observer.spec, "is_mindless", False))
        if is_obs_mindless:
            eff_tmpl = ILLUSION_SPELL_CATALOG.get(effect.spell_name.strip().lower())
            is_mind_aff = bool(eff_tmpl.is_mind_affecting) if eff_tmpl is not None else (
                effect.subschool.strip().lower() in ("phantasm", "pattern")
            )
            if is_mind_aff:
                return SensoryCheckResult(
                    bypassed=True,
                    reason="mindless_immune_to_mind_affecting_illusion",
                    foiled_by_mind_blank=False,
                    sense_triggered="mindless",
                    citation="Bestiary 1 pp. 307-309 (Mindless immune to mind-affecting illusions)",
                )

        # Solid-wall Line of Effect / Line of Sight check on `bmap` (CRB p. 363; Bestiary 1 p. 298)
        solid_path_clear = True
        if bmap is not None:
            if target_unit is not None and effect.kind in ("invisibility", "displacement", "mirror_image"):
                solid_path_clear = has_los(
                    bmap,
                    observer.x,
                    observer.y,
                    observer.spec.footprint,
                    target_unit.x,
                    target_unit.y,
                    target_unit.spec.footprint,
                )
            elif effect.cells:
                solid_path_clear = any(
                    has_los(bmap, observer.x, observer.y, observer.spec.footprint, sqx, sqy, 1)
                    for (sqx, sqy) in effect.cells
                )

        subject_mind_blank = self._subject_has_mind_blank(
            effect, target_unit=target_unit, caster_unit=caster_unit
        )

        # 1. Blindsight (Bestiary UMR p. 298): non-visual echolocation/vibration sense.
        # Ignores visual figments AND visual glamers, requires clear Line of Effect (solid walls block it),
        # and is NOT foiled by Mind Blank.
        if senses.blindsight_sq > 0 and dist_3d <= senses.blindsight_sq and solid_path_clear:
            return SensoryCheckResult(
                bypassed=True,
                reason="blindsight_ignores_visual_illusion",
                foiled_by_mind_blank=False,
                sense_triggered="blindsight",
                citation="Bestiary 1 p. 298 (Blindsight)",
            )

        # 2. True Seeing (CRB p. 363, 120 ft = 24 sq; does NOT penetrate solid objects) vs Mind Blank (CRB p. 313 + Paizo FAQ)
        if senses.true_seeing and dist_3d <= senses.true_seeing_range_sq and solid_path_clear:
            ts_res = ILLUSION_OVERRIDE_ENGINE.resolve(
                "true_seeing_pierces",
                {
                    "observer_has_true_seeing": True,
                    "in_true_seeing_range": True,
                    "subject_protected_by_mind_blank": subject_mind_blank,
                },
            )
            if ts_res.value is True:
                return SensoryCheckResult(
                    bypassed=True,
                    reason="true_seeing_pierces_illusion",
                    foiled_by_mind_blank=False,
                    sense_triggered="true_seeing",
                    citation="CRB p. 363 (True Seeing)",
                )
            if subject_mind_blank:
                # Mind Blank foiled True Seeing! Continue checking non-divination senses below.
                mind_blank_foiled = True
            else:
                mind_blank_foiled = False
        else:
            mind_blank_foiled = False

        # 3. See Invisibility (CRB p. 339): beats Invisibility ONLY (not Displacement, Mirror Image, or figments)
        #    and requires unobstructed Line of Sight (solid walls block it).
        if senses.see_invisibility and effect.kind == "invisibility" and solid_path_clear:
            si_res = ILLUSION_OVERRIDE_ENGINE.resolve(
                "see_invisibility_pierces",
                {
                    "observer_has_see_invisibility": True,
                    "effect_kind": effect.kind,
                    "subject_protected_by_mind_blank": subject_mind_blank,
                },
            )
            if si_res.value is True:
                return SensoryCheckResult(
                    bypassed=True,
                    reason="see_invisibility_pierces_invisibility",
                    foiled_by_mind_blank=False,
                    sense_triggered="see_invisibility",
                    citation="CRB p. 339 (See Invisibility)",
                )
            if subject_mind_blank:
                mind_blank_foiled = True

        # 3b. Blindsense (Bestiary UMR p. 298; R8-07 #3): pinpoints invisible creatures' squares
        # within range (requires clear LoE) without negating total concealment (50% miss chance).
        if senses.blindsense_sq > 0 and dist_3d <= senses.blindsense_sq and solid_path_clear:
            if effect.kind == "invisibility":
                return SensoryCheckResult(
                    bypassed=False,
                    reason="blindsense_pinpoints_invisible_square_keeps_concealment",
                    foiled_by_mind_blank=mind_blank_foiled,
                    pinpointed_only=True,
                    sense_triggered="blindsense",
                    citation="Bestiary 1 p. 298 (Blindsense)",
                )

        # 4. Tremorsense (Bestiary UMR p. 305): detects ground-contact vibrations ONLY (z == 0).
        # Provides sensory evidence (absence of ground vibrations) without automatically
        # removing visual figment belief for non-interacted observers.
        if senses.tremorsense_sq > 0 and observer.z == 0 and dist_2d <= senses.tremorsense_sq:
            if effect.kind == "fake_creature" and eff_z == 0:
                return SensoryCheckResult(
                    bypassed=False,
                    reason="tremorsense_detects_no_ground_vibrations_from_figment",
                    foiled_by_mind_blank=mind_blank_foiled,
                    provides_evidence=True,
                    sense_triggered="tremorsense",
                    citation="Bestiary 1 p. 305 (Tremorsense)",
                )
            if effect.kind == "invisibility" and eff_z == 0:
                # Pinpoints exact square, but target STILL keeps 50% total concealment!
                return SensoryCheckResult(
                    bypassed=False,
                    reason="tremorsense_pinpoints_grounded_invisible_square",
                    foiled_by_mind_blank=mind_blank_foiled,
                    pinpointed_only=True,
                    sense_triggered="tremorsense",
                    citation="Bestiary 1 p. 305 (Tremorsense)",
                )

        # 5. Scent (Bestiary UMR p. 304): detects absence of odor on Silent/Minor Image figments
        # as sensory evidence without auto-disbelieving visual figments; defeated by Major Image
        # (olfactory + thermal, CRB p. 308).
        # Round-9 (R9-09 #3): Solid barriers (`bmap` line-of-effect blocked) prevent scent from exposing a figment.
        if senses.scent and dist_3d <= senses.scent_range_sq:
            scent_path_clear = True
            if bmap is not None:
                if target_unit is not None and effect.kind in ("invisibility", "displacement", "mirror_image"):
                    scent_path_clear = has_los(
                        bmap,
                        observer.x,
                        observer.y,
                        observer.spec.footprint,
                        target_unit.x,
                        target_unit.y,
                        target_unit.spec.footprint,
                    )
                elif effect.cells:
                    scent_path_clear = any(
                        has_los(bmap, observer.x, observer.y, observer.spec.footprint, sqx, sqy, 1)
                        for (sqx, sqy) in effect.cells
                    )
            if scent_path_clear:
                if effect.kind == "fake_creature":
                    if "olfactory" not in effect.sensory_modalities:
                        return SensoryCheckResult(
                            bypassed=False,
                            reason="scent_exposes_odorless_figment",
                            foiled_by_mind_blank=mind_blank_foiled,
                            provides_evidence=True,
                            sense_triggered="scent",
                            citation="Bestiary 1 p. 304 (Scent) vs CRB p. 343 (Silent Image)",
                        )
                    return SensoryCheckResult(
                        bypassed=False,
                        reason="major_image_olfactory_thermal_defeats_scent",
                        foiled_by_mind_blank=mind_blank_foiled,
                        sense_triggered="scent_foiled",
                        citation="CRB p. 308 (Major Image includes smell and thermal)",
                    )
                if effect.kind == "invisibility" and dist_3d <= 1:
                    return SensoryCheckResult(
                        bypassed=False,
                        reason="scent_pinpoints_adjacent_invisible_creature",
                        foiled_by_mind_blank=mind_blank_foiled,
                        pinpointed_only=True,
                        sense_triggered="scent",
                        citation="Bestiary 1 p. 304 (Scent)",
                    )

        if mind_blank_foiled:
            return SensoryCheckResult(
                bypassed=False,
                reason="true_seeing_or_see_invisibility_foiled_by_mind_blank",
                foiled_by_mind_blank=True,
                sense_triggered="mind_blank",
                citation="CRB p. 313 (Mind Blank)",
            )
        return SensoryCheckResult(bypassed=False, reason="illusion_holds")

    def is_disbelieved_or_bypassed(
        self,
        observer: UnitV2,
        effect: IllusoryEffect,
        senses: Optional[SensoryProfile] = None,
        *,
        target_unit: Optional[UnitV2] = None,
        caster_unit: Optional[UnitV2] = None,
        bmap: Optional[BattleMap] = None,
    ) -> bool:
        """True if `observer` has already disbelieved `effect` or bypasses it via special senses."""
        if not effect.active:
            return True
        okey = observer_key(observer)
        if okey in effect.disbelieved_by:
            return True
        if senses is not None:
            sres = self.evaluate_senses(
                observer, effect, senses, target_unit=target_unit, caster_unit=caster_unit, bmap=bmap
            )
            if sres.bypassed:
                return True
        return False

    # ------------------------------------------------------------------
    # Zero-Leak Map Projection & Line-of-Sight Checks
    # ------------------------------------------------------------------

    def effective_battle_map_for_observer(
        self,
        bmap: BattleMap,
        observer: UnitV2,
        senses: Optional[SensoryProfile] = None,
        *,
        caster_units_by_uid: Optional[Dict[int, UnitV2]] = None,
    ) -> BattleMap:
        """Return a zero-leak `BattleMap` projection reflecting what `observer` perceives.

        Undisbelieved, un-bypassed opaque figment walls/pits appear as real `TileModifier`s;
        disbelieved or bypassed figments are transparent and passable to `observer`.
        Never grants a free Will save!
        """
        proj = bmap.copy()
        okey = observer_key(observer)
        for eff in self.active_effects():
            if not eff.cells:
                continue
            if eff.kind in ("invisibility", "mirror_image", "displacement"):
                continue
            caster_u = caster_units_by_uid.get(eff.caster_uid) if caster_units_by_uid else None
            sense_bypassed = (
                senses is not None
                and self.evaluate_senses(observer, eff, senses, caster_unit=caster_u, bmap=bmap).bypassed
            )
            if sense_bypassed:
                continue
            if okey in eff.disbelieved_by:
                # CRB p. 299 (Illusory Wall): Only the caster can see through Illusory Wall;
                # non-caster disbelievers know they can move through it, but it remains visually opaque.
                if eff.spell_name.strip().lower() == "illusory wall" and observer.uid != eff.caster_uid and eff.blocks_los:
                    proj.add_modifier(
                        eff.cells,
                        TileModifier(
                            kind=f"illusion_{eff.kind}",
                            difficult=False,
                            concealment=eff.concealment,
                            blocks_move=False,
                            blocks_los=True,
                            turns_left=max(1, eff.extended_rounds_remaining or (eff.fixed_rounds_remaining or 1)),
                            owner_team=eff.caster_team,
                        ),
                    )
                continue
            if eff.blocks_los or eff.blocks_perceived_move or eff.concealment > 0.0:
                proj.add_modifier(
                    eff.cells,
                    TileModifier(
                        kind=f"illusion_{eff.kind}",
                        difficult=(eff.kind == "terrain"),
                        concealment=eff.concealment,
                        blocks_move=eff.blocks_perceived_move,
                        blocks_los=eff.blocks_los,
                        turns_left=max(1, eff.extended_rounds_remaining or (eff.fixed_rounds_remaining or 1)),
                        owner_team=eff.caster_team,
                    ),
                )
        return proj

    def has_los_with_illusions(
        self,
        bmap: BattleMap,
        observer: UnitV2,
        target: UnitV2,
        senses: Optional[SensoryProfile] = None,
        *,
        caster_units_by_uid: Optional[Dict[int, UnitV2]] = None,
    ) -> bool:
        """Check whether `observer` has unobstructed LOS to `target`, accounting for figment walls."""
        proj = self.effective_battle_map_for_observer(
            bmap, observer, senses, caster_units_by_uid=caster_units_by_uid
        )
        return has_los(
            proj,
            observer.x,
            observer.y,
            observer.spec.footprint,
            target.x,
            target.y,
            target.spec.footprint,
        )

    def blocking_wall_between(
        self,
        bmap: BattleMap,
        observer: UnitV2,
        target: UnitV2,
        senses: Optional[SensoryProfile] = None,
    ) -> Optional[IllusoryEffect]:
        """Return the first active undisbelieved illusory wall blocking LOS between `observer` and `target`."""
        if not has_los(
            bmap,
            observer.x,
            observer.y,
            observer.spec.footprint,
            target.x,
            target.y,
            target.spec.footprint,
        ):
            return None  # Blocked by real terrain already
        okey = observer_key(observer)
        for eff in self.active_effects():
            if not eff.blocks_los or not eff.cells:
                continue
            sense_bypassed = (
                senses is not None
                and self.evaluate_senses(observer, eff, senses, bmap=bmap).bypassed
            )
            if sense_bypassed:
                continue
            if okey in eff.disbelieved_by:
                # CRB p. 299: Non-caster disbelievers still cannot see through Illusory Wall.
                if not (eff.spell_name.strip().lower() == "illusory wall" and observer.uid != eff.caster_uid):
                    continue
            tmp = bmap.copy()
            tmp.add_modifier(
                eff.cells,
                TileModifier(kind="illusion_wall", blocks_los=True, blocks_move=eff.blocks_perceived_move),
            )
            if not has_los(
                tmp,
                observer.x,
                observer.y,
                observer.spec.footprint,
                target.x,
                target.y,
                target.spec.footprint,
            ):
                return eff
        return None

    # ------------------------------------------------------------------
    # Explicit Interaction Disbelief & Communicated Proof (CRB p. 212)
    # ------------------------------------------------------------------

    def interact_with_illusion(
        self,
        observer: UnitV2,
        effect_id: str,
        interaction_kind: str,
        rng: np.random.Generator,
        *,
        action_cost: Optional[str] = None,
        senses: Optional[SensoryProfile] = None,
        round_num: int = 1,
        bmap: Optional[BattleMap] = None,
    ) -> DisbeliefResult:
        """Resolve an explicit interaction with an illusion (CRB p. 212).

        `interaction_kind`:
          - `"study"`: study the illusion carefully -> spends move (default) or standard action -> Will save.
          - `"attack"`: spend standard/attack action striking the figment -> Will save.
          - `"move_through"` / `"physical_proof"`: physically walk/pass through an illusory wall ->
            incontrovertible proof -> automatic disbelief!
        """
        eff = self.effects.get(effect_id)
        okey = observer_key(observer)
        if eff is None or not eff.active:
            return DisbeliefResult(
                effect_id=effect_id,
                observer_key=okey,
                interaction_kind=interaction_kind,
                action_spent="none",
                action_succeeded=False,
                rolled=False,
                disbelieved=True,
                reason="effect_inactive",
            )

        if okey in eff.disbelieved_by:
            return DisbeliefResult(
                effect_id=effect_id,
                observer_key=okey,
                interaction_kind=interaction_kind,
                action_spent="none",
                action_succeeded=True,
                rolled=False,
                disbelieved=True,
                reason="already_disbelieved",
            )

        kind = interaction_kind.strip().lower()
        cost = action_cost
        if cost is None:
            if kind == "study":
                cost = "move"
            elif kind == "attack":
                cost = "standard"
            elif kind in ("move_through", "physical_proof"):
                cost = "move_through"
            else:
                cost = "move"
        else:
            cost = str(cost).strip().lower()
            # Round-8 (R8-07 #4): Study / attack disbelief cannot bypass action economy via "free"/"none"
            if kind == "study" and cost not in ("move", "standard"):
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=False,
                    rolled=False,
                    disbelieved=False,
                    reason="invalid_action_cost_for_study",
                )
            if kind == "attack" and cost not in ("standard", "full"):
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=False,
                    rolled=False,
                    disbelieved=False,
                    reason="invalid_action_cost_for_attack",
                )
            # Round-9 (R9-01 #5): `move_through` / `physical_proof` cannot bypass movement via "none"/"free"
            if kind in ("move_through", "physical_proof") and cost not in ("move", "move_through", "full"):
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=False,
                    rolled=False,
                    disbelieved=False,
                    reason="invalid_action_cost_for_move_through",
                )

        # Round-6 hardening (R6-08 #1): Check passive continuous sensory bypass (Blindsight,
        # True Seeing, See Invisibility, Tremorsense) BEFORE charging a move/standard study action!
        if senses is not None:
            sres_pre = self.evaluate_senses(observer, eff, senses, bmap=bmap)
            if sres_pre.bypassed and sres_pre.sense_triggered in ("blindsight", "true_seeing", "see_invisibility", "tremorsense"):
                eff.disbelieved_by.add(okey)
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=True,
                    rolled=False,
                    dc=eff.dc,
                    disbelieved=True,
                    auto_proof=True,
                    reason=sres_pre.reason,
                )

        # Round-10 (R10-09 #1): Reject physical proof against non-figments BEFORE spending the move action!
        if kind in ("move_through", "physical_proof"):
            if eff.subschool != "figment" or eff.kind in ("invisibility", "displacement", "mirror_image"):
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=False,
                    rolled=False,
                    dc=eff.dc,
                    disbelieved=False,
                    auto_proof=False,
                    reason="physical_proof_requires_figment",
                )

        # Enforce real TurnActionBudget cost!
        if cost in ("move", "move_through"):
            if not observer.action_budget.spend_move():
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=False,
                    rolled=False,
                    disbelieved=False,
                    reason="no_move_action_remaining",
                )
        elif cost == "standard":
            if not observer.action_budget.spend_standard():
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent="none",
                    action_succeeded=False,
                    rolled=False,
                    disbelieved=False,
                    reason="no_standard_action_remaining",
                )

        eff.interacted_by.add(okey)

        # Incontrovertible physical proof (walking directly through an illusory stone wall, CRB p. 212)
        if kind in ("move_through", "physical_proof"):
            eff.disbelieved_by.add(okey)
            self.event_log.append(
                f"R{round_num}: Unit#{observer.uid} passed physically through {eff.spell_name} ({eff.effect_id}) -> auto-disbelieved"
            )
            return DisbeliefResult(
                effect_id=effect_id,
                observer_key=okey,
                interaction_kind=kind,
                action_spent=cost,
                action_succeeded=True,
                rolled=False,
                dc=eff.dc,
                disbelieved=True,
                auto_proof=True,
                reason="incontrovertible_physical_proof",
            )

        # Sensory bypass check if senses provided
        if senses is not None:
            sres = self.evaluate_senses(observer, eff, senses, bmap=bmap)
            if sres.bypassed:
                eff.disbelieved_by.add(okey)
                return DisbeliefResult(
                    effect_id=effect_id,
                    observer_key=okey,
                    interaction_kind=kind,
                    action_spent=cost,
                    action_succeeded=True,
                    rolled=False,
                    dc=eff.dc,
                    disbelieved=True,
                    auto_proof=True,
                    reason=sres.reason,
                )

        return self._roll_will_disbelief(observer, eff, kind, cost, rng, round_num=round_num)

    def _roll_will_disbelief(
        self,
        observer: UnitV2,
        eff: IllusoryEffect,
        interaction_kind: str,
        action_spent: str,
        rng: np.random.Generator,
        *,
        round_num: int = 1,
    ) -> DisbeliefResult:
        okey = observer_key(observer)
        proof_bonus = 4 if okey in eff.communicated_proof_by else 0
        # Gnome Illusion Resistance racial +2 vs illusions if tagged
        racial_bonus = 2 if ("gnome" in observer.spec.tags or "illusion_resistance" in observer.spec.tags) else 0
        will_mod = observer.spec.will + observer.conditions.combat_penalties()["saves"] + racial_bonus

        n_rolls = 2 if eff.persistent_rod else 1
        rolls: List[int] = []
        all_passed = True
        for _ in range(n_rolls):
            d20 = int(rng.integers(1, 21))
            rolls.append(d20)
            passed_one = (d20 == 20) or ((d20 != 1) and (d20 + will_mod + proof_bonus >= eff.dc))
            if not passed_one:
                all_passed = False

        if all_passed:
            eff.disbelieved_by.add(okey)

        self.event_log.append(
            f"R{round_num}: Unit#{observer.uid} Will disbelief vs {eff.spell_name} ({interaction_kind}) "
            f"rolls={rolls} +{will_mod}+{proof_bonus} vs DC {eff.dc} -> {'DISBELIEVED' if all_passed else 'BELIEVED'}"
        )
        return DisbeliefResult(
            effect_id=eff.effect_id,
            observer_key=okey,
            interaction_kind=interaction_kind,
            action_spent=action_spent,
            action_succeeded=True,
            rolled=True,
            d20_rolls=tuple(rolls),
            will_mod=will_mod,
            proof_bonus=proof_bonus,
            dc=eff.dc,
            disbelieved=all_passed,
            reason="will_save_passed" if all_passed else "will_save_failed",
        )

    def communicate_proof(
        self,
        effect_id: str,
        shouter: UnitV2,
        allies: Sequence[UnitV2],
        rng: np.random.Generator,
        *,
        earshot_sq: int = 12,
        round_num: int = 1,
    ) -> Dict[str, DisbeliefResult]:
        """CRB p. 212: A disbelieving viewer communicates proof to allies (+4 Will disbelief save)."""
        eff = self.effects.get(effect_id)
        if eff is None or not eff.active:
            return {}
        if observer_key(shouter) not in eff.disbelieved_by:
            return {}

        results: Dict[str, DisbeliefResult] = {}
        for ally in allies:
            if not ally.alive or ally.uid == shouter.uid or ally.team != shouter.team:
                continue
            if unit_dist_3d(shouter, ally) > earshot_sq:
                continue
            akey = observer_key(ally)
            if akey in eff.disbelieved_by or akey in eff.communicated_proof_by:
                # Round-8 (R8-07 #1): One communicated +4 save per observer per illusion (no infinite retries)
                continue
            eff.communicated_proof_by.add(akey)
            results[akey] = self._roll_will_disbelief(
                ally, eff, "communicated_proof", "communicated_free", rng, round_num=round_num
            )
        return results

    # ------------------------------------------------------------------
    # Multi-Round Concentration, Effortless Trickery & Extended Illusions
    # ------------------------------------------------------------------

    def maintain_concentration(
        self,
        caster: UnitV2,
        effect_id: str,
        *,
        has_effortless_trickery: Optional[bool] = None,
        allow_standard_fallback: bool = False,
        move_cells: Optional[Iterable[Tuple[int, int]]] = None,
        round_num: int = 1,
    ) -> ConcentrationResult:
        """Maintain concentration on an active illusion, enforcing `TurnActionBudget`.

        Per CRB p. 343 (`Silent Image`/`Minor Image`/`Major Image`), maintaining
        concentration also lets the caster pilot/reposition the figment (`move_cells`).
        """
        eff = self.effects.get(effect_id)
        if eff is None or not eff.active:
            return ConcentrationResult(
                effect_id=effect_id,
                maintained=False,
                action_used="none",
                expired=True,
                reason="effect_not_active",
            )
        if not eff.requires_concentration or not eff.is_concentrating:
            return ConcentrationResult(
                effect_id=effect_id,
                maintained=False,
                action_used="none",
                shifted_to_autopilot=eff.is_on_autopilot(),
                extended_rounds_remaining=eff.extended_rounds_remaining,
                reason="not_currently_concentrating",
            )

        if eff.concentration_maintained_this_round:
            return ConcentrationResult(
                effect_id=effect_id,
                maintained=False,
                action_used="none",
                reason="already_maintained_this_round",
            )

        has_et = (
            has_effortless_trickery
            if has_effortless_trickery is not None
            else any("effortless trickery" in f.lower() for f in caster.spec.feats)
        )
        swift_used = self.swift_concentration_used_round.get((caster.uid, round_num), False)
        if has_et and swift_used and not allow_standard_fallback:
            return ConcentrationResult(
                effect_id=effect_id,
                maintained=False,
                action_used="none",
                reason="effortless_trickery_once_per_round",
            )
        res = ILLUSION_OVERRIDE_ENGINE.resolve(
            "illusion_concentration_action",
            {
                "has_effortless_trickery": has_et,
                "is_illusion_spell": True,
                "swift_concentration_already_used": swift_used,
            },
        )
        action_needed = str(res.value)

        if action_needed == "swift":
            if caster.action_budget.spend_swift():
                eff.concentration_maintained_this_round = True
                if move_cells is not None:
                    eff.cells = frozenset((int(x), int(y)) for x, y in move_cells)
                self.swift_concentration_used_round[(caster.uid, round_num)] = True
                self.caster_concentration[caster.uid] = eff.effect_id
                return ConcentrationResult(
                    effect_id=effect_id,
                    maintained=True,
                    action_used="swift",
                    reason="effortless_trickery_swift_concentration",
                )
            if not allow_standard_fallback:
                return ConcentrationResult(
                    effect_id=effect_id,
                    maintained=False,
                    action_used="none",
                    reason="swift_action_unavailable",
                )
            action_needed = "standard"

        if action_needed == "standard":
            if caster.action_budget.spend_standard():
                eff.concentration_maintained_this_round = True
                if move_cells is not None:
                    eff.cells = frozenset((int(x), int(y)) for x, y in move_cells)
                self.caster_concentration[caster.uid] = eff.effect_id
                return ConcentrationResult(
                    effect_id=effect_id,
                    maintained=True,
                    action_used="standard",
                    reason="standard_action_concentration",
                )
            return ConcentrationResult(
                effect_id=effect_id,
                maintained=False,
                action_used="none",
                reason="standard_action_unavailable",
            )

        return ConcentrationResult(
            effect_id=effect_id, maintained=False, action_used="none", reason="unsupported_action"
        )

    def stop_concentration(
        self,
        caster_uid: int,
        effect_id: Optional[str] = None,
    ) -> Optional[IllusoryEffect]:
        """End active concentration, transitioning to `Extended Illusions` autopilot if available."""
        eid = effect_id or self.caster_concentration.get(caster_uid)
        if eid is None:
            return None
        eff = self.effects.get(eid)
        if self.caster_concentration.get(caster_uid) == eid:
            del self.caster_concentration[caster_uid]
        if eff is None or not eff.active:
            return eff
        eff.is_concentrating = False
        eff.concentration_maintained_this_round = False
        if eff.extended_rounds_max > 0:
            eff.extended_rounds_remaining = eff.extended_rounds_max
        else:
            eff.active = False
            self._cleanup_unit_glamer_state(eff)
        return eff

    def check_concentration_on_damage(
        self,
        caster: UnitV2,
        damage_taken: int,
        rng: np.random.Generator,
        *,
        caster_level: int = 12,
        casting_stat_mod: int = 7,
        continuous_damage: bool = False,
    ) -> Optional[ConcentrationResult]:
        """CRB p. 206: Concentration check on damage while concentrating.

        - Instantaneous injury (`continuous_damage=False`): `DC = 10 + damage + spell_level`.
        - Continuous damage (`continuous_damage=True`): `DC = 10 + floor(damage / 2) + spell_level`.
        """
        eid = self.caster_concentration.get(caster.uid)
        if eid is None or damage_taken <= 0:
            return None
        eff = self.effects.get(eid)
        if eff is None or not eff.active or not eff.is_concentrating:
            return None

        dmg_term = (int(damage_taken) // 2) if continuous_damage else int(damage_taken)
        dc = 10 + dmg_term + eff.spell_level
        d20 = int(rng.integers(1, 21))
        total = d20 + int(caster_level) + int(casting_stat_mod)
        if total >= dc:
            return ConcentrationResult(
                effect_id=eid,
                maintained=True,
                action_used="none",
                concentration_roll=total,
                concentration_dc=dc,
                reason="damage_concentration_passed",
            )
        self.stop_concentration(caster.uid, eid)
        return ConcentrationResult(
            effect_id=eid,
            maintained=False,
            action_used="none",
            shifted_to_autopilot=eff.is_on_autopilot(),
            extended_rounds_remaining=eff.extended_rounds_remaining,
            expired=not eff.active,
            concentration_roll=total,
            concentration_dc=dc,
            reason="damage_concentration_failed",
        )

    def advance_caster_turn(self, caster_uid: int) -> Dict[str, Any]:
        """Tick durations & autopilot clocks at the start of `caster_uid`'s new turn."""
        expired: List[str] = []
        autopilot_ticked: List[str] = []
        dropped_to_autopilot: List[str] = []

        for eff in list(self.effects.values()):
            if not eff.active or eff.caster_uid != caster_uid:
                continue
            if eff.requires_concentration:
                if eff.is_concentrating:
                    if not eff.concentration_maintained_this_round:
                        # Caster did not maintain concentration on the turn that just ended:
                        # transition to linger/autopilot and consume that 1 elapsed round immediately (no off-by-one!).
                        self.stop_concentration(caster_uid, eff.effect_id)
                        if eff.active:
                            eff.extended_rounds_remaining -= 1
                            if eff.extended_rounds_remaining <= 0:
                                eff.active = False
                                self._cleanup_unit_glamer_state(eff)
                                expired.append(eff.effect_id)
                            else:
                                dropped_to_autopilot.append(eff.effect_id)
                        else:
                            expired.append(eff.effect_id)
                    else:
                        # Reset flag for the new round; caster must maintain again this turn
                        eff.concentration_maintained_this_round = False
                else:
                    # On Extended Illusions / base post-concentration linger autopilot
                    eff.extended_rounds_remaining -= 1
                    autopilot_ticked.append(eff.effect_id)
                    if eff.extended_rounds_remaining <= 0:
                        eff.active = False
                        self._cleanup_unit_glamer_state(eff)
                        expired.append(eff.effect_id)
            elif eff.fixed_rounds_remaining is not None:
                eff.fixed_rounds_remaining -= 1
                if eff.fixed_rounds_remaining <= 0:
                    eff.active = False
                    self._cleanup_unit_glamer_state(eff)
                    expired.append(eff.effect_id)

        return {
            "expired": expired,
            "autopilot_ticked": autopilot_ticked,
            "dropped_to_autopilot": dropped_to_autopilot,
        }

    # ------------------------------------------------------------------
    # Fleeting Spell Swift Dismissal & Pit-Bridge Drop
    # ------------------------------------------------------------------

    def dismiss_illusion(
        self,
        caster: UnitV2,
        effect_id: str,
        *,
        units: Optional[Sequence[UnitV2]] = None,
        rng: Optional[np.random.Generator] = None,
        round_num: int = 1,
    ) -> FleetingDismissResult:
        """Dismiss an illusion (`Fleeting Spell` swift action vs CRB standard action).

        If dismissing a `bridge_over_pit` figment, any grounded creature standing on
        `real_pit_cells` must make a Reflex DC 20 save to catch the edge or fall into
        the real pit (`depth // 10` d6 falling damage + `prone`).
        """
        eff = self.effects.get(effect_id)
        if eff is None or not eff.active:
            return FleetingDismissResult(
                effect_id=effect_id, dismissed=False, action_used="none", reason="effect_inactive"
            )
        if eff.caster_uid != caster.uid:
            return FleetingDismissResult(
                effect_id=effect_id, dismissed=False, action_used="none", reason="not_caster"
            )
        # CRB pp. 292, 300; UI p. 150: Non-dismissible spells (Illusory Wall, Hallucinatory Terrain)
        # cannot be dismissed unless modified by Fleeting Spell.
        tmpl = ILLUSION_SPELL_CATALOG.get(eff.spell_name.strip().lower())
        if tmpl is not None and (not tmpl.dismissible) and (not eff.fleeting):
            return FleetingDismissResult(
                effect_id=effect_id,
                dismissed=False,
                action_used="none",
                reason="spell_not_dismissible",
            )

        res = ILLUSION_OVERRIDE_ENGINE.resolve(
            "illusion_dismiss_action",
            {"is_fleeting": eff.fleeting},
        )
        action_needed = str(res.value)
        if action_needed == "swift":
            if not caster.action_budget.spend_swift():
                return FleetingDismissResult(
                    effect_id=effect_id,
                    dismissed=False,
                    action_used="none",
                    reason="no_swift_action_remaining",
                )
        else:
            if not caster.action_budget.spend_standard():
                return FleetingDismissResult(
                    effect_id=effect_id,
                    dismissed=False,
                    action_used="none",
                    reason="no_standard_action_remaining",
                )

        if self.caster_concentration.get(caster.uid) == effect_id:
            del self.caster_concentration[caster.uid]
        eff.is_concentrating = False
        eff.extended_rounds_remaining = 0
        eff.active = False
        self._cleanup_unit_glamer_state(
            eff, target=caster if eff.target_uid == caster.uid else None
        )

        pit_victims: List[Dict[str, Any]] = []
        if eff.kind == "bridge_over_pit" and eff.real_pit_cells and units:
            gen = rng if rng is not None else np.random.default_rng(42)
            n_d6 = max(1, eff.pit_depth_ft // 10)
            for u in units:
                if not u.alive or u.z > 0:
                    continue
                if set(u.footprint_tiles()) & eff.real_pit_cells:
                    # Flying creatures hover; grounded creatures must Reflex DC 20 or fall
                    if u.spec.fly_sq > 0:
                        pit_victims.append({"uid": u.uid, "fell": False, "damage": 0, "reason": "flying"})
                        continue
                    d20 = int(gen.integers(1, 21))
                    ref_mod = u.spec.ref + u.conditions.combat_penalties()["saves"]
                    caught_edge = (d20 == 20) or ((d20 != 1) and (d20 + ref_mod >= 20))
                    if caught_edge:
                        pit_victims.append({"uid": u.uid, "fell": False, "damage": 0, "reflex_total": d20 + ref_mod})
                    else:
                        fall_dmg = int(sum(int(gen.integers(1, 7)) for _ in range(n_d6)))
                        u.hp = max(0, u.hp - fall_dmg)
                        u.prone = True
                        u.conditions.apply("prone", turns=2, is_magical=False)
                        pit_victims.append({
                            "uid": u.uid,
                            "fell": True,
                            "damage": fall_dmg,
                            "reflex_total": d20 + ref_mod,
                        })

        self.event_log.append(
            f"R{round_num}: Caster#{caster.uid} dismissed {eff.spell_name} ({eff.effect_id}) via {action_needed} action"
        )
        return FleetingDismissResult(
            effect_id=effect_id,
            dismissed=True,
            action_used=action_needed,
            pit_victims=tuple(pit_victims),
            reason="fleeting_swift_dismiss" if action_needed == "swift" else "standard_dismiss",
        )

    # ------------------------------------------------------------------
    # Threatening Illusion Flanking & Shadow Gambit Heads-I-Win Loop
    # ------------------------------------------------------------------

    def is_flanking_with_illusions(
        self,
        attacker: UnitV2,
        target: UnitV2,
        units: List[UnitV2],
        bmap: BattleMap,
        *,
        target_senses: Optional[SensoryProfile] = None,
        ax: Optional[int] = None,
        ay: Optional[int] = None,
        az: Optional[int] = None,
        rng: Optional[np.random.Generator] = None,
    ) -> Tuple[bool, Optional[str]]:
        """Check melee flanking including real allies AND active `Threatening Illusion` figments.

        Gnomes of Golarion p. 27:
        - A Threatening Illusion threatens only ONE designated 5-ft square and flanks only ONE target.
        - When first threatened, the target immediately receives a Will disbelief save (`rng` provided).

        Returns `(is_flanking, threatening_effect_id_or_None)`.
        """
        if attacker.spec.melee_single is None or attacker.grappled_turns > 0:
            return (False, None)
        if not can_melee_reach(attacker, target, bmap, ax=ax, ay=ay, az=az):
            return (False, None)
        # Oozes and flanking-immune creatures cannot be flanked
        if "flanking" in target.conditions.immunities:
            return (False, None)

        if is_flanking_v2(attacker, target, units, bmap, ax=ax, ay=ay, az=az):
            return (True, None)

        x1 = attacker.x if ax is None else ax
        y1 = attacker.y if ay is None else ay
        acx = x1 + 0.5 * attacker.spec.footprint
        acy = y1 + 0.5 * attacker.spec.footprint
        tcx = target.x + 0.5 * target.spec.footprint
        tcy = target.y + 0.5 * target.spec.footprint
        tkey = observer_key(target)

        for eff in self.active_effects():
            if not eff.threatening_illusion or eff.caster_team != attacker.team or not eff.cells:
                continue
            # Single-target flanking constraint (Gnomes of Golarion p. 27)
            if eff.threatening_target_uid is not None and eff.threatening_target_uid != target.uid:
                continue
            if self.is_disbelieved_or_bypassed(target, eff, target_senses, bmap=bmap):
                continue
            # Figment must threaten `target` (single 5-ft square, adjacent 2D & same altitude band)
            if abs(eff.z - target.z) > 1:
                continue
            threat_sq = eff.threatening_square if eff.threatening_square is not None else min(eff.cells)
            if threat_sq not in eff.cells:
                threat_sq = min(eff.cells)
            fx, fy = threat_sq
            if footprint_dist_2d(fx, fy, 1, target.x, target.y, target.spec.footprint) <= 1:
                if _opposite_side(acx, acy, fx + 0.5, fy + 0.5, tcx, tcy):
                    # Initial Will disbelief save when first threatened (Gnomes of Golarion p. 27)
                    if rng is not None and tkey not in eff.threatened_save_rolled_by:
                        eff.threatened_save_rolled_by.add(tkey)
                        eff.interacted_by.add(tkey)
                        racial_bonus = 2 if "illusion_resistance" in getattr(target.spec, "tags", frozenset()) else 0
                        will_mod = target.spec.will + target.conditions.combat_penalties()["will"] + racial_bonus
                        n_rolls = 2 if eff.persistent_rod else 1
                        rolls = [int(rng.integers(1, 21)) for _ in range(n_rolls)]
                        passed = all(
                            (r == 20) or ((r != 1) and (r + will_mod >= eff.dc))
                            for r in rolls
                        )
                        if passed:
                            eff.disbelieved_by.add(tkey)
                            continue
                    if eff.threatening_target_uid is None:
                        eff.threatening_target_uid = target.uid
                    return (True, eff.effect_id)
        return (False, None)

    def trigger_shadow_gambit(
        self,
        caster: UnitV2,
        effect_id: str,
        target: UnitV2,
        rng: np.random.Generator,
        *,
        damage_type: str = "fire",
        round_num: int = 1,
        boards: Optional[Dict[int, BeliefBoardV2]] = None,
        target_senses: Optional[SensoryProfile] = None,
        spend_action: bool = True,
        delivery: str = "ref",
        subject_to_sr: bool = True,
        caster_level: Optional[int] = None,
    ) -> ShadowGambitResult:
        """Snap an active figment via `Shadow Gambit` (Inner Sea Magic p. 12).

        - Ends the figment to deal `1d6 / spell level` damage.
        - Delivery: melee touch attack (`delivery="touch"`), Reflex half (`delivery="ref"`), or Fortitude half (`delivery="fort"`).
        - If the target has already disbelieved/bypassed the figment, it still takes HALF damage (not 0!).
        - Routes damage through SR, Evasion, Vulnerability, ER, DR, Incorporeal, Swarm, and Temp HP.
        """
        eff = self.effects.get(effect_id)
        if eff is None or not eff.active or not eff.shadow_gambit_ready:
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=0,
                raw_damage=0,
                final_damage=0,
                reason="figment_unavailable_or_not_eligible",
            )
        if eff.subschool != "figment":
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=eff.spell_level,
                raw_damage=0,
                final_damage=0,
                reason="not_figment_subschool",
            )
        caster_feats_l = {str(f).strip().lower() for f in getattr(caster.spec, "feats", ())}
        if "shadow gambit" not in caster_feats_l:
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=eff.spell_level,
                raw_damage=0,
                final_damage=0,
                reason="missing_shadow_gambit_feat",
            )
        if eff.caster_uid != caster.uid:
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=eff.spell_level,
                raw_damage=0,
                final_damage=0,
                reason="not_figment_caster",
            )
        if not target.alive:
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=eff.spell_level,
                raw_damage=0,
                final_damage=0,
                reason="target_not_alive",
            )
        # Target must be within or adjacent to the figment's area
        if eff.min_dist_to_point(target.x, target.y, target.z, target.spec.footprint) > 1:
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=eff.spell_level,
                raw_damage=0,
                final_damage=0,
                reason="target_out_of_figment_reach",
            )

        if spend_action and not caster.action_budget.spend_standard():
            return ShadowGambitResult(
                effect_id=effect_id,
                succeeded=False,
                target_uid=target.uid,
                damage_type=damage_type,
                spell_level=eff.spell_level,
                raw_damage=0,
                final_damage=0,
                reason="no_standard_action_remaining",
            )

        # Check whether target already disbelieved/bypassed BEFORE ending the figment!
        already_disbelieved = self.is_disbelieved_or_bypassed(target, eff, target_senses)

        # Shadow Gambit immediately ends the figment
        if self.caster_concentration.get(caster.uid) == effect_id:
            del self.caster_concentration[caster.uid]
        eff.is_concentrating = False
        eff.extended_rounds_remaining = 0
        eff.active = False
        self._cleanup_unit_glamer_state(
            eff, target=caster if eff.target_uid == caster.uid else None
        )

        dt = damage_type.lower().strip()
        deliv = delivery.strip().lower()
        if deliv not in ("touch", "ref", "fort"):
            deliv = "ref"

        # Spell Resistance check (Inner Sea Magic p. 12: SR applies)
        eff_cl = max(
            1,
            int(caster_level) if caster_level is not None else (
                caster.spec.hit_dice if caster.spec.hit_dice > 0 else max(1, int(round(caster.spec.cr)))
            ),
        )
        if subject_to_sr and target.spec.sr > 0:
            sr_roll = int(rng.integers(1, 21)) + eff_cl
            if sr_roll < target.spec.sr:
                return ShadowGambitResult(
                    effect_id=effect_id,
                    succeeded=False,
                    target_uid=target.uid,
                    damage_type=dt,
                    spell_level=eff.spell_level,
                    raw_damage=0,
                    final_damage=0,
                    dc=eff.dc,
                    figment_ended=True,
                    reason="blocked_by_sr",
                    save_type=deliv,
                    disbelieved_half=already_disbelieved,
                    sr_blocked=True,
                )

        n_dice = max(1, int(eff.spell_level))
        raw_dmg = int(sum(int(rng.integers(1, 7)) for _ in range(n_dice)))

        # Inner Sea Magic p. 12: Disbelieved target takes half damage (not 0!)
        working_dmg = float(math.floor(raw_dmg * 0.5)) if already_disbelieved else float(raw_dmg)

        d20 = int(rng.integers(1, 21))
        total = d20
        passed = False
        touch_hit: Optional[bool] = None

        if deliv == "touch":
            atk_mod = (
                caster.spec.melee_single.atk if caster.spec.melee_single is not None
                else max(1, int(round(caster.spec.cr * 0.5)))
            ) + caster.conditions.combat_penalties()["attack"]
            total = d20 + atk_mod
            tgt_tac = target.spec.touch_ac + target.buff_touch_bonus() + target.conditions.combat_penalties()["ac"]
            touch_hit = (d20 == 20) or ((d20 != 1) and (total >= tgt_tac))
            if not touch_hit:
                return ShadowGambitResult(
                    effect_id=effect_id,
                    succeeded=False,
                    target_uid=target.uid,
                    damage_type=dt,
                    spell_level=eff.spell_level,
                    raw_damage=raw_dmg,
                    final_damage=0,
                    will_roll=d20,
                    will_total=total,
                    dc=tgt_tac,
                    save_passed=False,
                    figment_ended=True,
                    reason="touch_attack_missed",
                    save_type="touch",
                    disbelieved_half=already_disbelieved,
                    touch_hit=False,
                )
            dmg_after_save = int(math.floor(working_dmg))
        else:
            save_base = target.spec.ref if deliv == "ref" else target.spec.fort
            save_pen = target.conditions.combat_penalties()[deliv]
            total = d20 + save_base + save_pen
            passed = (d20 == 20) or ((d20 != 1) and (total >= eff.dc))
            if deliv == "ref":
                mult = apply_reflex_evasion_multiplier(target, passed, half_on_save=True)
                dmg_after_save = int(math.floor(working_dmg * mult))
            else:
                dmg_after_save = int(math.floor(working_dmg * 0.5)) if passed else int(math.floor(working_dmg))

        # Route through canonical damage pipeline (Vulnerability, ER, DR, Incorporeal, Swarm, Temp HP)
        dmg_stats: Dict[str, Any] = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
        if dmg_after_save > 0:
            final_dmg = _apply_damage_and_emit(
                caster,
                target,
                float(dmg_after_save),
                dt,
                frozenset({"magic"}),
                0.0,
                round_num,
                boards or {},
                rng,
                dmg_stats,
                is_aoe=False,
                is_spell=True,
            )
        else:
            final_dmg = 0

        if boards and deliv in ("ref", "fort"):
            for b in boards.values():
                b.observe_event(
                    CombatEvent(
                        round_num=round_num,
                        kind="save",
                        actor_uid=caster.uid,
                        target_uid=target.uid,
                        roll_total=total,
                        save_type=deliv,
                        dc=eff.dc,
                        passed=passed,
                        is_nat1=(d20 == 1),
                        is_nat20=(d20 == 20),
                        detail=f"Shadow Gambit ({eff.spell_name})",
                    )
                )

        reason = "shadow_gambit_disbelieved_half" if already_disbelieved else "shadow_gambit_resolved"
        self.event_log.append(
            f"R{round_num}: Caster#{caster.uid} snapped Shadow Gambit on {eff.effect_id} -> "
            f"Target#{target.uid} took {final_dmg} {dt} dmg ({deliv} {total} vs DC {eff.dc}, disbelieved={already_disbelieved})"
        )
        return ShadowGambitResult(
            effect_id=effect_id,
            succeeded=True,
            target_uid=target.uid,
            damage_type=dt,
            spell_level=eff.spell_level,
            raw_damage=raw_dmg,
            final_damage=final_dmg,
            will_roll=d20,
            will_total=total,
            dc=eff.dc,
            save_passed=passed,
            figment_ended=True,
            reason=reason,
            save_type=deliv,
            disbelieved_half=already_disbelieved,
            sr_blocked=False,
            touch_hit=touch_hit,
        )

    # ------------------------------------------------------------------
    # Conceal Spell (Ultimate Intrigue p. 80)
    # ------------------------------------------------------------------

    def resolve_conceal_spell(
        self,
        caster: UnitV2,
        spell_name: str,
        spell_level: int,
        observers: Sequence[UnitV2],
        observer_senses: Dict[int, SensoryProfile],
        rng: np.random.Generator,
        *,
        caster_bluff_mod: int = 26,
        caster_sleight_mod: int = 17,
        caster_bluff_ranks: Optional[int] = None,
        caster_cha_mod: Optional[int] = None,
        base_casting_time: str = "standard",
        spend_action: bool = False,
        enemy_belief_board: Optional[BeliefBoardV2] = None,
        bmap: Optional[BattleMap] = None,
        round_num: int = 1,
        has_silent_rod: bool = False,
        caster_hidden: bool = False,
        is_buff: bool = False,
    ) -> ConcealSpellResult:
        """Ultimate Intrigue p. 80 `Conceal Spell`:

        - Increases casting time (`standard` -> `full_round`, `move` -> `standard`, `swift` -> `move`, `1_round` -> `2_rounds`).
        - Observer check: `1d20 + max(Perception, Sense Motive, Spellcraft) + spell_level` vs
          `DC 15 + ranks(Bluff/Disguise) + Cha` (falls back to `15 + caster_bluff_mod` when ranks/Cha omitted).
        - When concealed from an observer: suppresses `BeliefBoardV2` cast tells, Spellcraft ID,
          spellcasting-triggered AoOs, and readied counterspells.
        """
        ct_map = {
            "swift": "move",
            "move": "standard",
            "standard": "full_round",
            "full_round": "2_rounds",
            "1_round": "2_rounds",
        }
        base_ct = str(base_casting_time).strip().lower()
        eff_ct = ct_map.get(base_ct, "full_round")

        if spend_action:
            if eff_ct == "full_round":
                caster.action_budget.spend_full_round()
            elif eff_ct == "standard":
                caster.action_budget.spend_standard()
            elif eff_ct == "move":
                caster.action_budget.spend_move()

        if caster_bluff_ranks is not None or caster_cha_mod is not None:
            conceal_dc = 15 + max(0, int(caster_bluff_ranks or 0)) + int(caster_cha_mod or 0)
        else:
            conceal_dc = 15 + max(0, int(caster_bluff_mod))

        bluff_d20 = int(rng.integers(1, 21))
        sleight_d20 = int(rng.integers(1, 21))
        bluff_total = bluff_d20 + caster_bluff_mod + (2 if has_silent_rod else 0)
        sleight_total = sleight_d20 + caster_sleight_mod

        checks: Dict[str, Dict[str, Any]] = {}
        concealed: Set[str] = set()
        spotted: Set[str] = set()

        for obs in observers:
            if not obs.alive or obs.team == caster.team:
                continue
            okey = observer_key(obs)
            s = observer_senses.get(obs.uid, SensoryProfile(perception_mod=obs.spec.perception_mod))
            obs_mindless = bool(s.is_mindless or getattr(obs.spec, "is_mindless", False))

            # Check if observer can actually see caster's somatic motions (invisible/hidden OR behind opaque wall!)
            can_see_caster = not (caster_hidden or caster.hidden)
            if can_see_caster and bmap is not None:
                can_see_caster = self.has_los_with_illusions(bmap, obs, caster, s)
            if not can_see_caster and (caster_hidden or caster.hidden):
                invis_eff = next(
                    (
                        e for e in self.active_effects()
                        if e.target_uid == caster.uid and e.kind == "invisibility"
                    ),
                    None,
                )
                if invis_eff is not None:
                    sres = self.evaluate_senses(obs, invis_eff, s, target_unit=caster, caster_unit=caster, bmap=bmap)
                    can_see_caster = sres.bypassed
                elif s.blindsight_sq > 0 and unit_dist_3d(obs, caster) <= s.blindsight_sq:
                    can_see_caster = (
                        True if bmap is None else has_los(
                            bmap, obs.x, obs.y, obs.spec.footprint, caster.x, caster.y, caster.spec.footprint
                        )
                    )
                if can_see_caster and bmap is not None:
                    can_see_caster = self.has_los_with_illusions(bmap, obs, caster, s)

            # UI p. 80: Observer rolls max(Perception, Sense Motive, Spellcraft) + spell_level vs DC 15 + ranks + Cha
            if obs_mindless:
                # Mindless creatures have no Sense Motive/Spellcraft ranks; only visual Perception if visible
                if not can_see_caster:
                    is_concealed = True
                    best_obs_mod = 0
                    obs_d20 = 0
                    obs_total = 0
                else:
                    best_obs_mod = s.perception_mod
                    obs_d20 = int(rng.integers(1, 21))
                    obs_total = obs_d20 + best_obs_mod + int(spell_level)
                    is_concealed = obs_total < conceal_dc
            elif (not can_see_caster) and has_silent_rod:
                # Neither visible somatic nor audible verbal cues exist
                is_concealed = True
                best_obs_mod = max(s.sense_motive_mod, s.spellcraft_mod)
                obs_d20 = 0
                obs_total = 0
            else:
                if can_see_caster:
                    best_obs_mod = max(s.perception_mod, s.sense_motive_mod, s.spellcraft_mod)
                else:
                    best_obs_mod = max(s.sense_motive_mod, s.spellcraft_mod)
                obs_d20 = int(rng.integers(1, 21))
                obs_total = obs_d20 + best_obs_mod + int(spell_level)
                is_concealed = obs_total < conceal_dc

            if is_concealed:
                concealed.add(okey)
            else:
                spotted.add(okey)

            checks[okey] = {
                "observer_uid": obs.uid,
                "conceal_dc": conceal_dc,
                "observer_best_mod": best_obs_mod,
                "spell_level_bonus": int(spell_level),
                "observer_roll": obs_d20,
                "observer_total": obs_total,
                "can_see_caster": can_see_caster,
                "effective_casting_time": eff_ct,
                "concealed": is_concealed,
            }

        fully_concealed = len(spotted) == 0
        # Zero-leak BeliefBoardV2 integration: ONLY emit cast_spell / cast_buff if spotted!
        if (not fully_concealed) and enemy_belief_board is not None:
            enemy_belief_board.observe_event(
                CombatEvent(
                    round_num=round_num,
                    kind="cast_buff" if is_buff else "cast_spell",
                    actor_uid=caster.uid,
                    detail=spell_name,
                )
            )

        self.event_log.append(
            f"R{round_num}: Caster#{caster.uid} Conceal Spell ({spell_name} L{spell_level}, {base_ct}->{eff_ct}) "
            f"DC={conceal_dc} -> concealed={len(concealed)}/{len(concealed)+len(spotted)}"
        )
        return ConcealSpellResult(
            spell_name=spell_name,
            caster_uid=caster.uid,
            bluff_roll=bluff_total,
            sleight_roll=sleight_total,
            observer_checks=checks,
            concealed_from=frozenset(concealed),
            spotted_by=frozenset(spotted),
            fully_concealed=fully_concealed,
            spellcraft_suppressed_for=frozenset(concealed),
            aoo_prevented_for=frozenset(concealed),
            counterspell_prevented_for=frozenset(concealed),
            belief_event_suppressed=fully_concealed,
            conceal_dc=conceal_dc,
            base_casting_time=base_ct,
            effective_casting_time=eff_ct,
            casting_time_increased=(eff_ct != base_ct),
        )

    # ------------------------------------------------------------------
    # Defensive Glamers & Mirror Image Attack Filter
    # ------------------------------------------------------------------

    def resolve_defensive_glamer_on_attack(
        self,
        attacker: UnitV2,
        target: UnitV2,
        attack_roll: int,
        target_ac: int,
        raw_damage: float,
        rng: np.random.Generator,
        *,
        attacker_senses: Optional[SensoryProfile] = None,
        attacker_cannot_see: bool = False,
    ) -> Dict[str, Any]:
        """Resolve `Invisibility Field` / `Displacement` concealment AND `Mirror Image` pops on an attack.

        Enforces exact `True Seeing` + `Mind Blank` + `See Invisibility` + `Blindsight` counters,
        and CRB p. 314 (`Mirror Image` has no effect if the target is invisible to the attacker
        or the attacker cannot see the target).
        """
        best_concealment = 0.0
        concealment_source = ""
        mind_blank_foiled_ts = False
        true_seeing_pierced = False
        mirror_effect: Optional[IllusoryEffect] = None
        mirror_bypassed = False
        target_invisible_to_attacker = False

        for eff in self.active_effects():
            if eff.target_uid != target.uid:
                continue
            if eff.kind in ("invisibility", "displacement"):
                sres = self.evaluate_senses(
                    attacker, eff, attacker_senses, target_unit=target, caster_unit=target
                )
                if sres.foiled_by_mind_blank:
                    mind_blank_foiled_ts = True
                if sres.bypassed:
                    if sres.sense_triggered == "true_seeing":
                        true_seeing_pierced = True
                    continue
                if eff.kind == "invisibility":
                    target_invisible_to_attacker = True
                if eff.concealment > best_concealment:
                    best_concealment = eff.concealment
                    concealment_source = eff.spell_name
            elif eff.kind == "mirror_image" and eff.mirror_images_remaining > 0:
                sres = self.evaluate_senses(
                    attacker, eff, attacker_senses, target_unit=target, caster_unit=target
                )
                if sres.foiled_by_mind_blank:
                    mind_blank_foiled_ts = True
                if sres.bypassed:
                    mirror_bypassed = True
                    if sres.sense_triggered == "true_seeing":
                        true_seeing_pierced = True
                else:
                    mirror_effect = eff

        # CRB p. 314: An attacker must be able to see the figments to be fooled by Mirror Image.
        attacker_blinded = "blinded" in attacker.conditions.active_set()
        if attacker_cannot_see or attacker_blinded or target_invisible_to_attacker:
            mirror_bypassed = True

        # 1. Concealment miss chance roll (Displacement / Invisibility Field)
        if best_concealment > 0.0:
            miss_roll = float(rng.random())
            if miss_roll < best_concealment:
                return {
                    "hit_real_target": False,
                    "blocked_by": "concealment",
                    "source": concealment_source,
                    "damage_prevented": float(raw_damage),
                    "mirror_image_popped": False,
                    "mirror_image_bypassed": mirror_bypassed,
                    "mind_blank_foiled_true_seeing": mind_blank_foiled_ts,
                    "true_seeing_pierced": true_seeing_pierced,
                }

        # 2. Mirror Image target selection & near-miss image pop (CRB p. 314)
        if mirror_effect is not None and not mirror_bypassed and mirror_effect.mirror_images_remaining > 0:
            n_imgs = mirror_effect.mirror_images_remaining
            pick = int(rng.integers(0, n_imgs + 1))
            # CRB p. 314: Each image has AC = 10 + size_mod + dex_mod (not full touch_ac with deflection/dodge!)
            size_mod = SIZE_AC_MOD.get(getattr(target.spec, "size", "Medium"), 0)
            if getattr(target.spec, "dex_val", None) is not None:
                dex_mod = (int(target.spec.dex_val) - 10) // 2
            else:
                dex_mod = max(0, int(target.spec.ac) - int(target.spec.effective_flat_ac))
            image_ac = 10 + size_mod + dex_mod
            if pick > 0:
                # Struck an image (or missed within 5 of target AC -> near-miss destroys an image!)
                popped = (attack_roll >= image_ac) or ((target_ac - attack_roll) <= 5)
                if popped:
                    mirror_effect.mirror_images_remaining -= 1
                    target.pop_mirror_image()
                    if mirror_effect.mirror_images_remaining <= 0:
                        mirror_effect.active = False
                        self._cleanup_unit_glamer_state(mirror_effect, target=target)
                return {
                    "hit_real_target": False,
                    "blocked_by": "mirror_image",
                    "source": "Mirror Image",
                    "damage_prevented": float(raw_damage) if attack_roll >= target_ac else 0.0,
                    "mirror_image_popped": popped,
                    "mirror_image_bypassed": False,
                    "mirror_image_ac": image_ac,
                    "mirror_images_left": mirror_effect.mirror_images_remaining,
                    "mind_blank_foiled_true_seeing": mind_blank_foiled_ts,
                    "true_seeing_pierced": true_seeing_pierced,
                }
            # Real target chosen; if attack missed real AC by <= 5, pop an image (CRB p. 314)
            if attack_roll < target_ac:
                popped = (target_ac - attack_roll) <= 5
                if popped:
                    mirror_effect.mirror_images_remaining -= 1
                    target.pop_mirror_image()
                    if mirror_effect.mirror_images_remaining <= 0:
                        mirror_effect.active = False
                        self._cleanup_unit_glamer_state(mirror_effect, target=target)
                return {
                    "hit_real_target": False,
                    "blocked_by": "ac_miss",
                    "source": "AC",
                    "damage_prevented": 0.0,
                    "mirror_image_popped": popped,
                    "mirror_image_bypassed": False,
                    "mirror_image_ac": image_ac,
                    "mirror_images_left": mirror_effect.mirror_images_remaining,
                    "mind_blank_foiled_true_seeing": mind_blank_foiled_ts,
                    "true_seeing_pierced": true_seeing_pierced,
                }

        hit = attack_roll >= target_ac
        return {
            "hit_real_target": hit,
            "blocked_by": "" if hit else "ac_miss",
            "source": "",
            "damage_prevented": 0.0,
            "mirror_image_popped": False,
            "mirror_image_bypassed": mirror_bypassed,
            "mind_blank_foiled_true_seeing": mind_blank_foiled_ts,
            "true_seeing_pierced": true_seeing_pierced,
        }

    # ------------------------------------------------------------------
    # Pre-Combat Scouting & Surprise Round (Gloves of Reconnaissance)
    # ------------------------------------------------------------------

    def resolve_precombat_scouting(
        self,
        party: Sequence[UnitV2],
        enemies: Sequence[UnitV2],
        enemy_senses: Dict[int, SensoryProfile],
        caster_profile: IllusionCasterProfile,
        rng: np.random.Generator,
        *,
        use_gloves: bool = True,
        caster_invisible_prep: bool = False,
    ) -> ScoutingResult:
        """Resolve `Gloves of Reconnaissance` + `Stealth vs Perception` for a Surprise Round.

        Ultimate Equipment p. 252: Gloves of Reconnaissance let the wearer see and hear
        through solid material up to 5 feet thick (spending 1 of 10 rounds/day), mapping
        enemy positions and permitting pre-staging without granting any Stealth bonus
        or imposing any penalty on enemy Perception checks.
        """
        gloves_used = False
        if use_gloves and caster_profile.has_gloves_of_reconnaissance and caster_profile.gloves_rounds_left > 0:
            caster_profile.gloves_rounds_left -= 1
            gloves_used = True

        invis_bonus = 10 if caster_invisible_prep else 0  # Moving stealthily while invisible
        stealth_d20 = int(rng.integers(1, 21))
        party_stealth = stealth_d20 + caster_profile.stealth_mod + invis_bonus

        max_enemy_perc = -999
        for e in enemies:
            if not e.alive:
                continue
            s = enemy_senses.get(e.uid, SensoryProfile(perception_mod=e.spec.perception_mod))
            p_roll = int(rng.integers(1, 21)) + s.perception_mod
            if p_roll > max_enemy_perc:
                max_enemy_perc = p_roll

        surprise = party_stealth >= max_enemy_perc
        detail = (
            f"Gloves={'ON' if gloves_used else 'OFF'} Stealth={party_stealth} vs MaxEnemyPerc={max_enemy_perc} "
            f"-> {'SURPRISE_ROUND' if surprise else 'NORMAL_START'}"
        )
        self.event_log.append(f"R0 Scouting: {detail}")
        return ScoutingResult(
            used_gloves=gloves_used,
            gloves_rounds_remaining=caster_profile.gloves_rounds_left,
            party_stealth_roll=party_stealth,
            max_enemy_perception_roll=max_enemy_perc,
            surprise_round_granted=surprise,
            pre_staged_allowed=gloves_used or surprise,
            enemy_positions_mapped=gloves_used,
            detail=detail,
        )


# ============================================================================
# 4. Wave 2 Integration Adapter for CombatSimV2 (`engine/sim.py`)
# ============================================================================

class IllusionSimAdapter:
    """Composable adapter ready to hook `IllusionBoard` into `engine/sim.py` in Wave 2.

    Exposes clean lifecycle methods (`on_turn_start`, `get_observer_map`, `check_flanking`,
    `on_spell_cast`, `filter_attack_against_illusions`, `on_damage_taken`) without
    requiring modifications to `engine/sim.py`, `engine/belief.py`, or `engine/types.py`.
    """

    def __init__(
        self,
        board: Optional[IllusionBoard] = None,
        senses_by_uid: Optional[Dict[int, SensoryProfile]] = None,
        profiles_by_uid: Optional[Dict[int, IllusionCasterProfile]] = None,
    ) -> None:
        self.board: IllusionBoard = board if board is not None else IllusionBoard()
        self.senses_by_uid: Dict[int, SensoryProfile] = dict(senses_by_uid or {})
        self.profiles_by_uid: Dict[int, IllusionCasterProfile] = dict(profiles_by_uid or {})

    def register_unit_senses(self, uid: int, senses: SensoryProfile) -> None:
        self.senses_by_uid[uid] = senses

    def register_caster_profile(self, uid: int, profile: IllusionCasterProfile) -> None:
        self.profiles_by_uid[uid] = profile

    def on_turn_start(self, unit: UnitV2) -> Dict[str, Any]:
        return self.board.advance_caster_turn(unit.uid)

    def get_observer_map(
        self,
        bmap: BattleMap,
        observer: UnitV2,
        units: Optional[Sequence[UnitV2]] = None,
    ) -> BattleMap:
        by_uid = {u.uid: u for u in units} if units else None
        return self.board.effective_battle_map_for_observer(
            bmap, observer, self.senses_by_uid.get(observer.uid), caster_units_by_uid=by_uid
        )

    def check_flanking(
        self,
        attacker: UnitV2,
        target: UnitV2,
        units: List[UnitV2],
        bmap: BattleMap,
    ) -> Tuple[bool, Optional[str]]:
        return self.board.is_flanking_with_illusions(
            attacker, target, units, bmap, target_senses=self.senses_by_uid.get(target.uid)
        )

    def on_spell_cast(
        self,
        caster: UnitV2,
        spell_name: str,
        spell_level: int,
        enemies: Sequence[UnitV2],
        rng: np.random.Generator,
        *,
        enemy_belief_board: Optional[BeliefBoardV2] = None,
        round_num: int = 1,
        use_conceal_spell: bool = True,
        has_silent_rod: bool = False,
        is_buff: bool = False,
    ) -> Optional[ConcealSpellResult]:
        prof = self.profiles_by_uid.get(caster.uid)
        if not use_conceal_spell or prof is None or not prof.has_conceal_spell:
            if enemy_belief_board is not None:
                enemy_belief_board.observe_event(
                    CombatEvent(
                        round_num=round_num,
                        kind="cast_buff" if is_buff else "cast_spell",
                        actor_uid=caster.uid,
                        detail=spell_name,
                    )
                )
            return None
        return self.board.resolve_conceal_spell(
            caster,
            spell_name,
            spell_level,
            enemies,
            self.senses_by_uid,
            rng,
            caster_bluff_mod=prof.bluff_mod,
            caster_sleight_mod=prof.sleight_of_hand_mod,
            enemy_belief_board=enemy_belief_board,
            round_num=round_num,
            has_silent_rod=has_silent_rod,
            caster_hidden=caster.hidden,
            is_buff=is_buff,
        )

    def filter_attack_against_illusions(
        self,
        attacker: UnitV2,
        target: UnitV2,
        attack_roll: int,
        target_ac: int,
        raw_damage: float,
        rng: np.random.Generator,
    ) -> Dict[str, Any]:
        return self.board.resolve_defensive_glamer_on_attack(
            attacker,
            target,
            attack_roll,
            target_ac,
            raw_damage,
            rng,
            attacker_senses=self.senses_by_uid.get(attacker.uid),
        )

    def on_damage_taken(
        self,
        unit: UnitV2,
        damage_taken: int,
        rng: np.random.Generator,
        *,
        continuous_damage: bool = False,
    ) -> Optional[ConcentrationResult]:
        prof = self.profiles_by_uid.get(unit.uid)
        cl = prof.caster_level if prof else max(1, int(round(unit.spec.cr)))
        stat_mod = prof.int_mod if prof else max(0, ((unit.spec.int_val or 10) - 10) // 2)
        return self.board.check_concentration_on_damage(
            unit,
            damage_taken,
            rng,
            caster_level=cl,
            casting_stat_mod=stat_mod,
            continuous_damage=continuous_damage,
        )


# ============================================================================
# 5. Gnome Illusionist Build Loader & Tactical Encounter Roster
# ============================================================================

def load_gnome_illusionist_profile(
    build_path: Path = DEFAULT_GNOME_BUILD_PATH,
    *,
    mind_blank_active: bool = False,
) -> IllusionCasterProfile:
    """Load exact stats & feats from `builds/custom/custom_01_gnome_illusionist_tactician.json`."""
    raw = json.loads(build_path.read_text(encoding="utf-8"))
    lvl = int(raw.get("level", 12))
    base_int = int(raw.get("base_abilities", {}).get("int", 17))
    gear_int = int(raw.get("gear_ability_bonuses", {}).get("int", 4))
    bumps_int = sum(1 for v in raw.get("level_up_bumps", {}).values() if str(v).lower() == "int")
    total_int = base_int + gear_int + bumps_int
    int_mod = (total_int - 10) // 2

    base_dex = int(raw.get("base_abilities", {}).get("dex", 14))
    dex_mod = (base_dex - 10) // 2

    feats_lower = {str(f.get("feat", "")).strip().lower() for f in raw.get("feats_by_level", [])}
    traits_lower = {str(t).strip().lower() for t in raw.get("traits", [])}
    items_lower = {str(it.get("name", "")).strip().lower() for it in raw.get("items", [])}
    skills = raw.get("skill_ranks", {})

    # Bluff: ranks + 3 class (Fey Thoughts) + Int (Clever Wordplay) + 4 Deceitful (>=10 ranks) = 26
    bluff_ranks = int(skills.get("Bluff", 12))
    deceitful_bonus = 4 if ("deceitful" in feats_lower and bluff_ranks >= 10) else (2 if "deceitful" in feats_lower else 0)
    bluff_mod = bluff_ranks + 3 + int_mod + deceitful_bonus

    # Sleight of Hand: ranks + 3 class (Fey Thoughts) + Dex = 17
    sleight_ranks = int(skills.get("Sleight of Hand", 12))
    sleight_mod = sleight_ranks + 3 + dex_mod

    # Stealth: ranks + Dex + 4 Small size = 18
    stealth_ranks = int(skills.get("Stealth", 12))
    stealth_mod = stealth_ranks + dex_mod + 4

    # Perception: 12 Headband ranks + 2 Keen Senses + 5 Eyes of the Eagle = 19
    has_eote = any("eyes of the eagle" in it for it in items_lower)
    perception_mod = lvl + 2 + (5 if has_eote else 0)

    return IllusionCasterProfile(
        name=str(raw.get("name", "Smoke & Shadow Tactician")),
        wizard_level=lvl,
        caster_level=lvl,
        int_mod=int_mod,
        spell_focus_illusion=1 if "spell focus" in feats_lower else 0,
        gnome_magic_illusion_dc=1 if str(raw.get("race", "")).lower() == "gnome" else 0,
        bluff_mod=bluff_mod,
        sleight_of_hand_mod=sleight_mod,
        stealth_mod=stealth_mod,
        perception_mod=perception_mod,
        has_effortless_trickery=("effortless trickery" in feats_lower),
        has_extended_illusions=True,
        has_threatening_illusion=("threatening illusion" in feats_lower),
        has_magical_lineage_silent_image=("magical lineage" in traits_lower),
        has_shadow_gambit=("shadow gambit" in feats_lower),
        has_conceal_spell=("conceal spell" in feats_lower),
        has_solid_shadows=("solid shadows" in feats_lower),
        has_fleeting_spell=("fleeting spell" in feats_lower),
        has_gloves_of_reconnaissance=any("gloves of reconnaissance" in it for it in items_lower),
        gloves_rounds_left=10,
        persistent_rod_charges=3 if any("persistent" in it for it in items_lower) else 0,
        silent_rod_charges=3 if any("silent" in it for it in items_lower) else 0,
        extend_rod_charges=3 if any("extend" in it for it in items_lower) else 0,
        invisibility_field_rounds_left=lvl,
        mind_blank_active=mind_blank_active,
        original_book_verified=False,
    )


def build_gnome_illusionist_unit(
    uid: int = 0,
    team: int = 0,
    x: int = 1,
    y: int = 5,
    *,
    build_path: Path = DEFAULT_GNOME_BUILD_PATH,
    mind_blank_active: bool = False,
    naive_blaster: bool = False,
) -> Tuple[UnitV2, IllusionCasterProfile]:
    """Instantiate the real Level 12 Gnome Illusionist (or equal-level Naive Blaster) as `UnitV2`."""
    prof = load_gnome_illusionist_profile(build_path, mind_blank_active=mind_blank_active)
    feats: Tuple[str, ...] = (
        ("Spell Focus (Evocation)", "Empower Spell", "Improved Initiative")
        if naive_blaster
        else (
            "Effortless Trickery",
            "Spell Focus (Illusion)",
            "Shadow Gambit",
            "Threatening Illusion",
            "Deceitful",
            "Conceal Spell",
            "Solid Shadows",
            "Fleeting Spell",
        )
    )
    tags = frozenset({"gnome", "illusion_resistance"})
    wards = frozenset({"mind_blank"}) if mind_blank_active else frozenset()
    spec = CreatureV2(
        name="Naive Blaster Wizard 12" if naive_blaster else "Gnome Illusionist 12",
        cr=12.0,
        ctype="humanoid",
        size="Small",
        footprint=1,
        hp=92,
        ac=20,          # Base 16 + Wand of Mage Armor +4
        touch_ac=16,
        fort=11,
        ref=10,
        will=12,
        cmd=19,
        init_mod=2,
        land_sq=4,
        fly_sq=0,
        reach_sq=1,
        melee_single=AttackSpec("Dagger", 6, 3.0, "piercing"),
        ranged_single=AttackSpec("Acid Ray", 9, 10.5, "acid", is_touch=True, is_spell=True),
        ranged_range_sq=12,
        aoes=(
            AoESpec(
                name="Fireball",
                shape="burst",
                radius_sq=4,
                range_sq=20,
                dmg=35.0,   # 10d6 avg
                dmg_type="fire",
                dc=20,
                save_type="ref",
                spell_level=3,
                uses=6,
            ),
        ),
        int_val=24,
        wis_val=10,
        stealth_mod=prof.stealth_mod,
        perception_mod=prof.perception_mod,
        knowledge_bonuses=(("arcana", 22), ("planes", 22), ("local", 16), ("religion", 14)),
        appearance=VisibleAppearance("Small", 1, "humanoid", "robes", "staff_focus", False),
        feats=feats,
        tags=tags,
        hit_dice=12,
        initial_wards=wards,
    )
    unit = UnitV2(uid=uid, team=team, spec=spec, x=x, y=y, z=0, hp=spec.hp)
    if naive_blaster:
        prof = IllusionCasterProfile(
            name="Naive Blaster Wizard 12",
            wizard_level=12,
            caster_level=12,
            int_mod=7,
            spell_focus_illusion=0,
            gnome_magic_illusion_dc=1,
            bluff_mod=2,
            sleight_of_hand_mod=2,
            stealth_mod=6,
            perception_mod=10,
            has_effortless_trickery=False,
            has_extended_illusions=False,
            has_threatening_illusion=False,
            has_magical_lineage_silent_image=False,
            has_shadow_gambit=False,
            has_conceal_spell=False,
            has_solid_shadows=False,
            has_fleeting_spell=False,
            has_gloves_of_reconnaissance=False,
            gloves_rounds_left=0,
            persistent_rod_charges=0,
            silent_rod_charges=0,
            extend_rod_charges=0,
            invisibility_field_rounds_left=0,
            mind_blank_active=False,
        )
    return unit, prof


def _build_balanced_party(
    *,
    naive_blaster: bool = False,
    mind_blank_active: bool = False,
) -> Tuple[List[UnitV2], IllusionCasterProfile]:
    """Build a balanced 4-PC Level 12 PF1e party (Illusionist, Fighter, Unchained Rogue, Cleric)."""
    wiz, prof = build_gnome_illusionist_unit(
        uid=0, team=0, x=1, y=5, mind_blank_active=mind_blank_active, naive_blaster=naive_blaster
    )

    fighter_atk1 = AttackSpec("Greatsword +2 Holy", 20, 26.5, "slashing", frozenset({"magic", "good"}))
    fighter_atk2 = AttackSpec("Greatsword +2 Holy", 15, 26.5, "slashing", frozenset({"magic", "good"}))
    fighter_atk3 = AttackSpec("Greatsword +2 Holy", 10, 26.5, "slashing", frozenset({"magic", "good"}))
    fighter = UnitV2(
        uid=1,
        team=0,
        spec=CreatureV2(
            name="Fighter 12",
            cr=12.0,
            ctype="humanoid",
            size="Medium",
            footprint=1,
            hp=118,
            ac=26,
            touch_ac=13,
            fort=12,
            ref=8,
            will=7,
            cmd=30,
            init_mod=4,
            land_sq=6,
            fly_sq=0,
            reach_sq=1,
            melee_full=(fighter_atk1, fighter_atk2, fighter_atk3),
            melee_single=fighter_atk1,
            ranged_single=AttackSpec("Comp Longbow", 15, 11.5, "piercing", frozenset({"magic"})),
            ranged_range_sq=16,
            perception_mod=11,
            appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "two_handed_melee", False),
            hit_dice=12,
        ),
        x=3,
        y=4,
        hp=118,
    )

    rogue_atk1 = AttackSpec("Short Sword +2", 16, 11.5, "piercing", frozenset({"magic"}))
    rogue_atk2 = AttackSpec("Short Sword +2", 16, 11.5, "piercing", frozenset({"magic"}))
    rogue_atk3 = AttackSpec("Short Sword +2", 11, 11.5, "piercing", frozenset({"magic"}))
    rogue = UnitV2(
        uid=2,
        team=0,
        spec=CreatureV2(
            name="Unchained Rogue 12",
            cr=12.0,
            ctype="humanoid",
            size="Medium",
            footprint=1,
            hp=88,
            ac=24,
            touch_ac=16,
            fort=8,
            ref=14,
            will=7,
            cmd=25,
            init_mod=6,
            land_sq=6,
            fly_sq=0,
            reach_sq=1,
            melee_full=(rogue_atk1, rogue_atk2, rogue_atk3),
            melee_single=rogue_atk1,
            ranged_single=AttackSpec("Shortbow +2", 16, 9.5, "piercing", frozenset({"magic"})),
            ranged_range_sq=12,
            has_sneak=True,
            sneak_dice=6,  # 6d6 Sneak Attack = +21 avg dmg when flanking or target flat-footed!
            stealth_mod=18,
            perception_mod=17,
            appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "dual_light", False),
            hit_dice=12,
        ),
        x=3,
        y=6,
        hp=88,
    )

    cleric_atk1 = AttackSpec("Warhammer +2", 14, 12.5, "bludgeoning", frozenset({"magic"}))
    cleric_atk2 = AttackSpec("Warhammer +2", 9, 12.5, "bludgeoning", frozenset({"magic"}))
    cleric = UnitV2(
        uid=3,
        team=0,
        spec=CreatureV2(
            name="Cleric 12",
            cr=12.0,
            ctype="humanoid",
            size="Medium",
            footprint=1,
            hp=104,
            ac=25,
            touch_ac=12,
            fort=12,
            ref=6,
            will=14,
            cmd=24,
            init_mod=1,
            land_sq=4,
            fly_sq=0,
            reach_sq=1,
            melee_full=(cleric_atk1, cleric_atk2),
            melee_single=cleric_atk1,
            heals=(
                HealSpec("Cure Critical Wounds", range_sq=2, heal_avg=30.0, is_aoe_allies=False, uses=4),
                HealSpec("Channel Positive Energy", range_sq=6, heal_avg=21.0, is_aoe_allies=True, radius_sq=6, uses=4),
            ),
            perception_mod=12,
            knowledge_bonuses=(("religion", 16), ("planes", 14)),
            appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
            hit_dice=12,
        ),
        x=2,
        y=5,
        hp=104,
    )

    return [wiz, fighter, rogue, cleric], prof


def _build_encounter_enemies(
    suite: str,
) -> Tuple[List[UnitV2], Dict[int, SensoryProfile], BattleMap, FrozenSet[Tuple[int, int]]]:
    """Create deterministic CR 13-14 enemy squads, senses, and tactical arena maps."""
    walls = {(6, 1), (6, 2), (6, 9), (6, 10)}
    bmap = BattleMap(width=14, height=12, walls=walls)
    real_pit_cells = frozenset({(6, 5), (6, 6)})

    senses: Dict[int, SensoryProfile] = {}

    if suite == "tactical_ambush":
        # Balanced CR 13 squad: 2x Giant Ravagers (CR 9), 1x Deadeye Archer (CR 10), 1x Battle Mage Counterspeller (CR 10)
        br_a1 = AttackSpec("Greataxe", 17, 23.0, "slashing", frozenset({"magic"}))
        br_a2 = AttackSpec("Greataxe", 12, 23.0, "slashing", frozenset({"magic"}))
        br_spec = CreatureV2(
            name="Giant Ravager",
            cr=9.0,
            ctype="humanoid",
            size="Large",
            footprint=2,
            hp=112,
            ac=22,
            touch_ac=11,
            fort=11,
            ref=5,
            will=6,
            cmd=28,
            init_mod=1,
            land_sq=6,
            fly_sq=0,
            reach_sq=2,
            melee_full=(br_a1, br_a2),
            melee_single=br_a1,
            perception_mod=11,
            appearance=VisibleAppearance("Large", 2, "humanoid", "light_armor", "two_handed_melee", False),
            hit_dice=11,
        )
        b1 = UnitV2(uid=10, team=1, spec=br_spec, x=8, y=3, hp=br_spec.hp)
        b2 = UnitV2(uid=11, team=1, spec=br_spec, x=8, y=7, hp=br_spec.hp)

        arch_a1 = AttackSpec("Composite Longbow +2", 18, 15.0, "piercing", frozenset({"magic"}))
        arch_a2 = AttackSpec("Composite Longbow +2", 18, 15.0, "piercing", frozenset({"magic"}))
        arch_a3 = AttackSpec("Composite Longbow +2", 13, 15.0, "piercing", frozenset({"magic"}))
        archer = UnitV2(
            uid=12,
            team=1,
            spec=CreatureV2(
                name="Deadeye Archer Captain",
                cr=10.0,
                ctype="humanoid",
                size="Medium",
                footprint=1,
                hp=86,
                ac=23,
                touch_ac=15,
                fort=8,
                ref=11,
                will=7,
                cmd=25,
                init_mod=6,
                land_sq=6,
                fly_sq=0,
                reach_sq=1,
                melee_single=AttackSpec("Shortsword", 13, 8.0, "piercing"),
                ranged_full=(arch_a1, arch_a2, arch_a3),
                ranged_single=arch_a1,
                ranged_range_sq=16,
                perception_mod=14,
                appearance=VisibleAppearance("Medium", 1, "humanoid", "light_armor", "bow_ranged", False),
                hit_dice=10,
            ),
            x=11,
            y=4,
            hp=86,
        )

        mage = UnitV2(
            uid=13,
            team=1,
            spec=CreatureV2(
                name="Enemy Battle Mage",
                cr=10.0,
                ctype="humanoid",
                size="Medium",
                footprint=1,
                hp=74,
                ac=20,
                touch_ac=14,
                fort=7,
                ref=8,
                will=10,
                cmd=19,
                init_mod=5,
                land_sq=6,
                fly_sq=0,
                reach_sq=1,
                melee_single=AttackSpec("Staff", 7, 4.5, "bludgeoning"),
                ranged_single=AttackSpec("Scorching Ray", 12, 24.0, "fire", is_touch=True, is_spell=True),
                ranged_range_sq=14,
                aoes=(
                    AoESpec("Fireball", "burst", 4, 18, 28.0, "fire", 18, "ref", spell_level=3, uses=3),
                ),
                perception_mod=12,
                tags=frozenset({"counterspeller"}),
                appearance=VisibleAppearance("Medium", 1, "humanoid", "robes", "staff_focus", False),
                hit_dice=10,
            ),
            x=11,
            y=7,
            hp=74,
        )

        senses[10] = SensoryProfile(perception_mod=11, sense_motive_mod=6)
        senses[11] = SensoryProfile(perception_mod=11, sense_motive_mod=6)
        senses[12] = SensoryProfile(perception_mod=14, sense_motive_mod=9)
        senses[13] = SensoryProfile(perception_mod=12, sense_motive_mod=10, spellcraft_mod=17)
        return [b1, b2, archer, mage], senses, bmap, real_pit_cells

    if suite == "high_will_cabal":
        # 3x High-Will Planar Inquisitors / Devils (Will +15, Fire Resist 15, SR 21) + 1 Scent Hound
        inq_m1 = AttackSpec("Halberd +2", 18, 22.0, "slashing", frozenset({"magic", "evil"}))
        inq_m2 = AttackSpec("Halberd +2", 13, 22.0, "slashing", frozenset({"magic", "evil"}))
        inq_r = AttackSpec("Unholy Ray", 15, 22.0, "cold", is_touch=True, is_spell=True)
        inq_spec = CreatureV2(
            name="High-Will Planar Inquisitor",
            cr=11.0,
            ctype="outsider",
            size="Medium",
            footprint=1,
            hp=118,
            ac=25,
            touch_ac=14,
            fort=11,
            ref=9,
            will=15,       # High Will!
            cmd=28,
            init_mod=5,
            land_sq=6,
            fly_sq=0,
            reach_sq=1,
            melee_full=(inq_m1, inq_m2),
            melee_single=inq_m1,
            ranged_single=inq_r,
            ranged_range_sq=14,
            energy_resist=(("fire", 15),),
            sr=21,
            perception_mod=15,
            appearance=VisibleAppearance("Medium", 1, "outsider", "heavy_armor", "two_handed_melee", False),
            hit_dice=12,
        )
        i1 = UnitV2(uid=20, team=1, spec=inq_spec, x=8, y=3, hp=inq_spec.hp)
        i2 = UnitV2(uid=21, team=1, spec=inq_spec, x=9, y=6, hp=inq_spec.hp)
        i3 = UnitV2(uid=22, team=1, spec=inq_spec, x=10, y=8, hp=inq_spec.hp)

        hound_atk1 = AttackSpec("Bite", 17, 19.0, "piercing", frozenset({"magic"}))
        hound_atk2 = AttackSpec("Claws", 15, 14.0, "slashing", frozenset({"magic"}))
        hound = UnitV2(
            uid=23,
            team=1,
            spec=CreatureV2(
                name="Shadow-Scent Hellhound Alpha",
                cr=9.0,
                ctype="outsider",
                size="Large",
                footprint=2,
                hp=104,
                ac=23,
                touch_ac=13,
                fort=11,
                ref=10,
                will=9,
                cmd=27,
                init_mod=6,
                land_sq=8,
                fly_sq=0,
                reach_sq=1,
                melee_full=(hound_atk1, hound_atk2),
                melee_single=hound_atk1,
                energy_immune=frozenset({"fire"}),
                perception_mod=14,
                tags=frozenset({"scent"}),
                appearance=VisibleAppearance("Large", 2, "outsider", "natural_scales", "natural_claws", False),
                hit_dice=10,
            ),
            x=7,
            y=5,
            hp=104,
        )
        senses[20] = SensoryProfile(perception_mod=15, sense_motive_mod=13)
        senses[21] = SensoryProfile(perception_mod=15, sense_motive_mod=13)
        senses[22] = SensoryProfile(perception_mod=15, sense_motive_mod=13)
        senses[23] = SensoryProfile(scent=True, scent_range_sq=6, perception_mod=14, sense_motive_mod=7)
        return [i1, i2, i3, hound], senses, bmap, real_pit_cells

    # Suite 3: `true_seeing_boss` — CR 14 True Seeing Boss + 2x CR 9 Bodyguards
    boss_m1 = AttackSpec("Abyssal Glaive +3", 22, 27.0, "slashing", frozenset({"magic", "evil"}))
    boss_m2 = AttackSpec("Abyssal Glaive +3", 17, 27.0, "slashing", frozenset({"magic", "evil"}))
    boss_m3 = AttackSpec("Abyssal Glaive +3", 12, 27.0, "slashing", frozenset({"magic", "evil"}))
    boss_ray = AttackSpec("Hellfire Ray", 19, 34.0, "fire", is_touch=True, is_spell=True)
    boss = UnitV2(
        uid=30,
        team=1,
        spec=CreatureV2(
            name="True-Seeing Planar Warlord (CR 14)",
            cr=14.0,
            ctype="outsider",
            size="Large",
            footprint=2,
            hp=185,
            ac=26,
            touch_ac=15,
            fort=14,
            ref=12,
            will=15,
            cmd=34,
            init_mod=7,
            land_sq=8,
            fly_sq=0,
            reach_sq=2,
            melee_full=(boss_m1, boss_m2, boss_m3),
            melee_single=boss_m1,
            ranged_full=(boss_ray,),
            ranged_single=boss_ray,
            ranged_range_sq=16,
            dr_amount=10,
            dr_bypass=frozenset({"good"}),
            energy_resist=(("fire", 15),),
            perception_mod=20,
            tags=frozenset({"true_seeing", "boss"}),
            appearance=VisibleAppearance("Large", 2, "outsider", "heavy_armor", "two_handed_melee", True),
            hit_dice=15,
        ),
        x=9,
        y=5,
        hp=185,
    )
    bg_a1 = AttackSpec("Longsword +1", 15, 16.5, "slashing", frozenset({"magic"}))
    bg_a2 = AttackSpec("Longsword +1", 10, 16.5, "slashing", frozenset({"magic"}))
    bg_spec = CreatureV2(
        name="Planar Bodyguard",
        cr=9.0,
        ctype="humanoid",
        size="Medium",
        footprint=1,
        hp=92,
        ac=22,
        touch_ac=12,
        fort=9,
        ref=6,
        will=7,
        cmd=25,
        init_mod=2,
        land_sq=6,
        fly_sq=0,
        reach_sq=1,
        melee_full=(bg_a1, bg_a2),
        melee_single=bg_a1,
        perception_mod=11,
        appearance=VisibleAppearance("Medium", 1, "humanoid", "heavy_armor", "shield_melee", False),
        hit_dice=9,
    )
    bg1 = UnitV2(uid=31, team=1, spec=bg_spec, x=8, y=3, hp=bg_spec.hp)
    bg2 = UnitV2(uid=32, team=1, spec=bg_spec, x=8, y=8, hp=bg_spec.hp)

    senses[30] = SensoryProfile(true_seeing=True, true_seeing_range_sq=24, perception_mod=20, sense_motive_mod=16)
    senses[31] = SensoryProfile(perception_mod=11, sense_motive_mod=6)
    senses[32] = SensoryProfile(perception_mod=11, sense_motive_mod=6)
    return [boss, bg1, bg2], senses, bmap, real_pit_cells


# ============================================================================
# 6. Live Multi-Round Tactical Illusion Combat Simulator
# ============================================================================

def _step_toward(
    unit: UnitV2,
    dest: Tuple[int, int],
    units: List[UnitV2],
    bmap: BattleMap,
    max_steps: int,
) -> Tuple[int, int, int]:
    """Move `unit` using exact `dijkstra_move_map` up to `max_steps` toward `dest`."""
    if max_steps <= 0:
        return (unit.x, unit.y, 0)
    dmap = dijkstra_move_map(unit, units, bmap, max_cost=max_steps)
    if not dmap:
        return (unit.x, unit.y, 0)
    best_pos = (unit.x, unit.y)
    best_key = (
        footprint_dist_2d(unit.x, unit.y, unit.spec.footprint, dest[0], dest[1], 1),
        0,
        0,
    )
    for pos, (cost, aoos) in dmap.items():
        if pos == (unit.x, unit.y):
            continue
        dist = footprint_dist_2d(pos[0], pos[1], unit.spec.footprint, dest[0], dest[1], 1)
        k = (dist, aoos, cost)
        if k < best_key:
            best_key = k
            best_pos = pos
    cost_used = dmap.get(best_pos, (0, 0))[0]
    unit.x, unit.y = best_pos
    return (best_pos[0], best_pos[1], cost_used)


def _resolve_weapon_strike(
    attacker: UnitV2,
    atk: AttackSpec,
    target: UnitV2,
    rng: np.random.Generator,
    illusion_board: IllusionBoard,
    senses_by_uid: Dict[int, SensoryProfile],
    boards: Dict[int, BeliefBoardV2],
    round_num: int,
    metrics: Dict[str, Any],
    *,
    is_flanking: bool = False,
    flank_illusion_id: Optional[str] = None,
    attacker_unseen: bool = False,
    target_flat_footed: bool = False,
    bonus_atk: int = 0,
) -> int:
    """Resolve one weapon/ray attack with exact PF1e crit, Sneak Attack, DR, and illusion filtering."""
    if not attacker.alive or not target.alive:
        return 0
    d20 = int(rng.integers(1, 21))
    is_nat1 = d20 == 1
    is_nat20 = d20 == 20

    eff_atk = atk.atk + bonus_atk + (2 if is_flanking else 0) + (2 if attacker_unseen else 0)
    roll_total = d20 + eff_atk

    if atk.is_touch:
        target_ac = target.spec.touch_ac
    elif target_flat_footed or attacker_unseen:
        target_ac = target.spec.effective_flat_ac
    else:
        target_ac = target.spec.ac
    if target.prone and not atk.is_touch:
        target_ac -= 4

    # Compute potential raw damage for accurate counterfactual damage-prevented tracking
    raw_dmg = float(atk.dmg) * float(rng.uniform(0.85, 1.15))
    # Sneak Attack applies on flanking, flat-footed, or unseen attacker (CRB p. 68)
    sneak_active = (
        attacker.spec.has_sneak
        and attacker.spec.sneak_dice > 0
        and (not target.spec.precision_immune)
        and (is_flanking or target_flat_footed or attacker_unseen)
    )
    sneak_dmg = (
        float(sum(int(rng.integers(1, 7)) for _ in range(attacker.spec.sneak_dice)))
        if sneak_active
        else 0.0
    )

    if is_flanking and flank_illusion_id is not None:
        metrics["flank_bonus_attacks_granted"] += 1

    # Filter through target's defensive glamers / Mirror Image BEFORE finalizing damage
    glamer_res = illusion_board.resolve_defensive_glamer_on_attack(
        attacker,
        target,
        roll_total if not is_nat1 else -999,
        target_ac,
        raw_dmg + sneak_dmg,
        rng,
        attacker_senses=senses_by_uid.get(attacker.uid),
    )
    if glamer_res.get("mind_blank_foiled_true_seeing"):
        metrics["true_seeing_foiled_by_mind_blank"] += 1
    if glamer_res.get("true_seeing_pierced"):
        metrics["true_seeing_pierced_count"] += 1

    if glamer_res["blocked_by"] in ("concealment", "mirror_image"):
        if target.team == 0:
            metrics["ally_damage_prevented_los_concealment"] += float(glamer_res["damage_prevented"])
        for b in boards.values():
            b.observe_event(
                CombatEvent(
                    round_num=round_num,
                    kind="attack",
                    actor_uid=attacker.uid,
                    target_uid=target.uid,
                    roll_total=roll_total,
                    is_nat1=is_nat1,
                    is_nat20=is_nat20,
                    hit=False,
                    is_touch=atk.is_touch,
                    detail=f"blocked_by_{glamer_res['blocked_by']}",
                )
            )
        return 0

    hit = is_nat20 or ((not is_nat1) and glamer_res["hit_real_target"])
    for b in boards.values():
        b.observe_event(
            CombatEvent(
                round_num=round_num,
                kind="attack",
                actor_uid=attacker.uid,
                target_uid=target.uid,
                roll_total=roll_total,
                is_nat1=is_nat1,
                is_nat20=is_nat20,
                hit=hit,
                is_touch=atk.is_touch,
                detail=atk.name,
            )
        )
    if not hit:
        return 0

    # Crit check (precision dice never multiplied)
    dmg = raw_dmg
    if d20 >= atk.crit_range_min:
        confirm = int(rng.integers(1, 21)) + eff_atk
        if confirm >= target_ac:
            dmg *= atk.crit_mult
    total_raw = dmg + sneak_dmg

    # Apply DR / Energy Resistance
    dt = atk.dmg_type.lower().strip()
    blocked = 0.0
    if dt in target.spec.energy_immune:
        blocked = total_raw
    else:
        eres = dict(target.spec.energy_resist)
        if dt in eres:
            blocked = min(total_raw, float(eres[dt]))
        elif dt in ("bludgeoning", "piercing", "slashing") and target.spec.dr_amount > 0:
            bypassed = bool(target.spec.dr_bypass and (atk.materials & target.spec.dr_bypass))
            if not bypassed:
                blocked = min(total_raw, float(target.spec.dr_amount))

    dealt = max(0, int(round(total_raw - blocked)))
    if dealt > 0:
        target.hp = max(0, target.hp - dealt)
    for b in boards.values():
        b.observe_event(
            CombatEvent(
                round_num=round_num,
                kind="damage",
                actor_uid=attacker.uid,
                target_uid=target.uid,
                dmg_dealt=dealt,
                dmg_blocked=int(round(blocked)),
                dmg_type=dt,
                materials=atk.materials,
                detail=atk.name,
            )
        )
    return dealt


def _place_wall_cells_between(
    bmap: BattleMap,
    party: Sequence[UnitV2],
    enemies: Sequence[UnitV2],
    *,
    prefer_column: Optional[int] = None,
) -> FrozenSet[Tuple[int, int]]:
    """Place a 5-tile opaque illusory wall segment that splits enemy backline from frontline/party.

    Classic PF1e divide-and-conquer placement: when enemies have ranged/caster backliners
    behind melee bruisers, drop the wall directly in front of the backliners so they lose
    LOS while the party focuses the isolated frontline!
    """
    occ = {
        tile
        for u in list(party) + list(enemies)
        if u.alive and u.z == 0
        for tile in u.footprint_tiles()
    }
    col = prefer_column
    if col is None:
        ranged_e = [e for e in enemies if e.alive and (e.spec.ranged_full or e.spec.aoes)]
        if ranged_e:
            min_rx = min(e.x for e in ranged_e)
            col = max(4, min(bmap.width - 2, min_rx - 1))
        else:
            alive_e = [e for e in enemies if e.alive]
            alive_p = [p for p in party if p.alive]
            if alive_e and alive_p:
                col = max(3, min(bmap.width - 2, (max(p.x for p in alive_p) + min(e.x for e in alive_e)) // 2))
            else:
                col = 6
    candidates = [(col, y) for y in (2, 3, 4, 5, 6, 7, 8, 9)]
    chosen: List[Tuple[int, int]] = []
    for pos in candidates:
        if bmap.in_bounds(pos[0], pos[1], 1) and not bmap.is_blocked(pos[0], pos[1]) and pos not in occ:
            chosen.append(pos)
            if len(chosen) >= 6:
                break
    return frozenset(chosen)


def _find_flank_cell_for_figment(
    bmap: BattleMap,
    ally: UnitV2,
    target: UnitV2,
    units: Sequence[UnitV2],
) -> Optional[Tuple[int, int]]:
    """Find an empty adjacent square opposite `ally` across `target` for `Threatening Illusion`."""
    occ = {tile for u in units if u.alive and u.z == 0 for tile in u.footprint_tiles()}
    acx = ally.x + 0.5 * ally.spec.footprint
    acy = ally.y + 0.5 * ally.spec.footprint
    tfp = target.spec.footprint
    tcx = target.x + 0.5 * tfp
    tcy = target.y + 0.5 * tfp
    for cx in range(target.x - 1, target.x + tfp + 1):
        for cy in range(target.y - 1, target.y + tfp + 1):
            if not bmap.in_bounds(cx, cy, 1) or bmap.is_blocked(cx, cy) or (cx, cy) in occ:
                continue
            if footprint_dist_2d(cx, cy, 1, target.x, target.y, tfp) != 1:
                continue
            if _opposite_side(acx, acy, cx + 0.5, cy + 0.5, tcx, tcy):
                return (cx, cy)
    return None


def _cast_blaster_fireball(
    caster: UnitV2,
    enemies: Sequence[UnitV2],
    rng: np.random.Generator,
    boards: Dict[int, BeliefBoardV2],
    round_num: int,
    *,
    dc: int = 20,
    avg_dmg: float = 35.0,
    dmg_type: str = "fire",
    max_targets: int = 3,
    subject_to_sr: bool = True,
) -> int:
    """Resolve a direct AoE spell cast (Fireball / Lightning Bolt) against clustered enemies."""
    alive_e = [e for e in enemies if e.alive][:max_targets]
    total_dmg = 0
    for e in alive_e:
        if subject_to_sr and e.spec.sr > 0:
            sr_roll = int(rng.integers(1, 21)) + 12
            if sr_roll < e.spec.sr:
                continue
        d20 = int(rng.integers(1, 21))
        passed = (d20 == 20) or ((d20 != 1) and (d20 + e.spec.ref >= dc))
        dmg = avg_dmg * float(rng.uniform(0.85, 1.15))
        if passed:
            dmg *= 0.5
        if dmg_type in e.spec.energy_immune:
            dmg = 0.0
        else:
            eres = dict(e.spec.energy_resist)
            if dmg_type in eres:
                dmg = max(0.0, dmg - float(eres[dmg_type]))
        dealt = max(0, int(round(dmg)))
        if dealt > 0:
            e.hp = max(0, e.hp - dealt)
            total_dmg += dealt
        for b in boards.values():
            b.observe_event(
                CombatEvent(
                    round_num=round_num,
                    kind="damage",
                    actor_uid=caster.uid,
                    target_uid=e.uid,
                    dmg_dealt=dealt,
                    dmg_type=dmg_type,
                    detail="Fireball aoe",
                )
            )
    return total_dmg


def _cast_shadow_evocation_or_conjuration(
    caster: UnitV2,
    prof: IllusionCasterProfile,
    enemies: Sequence[UnitV2],
    senses_by_uid: Dict[int, SensoryProfile],
    rng: np.random.Generator,
    boards: Dict[int, BeliefBoardV2],
    round_num: int,
    metrics: Dict[str, Any],
    *,
    solid_shadows: bool,
    spell_key: str = "shadow_evocation",
    base_dmg: float = 42.0,
    dmg_type: str = "cold",
    max_targets: int = 3,
) -> int:
    """Resolve live `Shadow Evocation` / `Shadow Conjuration` using `engine/sim.py` & `engine/shadow_magic.py`."""
    alive_e = [e for e in enemies if e.alive][:max_targets]
    if not alive_e:
        return 0
    metrics["shadow_magic_casts"] += 1
    total_dealt = 0
    eff_reality = effective_reality_fraction(spell_key, solid_shadows=solid_shadows)
    dc = compute_shadow_dc(
        spell_key=spell_key,
        caster_stat_mod=prof.int_mod,
        spell_focus_bonus=prof.spell_focus_illusion,
        extra_dc_bonus=prof.gnome_magic_illusion_dc,
    )

    for e in alive_e:
        # CRB pp. 340-341: Shadow Evocation / Shadow Conjuration are always SR: yes!
        if e.spec.sr > 0:
            sr_roll = int(rng.integers(1, 21)) + int(prof.caster_level)
            if sr_roll < e.spec.sr:
                metrics["sr_blocks"] = metrics.get("sr_blocks", 0) + 1
                continue

        s = senses_by_uid.get(e.uid, SensoryProfile())
        # True Seeing sees shadow stuff's translucent nature (auto-disbelieved),
        # YET real shadow matter STILL deals `effective_reality` (40% with Solid Shadows)!
        if s.true_seeing and unit_dist_3d(caster, e) <= s.true_seeing_range_sq:
            reality_mult = eff_reality
        else:
            sh_res = resolve_live_shadow_cast(
                caster,
                e,
                spell_key,
                base_value=1.0,
                rng=rng,
                round_num=round_num,
                boards=boards,
                caster_stat_mod=prof.int_mod,
                spell_focus_bonus=prof.spell_focus_illusion,
                solid_shadows=solid_shadows,
                extra_dc_bonus=prof.gnome_magic_illusion_dc,
            )
            reality_mult = float(sh_res["reality_multiplier"])

        metrics["_shadow_reality_mults"].append(reality_mult)
        # Secondary Reflex half save (CRB p. 341 + Evasion + floor() rounding)
        d20_ref = int(rng.integers(1, 21))
        ref_mod = e.spec.ref + e.conditions.combat_penalties()["ref"]
        ref_passed = (d20_ref == 20) or ((d20_ref != 1) and (d20_ref + ref_mod >= dc))
        sec_mult = apply_reflex_evasion_multiplier(e, ref_passed, half_on_save=True)
        pre_mit = math.floor(base_dmg * float(rng.uniform(0.85, 1.15)) * reality_mult * sec_mult)
        if pre_mit <= 0:
            continue
        dmg_stats: Dict[str, Any] = {"sneak_hits": 0, "dr_bypasses": 0, "regen_suppressions": 0}
        dealt = _apply_damage_and_emit(
            caster,
            e,
            float(pre_mit),
            dmg_type,
            frozenset(),
            0.0,
            round_num,
            boards,
            rng,
            dmg_stats,
            is_aoe=True,
            is_spell=True,
        )
        total_dealt += dealt
    metrics["shadow_magic_damage"] += total_dealt
    return total_dealt


SUPPORTED_MODES: Tuple[str, ...] = (
    "naive_blaster_baseline",
    "figment_wall_effortless_fleeting",
    "threatening_gambit_conceal",
    "full_gnome_illusionist_tactician",
    "high_will_naive_blaster",
    "high_will_base_shadow",
    "high_will_solid_shadows",
    "true_seeing_boss_no_mind_blank",
    "true_seeing_boss_mind_blank_shadow_pivot",
)


def run_illusion_encounter(
    mode: str,
    seed: int = 42,
    *,
    max_rounds: int = 16,
    build_path: Path = DEFAULT_GNOME_BUILD_PATH,
) -> Dict[str, Any]:
    """Run one deterministic seeded multi-round PF1e tactical encounter with creative illusions.

    Modes:
      - `naive_blaster_baseline`: (a) Balanced 4-PC party with Naive Blaster (no figments/scouting)
      - `figment_wall_effortless_fleeting`: (b) Opaque Figment Wall + Effortless Trickery + Fleeting Spell + Gloves scouting
      - `threatening_gambit_conceal`: (c) Threatening Illusion + Shadow Gambit + Conceal Spell + Effortless Trickery
      - `full_gnome_illusionist_tactician`: Full Gnome Illusionist combining every creative mechanic
      - `high_will_naive_blaster`: (d-baseline) Naive Blaster vs High-Will Planar Inquisitors + Scent Hound
      - `high_will_base_shadow`: (d1) Base Shadow Magic (20%) + Silent Image vs High-Will + Scent Hound
      - `high_will_solid_shadows`: (d2) Solid Shadows (40%) + Major Image (defeats Scent) vs High-Will + Scent Hound
      - `true_seeing_boss_no_mind_blank`: (e1) True Seeing CR 14 Boss WITHOUT Mind Blank / Shadow Pivot
      - `true_seeing_boss_mind_blank_shadow_pivot`: (e2) True Seeing CR 14 Boss WITH Mind Blank + Solid Shadows Pivot
    """
    if mode not in SUPPORTED_MODES:
        raise ValueError(f"Unsupported mode {mode!r}. Valid modes: {SUPPORTED_MODES}")

    rng = np.random.default_rng(seed)

    # Determine encounter suite & caster config
    if mode in ("high_will_naive_blaster", "high_will_base_shadow", "high_will_solid_shadows"):
        suite = "high_will_cabal"
    elif mode in ("true_seeing_boss_no_mind_blank", "true_seeing_boss_mind_blank_shadow_pivot"):
        suite = "true_seeing_boss"
    else:
        suite = "tactical_ambush"

    is_naive = mode in ("naive_blaster_baseline", "high_will_naive_blaster")
    use_mind_blank = mode == "true_seeing_boss_mind_blank_shadow_pivot"
    use_wall_fleeting = mode in (
        "figment_wall_effortless_fleeting",
        "full_gnome_illusionist_tactician",
        "true_seeing_boss_no_mind_blank",
        "true_seeing_boss_mind_blank_shadow_pivot",
    )
    use_threatening_gambit = mode in (
        "threatening_gambit_conceal",
        "full_gnome_illusionist_tactician",
        "high_will_base_shadow",
        "high_will_solid_shadows",
        "true_seeing_boss_mind_blank_shadow_pivot",
    )
    use_conceal_spell = mode in (
        "threatening_gambit_conceal",
        "full_gnome_illusionist_tactician",
        "high_will_solid_shadows",
        "true_seeing_boss_mind_blank_shadow_pivot",
    )
    use_scouting = mode in (
        "figment_wall_effortless_fleeting",
        "threatening_gambit_conceal",
        "full_gnome_illusionist_tactician",
        "high_will_solid_shadows",
        "true_seeing_boss_mind_blank_shadow_pivot",
    )
    use_shadow_magic = mode in (
        "full_gnome_illusionist_tactician",
        "high_will_base_shadow",
        "high_will_solid_shadows",
        "true_seeing_boss_mind_blank_shadow_pivot",
    )
    use_solid_shadows = mode in (
        "full_gnome_illusionist_tactician",
        "high_will_solid_shadows",
        "true_seeing_boss_mind_blank_shadow_pivot",
    )

    party, prof = _build_balanced_party(naive_blaster=is_naive, mind_blank_active=use_mind_blank)
    enemies, enemy_senses, bmap, real_pit_cells = _build_encounter_enemies(suite)
    units: List[UnitV2] = party + enemies
    u_by_id: Dict[int, UnitV2] = {u.uid: u for u in units}

    senses_by_uid: Dict[int, SensoryProfile] = dict(enemy_senses)
    for p in party:
        senses_by_uid[p.uid] = SensoryProfile(perception_mod=p.spec.perception_mod, sense_motive_mod=6)

    # Independent Zero-Leak BeliefBoards
    boards: Dict[int, BeliefBoardV2] = {
        0: BeliefBoardV2(team=0, mode="realistic"),
        1: BeliefBoardV2(team=1, mode="blind"),
    }
    boards[0].initialize_encounter(party, enemies, rng=rng)
    boards[1].initialize_encounter(enemies, party, rng=rng)

    illusion_board = IllusionBoard()
    wiz, fighter, rogue, cleric = party

    metrics: Dict[str, Any] = {
        "mode": mode,
        "suite": suite,
        "seed": seed,
        "surprise_round_granted": False,
        "enemy_actions_wasted_disbelief": 0,
        "enemy_actions_wasted_rerouting": 0,
        "enemy_actions_wasted_total": 0,
        "ally_damage_prevented_los_concealment": 0.0,
        "flank_bonus_attacks_granted": 0,
        "shadow_gambit_snaps": 0,
        "shadow_gambit_damage": 0,
        "fleeting_swift_dismissals": 0,
        "pit_trap_falls": 0,
        "effortless_trickery_swift_maintains": 0,
        "extended_illusions_autopilot_rounds": 0,
        "conceal_spell_attempts": 0,
        "conceal_spell_successes": 0,
        "conceal_spell_observer_checks": 0,
        "conceal_spell_observer_fooled": 0,
        "aoos_or_counterspells_prevented": 0,
        "belief_tells_suppressed": 0,
        "shadow_magic_casts": 0,
        "shadow_magic_damage": 0,
        "_shadow_reality_mults": [],
        "true_seeing_pierced_count": 0,
        "true_seeing_foiled_by_mind_blank": 0,
        "scent_bypassed_silent_image": 0,
        "major_image_foiled_scent": 0,
        "caster_damage_taken": 0,
        "original_book_verified": False,
    }

    # Track per-mode spell slot budgets (realistic 12th-level wizard encounter budget)
    slots_left = {
        "wall": 4,
        "threatening": 5,
        "shadow": 4,
        "fireball": 6,
        "defense": 3,
    }
    # Active tracked illusion IDs
    active_wall_id: Optional[str] = None
    active_bridge_id: Optional[str] = None
    active_flank_id: Optional[str] = None
    active_flank_target_uid: Optional[int] = None
    enemy_counterspell_ready: bool = any("counterspeller" in e.spec.tags for e in enemies)

    # Pre-combat Scouting & Surprise Round (`Gloves of Reconnaissance`)
    scouting_res: Optional[ScoutingResult] = None
    if use_scouting:
        scouting_res = illusion_board.resolve_precombat_scouting(
            party, enemies, enemy_senses, prof, rng, use_gloves=True
        )
        metrics["surprise_round_granted"] = scouting_res.surprise_round_granted

    def _do_conceal_cast(spell_name: str, spell_level: int, rnd: int, is_buff: bool = False) -> Tuple[bool, bool]:
        """Returns `(was_fully_concealed, counterspelled)`."""
        nonlocal enemy_counterspell_ready
        alive_e = [e for e in enemies if e.alive]
        if use_conceal_spell and prof.has_conceal_spell:
            metrics["conceal_spell_attempts"] += 1
            use_silent = prof.silent_rod_charges > 0
            if use_silent:
                prof.silent_rod_charges -= 1
            cres = illusion_board.resolve_conceal_spell(
                wiz,
                spell_name,
                spell_level,
                alive_e,
                senses_by_uid,
                rng,
                caster_bluff_mod=prof.bluff_mod,
                caster_sleight_mod=prof.sleight_of_hand_mod,
                enemy_belief_board=boards[1],
                bmap=bmap,
                round_num=rnd,
                has_silent_rod=use_silent,
                caster_hidden=wiz.hidden,
                is_buff=is_buff,
            )
            metrics["conceal_spell_observer_checks"] += len(cres.observer_checks)
            metrics["conceal_spell_observer_fooled"] += len(cres.concealed_from)
            if cres.fully_concealed:
                metrics["conceal_spell_successes"] += 1
                metrics["belief_tells_suppressed"] += 1
            # Check enemy Battle Mage counterspell
            counterspeller = next((e for e in alive_e if "counterspeller" in e.spec.tags), None)
            if counterspeller is not None and enemy_counterspell_ready:
                if observer_key(counterspeller) in cres.counterspell_prevented_for:
                    metrics["aoos_or_counterspells_prevented"] += 1
                    return (cres.fully_concealed, False)
                # Spotted by counterspeller! Roll Dispel counterspell (1d20 + 11 vs 11 + 12 = 23)
                enemy_counterspell_ready = False
                if int(rng.integers(1, 21)) + 11 >= 23:
                    return (False, True)
            return (cres.fully_concealed, False)

        # Unconcealed cast -> enemy BeliefBoard sees it and Battle Mage can counterspell!
        boards[1].observe_event(
            CombatEvent(
                round_num=rnd,
                kind="cast_buff" if is_buff else "cast_spell",
                actor_uid=wiz.uid,
                detail=spell_name,
            )
        )
        counterspeller = next((e for e in alive_e if "counterspeller" in e.spec.tags), None)
        if counterspeller is not None and enemy_counterspell_ready:
            enemy_counterspell_ready = False
            if int(rng.integers(1, 21)) + 11 >= 23:
                return (False, True)
        return (False, False)

    def _activate_caster_defenses(rnd: int) -> None:
        """Activate `Invisibility Field` (swift) / `Displacement` / `Mirror Image`."""
        if slots_left["defense"] <= 0:
            return
        # Wizard Illusionist `Invisibility Field` (Su, swift action!) or `Displacement` + `Mirror Image`
        has_invis = any(e.active and e.target_uid == wiz.uid and e.kind == "invisibility" for e in illusion_board.effects.values())
        if not has_invis and prof.invisibility_field_rounds_left > 0 and wiz.action_budget.spend_swift():
            prof.invisibility_field_rounds_left -= 1
            illusion_board.add_illusion(
                wiz,
                "Invisibility Field",
                cells={(wiz.x, wiz.y)},
                dc=prof.illusion_dc(4),
                target_uid=wiz.uid,
                caster_level=prof.caster_level,
                round_num=rnd,
            )
            return
        has_mi = any(e.active and e.target_uid == wiz.uid and e.kind == "mirror_image" for e in illusion_board.effects.values())
        if not has_mi and wiz.action_budget.can_spend_standard():
            wiz.action_budget.spend_standard()
            slots_left["defense"] -= 1
            _, countered = _do_conceal_cast("Mirror Image", 2, rnd, is_buff=True)
            if not countered:
                illusion_board.add_illusion(
                    wiz,
                    "Mirror Image",
                    cells={(wiz.x, wiz.y)},
                    dc=prof.illusion_dc(2),
                    target_uid=wiz.uid,
                    caster_level=prof.caster_level,
                    rng=rng,
                    round_num=rnd,
                )

    def _wizard_turn(rnd: int, is_surprise: bool) -> None:
        nonlocal active_wall_id, active_bridge_id, active_flank_id, active_flank_target_uid
        if not wiz.alive:
            return
        alive_e = [e for e in enemies if e.alive]
        if not alive_e:
            return

        wiz.action_budget.start_turn(surprise=is_surprise)
        tick = illusion_board.advance_caster_turn(wiz.uid)
        metrics["extended_illusions_autopilot_rounds"] += len(tick["autopilot_ticked"])

        if active_wall_id and (not illusion_board.get(active_wall_id) or not illusion_board.get(active_wall_id).active):
            active_wall_id = None
        if active_bridge_id and (not illusion_board.get(active_bridge_id) or not illusion_board.get(active_bridge_id).active):
            active_bridge_id = None
        if active_flank_id and (not illusion_board.get(active_flank_id) or not illusion_board.get(active_flank_id).active):
            active_flank_id = None
            active_flank_target_uid = None

        # Mode (a) & (d-baseline): Naive Blaster — casts direct AoEs / rays with zero figments!
        if is_naive:
            if wiz.action_budget.spend_standard():
                _, countered = _do_conceal_cast("Fireball", 3, rnd)
                if not countered:
                    if slots_left["fireball"] > 0:
                        slots_left["fireball"] -= 1
                        _cast_blaster_fireball(wiz, alive_e, rng, boards, rnd, dc=20, avg_dmg=35.0)
                    else:
                        tgt = min(alive_e, key=lambda e: unit_dist_2d(wiz, e))
                        if wiz.spec.ranged_single is not None:
                            _resolve_weapon_strike(
                                wiz, wiz.spec.ranged_single, tgt, rng, illusion_board, senses_by_uid, boards, rnd, metrics
                            )
            return

        # Surprise round pre-staged creative setup!
        if is_surprise:
            if use_wall_fleeting and slots_left["wall"] > 0 and wiz.action_budget.spend_standard():
                slots_left["wall"] -= 1
                concealed, countered = _do_conceal_cast("Silent Image", 1, rnd)
                if not countered:
                    wall_cells = _place_wall_cells_between(bmap, party, alive_e)
                    use_pers = prof.persistent_rod_charges > 0
                    if use_pers:
                        prof.persistent_rod_charges -= 1
                    eff = illusion_board.add_illusion(
                        wiz,
                        "Silent Image",
                        cells=wall_cells,
                        dc=prof.illusion_dc(1),
                        kind="wall",
                        fleeting=prof.has_fleeting_spell,
                        persistent_rod=use_pers,
                        extended_illusions_rounds=prof.extended_illusions_rounds,
                        caster_level=prof.caster_level,
                        concealed_cast=concealed,
                        briefed_allies=party,
                        round_num=rnd,
                    )
                    active_wall_id = eff.effect_id
                    return
            if use_threatening_gambit and slots_left["threatening"] > 0 and wiz.action_budget.spend_standard():
                slots_left["threatening"] -= 1
                non_ts = [e for e in alive_e if not senses_by_uid.get(e.uid, SensoryProfile()).true_seeing]
                tgt = min(non_ts or alive_e, key=lambda e: unit_dist_2d(fighter, e))
                fcell = _find_flank_cell_for_figment(bmap, fighter if fighter.alive else rogue, tgt, units)
                if fcell is not None:
                    use_major = (
                        mode in ("high_will_solid_shadows", "full_gnome_illusionist_tactician", "threatening_gambit_conceal")
                        and (any(senses_by_uid.get(e.uid, SensoryProfile()).scent for e in alive_e) or mode == "threatening_gambit_conceal")
                    )
                    spell_nm = "Major Image" if use_major else "Silent Image"
                    s_lvl = 3 if use_major else 1
                    concealed, countered = _do_conceal_cast(spell_nm, s_lvl, rnd)
                    if not countered:
                        eff = illusion_board.add_illusion(
                            wiz,
                            spell_nm,
                            cells={fcell},
                            dc=prof.illusion_dc(s_lvl),
                            kind="fake_creature",
                            threatening_illusion=True,
                            threatening_target_uid=tgt.uid,
                            metamagic_reducer=(1 if (spell_nm == "Silent Image" and prof.has_magical_lineage_silent_image) else 0),
                            fleeting=prof.has_fleeting_spell,
                            extended_illusions_rounds=prof.extended_illusions_rounds,
                            slot_level=prof.effective_slot_level(spell_nm, threatening=True),
                            caster_level=prof.caster_level,
                            concealed_cast=concealed,
                            briefed_allies=party,
                            round_num=rnd,
                        )
                        active_flank_id = eff.effect_id
                        active_flank_target_uid = tgt.uid
            return

        # ---- REGULAR ROUND DECISION TREE ----

        # 1. Check `Fleeting Spell` Swift Dismissal of fake bridge if an enemy stepped onto `real_pit_cells`!
        if active_bridge_id is not None:
            beff = illusion_board.get(active_bridge_id)
            if beff and beff.active and beff.fleeting:
                on_bridge = [
                    e for e in alive_e
                    if e.z == 0 and (set(e.footprint_tiles()) & beff.real_pit_cells)
                ]
                if on_bridge and wiz.action_budget.can_spend_swift():
                    dres = illusion_board.dismiss_illusion(wiz, active_bridge_id, units=enemies, rng=rng, round_num=rnd)
                    if dres.dismissed:
                        metrics["fleeting_swift_dismissals"] += 1
                        metrics["pit_trap_falls"] += sum(1 for v in dres.pit_victims if v.get("fell"))
                        active_bridge_id = None

        # 2. Check `Fleeting Spell` Swift Dismissal of opaque wall for one-way ambush when enemies are close
        #    and haven't all disbelieved it, freeing allies' clear shots while caster keeps standard action!
        if (
            active_wall_id is not None
            and rnd >= 3
            and (rnd % 2 == 1)
            and wiz.action_budget.can_spend_swift()
        ):
            weff = illusion_board.get(active_wall_id)
            if weff and weff.active and weff.fleeting:
                dres = illusion_board.dismiss_illusion(wiz, active_wall_id, round_num=rnd)
                if dres.dismissed:
                    metrics["fleeting_swift_dismissals"] += 1
                    active_wall_id = None

        # 3. Swift-action `Invisibility Field` protection ONLY when not needing swift to pilot active concentration
        if mode in (
            "figment_wall_effortless_fleeting",
            "threatening_gambit_conceal",
            "full_gnome_illusionist_tactician",
            "high_will_solid_shadows",
            "true_seeing_boss_no_mind_blank",
            "true_seeing_boss_mind_blank_shadow_pivot",
        ):
            has_invis = any(
                e.active and e.target_uid == wiz.uid and e.kind == "invisibility"
                for e in illusion_board.effects.values()
            )
            active_conc_eid = illusion_board.caster_concentration.get(wiz.uid)
            need_swift_pilot = (
                active_conc_eid is not None
                and active_conc_eid == active_flank_id
                and illusion_board.get(active_conc_eid) is not None
                and illusion_board.get(active_conc_eid).active
            )
            if (
                not has_invis
                and (not need_swift_pilot or rnd == 1)
                and prof.invisibility_field_rounds_left > 0
                and wiz.action_budget.can_spend_swift()
            ):
                _activate_caster_defenses(rnd)

        # 4. Maintain active concentration figment via swift action (`Effortless Trickery`) AND pilot it!
        conc_eid = illusion_board.caster_concentration.get(wiz.uid)
        if conc_eid is not None and wiz.action_budget.can_spend_swift():
            ceff = illusion_board.get(conc_eid)
            if ceff and ceff.active and ceff.is_concentrating:
                pilot_cells: Optional[Set[Tuple[int, int]]] = None
                if conc_eid == active_flank_id and active_flank_target_uid is not None:
                    ftgt = u_by_id.get(active_flank_target_uid)
                    if ftgt is None or not ftgt.alive:
                        non_ts = [e for e in alive_e if not senses_by_uid.get(e.uid, SensoryProfile()).true_seeing]
                        anchor = fighter if fighter.alive else (rogue if rogue.alive else cleric)
                        ftgt = min(non_ts or alive_e, key=lambda e: unit_dist_2d(anchor, e)) if anchor.alive else None
                        active_flank_target_uid = ftgt.uid if ftgt is not None else None
                    if ftgt is not None and ftgt.alive:
                        anchor = fighter if fighter.alive else (rogue if rogue.alive else cleric)
                        if anchor.alive:
                            new_fc = _find_flank_cell_for_figment(bmap, anchor, ftgt, units)
                            if new_fc is not None:
                                pilot_cells = {new_fc}
                cres = illusion_board.maintain_concentration(
                    wiz,
                    conc_eid,
                    has_effortless_trickery=prof.has_effortless_trickery,
                    move_cells=pilot_cells,
                    round_num=rnd,
                )
                if cres.maintained and cres.action_used == "swift":
                    metrics["effortless_trickery_swift_maintains"] += 1

        # 5. Standard-action tactical choice (still available because Effortless Trickery used swift!)
        if not wiz.action_budget.can_spend_standard():
            return

        # 5a. Defensive Mirror Image on Round 1 for Boss or when caster is exposed
        if (
            rnd == 1
            and mode in ("true_seeing_boss_no_mind_blank", "true_seeing_boss_mind_blank_shadow_pivot")
            and slots_left["defense"] > 0
            and not any(e.active and e.target_uid == wiz.uid and e.kind == "mirror_image" for e in illusion_board.effects.values())
        ):
            _activate_caster_defenses(rnd)
            if not wiz.action_budget.can_spend_standard():
                return

        # 5b. True Seeing Boss WITHOUT Mind Blank: naive illusionist keeps relying on pure figments against boss
        if mode == "true_seeing_boss_no_mind_blank":
            if slots_left["wall"] > 0 and active_wall_id is None:
                wiz.action_budget.spend_standard()
                slots_left["wall"] -= 1
                _, countered = _do_conceal_cast("Silent Image", 1, rnd)
                if not countered:
                    wall_cells = _place_wall_cells_between(bmap, party, alive_e)
                    eff = illusion_board.add_illusion(
                        wiz,
                        "Silent Image",
                        cells=wall_cells,
                        dc=prof.illusion_dc(1),
                        kind="wall",
                        fleeting=prof.has_fleeting_spell,
                        extended_illusions_rounds=prof.extended_illusions_rounds,
                        caster_level=prof.caster_level,
                        briefed_allies=party,
                        round_num=rnd,
                    )
                    active_wall_id = eff.effect_id
                return
            # Otherwise fallback to weak acid ray (no Shadow Magic pivot!)
            wiz.action_budget.spend_standard()
            tgt = min(alive_e, key=lambda e: unit_dist_2d(wiz, e))
            if wiz.spec.ranged_single is not None:
                _resolve_weapon_strike(
                    wiz, wiz.spec.ranged_single, tgt, rng, illusion_board, senses_by_uid, boards, rnd, metrics
                )
            return

        # 5c. Shadow Gambit snap! If an active figment has been IGNORED (not disbelieved) by its adjacent target,
        #     snap it for real 1d6/spell_level damage (Will half)!
        if (
            use_threatening_gambit
            and prof.has_shadow_gambit
            and active_flank_id is not None
        ):
            feff = illusion_board.get(active_flank_id)
            if feff and feff.active and (rnd - feff.created_round >= 1):
                # Snap against ANY adjacent enemy who ignored/has not disbelieved the figment!
                gambit_targets = [
                    e for e in alive_e
                    if feff.min_dist_to_point(e.x, e.y, e.z, e.spec.footprint) <= 1
                    and not illusion_board.is_disbelieved_or_bypassed(e, feff, senses_by_uid.get(e.uid), bmap=bmap)
                ]
                if gambit_targets:
                    ftgt = min(gambit_targets, key=lambda e: e.hp)
                    sg = illusion_board.trigger_shadow_gambit(
                        wiz,
                        active_flank_id,
                        ftgt,
                        rng,
                        damage_type="cold" if suite == "high_will_cabal" else "fire",
                        round_num=rnd,
                        boards=boards,
                        target_senses=senses_by_uid.get(ftgt.uid),
                    )
                    if sg.succeeded:
                        metrics["shadow_gambit_snaps"] += 1
                        metrics["shadow_gambit_damage"] += sg.final_damage
                        active_flank_id = None
                        active_flank_target_uid = None
                        return

        # 5d. Place opaque `Fleeting` Figment Wall (or Fake Bridge over Pit!) if none active
        if use_wall_fleeting and active_wall_id is None and slots_left["wall"] > 0:
            # Count enemies that are NOT True Seeing (wall still isolates bodyguards/archers!)
            non_ts_enemies = [e for e in alive_e if not senses_by_uid.get(e.uid, SensoryProfile()).true_seeing]
            if non_ts_enemies and (rnd <= 4 or mode == "figment_wall_effortless_fleeting"):
                wiz.action_budget.spend_standard()
                slots_left["wall"] -= 1
                spell_nm = "Major Image" if suite == "high_will_cabal" else "Silent Image"
                s_lvl = 3 if spell_nm == "Major Image" else 1
                concealed, countered = _do_conceal_cast(spell_nm, s_lvl, rnd)
                if not countered:
                    wall_cells = _place_wall_cells_between(bmap, party, non_ts_enemies)
                    use_pers = prof.persistent_rod_charges > 0
                    if use_pers:
                        prof.persistent_rod_charges -= 1
                    eff = illusion_board.add_illusion(
                        wiz,
                        spell_nm,
                        cells=wall_cells,
                        dc=prof.illusion_dc(s_lvl),
                        kind="wall",
                        fleeting=prof.has_fleeting_spell,
                        persistent_rod=use_pers,
                        extended_illusions_rounds=prof.extended_illusions_rounds,
                        caster_level=prof.caster_level,
                        concealed_cast=concealed,
                        briefed_allies=party,
                        round_num=rnd,
                    )
                    active_wall_id = eff.effect_id
                return

        # 5e. Place `Threatening Illusion` flanking figment (`Major Image` vs Scent/for 3d6 Shadow Gambit, `Silent Image` otherwise)
        if use_threatening_gambit and active_flank_id is None and slots_left["threatening"] > 0:
            non_ts = [e for e in alive_e if not senses_by_uid.get(e.uid, SensoryProfile()).true_seeing]
            anchor_ally = fighter if fighter.alive else (rogue if rogue.alive else cleric)
            if non_ts and anchor_ally.alive:
                tgt = min(non_ts, key=lambda e: unit_dist_2d(anchor_ally, e))
                fcell = _find_flank_cell_for_figment(bmap, anchor_ally, tgt, units)
                if fcell is not None:
                    wiz.action_budget.spend_standard()
                    slots_left["threatening"] -= 1
                    use_major = (
                        mode in ("high_will_solid_shadows", "full_gnome_illusionist_tactician", "threatening_gambit_conceal")
                        and (any(senses_by_uid.get(e.uid, SensoryProfile()).scent for e in alive_e) or mode == "threatening_gambit_conceal")
                    )
                    spell_nm = "Major Image" if use_major else "Silent Image"
                    s_lvl = 3 if use_major else 1
                    concealed, countered = _do_conceal_cast(spell_nm, s_lvl, rnd)
                    if not countered:
                        eff = illusion_board.add_illusion(
                            wiz,
                            spell_nm,
                            cells={fcell},
                            dc=prof.illusion_dc(s_lvl),
                            kind="fake_creature",
                            threatening_illusion=True,
                            threatening_target_uid=tgt.uid,
                            metamagic_reducer=(1 if (spell_nm == "Silent Image" and prof.has_magical_lineage_silent_image) else 0),
                            fleeting=prof.has_fleeting_spell,
                            extended_illusions_rounds=prof.extended_illusions_rounds,
                            slot_level=prof.effective_slot_level(spell_nm, threatening=True),
                            caster_level=prof.caster_level,
                            concealed_cast=concealed,
                            briefed_allies=party,
                            round_num=rnd,
                        )
                        active_flank_id = eff.effect_id
                        active_flank_target_uid = tgt.uid
                    return

        # 5f. Shadow Magic Pivot (`Solid Shadows` Shadow Evocation / Conjuration)
        if use_shadow_magic and slots_left["shadow"] > 0:
            wiz.action_budget.spend_standard()
            slots_left["shadow"] -= 1
            _, countered = _do_conceal_cast("Shadow Evocation", 5, rnd)
            if not countered:
                _cast_shadow_evocation_or_conjuration(
                    wiz,
                    prof,
                    alive_e,
                    senses_by_uid,
                    rng,
                    boards,
                    rnd,
                    metrics,
                    solid_shadows=use_solid_shadows,
                    spell_key="shadow_evocation",
                    base_dmg=42.0,
                    dmg_type="cold",
                )
            return

        # 5g. Fake bridge trap over real pit OR Displacement buff on Fighter in `figment_wall_effortless_fleeting`
        if (
            mode == "figment_wall_effortless_fleeting"
            and slots_left["defense"] > 0
            and fighter.alive
            and not any(e.active and e.target_uid == fighter.uid and e.kind == "displacement" for e in illusion_board.effects.values())
        ):
            wiz.action_budget.spend_standard()
            slots_left["defense"] -= 1
            _, countered = _do_conceal_cast("Displacement", 3, rnd, is_buff=True)
            if not countered:
                illusion_board.add_illusion(
                    wiz,
                    "Displacement",
                    cells={(fighter.x, fighter.y)},
                    dc=prof.illusion_dc(3),
                    target_uid=fighter.uid,
                    caster_level=prof.caster_level,
                    round_num=rnd,
                )
            return

        if (
            use_wall_fleeting
            and active_bridge_id is None
            and slots_left["wall"] > 0
            and suite == "tactical_ambush"
        ):
            wiz.action_budget.spend_standard()
            slots_left["wall"] -= 1
            concealed, countered = _do_conceal_cast("Silent Image", 1, rnd)
            if not countered:
                eff = illusion_board.add_illusion(
                    wiz,
                    "Silent Image",
                    cells=real_pit_cells,
                    dc=prof.illusion_dc(1),
                    kind="bridge_over_pit",
                    fleeting=prof.has_fleeting_spell,
                    extended_illusions_rounds=prof.extended_illusions_rounds,
                    caster_level=prof.caster_level,
                    concealed_cast=concealed,
                    real_pit_cells=real_pit_cells,
                    pit_depth_ft=20,
                    briefed_allies=party,
                    round_num=rnd,
                )
                active_bridge_id = eff.effect_id
            return

        # Fallback: direct Acid Ray / cantrip
        wiz.action_budget.spend_standard()
        tgt = min(alive_e, key=lambda e: unit_dist_2d(wiz, e))
        if wiz.spec.ranged_single is not None:
            _resolve_weapon_strike(
                wiz, wiz.spec.ranged_single, tgt, rng, illusion_board, senses_by_uid, boards, rnd, metrics
            )

    def _ally_turn(ally: UnitV2, rnd: int, is_surprise: bool) -> None:
        if not ally.alive:
            return
        alive_e = [e for e in enemies if e.alive]
        if not alive_e:
            return
        ally.action_budget.start_turn(surprise=is_surprise)

        # Cleric heals wounded allies first if anyone below 60% HP
        if ally.spec.heals:
            wounded = [p for p in party if p.alive and p.hp < 0.62 * p.spec.hp]
            if wounded and ally.heal_uses[0] > 0 and ally.action_budget.spend_standard():
                patient = min(wounded, key=lambda p: p.hp / max(1, p.spec.hp))
                ally.heal_uses[0] -= 1
                heal_amt = int(round(ally.spec.heals[0].heal_avg * float(rng.uniform(0.85, 1.15))))
                patient.hp = min(patient.spec.hp, patient.hp + heal_amt)
                return

        # Prioritize target already flanked by `Threatening Illusion`, otherwise closest alive enemy
        preferred: Optional[UnitV2] = None
        if active_flank_target_uid is not None:
            cand = u_by_id.get(active_flank_target_uid)
            if cand and cand.alive:
                preferred = cand
        tgt = preferred if preferred is not None else min(alive_e, key=lambda e: unit_dist_2d(ally, e))

        # Check if we can melee directly; if not, move toward target (allies know figments are fake!)
        if not can_melee_reach(ally, tgt, bmap):
            if is_surprise:
                # Surprise round: if ranged available, fire single ranged attack against flat-footed target!
                if ally.spec.ranged_single is not None and ally.action_budget.spend_standard():
                    _resolve_weapon_strike(
                        ally,
                        ally.spec.ranged_single,
                        tgt,
                        rng,
                        illusion_board,
                        senses_by_uid,
                        boards,
                        rnd,
                        metrics,
                        target_flat_footed=True,
                    )
                elif ally.action_budget.spend_move():
                    _step_toward(ally, (tgt.x, tgt.y), units, bmap, ally.spec.land_sq)
                return
            if ally.action_budget.spend_move():
                _step_toward(ally, (tgt.x, tgt.y), units, bmap, ally.spec.land_sq)

        if can_melee_reach(ally, tgt, bmap):
            is_flank, flank_id = illusion_board.is_flanking_with_illusions(
                ally, tgt, units, bmap, target_senses=senses_by_uid.get(tgt.uid), rng=rng
            )
            if ally.action_budget.can_spend_full_round() and len(ally.spec.melee_full) > 1:
                ally.action_budget.spend_full_round()
                routine = ally.spec.melee_full
            elif ally.action_budget.spend_standard():
                routine = (ally.spec.melee_single,) if ally.spec.melee_single is not None else ()
            else:
                routine = ()
            for atk in routine:
                if not tgt.alive or atk is None:
                    break
                _resolve_weapon_strike(
                    ally,
                    atk,
                    tgt,
                    rng,
                    illusion_board,
                    senses_by_uid,
                    boards,
                    rnd,
                    metrics,
                    is_flanking=is_flank,
                    flank_illusion_id=flank_id,
                    target_flat_footed=tgt.conditions.flat_footed,
                )
        elif ally.spec.ranged_single is not None and ally.action_budget.spend_standard():
            _resolve_weapon_strike(
                ally,
                ally.spec.ranged_single,
                tgt,
                rng,
                illusion_board,
                senses_by_uid,
                boards,
                rnd,
                metrics,
                target_flat_footed=tgt.conditions.flat_footed,
            )

    def _enemy_turn(enemy: UnitV2, rnd: int) -> None:
        if not enemy.alive:
            return
        alive_p = [p for p in party if p.alive]
        if not alive_p:
            return

        enemy.action_budget.start_turn(surprise=False)
        enemy.conditions.flat_footed = False
        if enemy.prone and enemy.action_budget.spend_move():
            enemy.prone = False

        esenses = senses_by_uid.get(enemy.uid, SensoryProfile(perception_mod=enemy.spec.perception_mod))
        # ZERO-LEAK OBSERVER MAP PROJECTION
        obs_map = illusion_board.effective_battle_map_for_observer(
            bmap, enemy, esenses, caster_units_by_uid={wiz.uid: wiz}
        )

        # Check Scent interaction with adjacent/nearby fake_creature figments for explicit metric tracking
        for eff in illusion_board.active_effects():
            if eff.kind == "fake_creature" and esenses.scent and eff.min_dist_to_point(enemy.x, enemy.y, enemy.z, enemy.spec.footprint) <= esenses.scent_range_sq:
                sres = illusion_board.evaluate_senses(enemy, eff, esenses, bmap=bmap)
                if sres.sense_triggered == "scent":
                    metrics["scent_bypassed_silent_image"] += 1
                elif sres.sense_triggered == "scent_foiled":
                    metrics["major_image_foiled_scent"] += 1

        # Select primary target based ONLY on visible / believed threat (Boss & Archer & Mage focus caster if spotted/visible!)
        caster_known = (
            wiz.alive
            and (
                boards[1].beliefs[wiz.uid].inferred_caster
                or esenses.true_seeing
                or (not wiz.hidden)
            )
        )
        # Check whether `enemy` can actually see `wiz` (Invisibility Field + Mind Blank hides wiz from True Seeing too!)
        wiz_invis_eff = next(
            (e for e in illusion_board.active_effects() if e.target_uid == wiz.uid and e.kind == "invisibility"),
            None,
        )
        wiz_seen_by_enemy = wiz.alive
        if wiz_seen_by_enemy and wiz_invis_eff is not None:
            sres_invis = illusion_board.evaluate_senses(enemy, wiz_invis_eff, esenses, target_unit=wiz, caster_unit=wiz, bmap=bmap)
            if sres_invis.foiled_by_mind_blank:
                metrics["true_seeing_foiled_by_mind_blank"] += 1
            if sres_invis.bypassed:
                if sres_invis.sense_triggered == "true_seeing":
                    metrics["true_seeing_pierced_count"] += 1
                wiz_seen_by_enemy = True
            else:
                wiz_seen_by_enemy = False

        if (
            ("boss" in enemy.spec.tags or enemy.spec.ranged_single is not None)
            and caster_known
            and wiz_seen_by_enemy
            and illusion_board.has_los_with_illusions(bmap, enemy, wiz, esenses)
        ):
            tgt = wiz
        else:
            visible_p = [
                p for p in alive_p
                if illusion_board.has_los_with_illusions(bmap, enemy, p, esenses)
                and (p.uid != wiz.uid or wiz_seen_by_enemy)
            ]
            if visible_p:
                tgt = min(visible_p, key=lambda p: unit_dist_2d(enemy, p))
            else:
                tgt = min(alive_p, key=lambda p: unit_dist_2d(enemy, p))

        # Check if an undisbelieved opaque figment wall currently blocks LOS to `tgt`!
        wall_eff = illusion_board.blocking_wall_between(bmap, enemy, tgt, esenses)
        if wall_eff is not None:
            # Record counterfactual damage prevented from blocked full attack / ranged shot!
            est_blocked_dmg = (
                sum(a.dmg for a in enemy.spec.ranged_full) * 0.55
                if enemy.spec.ranged_full
                else (enemy.spec.aoes[0].dmg * 0.75 if enemy.spec.aoes else (enemy.spec.melee_single.dmg * 0.50 if enemy.spec.melee_single else 0.0))
            )
            # Enemy has NO free save on sight! Must either spend a move action to study OR reroute around the wall!
            if enemy.spec.ranged_full or enemy.spec.aoes:
                # Ranged / caster spends move action to study suspicious sudden wall OR repositions around it
                if rnd >= 2 and enemy.action_budget.can_spend_move():
                    dres = illusion_board.interact_with_illusion(
                        enemy, wall_eff.effect_id, "study", rng, action_cost="move", senses=esenses, round_num=rnd, bmap=bmap
                    )
                    if dres.action_succeeded:
                        metrics["enemy_actions_wasted_disbelief"] += 1
                        metrics["enemy_actions_wasted_total"] += 1
                        if dres.disbelieved:
                            # Shout proof to allies (+4 Will save)!
                            illusion_board.communicate_proof(
                                wall_eff.effect_id, enemy, enemies, rng, round_num=rnd
                            )
                        else:
                            # Still believes wall! Loses ranged volley this turn!
                            metrics["ally_damage_prevented_los_concealment"] += est_blocked_dmg
                            return
                else:
                    # Round 1: believes wall is real stone -> wastes move action rerouting around it!
                    enemy.action_budget.spend_move()
                    _step_toward(enemy, (tgt.x, tgt.y), units, obs_map, enemy.spec.land_sq)
                    metrics["enemy_actions_wasted_rerouting"] += 1
                    metrics["enemy_actions_wasted_total"] += 1
                    metrics["ally_damage_prevented_los_concealment"] += est_blocked_dmg * 0.65
                    # Re-check LOS after moving
                    if not illusion_board.has_los_with_illusions(bmap, enemy, tgt, esenses):
                        return
            else:
                # Melee bruiser paths AROUND the perceived wall using zero-leak `obs_map`!
                if enemy.action_budget.spend_move():
                    _step_toward(enemy, (tgt.x, tgt.y), units, obs_map, enemy.spec.land_sq)
                    metrics["enemy_actions_wasted_rerouting"] += 1
                    metrics["enemy_actions_wasted_total"] += 1
                    if not can_melee_reach(enemy, tgt, obs_map):
                        metrics["ally_damage_prevented_los_concealment"] += est_blocked_dmg
                        # Bruiser double-moves around wall; turn ends without attacking!
                        if enemy.action_budget.spend_standard():
                            _step_toward(enemy, (tgt.x, tgt.y), units, obs_map, enemy.spec.land_sq)
                        return

        # Check if enemy is adjacent to an undisbelieved `Threatening Illusion` figment!
        adj_figment = next(
            (
                eff for eff in illusion_board.active_effects()
                if eff.threatening_illusion
                and eff.caster_team == 0
                and not illusion_board.is_disbelieved_or_bypassed(enemy, eff, esenses, bmap=bmap)
                and eff.min_dist_to_point(enemy.x, enemy.y, enemy.z, enemy.spec.footprint) <= 1
            ),
            None,
        )
        if adj_figment is not None and not esenses.true_seeing:
            # 50% of the time an enemy spends an attack/study action trying to kill/verify the flanking figment
            # (the other 50% they ignore it -> triggering Fighter/Rogue flank + Shadow Gambit heads-I-win loop!)
            if float(rng.random()) < 0.45 and enemy.action_budget.can_spend_standard():
                dres = illusion_board.interact_with_illusion(
                    enemy, adj_figment.effect_id, "attack", rng, action_cost="standard", senses=esenses, round_num=rnd, bmap=bmap
                )
                if dres.action_succeeded:
                    metrics["enemy_actions_wasted_disbelief"] += 1
                    metrics["enemy_actions_wasted_total"] += 1
                    if enemy.spec.melee_single is not None:
                        metrics["ally_damage_prevented_los_concealment"] += enemy.spec.melee_single.dmg * 0.60
                    if dres.disbelieved:
                        illusion_board.communicate_proof(
                            adj_figment.effect_id, enemy, enemies, rng, round_num=rnd
                        )
                    return

        # Ranged / Spellcaster enemy action
        if enemy.spec.aoes and enemy.aoe_uses[0] > 0 and enemy.action_budget.can_spend_standard():
            if illusion_board.has_los_with_illusions(bmap, enemy, tgt, esenses):
                enemy.action_budget.spend_standard()
                enemy.aoe_uses[0] -= 1
                _cast_blaster_fireball(
                    enemy, alive_p, rng, boards, rnd, dc=enemy.spec.aoes[0].dc, avg_dmg=enemy.spec.aoes[0].dmg, max_targets=2
                )
                return

        if (
            enemy.spec.ranged_single is not None
            and unit_dist_2d(enemy, tgt) <= max(1, enemy.spec.ranged_range_sq)
            and illusion_board.has_los_with_illusions(bmap, enemy, tgt, esenses)
            and not can_melee_reach(enemy, tgt, obs_map)
        ):
            if enemy.action_budget.can_spend_full_round() and len(enemy.spec.ranged_full) > 1:
                enemy.action_budget.spend_full_round()
                routine = enemy.spec.ranged_full
            elif enemy.action_budget.spend_standard():
                routine = (enemy.spec.ranged_single,)
            else:
                routine = ()
            for atk in routine:
                if not tgt.alive:
                    break
                before_wiz = wiz.hp
                _resolve_weapon_strike(
                    enemy, atk, tgt, rng, illusion_board, senses_by_uid, boards, rnd, metrics
                )
                if tgt.uid == wiz.uid and wiz.hp < before_wiz:
                    dmg_w = before_wiz - wiz.hp
                    metrics["caster_damage_taken"] += dmg_w
                    illusion_board.check_concentration_on_damage(wiz, dmg_w, rng, caster_level=prof.caster_level, casting_stat_mod=prof.int_mod)
            return

        # Melee movement & strike (walks onto fake bridge if undisbelieved!)
        if not can_melee_reach(enemy, tgt, obs_map):
            if enemy.action_budget.spend_move():
                _step_toward(enemy, (tgt.x, tgt.y), units, obs_map, enemy.spec.land_sq)

        if can_melee_reach(enemy, tgt, obs_map):
            if enemy.action_budget.can_spend_full_round() and len(enemy.spec.melee_full) > 1:
                enemy.action_budget.spend_full_round()
                routine = enemy.spec.melee_full
            elif enemy.action_budget.spend_standard():
                routine = (enemy.spec.melee_single,) if enemy.spec.melee_single is not None else ()
            else:
                routine = ()
            for atk in routine:
                if not tgt.alive or atk is None:
                    break
                before_wiz = wiz.hp
                _resolve_weapon_strike(
                    enemy, atk, tgt, rng, illusion_board, senses_by_uid, boards, rnd, metrics
                )
                if tgt.uid == wiz.uid and wiz.hp < before_wiz:
                    dmg_w = before_wiz - wiz.hp
                    metrics["caster_damage_taken"] += dmg_w
                    illusion_board.check_concentration_on_damage(wiz, dmg_w, rng, caster_level=prof.caster_level, casting_stat_mod=prof.int_mod)

    # ---- SURPRISE ROUND (Round 0) ----
    if scouting_res is not None and scouting_res.surprise_round_granted:
        for e in enemies:
            e.conditions.flat_footed = True
        _wizard_turn(rnd=0, is_surprise=True)
        for ally in (fighter, rogue, cleric):
            _ally_turn(ally, rnd=0, is_surprise=True)

    # ---- ROLL INITIATIVE & RUN MULTI-ROUND COMBAT ----
    init_order = sorted(
        units,
        key=lambda u: (int(rng.integers(1, 21)) + u.spec.init_mod, u.spec.init_mod, -u.uid),
        reverse=True,
    )
    if scouting_res is None or not scouting_res.surprise_round_granted:
        for u in units:
            u.conditions.flat_footed = True

    rounds_played = 0
    for rnd in range(1, max_rounds + 1):
        rounds_played = rnd
        for u in init_order:
            if not any(p.alive for p in party) or not any(e.alive for e in enemies):
                break
            if not u.alive:
                continue
            u.conditions.flat_footed = False
            if u.uid == wiz.uid:
                _wizard_turn(rnd=rnd, is_surprise=False)
            elif u.team == 0:
                _ally_turn(u, rnd=rnd, is_surprise=False)
            else:
                _enemy_turn(u, rnd=rnd)
        if not any(p.alive for p in party) or not any(e.alive for e in enemies):
            break

    party_alive = sum(1 for p in party if p.alive)
    enemies_alive = sum(1 for e in enemies if e.alive)
    party_max_hp = sum(p.spec.hp for p in party)
    party_rem_hp = sum(max(0, p.hp) for p in party)
    enemy_max_hp = sum(e.spec.hp for e in enemies)
    enemy_rem_hp = sum(max(0, e.hp) for e in enemies)

    if party_alive > 0 and enemies_alive == 0:
        winner = 0
    elif enemies_alive > 0 and party_alive == 0:
        winner = 1
    else:
        winner = 0 if (party_rem_hp / max(1, party_max_hp)) >= (enemy_rem_hp / max(1, enemy_max_hp)) else 1

    sh_mults = metrics.pop("_shadow_reality_mults")
    metrics["shadow_magic_avg_reality_mult"] = round(float(np.mean(sh_mults)), 4) if sh_mults else 0.0
    metrics["conceal_spell_success_rate"] = (
        round(metrics["conceal_spell_successes"] / metrics["conceal_spell_attempts"], 4)
        if metrics["conceal_spell_attempts"] > 0
        else 0.0
    )
    metrics["conceal_spell_per_observer_rate"] = (
        round(metrics["conceal_spell_observer_fooled"] / metrics["conceal_spell_observer_checks"], 4)
        if metrics["conceal_spell_observer_checks"] > 0
        else 0.0
    )
    metrics["ally_damage_prevented_los_concealment"] = round(metrics["ally_damage_prevented_los_concealment"], 2)
    metrics["winner"] = winner
    metrics["party_won"] = winner == 0
    metrics["rounds_played"] = rounds_played
    metrics["party_alive"] = party_alive
    metrics["enemies_alive"] = enemies_alive
    metrics["caster_survived"] = wiz.alive
    metrics["caster_hp_remaining"] = max(0, wiz.hp)
    metrics["party_hp_remaining_pct"] = round(100.0 * party_rem_hp / max(1, party_max_hp), 2)
    metrics["enemy_belief_inferred_caster"] = bool(boards[1].beliefs[wiz.uid].inferred_caster)
    return metrics


def run_illusion_benchmark(
    n_trials: int = 40,
    base_seed: int = 2026,
    *,
    write_output: bool = True,
    out_path: Path = DEFAULT_BENCHMARK_OUT_PATH,
    build_path: Path = DEFAULT_GNOME_BUILD_PATH,
) -> Dict[str, Any]:
    """Run full seeded multi-mode illusion combat benchmark and write empirical JSON report."""
    profile = load_gnome_illusionist_profile(build_path)
    mode_summaries: Dict[str, Dict[str, Any]] = {}

    for m_idx, mode in enumerate(SUPPORTED_MODES):
        trials: List[Dict[str, Any]] = []
        for t in range(n_trials):
            seed = base_seed + m_idx * 1000 + t
            trials.append(run_illusion_encounter(mode, seed=seed, build_path=build_path))

        n = float(len(trials))
        total_conc_att = sum(r["conceal_spell_attempts"] for r in trials)
        total_conc_ok = sum(r["conceal_spell_successes"] for r in trials)
        total_obs_chk = sum(r["conceal_spell_observer_checks"] for r in trials)
        total_obs_fooled = sum(r["conceal_spell_observer_fooled"] for r in trials)
        sh_trials = [r["shadow_magic_avg_reality_mult"] for r in trials if r["shadow_magic_casts"] > 0]

        mode_summaries[mode] = {
            "mode": mode,
            "suite": trials[0]["suite"],
            "n_trials": len(trials),
            "win_rate": round(sum(1 for r in trials if r["party_won"]) / n, 4),
            "caster_survival_rate": round(sum(1 for r in trials if r["caster_survived"]) / n, 4),
            "avg_rounds": round(sum(r["rounds_played"] for r in trials) / n, 2),
            "avg_party_hp_remaining_pct": round(sum(r["party_hp_remaining_pct"] for r in trials) / n, 2),
            "avg_caster_damage_taken": round(sum(r["caster_damage_taken"] for r in trials) / n, 2),
            "surprise_round_rate": round(sum(1 for r in trials if r["surprise_round_granted"]) / n, 4),
            "avg_enemy_actions_wasted_disbelief": round(sum(r["enemy_actions_wasted_disbelief"] for r in trials) / n, 2),
            "avg_enemy_actions_wasted_rerouting": round(sum(r["enemy_actions_wasted_rerouting"] for r in trials) / n, 2),
            "avg_enemy_actions_wasted_total": round(sum(r["enemy_actions_wasted_total"] for r in trials) / n, 2),
            "avg_ally_damage_prevented_los_concealment": round(
                sum(r["ally_damage_prevented_los_concealment"] for r in trials) / n, 2
            ),
            "avg_flank_bonus_attacks_granted": round(sum(r["flank_bonus_attacks_granted"] for r in trials) / n, 2),
            "avg_shadow_gambit_snaps": round(sum(r["shadow_gambit_snaps"] for r in trials) / n, 2),
            "avg_shadow_gambit_damage": round(sum(r["shadow_gambit_damage"] for r in trials) / n, 2),
            "avg_fleeting_swift_dismissals": round(sum(r["fleeting_swift_dismissals"] for r in trials) / n, 2),
            "avg_effortless_trickery_swift_maintains": round(
                sum(r["effortless_trickery_swift_maintains"] for r in trials) / n, 2
            ),
            "avg_extended_illusions_autopilot_rounds": round(
                sum(r["extended_illusions_autopilot_rounds"] for r in trials) / n, 2
            ),
            "conceal_spell_attempts_total": total_conc_att,
            "conceal_spell_success_rate": round(total_conc_ok / total_conc_att, 4) if total_conc_att > 0 else 0.0,
            "conceal_spell_per_observer_rate": round(total_obs_fooled / total_obs_chk, 4) if total_obs_chk > 0 else 0.0,
            "avg_aoos_or_counterspells_prevented": round(
                sum(r["aoos_or_counterspells_prevented"] for r in trials) / n, 2
            ),
            "avg_belief_tells_suppressed": round(sum(r["belief_tells_suppressed"] for r in trials) / n, 2),
            "avg_shadow_magic_casts": round(sum(r["shadow_magic_casts"] for r in trials) / n, 2),
            "avg_shadow_magic_damage": round(sum(r["shadow_magic_damage"] for r in trials) / n, 2),
            "avg_shadow_magic_reality_mult": round(float(np.mean(sh_trials)), 4) if sh_trials else 0.0,
            "avg_true_seeing_pierced": round(sum(r["true_seeing_pierced_count"] for r in trials) / n, 2),
            "avg_true_seeing_foiled_by_mind_blank": round(
                sum(r["true_seeing_foiled_by_mind_blank"] for r in trials) / n, 2
            ),
            "avg_scent_bypassed_silent_image": round(sum(r["scent_bypassed_silent_image"] for r in trials) / n, 2),
            "avg_major_image_foiled_scent": round(sum(r["major_image_foiled_scent"] for r in trials) / n, 2),
            "original_book_verified": False,
        }

    # Analytical Shadow Magic reference check via engine/shadow_magic.py against Will +15 foes
    sh_base_ana = evaluate_shadow_cast(
        "shadow_evocation",
        target_will_mod=15,
        base_value=42.0,
        caster_stat_mod=profile.int_mod,
        spell_focus_bonus=profile.spell_focus_illusion,
        extra_dc_bonus=profile.gnome_magic_illusion_dc,
        solid_shadows=False,
    )
    sh_solid_ana = evaluate_shadow_cast(
        "shadow_evocation",
        target_will_mod=15,
        base_value=42.0,
        caster_stat_mod=profile.int_mod,
        spell_focus_bonus=profile.spell_focus_illusion,
        extra_dc_bonus=profile.gnome_magic_illusion_dc,
        solid_shadows=True,
    )

    naive = mode_summaries["naive_blaster_baseline"]
    wall_m = mode_summaries["figment_wall_effortless_fleeting"]
    threat_m = mode_summaries["threatening_gambit_conceal"]
    full_m = mode_summaries["full_gnome_illusionist_tactician"]
    hw_base = mode_summaries["high_will_base_shadow"]
    hw_solid = mode_summaries["high_will_solid_shadows"]
    ts_no_mb = mode_summaries["true_seeing_boss_no_mind_blank"]
    ts_mb = mode_summaries["true_seeing_boss_mind_blank_shadow_pivot"]

    report: Dict[str, Any] = {
        "benchmark_name": "PF1e Creative Magic, Figments, Concentration & Information Asymmetry Combat Benchmark",
        "original_book_verified": False,
        "build_source": str(build_path.relative_to(REPO_ROOT)) if build_path.is_relative_to(REPO_ROOT) else str(build_path),
        "caster_profile": {
            "name": profile.name,
            "wizard_level": profile.wizard_level,
            "int_mod": profile.int_mod,
            "silent_image_dc": profile.illusion_dc(1),
            "major_image_dc": profile.illusion_dc(3),
            "threatening_silent_image_slot_level": profile.effective_slot_level("Silent Image", threatening=True),
            "extended_illusions_autopilot_rounds": profile.extended_illusions_rounds,
            "bluff_mod": profile.bluff_mod,
            "sleight_of_hand_mod": profile.sleight_of_hand_mod,
            "stealth_mod": profile.stealth_mod,
            "original_book_verified": False,
        },
        "simulation_config": {
            "n_trials_per_mode": n_trials,
            "base_seed": base_seed,
            "total_encounters_simulated": n_trials * len(SUPPORTED_MODES),
            "modes": list(SUPPORTED_MODES),
        },
        "modes": mode_summaries,
        "comparative_deltas": {
            "tactical_ambush_suite": {
                "full_tactician_vs_naive_win_rate_delta": round(full_m["win_rate"] - naive["win_rate"], 4),
                "full_tactician_vs_naive_hp_rem_pct_delta": round(
                    full_m["avg_party_hp_remaining_pct"] - naive["avg_party_hp_remaining_pct"], 2
                ),
                "wall_fleeting_vs_naive_win_rate_delta": round(wall_m["win_rate"] - naive["win_rate"], 4),
                "threatening_conceal_vs_naive_win_rate_delta": round(threat_m["win_rate"] - naive["win_rate"], 4),
                "full_tactician_enemy_actions_wasted": full_m["avg_enemy_actions_wasted_total"],
                "full_tactician_ally_damage_prevented": full_m["avg_ally_damage_prevented_los_concealment"],
                "threatening_conceal_flank_attacks": threat_m["avg_flank_bonus_attacks_granted"],
                "threatening_conceal_stealth_success_rate": threat_m["conceal_spell_success_rate"],
            },
            "high_will_solid_shadows_suite": {
                "solid_vs_base_shadow_win_rate_delta": round(hw_solid["win_rate"] - hw_base["win_rate"], 4),
                "solid_vs_base_shadow_damage_delta": round(
                    hw_solid["avg_shadow_magic_damage"] - hw_base["avg_shadow_magic_damage"], 2
                ),
                "solid_vs_base_empirical_reality_mult_delta": round(
                    hw_solid["avg_shadow_magic_reality_mult"] - hw_base["avg_shadow_magic_reality_mult"], 4
                ),
                "analytical_shadow_evocation_will15_base_ev": round(sh_base_ana["expected_value"], 2),
                "analytical_shadow_evocation_will15_solid_ev": round(sh_solid_ana["expected_value"], 2),
                "major_image_foiled_scent_avg": hw_solid["avg_major_image_foiled_scent"],
                "silent_image_bypassed_by_scent_avg": hw_base["avg_scent_bypassed_silent_image"],
            },
            "true_seeing_vs_mind_blank_delta": {
                "win_rate_without_mind_blank": ts_no_mb["win_rate"],
                "win_rate_with_mind_blank_and_shadow_pivot": ts_mb["win_rate"],
                "win_rate_delta": round(ts_mb["win_rate"] - ts_no_mb["win_rate"], 4),
                "caster_survival_without_mind_blank": ts_no_mb["caster_survival_rate"],
                "caster_survival_with_mind_blank": ts_mb["caster_survival_rate"],
                "caster_survival_delta": round(ts_mb["caster_survival_rate"] - ts_no_mb["caster_survival_rate"], 4),
                "caster_damage_taken_without_mind_blank": ts_no_mb["avg_caster_damage_taken"],
                "caster_damage_taken_with_mind_blank": ts_mb["avg_caster_damage_taken"],
                "caster_damage_reduction": round(
                    ts_no_mb["avg_caster_damage_taken"] - ts_mb["avg_caster_damage_taken"], 2
                ),
                "ally_damage_prevented_delta": round(
                    ts_mb["avg_ally_damage_prevented_los_concealment"]
                    - ts_no_mb["avg_ally_damage_prevented_los_concealment"],
                    2,
                ),
                "avg_true_seeing_pierced_without_mind_blank": ts_no_mb["avg_true_seeing_pierced"],
                "avg_true_seeing_foiled_by_mind_blank": ts_mb["avg_true_seeing_foiled_by_mind_blank"],
                "avg_shadow_pivot_damage_with_mind_blank": ts_mb["avg_shadow_magic_damage"],
            },
        },
    }

    if write_output:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    return report


if __name__ == "__main__":
    summary = run_illusion_benchmark(n_trials=40, base_seed=2026, write_output=True)
    print("=== PF1e Creative Illusion & Belief Runtime Benchmark ===")
    for m_name, m in summary["modes"].items():
        print(
            f"  {m_name:42s} | WR={m['win_rate']*100:5.1f}% | HP={m['avg_party_hp_remaining_pct']:5.1f}% | "
            f"Wasted={m['avg_enemy_actions_wasted_total']:4.2f} | PrevDmg={m['avg_ally_damage_prevented_los_concealment']:5.1f} | "
            f"Flank={m['avg_flank_bonus_attacks_granted']:4.2f} | Conceal={m['conceal_spell_success_rate']*100:5.1f}%"
        )
    ts_d = summary["comparative_deltas"]["true_seeing_vs_mind_blank_delta"]
    print(
        f"  True Seeing vs Mind Blank Delta: WR {ts_d['win_rate_without_mind_blank']*100:.1f}% -> "
        f"{ts_d['win_rate_with_mind_blank_and_shadow_pivot']*100:.1f}% ({ts_d['win_rate_delta']*100:+.1f}%), "
        f"Caster Survival {ts_d['caster_survival_without_mind_blank']*100:.1f}% -> "
        f"{ts_d['caster_survival_with_mind_blank']*100:.1f}%"
    )
    print(f"Wrote benchmark report to {DEFAULT_BENCHMARK_OUT_PATH}")
