#!/usr/bin/env python3
"""
Shared immutable and live state contracts for PF1e Tactical Engine v2.
All subsystems (spatial, belief, pf1_ingest, tactical_ai, sim) import exclusively from here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from engine.conditions import ConditionTracker

# ============================================================================
# 1. Size, Footprints, Knowledge Skills, and Damage Metadata
# ============================================================================

SIZE_FOOTPRINT: Dict[str, int] = {
    "Fine": 1,
    "Diminutive": 1,
    "Tiny": 1,
    "Small": 1,
    "Medium": 1,
    "Large": 2,
    "Huge": 3,
    "Gargantuan": 4,
    "Colossal": 4,
}

TYPE_KNOWLEDGE_SKILL: Dict[str, str] = {
    "aberration": "dungeoneering",
    "animal": "nature",
    "construct": "arcana",
    "dragon": "arcana",
    "fey": "nature",
    "humanoid": "local",
    "magical beast": "arcana",
    "monstrous humanoid": "nature",
    "ooze": "dungeoneering",
    "outsider": "planes",
    "plant": "nature",
    "undead": "religion",
    "vermin": "nature",
}

MONSTER_RARITY_BASE_DC: Dict[str, int] = {
    "common": 5,
    "standard": 10,
    "rare": 15,
}

ENERGY_TYPES = ("fire", "cold", "acid", "electricity", "sonic", "force", "negative", "positive")
PHYSICAL_TYPES = ("bludgeoning", "piercing", "slashing")

_SIZE_AC_MOD: Dict[str, int] = {
    "Fine": 8,
    "Diminutive": 4,
    "Tiny": 2,
    "Small": 1,
    "Medium": 0,
    "Large": -1,
    "Huge": -2,
    "Gargantuan": -4,
    "Colossal": -8,
}

_INTRINSIC_CTYPE_IMMUNITIES: Dict[str, FrozenSet[str]] = {
    "undead": frozenset({
        "mind_affecting", "bleed", "death", "disease", "paralysis", "paralyzed",
        "poison", "sleep", "stun", "stunned", "nonlethal", "energy_drain",
        "negative_level", "fatigue", "fatigued", "exhausted", "ability_damage",
        "ability_drain",
    }),
    "construct": frozenset({
        "mind_affecting", "bleed", "death", "disease", "paralysis", "paralyzed",
        "poison", "sleep", "stun", "stunned", "nonlethal", "energy_drain",
        "negative_level", "fatigue", "fatigued", "exhausted", "ability_damage",
        "ability_drain",
    }),
    "ooze": frozenset({
        "mind_affecting", "paralysis", "paralyzed", "sleep", "stun", "stunned",
        "polymorph", "prone", "flanking", "gaze",
    }),
    "plant": frozenset({
        "mind_affecting", "paralysis", "paralyzed", "poison", "polymorph",
        "sleep", "stun", "stunned",
    }),
    "vermin": frozenset({"mind_affecting"}),
}


def _canonical_buff_source(name: str) -> str:
    """Normalize a buff display name to its canonical spell/item source for same-source deduplication."""
    s = name.strip().lower()
    for ch in ("(", "["):
        if ch in s:
            s = s.split(ch, 1)[0].strip()
    if "+" in s:
        s = s.split("+", 1)[0].strip()
    return s


def infer_buff_bonus_type(name: str, bonus_type: str = "") -> str:
    """Infer PF1e CRB bonus type from a buff name when `bonus_type` is not explicitly specified."""
    bt = (bonus_type or "").strip().lower()
    if bt:
        return bt
    bn = name.strip().lower()
    if any(k in bn for k in ("mage armor", "bracers of armor", "inertial armor")):
        return "armor"
    if any(k in bn for k in ("shield of faith", "ring of protection", "protection from ", "magic circle")):
        return "deflection"
    if bn == "shield" or bn.startswith("shield ") or bn.startswith("shield(") or "shield spell" in bn:
        return "shield"
    if any(k in bn for k in ("barkskin", "amulet of natural", "ironskin")):
        return "natural_armor"
    if any(k in bn for k in ("heroism", "good hope", "bless", "inspire courage", "rage", "aid")):
        return "morale"
    if any(k in bn for k in ("haste", "blessing of fervor")):
        return "dodge"
    if any(k in bn for k in ("divine favor", "divine power", "prayer")):
        return "luck"
    if any(k in bn for k in ("bull's strength", "cat's grace", "bear's endurance", "owl's wisdom", "fox's cunning", "eagle's splendor")):
        return "enhancement"
    if "foresight" in bn:
        return "insight"
    if "sacred" in bn:
        return "sacred"
    if "profane" in bn:
        return "profane"
    return ""


def infer_buff_duration_minutes(name: str, caster_level: int = 6, duration_rounds: int = 6) -> float:
    """Infer PF1e CRB duration in minutes (0.1 min = 1 round) for cross-room buff persistence."""
    cl = max(1, int(caster_level))
    bn = (name or "").strip().lower()
    # Hour/level (60 min/CL)
    if any(
        k in bn
        for k in (
            "mage armor",
            "overland flight",
            "longstrider",
            "wild shape",
            "greater magic fang",
            "greater magic weapon",
            "endure elements",
            "false life",
            "life bubble",
            "mind blank",
            "phantom steed",
        )
    ):
        return float(60 * cl)
    # 10 min/level (10 min/CL)
    if any(
        k in bn
        for k in (
            "barkskin",
            "heroism",
            "mutagen",
            "stoneskin",
            "see invisibility",
            "air walk",
            "resinous skin",
            "ironskin",
            "protection from energy",
            "resist energy",
            "freedom of movement",
            "greater false life",
            "alchemical allocation",
        )
    ):
        return float(10 * cl)
    # 1 min/level (1 min/CL)
    if any(
        k in bn
        for k in (
            "shield of faith",
            "shield",
            "blur",
            "mirror image",
            "bless",
            "invisibility",
            "fly",
            "enlarge person",
            "lead blades",
            "gravity bow",
            "strong jaw",
            "protection from ",
            "magic circle",
            "bull's strength",
            "cat's grace",
            "bear's endurance",
            "owl's wisdom",
            "fox's cunning",
            "eagle's splendor",
            "good hope",
            "aid",
            "death ward",
            "beast shape",
            "form of the dragon",
        )
    ):
        if "greater invisibility" in bn:
            return round(0.1 * cl, 2)
        return float(cl)
    # Round/level (0.1 min/round)
    if any(
        k in bn
        for k in (
            "haste",
            "displacement",
            "greater invisibility",
            "divine favor",
            "divine power",
            "prayer",
            "blink",
            "rage",
            "smite",
            "bane",
            "true strike",
        )
    ):
        return round(0.1 * max(1, duration_rounds, cl), 2)
    return round(0.1 * max(1, duration_rounds), 2)


def is_personal_range_buff(bspec: "BuffSpec") -> bool:
    """Return True if a buff is Personal-range (CRB pp. 272, 314, 342) and cannot target unrelated allies."""
    if bspec.target_scope == "self" or bspec.mirror_images > 0:
        return True
    bn = bspec.name.strip().lower()
    if "shield of faith" in bn or "shield other" in bn or "magic circle" in bn:
        return False
    if bn == "shield" or bn.startswith("shield ") or bn.startswith("shield(") or "shield spell" in bn:
        return True
    return any(
        k in bn
        for k in (
            "mirror image",
            "divine power",
            "divine favor",
            "true strike",
            "see invisibility",
            "expeditious retreat",
            "longstrider",
            "false life",
            "lead blades",
            "gravity bow",
            "blink",
            "spell turning",
            "iron body",
            "fiery body",
            "frightful aspect",
            "angelic aspect",
        )
    )


@dataclass(frozen=True)
class AttackSpec:
    name: str
    atk: int
    dmg: float
    dmg_type: str = "slashing"          # physical or energy type
    materials: FrozenSet[str] = frozenset()  # e.g. {"magic", "cold_iron", "silver", "adamantine", "good"}
    is_touch: bool = False
    is_spell: bool = False              # subject to SR / Spell Immunity
    has_grab: bool = False
    has_trip: bool = False              # free trip CMB check on hit (Wolf, Dire Wolf)
    crit_mult: float = 2.0
    # Tier 1.3 structured routine & multiplier algebra fields (backward-compatible defaults)
    attack_kind: str = "manufactured"   # "manufactured" | "natural" | "spell"
    limb_id: str = ""                   # e.g. "right_hand", "left_hand", "mouth", "wings"
    is_primary: bool = True             # natural attack primary vs secondary
    bonus_dice_dmg: float = 0.0         # elemental/bonus dice (e.g., Flaming +3.5) — NEVER multiplied on crit!
    precision_dmg: float = 0.0          # precision dice — NEVER multiplied on crit, IS reduced by DR!
    str_mod: int = 0                    # optional Str mod for 0.5x secondary / 1.5x sole-primary natural adjustment
    crit_range_min: int = 20            # natural roll threshold for crit threat (e.g., 18 for 18-20)
    energy_drain_levels: int = 0        # Bestiary UMR Energy Drain negative levels on hit (blocked by Death Ward)
    is_manyshot: bool = False           # CRB p. 130: paired first-attack arrow (crit & precision once only)
    weapon_enhancement_bonus: int = 0   # Optional explicit weapon-specific enhancement/focus bonus for maneuver separation
    maneuver_traits: Tuple[str, ...] = ()  # Optional weapon maneuver traits (e.g., ("trip",), ("disarm",), ("bull_rush",))
    weapon_dice_avg: float = 0.0        # Optional explicit weapon-dice-only average for Vital Strike (CRB p. 136)


@dataclass(frozen=True)
class AoESpec:
    name: str
    shape: str                          # "burst", "line", "cone"
    radius_sq: int                      # burst radius in squares (e.g. 2 or 3), or line/cone length in squares
    range_sq: int                       # cast range (0 for self-origin breath line/cone)
    dmg: float
    dmg_type: str                       # "fire", "acid", "cold", "electricity", "sonic", "force", "positive"
    dc: int
    save_type: str = "ref"              # "ref", "fort", "will"
    half_on_save: bool = True
    is_spell: bool = True
    subject_to_sr: bool = True
    uses: int = 2                       # -1 for recharge-based breath weapon
    cooldown: int = 0                   # e.g. 3 for breath weapon recharge
    spell_level: int = 3
    ability_kind: str = ""              # optional explicit "spell"|"sp"|"su"|"ex"|"na"
    affects_objects: bool = False       # Bestiary pp. 307, 309: construct/undead Fort immunity unless True


@dataclass(frozen=True)
class ControlSpec:
    name: str
    range_sq: int
    dc: int
    save_type: str                      # "will", "fort", "ref"
    effect: str = "staggered"           # "staggered", "paralyzed", "frightened", "blinded", "entangled"
    duration: int = 2
    is_spell: bool = True
    subject_to_sr: bool = True
    is_mind_affecting: bool = False
    uses: int = 2
    spell_level: int = 2
    ability_kind: str = ""              # optional explicit "spell"|"sp"|"su"|"ex"|"na"
    affects_objects: bool = False       # Bestiary pp. 307, 309: construct/undead Fort immunity unless True
    is_mental_control: Optional[bool] = None  # CRB p. 327: PfE suppresses ongoing mental control, not all mind-affecting


@dataclass(frozen=True)
class HealSpec:
    name: str
    range_sq: int                       # 1 for touch Cure, 6 for Channel Energy burst
    heal_avg: float
    is_aoe_allies: bool = False
    radius_sq: int = 0
    uses: int = 3


@dataclass(frozen=True)
class BuffSpec:
    name: str
    target_scope: str                   # "self" or "allies"
    ac_bonus: int = 0                   # e.g. Shield (+4), Barkskin (+3), Haste (+1)
    touch_ac_bonus: int = 0             # e.g. Haste (+1 dodge)
    atk_bonus: int = 0                  # e.g. Bless (+1), Haste (+1)
    extra_attack: bool = False          # e.g. Haste
    concealment: float = 0.0            # e.g. Blur (0.20), Displacement (0.50)
    mirror_images: int = 0              # exact PF1e Mirror Image count (1d4 + CL/3, max 8)
    duration: int = 6
    uses: int = 1
    spell_level: int = 2
    bonus_type: str = ""                # e.g. "armor", "shield", "deflection", "natural_armor", "morale", "dodge"
    duration_minutes: float = 0.0       # Cross-room duration clock (0.0 -> inferred from spell name / rounds)


@dataclass(frozen=True)
class SummonSpec:
    """Live Summon Monster / Summon Nature's Ally action spec."""
    name: str                           # e.g. "Summon Monster III"
    spell_level: int = 3
    creature_name: str = "Dire Wolf"    # Bestiary creature name to instantiate
    template_name: str = "Celestial"    # Optional template ("Celestial", "Fiendish", "")
    count: int = 1                      # 1 for top-tier, 2-3 for lower-tier or Superior Summoning
    range_sq: int = 7
    duration: int = 6
    uses: int = 1
    augment_summoning: bool = False     # +4 Str / +4 Con via BonusLedger!
    superior_summoning: bool = False    # +1 creature when count >= 2
    actual_hd: int = 0                  # Actual Bestiary HD for Augment Summoning (+2 HP/HD)
    is_summoner_sla: bool = False       # Standard-action SLA override (APG p. 57)
    alignment_subtype_match: bool = False  # Enables Sacred Summons standard-action override (UM p. 155)


@dataclass(frozen=True)
class PolymorphSpec:
    """Live mid-combat Polymorph transformation (Beast Shape, Form of the Dragon, Enlarge Person)."""
    name: str                           # e.g. "Beast Shape II (Dire Tiger)" or "Form of the Dragon I"
    form_name: str                      # Display form label
    spell_level: int = 4
    target_size: str = "Large"          # Changes footprint & reach dynamically!
    str_bonus: int = 4                  # Size bonus to Strength (via BonusLedger)
    dex_bonus: int = -2                 # Size modifier to Dexterity
    con_bonus: int = 0                  # Size bonus to Constitution
    nac_bonus: int = 4                  # Natural armor bonus
    fly_sq: int = 0                     # Granted fly speed (e.g. 12 for Dragon)
    reach_sq: int = 2                   # Granted melee reach in squares
    grant_pounce: bool = False
    grant_grab: bool = False
    natural_attacks: Tuple[AttackSpec, ...] = ()
    breath_weapon: Optional[AoESpec] = None
    duration: int = 6
    uses: int = 1
    is_size_only: bool = False          # Paizo FAQ #v5748eaic9t5u: non-polymorph size spell suppressed while polymorphed


@dataclass(frozen=True)
class TerrainSpec:
    name: str
    shape: str                          # "burst" or "wall"
    radius_sq: int
    range_sq: int
    difficult: bool = True              # 2x movement cost (Web, Grease)
    concealment: float = 0.0            # 0.20 or 0.50 (Obscuring Mist)
    blocks_move: bool = False           # Wall of Stone / Ice
    blocks_los: bool = False
    dc: int = 15
    save_type: str = "ref"
    duration: int = 4
    uses: int = 1
    spell_level: int = 2


@dataclass(frozen=True)
class VisibleAppearance:
    """Strictly public, zero-leak observables visible on Round 1 without Knowledge checks."""
    size: str
    footprint: int
    ctype_silhouette: str               # "humanoid", "dragon", "ooze", "beast", "aberration", "undead", "construct", "outsider", "fey"
    armor_class_visual: str             # "heavy_armor", "light_armor", "robes", "natural_scales", "amorphous", "incorporeal", "none"
    weapon_visual: str                  # "two_handed_melee", "shield_melee", "dual_light", "bow_ranged", "staff_focus", "natural_claws", "tentacles", "none"
    has_visible_wings: bool = False


@dataclass(frozen=True)
class CreatureV2:
    name: str
    cr: float
    ctype: str
    size: str
    footprint: int
    hp: int
    ac: int
    touch_ac: int
    fort: int
    ref: int
    will: int
    cmd: int
    init_mod: int
    land_sq: int
    fly_sq: int
    reach_sq: int
    flat_footed_ac: Optional[int] = None

    @property
    def effective_flat_ac(self) -> int:
        if self.flat_footed_ac is not None:
            return self.flat_footed_ac
        size_mod = _SIZE_AC_MOD.get(self.size, 0)
        non_size_touch = self.touch_ac - 10 - size_mod
        if non_size_touch <= 0:
            return self.ac
        init_pos = max(0, self.init_mod)
        excess = non_size_touch - init_pos
        dex_and_dodge = non_size_touch if excess <= 2 else init_pos
        return max(1, self.ac - dex_and_dodge)
    # Exact parsed actions
    melee_full: Tuple[AttackSpec, ...] = ()
    melee_single: Optional[AttackSpec] = None
    ranged_full: Tuple[AttackSpec, ...] = ()
    ranged_single: Optional[AttackSpec] = None
    ranged_range_sq: int = 0
    aoes: Tuple[AoESpec, ...] = ()
    controls: Tuple[ControlSpec, ...] = ()
    heals: Tuple[HealSpec, ...] = ()
    buffs: Tuple[BuffSpec, ...] = ()
    terrains: Tuple[TerrainSpec, ...] = ()
    summons: Tuple[SummonSpec, ...] = ()
    polymorphs: Tuple[PolymorphSpec, ...] = ()
    # Exact defenses & resistances
    dr_amount: int = 0
    dr_bypass: FrozenSet[str] = frozenset()       # empty = DR/—, e.g. {"cold_iron", "evil"}
    dr_bypass_all: bool = False                   # True for compound 'and' DR (e.g. cold iron AND good)
    energy_resist: Tuple[Tuple[str, int], ...] = ()
    energy_immune: FrozenSet[str] = frozenset()
    sr: int = 0
    sr_pen: int = 0                               # Spell Penetration / Greater Spell Penetration bonus
    spell_immune: bool = False
    precision_immune: bool = False
    mind_immune: bool = False
    is_incorporeal: bool = False
    fast_heal: int = 0
    regen_amount: int = 0
    regen_suppress: FrozenSet[str] = frozenset()  # e.g. {"fire", "acid"} for Troll
    # Traits & cognition
    has_pounce: bool = False
    has_grab: bool = False
    has_trip: bool = False
    has_sneak: bool = False
    sneak_dice: int = 0                 # e.g. 3 for Lv 6 Rogue (3d6)
    aoos_per_round: int = 1             # >1 for Combat Reflexes
    acrobatics_mod: int = 0             # Tumble through threatened squares (vs enemy CMD)
    stealth_mod: int = 0
    perception_mod: int = 4
    int_val: Optional[int] = 10
    wis_val: Optional[int] = 10
    int_tier: int = 3
    is_mindless: bool = False
    knowledge_skill: str = "arcana"
    knowledge_bonuses: Tuple[Tuple[str, int], ...] = ()  # PC/monster's own knowledge bonuses
    morale_retreat_hp: float = 0.0      # 0.0 = fights to death; 0.25 = flees below 25% HP when outmatched
    dom_arch: int = 1
    arch_w: Tuple[float, ...] = (0.0, 1.0, 0.0, 0.0, 0.0, 0.0)
    appearance: VisibleAppearance = field(default_factory=lambda: VisibleAppearance("Medium", 1, "humanoid", "none", "natural_claws", False))
    feats: Tuple[str, ...] = ()
    tags: FrozenSet[str] = frozenset()
    # Tier 1.1-1.3 combat/multi-body/ward capabilities (backward-compatible defaults)
    is_swarm: bool = False
    is_evil: bool = False
    is_eidolon: bool = False
    has_multiattack: bool = False
    has_vital_strike: bool = False
    has_sacred_summons: bool = False
    has_acadamae_graduate: bool = False
    is_spontaneous_caster: bool = False
    occupied_limbs: FrozenSet[str] = frozenset()  # Limbs holding manufactured weapons or shields
    hit_dice: int = 0                   # Actual HD (for negative-level death & Augment Summoning)
    # Tier 2.1-2.2 DependentLink declarative binding & UMR fields (backward-compatible defaults)
    dependent_kind: str = ""            # "eidolon" | "animal_companion" | "familiar" | "mount" | "cohort" | "undead"
    owner_slot_idx: int = -1            # Index into same-team spec list for automatic DependentLink wiring
    life_link_active: bool = False
    share_spells: bool = False
    shared_teamwork_feats: FrozenSet[str] = frozenset()
    synthesist_temp_hp: int = 0
    constrict_dmg: float = 0.0          # Bestiary UMR Constrict automatic damage on successful Grab/Grapple
    initial_wards: FrozenSet[str] = frozenset()  # Pre-buffed wards e.g. {"protection_from_evil", "freedom_of_movement"}
    # Shared Interface Contract with Patcher 4 (optional backward-compatible defaults)
    dr_entries: Tuple[Tuple[int, FrozenSet[str], bool], ...] = ()  # (amount, bypass_tags, bypass_all)
    energy_vulnerable: FrozenSet[str] = frozenset()
    min_reach_sq: Optional[int] = None
    condition_immunities: FrozenSet[str] = frozenset()
    # Optional EitR 2021 & ability score metadata (strictly opt-in; backward-compatible defaults)
    str_val: Optional[int] = None
    dex_val: Optional[int] = None
    con_val: Optional[int] = None
    bab: Optional[int] = None
    use_elephant_in_the_room: bool = False
    has_savage_charge: bool = False
    uses_risky_strike: bool = False
    uses_defensive_stance: bool = False
    knowledge_rarity: str = "standard"  # "common" (5+CR), "standard" (10+CR), "rare" (15+CR)


# ============================================================================
# 1b. Tier 1.1 Action Economy & Tier 1.3 Size-Stacking State Machines
# ============================================================================

@dataclass
class PendingCastSpec:
    """Tracks a 1-round spell (e.g., Summon Monster) exposed to interruption until caster's next turn."""
    kind: str                           # "summon"
    ability_idx: int
    spell_level: int
    anchor: Tuple[int, int]
    damage_taken: int = 0
    casting_time: str = "1_round"


@dataclass
class TurnActionBudget:
    """Exact PF1e per-turn action economy mirror of Lean `CombatRules.lean` (CRB pp. 181-188)."""
    standard_left: int = 1
    move_left: int = 1
    swift_left: int = 1
    immediate_debt_next_turn: bool = False
    free_hand_available: bool = True
    _conditions: Optional[ConditionTracker] = field(default=None, repr=False, compare=False)

    def start_turn(self, surprise: bool = False, *, surprise_round: bool = False) -> None:
        if surprise or surprise_round:
            # CRB p. 178: Surprise round allows only a single standard OR move action (no full-round)
            self.standard_left = 1
            self.move_left = 0
        else:
            self.standard_left = 1
            self.move_left = 1
        self.swift_left = 0 if self.immediate_debt_next_turn else 1
        self.immediate_debt_next_turn = False

    def can_spend_standard(self) -> bool:
        return self.standard_left >= 1

    def can_spend_move(self) -> bool:
        return self.move_left >= 1 or self.standard_left >= 1

    def can_spend_full_round(self) -> bool:
        return self.standard_left >= 1 and self.move_left >= 1

    def can_spend_swift(self) -> bool:
        if self.swift_left < 1:
            return False
        if self._conditions is not None:
            act = self._conditions.active_set()
            if not self._conditions.can_act() or ("nauseated" in act):
                return False
        return True

    def spend_standard(self) -> bool:
        if self.standard_left < 1:
            return False
        self.standard_left -= 1
        return True

    def spend_move(self) -> bool:
        if self.move_left >= 1:
            self.move_left -= 1
            return True
        if self.standard_left >= 1:
            self.standard_left -= 1
            return True
        return False

    def spend_full_round(self) -> bool:
        if not self.can_spend_full_round():
            return False
        self.standard_left -= 1
        self.move_left -= 1
        return True

    def spend_swift(self) -> bool:
        if not self.can_spend_swift():
            return False
        self.swift_left -= 1
        return True

    def spend_off_turn_immediate(self) -> bool:
        """CRB p. 188 / p. 567: Off-turn immediate action consumes next turn's swift action;
        forbidden while flat-footed or unable to act."""
        if self.immediate_debt_next_turn:
            return False
        if self._conditions is not None:
            act = self._conditions.active_set()
            if self._conditions.flat_footed or not self._conditions.can_act() or ("nauseated" in act):
                return False
        self.immediate_debt_next_turn = True
        return True

    def copy(self) -> "TurnActionBudget":
        return TurnActionBudget(
            standard_left=self.standard_left,
            move_left=self.move_left,
            swift_left=self.swift_left,
            immediate_debt_next_turn=self.immediate_debt_next_turn,
            free_hand_available=self.free_hand_available,
            _conditions=self._conditions,
        )


@dataclass
class SizeStackingLedger:
    """Exact mirror of Paizo Size Stacking FAQ #v5748eaic9t5u & Lean `CombatRules.lean`.
    At most 1 actual size increase + 1 effective size increase stack; polymorph suppresses
    non-polymorph actual size changes while preserving effective weapon-size increases."""
    actual_size_delta: int = 0
    effective_size_delta: int = 0
    polymorph_active: bool = False
    polymorph_size_delta: int = 0

    def apply_actual_size(self, delta: int) -> bool:
        """Non-polymorph actual size spell (Enlarge Person, Righteous Might): takes max, suppressed if polymorphed."""
        if self.polymorph_active:
            return False
        self.actual_size_delta = max(self.actual_size_delta, delta)
        return True

    def apply_effective_size(self, delta: int) -> None:
        """Effective weapon/natural size increase (Lead Blades, Impact, Strong Jaw): takes max, stacks with actual."""
        self.effective_size_delta = max(self.effective_size_delta, delta)

    def apply_polymorph(self, poly_delta: int) -> None:
        """CRB p. 212 & FAQ: Polymorph replaces active actual size change while keeping effective increases."""
        self.polymorph_active = True
        self.polymorph_size_delta = poly_delta
        self.actual_size_delta = 0

    def clear_polymorph(self) -> None:
        self.polymorph_active = False
        self.polymorph_size_delta = 0

    def active_actual_steps(self) -> int:
        return self.polymorph_size_delta if self.polymorph_active else self.actual_size_delta

    def effective_total_steps(self) -> int:
        return self.active_actual_steps() + self.effective_size_delta

    def copy(self) -> "SizeStackingLedger":
        return SizeStackingLedger(
            actual_size_delta=self.actual_size_delta,
            effective_size_delta=self.effective_size_delta,
            polymorph_active=self.polymorph_active,
            polymorph_size_delta=self.polymorph_size_delta,
        )


# ============================================================================
# 2. Live Battle State, Terrain Modifiers, Actions, Events & GM Receipt
# ============================================================================

@dataclass
class TileModifier:
    kind: str                           # "web", "grease", "obscuring_mist", "wall"
    difficult: bool = False
    concealment: float = 0.0
    blocks_move: bool = False
    blocks_los: bool = False
    turns_left: int = 4
    owner_team: int = 0


@dataclass
class ActiveBuff:
    name: str
    ac_bonus: int = 0
    touch_ac_bonus: int = 0
    atk_bonus: int = 0
    extra_attack: bool = False
    concealment: float = 0.0
    mirror_images: int = 0              # exact remaining Mirror Images (popped on miss!)
    turns_left: int = 5
    bonus_type: str = ""                # e.g. "armor", "shield", "deflection", "natural_armor", "morale", "dodge"
    duration_minutes_left: float = 0.0  # Cross-room clock in minutes (0.0 = round-scale only)
    caster_level: int = 6               # Caster level for Dispel Magic DC (11 + CL, CRB p. 272)
    ability_kind: str = "spell"         # "spell"|"spell_arcane"|"spell_divine"|"spell_psychic"|"sp"|"su"|"ex"|"na"


@dataclass
class UnitV2:
    uid: int
    team: int                           # 0 = Party, 1 = Monsters
    spec: CreatureV2
    x: int                              # Top-left anchor x of footprint
    y: int                              # Top-left anchor y of footprint
    z: int = 0                          # Altitude in 5-ft squares (0 = ground, 3 = 15 ft aloft)
    hp: int = 40
    aoe_uses: List[int] = field(default_factory=list)
    aoe_cds: List[int] = field(default_factory=list)
    ctrl_uses: List[int] = field(default_factory=list)
    heal_uses: List[int] = field(default_factory=list)
    buff_uses: List[int] = field(default_factory=list)
    terrain_uses: List[int] = field(default_factory=list)
    summon_uses: List[int] = field(default_factory=list)
    poly_uses: List[int] = field(default_factory=list)
    active_buffs: List[ActiveBuff] = field(default_factory=list)
    debuff_turns: int = 0
    grappled_turns: int = 0
    prone: bool = False                 # -4 melee AC, +4 ranged AC, -4 melee atk; stand provokes AoO
    hidden: bool = False                # Stealthed / Invisible (true position hidden from opponent BeliefBoard!)
    ready_interrupt: bool = False       # Readied attack to disrupt enemy spellcasting
    regen_suppressed_turns: int = 0
    charge_ac_pen: int = 0
    total_def: int = 0
    aoo_left: int = 1
    fled: bool = False
    is_summon: bool = False             # True for live Summon Monster / SNA tokens!
    summon_turns_left: int = 0
    summoner_uid: int = -1
    polymorphed_turns: int = 0
    polymorph_form: str = ""
    polymorph_hp_bonus: int = 0         # Gained Con HP while polymorphed; subtracted on end (CRB p. 16/212)
    original_spec: Optional[CreatureV2] = None
    conditions: ConditionTracker = field(default_factory=ConditionTracker)
    action_budget: TurnActionBudget = field(default_factory=TurnActionBudget)
    pending_cast: Optional[PendingCastSpec] = None
    size_ledger: SizeStackingLedger = field(default_factory=SizeStackingLedger)
    active_wards: Set[str] = field(default_factory=set)
    in_antimagic_field: bool = False
    is_eidolon: bool = False
    # Tier 2.1 Generalized DependentLink & Synthesist temp HP pool
    dependent_link: Optional[Any] = None
    temp_hp: int = 0
    unfused_spec: Optional[CreatureV2] = None
    bomb_charges_left: int = -1
    grappler_uid: int = -1              # Active grappler holding this unit (cleared on escape or grappler KO)
    combat_consumables: List[Dict[str, Any]] = field(default_factory=list)  # Potions / elixirs usable in combat
    disarmed_turns: int = 0             # Temporary penalty if disarmed in combat

    def __post_init__(self):
        if not self.aoe_uses and self.spec.aoes:
            self.aoe_uses = [a.uses for a in self.spec.aoes]
            self.aoe_cds = [0 for _ in self.spec.aoes]
        if not self.ctrl_uses and self.spec.controls:
            self.ctrl_uses = [c.uses for c in self.spec.controls]
        if not self.heal_uses and self.spec.heals:
            self.heal_uses = [h.uses for h in self.spec.heals]
        if not self.buff_uses and self.spec.buffs:
            self.buff_uses = [b.uses for b in self.spec.buffs]
        if not self.terrain_uses and self.spec.terrains:
            self.terrain_uses = [t.uses for t in self.spec.terrains]
        if not self.summon_uses and self.spec.summons:
            self.summon_uses = [s.uses for s in self.spec.summons]
        if not self.poly_uses and self.spec.polymorphs:
            self.poly_uses = [p.uses for p in self.spec.polymorphs]
        if self.spec.initial_wards and not self.active_wards:
            self.active_wards = set(self.spec.initial_wards)
        if self.spec.synthesist_temp_hp > 0 and self.temp_hp == 0:
            self.temp_hp = self.spec.synthesist_temp_hp
        if self.spec.is_eidolon:
            self.is_eidolon = True
        self.action_budget._conditions = self.conditions
        # Populate intrinsic ctype and declared condition immunities onto ConditionTracker
        if self.spec.condition_immunities:
            self.conditions.immunities.update(str(x).strip().lower() for x in self.spec.condition_immunities)
        ct_imm = _INTRINSIC_CTYPE_IMMUNITIES.get(self.spec.ctype.strip().lower())
        if ct_imm:
            self.conditions.immunities.update(ct_imm)
        if self.spec.mind_immune:
            self.conditions.immunities.add("mind_affecting")
        tags_l = {str(t).strip().lower() for t in self.spec.tags}
        if "poison_immune" in tags_l or "demon" in tags_l:
            self.conditions.immunities.add("poison")
        if self.bomb_charges_left < 0:
            has_bombs = any("bomb" in a.name.lower() for a in self.spec.ranged_full) or (
                self.spec.ranged_single is not None and "bomb" in self.spec.ranged_single.name.lower()
            )
            if has_bombs:
                lvl = self.spec.hit_dice if self.spec.hit_dice > 0 else max(1, int(round(self.spec.cr)))
                int_mod = max(0, ((self.spec.int_val if self.spec.int_val is not None else 10) - 10) // 2)
                extra_bombs = 2 * sum(1 for f in self.spec.feats if "extra bombs" in f.lower())
                self.bomb_charges_left = lvl + int_mod + extra_bombs

    @property
    def alive(self) -> bool:
        return self.hp > 0 and not self.fled

    @property
    def aloft(self) -> bool:
        return self.z > 0

    @property
    def max_move_sq(self) -> int:
        if self.grappled_turns > 0:
            return 0
        mult = self.conditions.speed_multiplier()
        if mult <= 0.0:
            return 0
        base = max(self.spec.land_sq, self.spec.fly_sq)
        if mult < 1.0:
            return max(1, int(base * mult)) if base > 0 else 0
        return base

    def footprint_tiles(self, ox: Optional[int] = None, oy: Optional[int] = None) -> List[Tuple[int, int]]:
        bx = self.x if ox is None else ox
        by = self.y if oy is None else oy
        fp = self.spec.footprint
        return [(bx + dx, by + dy) for dx in range(fp) for dy in range(fp)]

    def _buff_active_in_amf(self, buff: ActiveBuff) -> bool:
        """CRB pp. 221, 244: AMF suppresses spells, SLAs, and (Su) buffs, but preserves (Ex)/(Na) buffs."""
        if not self.in_antimagic_field:
            return True
        kind = str(getattr(buff, "ability_kind", "spell") or "spell").strip().lower()
        return kind in ("ex", "na")

    def _resolve_typed_buff_sum(self, attr: str, exclude_dodge: bool = False) -> int:
        typed_max: Dict[str, int] = {}
        dodge_by_src: Dict[str, int] = {}
        untyped_by_src: Dict[str, int] = {}
        penalty_sum = 0
        for b in self.active_buffs:
            if not self._buff_active_in_amf(b):
                continue
            val = int(getattr(b, attr, 0))
            if val == 0:
                continue
            bt = infer_buff_bonus_type(b.name, getattr(b, "bonus_type", ""))
            if bt == "dodge" and exclude_dodge:
                continue
            if val < 0:
                penalty_sum += val
                continue
            src = _canonical_buff_source(b.name)
            if bt == "dodge":
                if val > dodge_by_src.get(src, 0):
                    dodge_by_src[src] = val
            elif bt in ("", "untyped", "circumstance"):
                if val > untyped_by_src.get(src, 0):
                    untyped_by_src[src] = val
            else:
                if val > typed_max.get(bt, 0):
                    typed_max[bt] = val
        return sum(typed_max.values()) + sum(dodge_by_src.values()) + sum(untyped_by_src.values()) + penalty_sum

    def buff_ac_bonus(self, exclude_dodge: bool = False) -> int:
        return self._resolve_typed_buff_sum("ac_bonus", exclude_dodge=exclude_dodge)

    def buff_touch_bonus(self, exclude_dodge: bool = False) -> int:
        return self._resolve_typed_buff_sum("touch_ac_bonus", exclude_dodge=exclude_dodge)

    def buff_atk_bonus(self) -> int:
        return self._resolve_typed_buff_sum("atk_bonus", exclude_dodge=False)

    def has_haste(self) -> bool:
        return any(b.extra_attack for b in self.active_buffs if self._buff_active_in_amf(b))

    def buff_concealment(self) -> float:
        return max((b.concealment for b in self.active_buffs if self._buff_active_in_amf(b)), default=0.0)

    def mirror_images_count(self) -> int:
        return sum(max(0, b.mirror_images) for b in self.active_buffs if self._buff_active_in_amf(b))

    def pop_mirror_image(self) -> bool:
        for b in self.active_buffs:
            if b.mirror_images > 0:
                b.mirror_images -= 1
                return True
        return False

    def effective_hit_dice(self) -> int:
        if self.spec.hit_dice > 0:
            return self.spec.hit_dice
        return max(1, int(round(self.spec.cr)))

    def advance_dungeon_minutes(self, minutes: float) -> Dict[str, Any]:
        """Advance out-of-combat dungeon clock in minutes across rooms.

        Round-scale buffs expire immediately when `minutes >= 1.0`. Minute/10-min/hour buffs
        decrement accurately and retain full combat `turns_left` while remaining minutes > 0.
        Short combat conditions clear while persistent afflictions, fatigue, and negative levels stay.
        """
        mins = max(0.0, float(minutes))
        expired_buffs: List[str] = []
        kept_buffs: List[ActiveBuff] = []
        for ab in self.active_buffs:
            rem = ab.duration_minutes_left
            if rem <= 0.0:
                rem = infer_buff_duration_minutes(ab.name, ab.caster_level, ab.turns_left)
            rem -= mins
            if rem > 0.05:
                ab.duration_minutes_left = round(rem, 2)
                ab.turns_left = max(1, min(100, int(round(rem * 10.0))))
                kept_buffs.append(ab)
            else:
                expired_buffs.append(ab.name)
        self.active_buffs = kept_buffs

        # Clear short combat-only flags; keep long afflictions, negative levels, fatigue, exhausted
        if mins >= 0.5:
            self.debuff_turns = 0
            self.grappled_turns = 0
            self.grappler_uid = -1
            self.prone = False
            self.disarmed_turns = 0
            self.charge_ac_pen = 0
            self.total_def = 0
            self.ready_interrupt = False
            self.pending_cast = None
            for short_c in ("staggered", "dazed", "stunned", "paralyzed", "grappled", "pinned", "prone", "entangled", "frightened", "panicked", "shaken", "nauseated", "cowering"):
                self.conditions.durations.pop(short_c, None)
            if not any("invisibility" in ab.name.lower() for ab in self.active_buffs):
                self.hidden = False

        # Tick timed polymorph duration (if not permanent/hour-scale Wild Shape)
        if self.polymorphed_turns > 0 and self.original_spec is not None:
            poly_rem_min = self.polymorphed_turns * 0.1 - mins
            if poly_rem_min <= 0.0:
                self.spec = self.original_spec
                self.hp = min(self.hp, self.spec.hp)
                n_orig_aoe = len(self.original_spec.aoes)
                self.aoe_uses = self.aoe_uses[:n_orig_aoe]
                self.aoe_cds = self.aoe_cds[:n_orig_aoe]
                self.polymorphed_turns = 0
                self.polymorph_form = ""
                self.original_spec = None
                self.size_ledger.clear_polymorph()
            else:
                self.polymorphed_turns = max(1, int(round(poly_rem_min * 10.0)))

        return {
            "minutes_advanced": mins,
            "expired_buffs": expired_buffs,
            "active_buffs_remaining": [b.name for b in self.active_buffs],
        }

    def copy(self) -> "UnitV2":
        u = UnitV2(
            uid=self.uid, team=self.team, spec=self.spec,
            x=self.x, y=self.y, z=self.z, hp=self.hp,
            aoe_uses=list(self.aoe_uses), aoe_cds=list(self.aoe_cds),
            ctrl_uses=list(self.ctrl_uses), heal_uses=list(self.heal_uses),
            buff_uses=list(self.buff_uses), terrain_uses=list(self.terrain_uses),
            summon_uses=list(self.summon_uses), poly_uses=list(self.poly_uses),
            active_buffs=[ActiveBuff(**vars(b)) for b in self.active_buffs],
            debuff_turns=self.debuff_turns, grappled_turns=self.grappled_turns,
            prone=self.prone, hidden=self.hidden, ready_interrupt=self.ready_interrupt,
            regen_suppressed_turns=self.regen_suppressed_turns,
            charge_ac_pen=self.charge_ac_pen, total_def=self.total_def,
            aoo_left=self.aoo_left, fled=self.fled,
            is_summon=self.is_summon, summon_turns_left=self.summon_turns_left,
            summoner_uid=self.summoner_uid, polymorphed_turns=self.polymorphed_turns,
            polymorph_form=self.polymorph_form, original_spec=self.original_spec,
            conditions=self.conditions.copy(),
            action_budget=self.action_budget.copy(),
            pending_cast=PendingCastSpec(**vars(self.pending_cast)) if self.pending_cast else None,
            size_ledger=self.size_ledger.copy(),
            active_wards=set(self.active_wards),
            in_antimagic_field=self.in_antimagic_field,
            is_eidolon=self.is_eidolon,
            dependent_link=self.dependent_link.copy() if self.dependent_link is not None else None,
            temp_hp=self.temp_hp,
            unfused_spec=self.unfused_spec,
            bomb_charges_left=self.bomb_charges_left,
            grappler_uid=self.grappler_uid,
            combat_consumables=[dict(c) for c in self.combat_consumables],
            disarmed_turns=self.disarmed_turns,
        )
        return u


@dataclass(frozen=True)
class ActionV2:
    kind: str                           # "full_melee", "move_melee", "charge", "ranged", "aoe", "control",
                                        # "heal", "buff", "terrain", "probe", "disengage", "retreat", "defend", "delay"
    dest: Tuple[int, int]
    dest_z: int = 0
    target_uid: int = -1
    ability_idx: int = 0                # index into aoes / controls / heals / buffs / terrains
    aoe_center: Tuple[int, int] = (-1, -1)
    path_aoos: int = 0                  # exact AoOs provoked along Dijkstra path + action
    move_cost: int = 0


@dataclass
class CombatEvent:
    round_num: int
    kind: str                           # "attack", "save", "damage", "cast_buff", "cast_spell", "immune_resist", "sr_block", "precision_immune", "regen", "fly"
    actor_uid: int
    target_uid: int = -1
    roll_total: int = 0
    is_nat1: bool = False
    is_nat20: bool = False
    hit: bool = False
    is_touch: bool = False
    dmg_dealt: int = 0
    dmg_blocked: int = 0
    dmg_type: str = ""
    materials: FrozenSet[str] = frozenset()
    save_type: str = ""
    dc: int = 0
    passed: bool = False
    detail: str = ""


@dataclass
class CandidateSummary:
    action_desc: str
    total_score: float
    hp_swing: float
    threat_cost: float
    coord_bonus: float
    voi_bonus: float


@dataclass
class DecisionReceipt:
    """GM-facing explainability receipt produced on every turn."""
    round_num: int
    actor_uid: int
    actor_name: str
    team: int
    override_mode: str                  # "normal", "reckless", "cautious", "retreat", "focus:<uid>"
    doctrine: str
    role: str
    chosen_action: str
    latency_ms: float
    top_candidates: List[CandidateSummary] = field(default_factory=list)
    belief_summary: Dict[str, str] = field(default_factory=dict)
    recent_tms_events: List[str] = field(default_factory=list)
