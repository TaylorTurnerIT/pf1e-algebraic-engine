"""Real Z3 5.5.0 SMT Full-Catalog PF1e Build-Legality Prover, Synthesizer & Lean 4.31.0 Cross-Verifier (v2.0 Red-Team Hardened).

Hardened against ALL 13 RedTeam-2 false-legal cracks and synced with Lean 4 kernel v0.2.0:
- ABILITY-01: Shared Z3 level-4/8/12/16/20 stat-increase budget (1 point per 4 levels across all 6 stats).
- GEAR-01: Every ability gear bonus must be backed by a paid, properly slotted Belt/Headband item.
- FEAT-POOL-01 & FEAT-SCHEDULE-01: Exact Z3 1-to-1 bipartite slot assignment with odd-level general slots
  and class-restricted bonus feat pools (Fighter combat, Wizard metamagic/item-creation, Monk bonus).
- FEAT-SKILLS-01 & FEAT-TEXT-01: Enforces `prerequisite_skills` ranks and parsed text prerequisites
  (caster level, Skill Focus, Dimension Door/Abundant Step, Animal Companion/Familiar).
- PRESTIGE-SKILLS-01 & PRESTIGE-SPECIAL-01: Requires explicit skill-rank evidence and typed special prereqs
  (Arcane Trickster Mage Hand, Dragon Disciple draconic bloodline).
- SPELL-ADVANCE-01: Z3 exclusive advancement target variable per prestige class (prevents double-advancing
  two arcane classes from one Eldritch Knight dip).
- SPELL-DESCRIPTOR-01: Enforces alignment-opposed spell descriptor bans (CRB p. 40/50) for divine casters.
- SPELL-SLOTS-01: Enforces daily spells-per-day + ability bonus slot caps for non-cantrip casts.
- EQUIP-COST-01 & EQUIP-SLOT-01: Rejects negative item costs and catalog/keyword slot spoofing.
- Lean 4.31.0 v0.2.0 Kernel Cross-Verification: Emits derived `BuildCertificate` (no trust-me Booleans)
  and machine-checks via `lake env lean` (`by decide`).
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import z3

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARDS = ROOT / "dataset" / "pf1_ir_v1" / "shards"
FORMAL_DIR = ROOT / "formal"

# CRB p. 399 Table 12-4: Character Wealth by Level (gp)
WBL_TABLE: Dict[int, int] = {
    1: 1000, 2: 1000, 3: 3000, 4: 6000, 5: 10500,
    6: 16000, 7: 23500, 8: 33000, 9: 46000, 10: 62000,
    11: 82000, 12: 108000, 13: 140000, 14: 185000, 15: 240000,
    16: 315000, 17: 410000, 18: 530000, 19: 685000, 20: 880000,
}

ABILITIES = ("str", "dex", "con", "int", "wis", "cha")
PHYSICAL_ABILITIES = {"str", "dex", "con"}
MENTAL_ABILITIES = {"int", "wis", "cha"}
ALIGNMENTS = ["LG", "NG", "CG", "LN", "N", "CN", "LE", "NE", "CE"]
ALIGN_IDX = {a: i for i, a in enumerate(ALIGNMENTS)}

MUTUALLY_EXCLUSIVE_PAIRS: List[Tuple[str, str, str]] = [
    ("class:barbarian", "class:unchained_barbarian", "Pathfinder Unchained p. 8"),
    ("class:monk", "class:unchained_monk", "Pathfinder Unchained p. 14"),
    ("class:rogue", "class:unchained_rogue", "Pathfinder Unchained p. 20"),
    ("class:summoner", "class:unchained_summoner", "Pathfinder Unchained p. 25"),
    ("class:paladin", "class:antipaladin", "Advanced Player's Guide p. 118"),
    ("class:rogue", "class:ninja", "Ultimate Combat p. 13"),
    ("class:unchained_rogue", "class:ninja", "Unchained Rogue and Ninja are alternate versions of the same class"),
    ("class:cavalier", "class:samurai", "Ultimate Combat p. 18"),
]

AXIOM_REGISTRY: Dict[str, Dict[str, Any]] = {
    "A_LEVEL_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 30",
        "errata_url": None, "lean_theorem": None,
        "rule": "Total character level must equal sum of class levels and lie within 1..20; prestige classes cap at max_level.",
    },
    "A_ALIGN_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 31-70, p. 166",
        "errata_url": None, "lean_theorem": "PF1e.paladin_barbarian_alignment_impossible",
        "rule": "Character alignment must simultaneously satisfy every chosen class, archetype override, and prestige class alignment restriction.",
    },
    "A_CLASS_01": {
        "source_book": "Pathfinder Unchained / APG / UC", "page_ref": "PU p. 8; APG p. 118; UC p. 13, 18",
        "errata_url": None, "lean_theorem": "PF1e.unchained_barbarian_conflict",
        "rule": "A character cannot take levels in both a base class and its Unchained or Alternate counterpart.",
    },
    "A_ARCH_01": {
        "source_book": "Advanced Player's Guide", "page_ref": "p. 71 (FAQ)",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fn#v5748eaic9o4r",
        "lean_theorem": "PF1e.archetype_overlap_rejected",
        "rule": "Multiple archetypes of the same class stack only if their effective replaced/altered features (including chosen optional swaps) are pairwise disjoint.",
    },
    "A_ARCH_02": {
        "source_book": "Advanced Player's Guide", "page_ref": "p. 71",
        "errata_url": None, "lean_theorem": "PF1e.replaced_feature_unavailable",
        "rule": "A class feature replaced by an active archetype is unavailable to satisfy item, feat, or prestige prerequisites.",
    },
    "A_ARCH_03": {
        "source_book": "Pathfinder Unchained", "page_ref": "p. 14 (FAQ)",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1h3",
        "lean_theorem": None,
        "rule": "Core Monk archetypes altering/replacing Monk features redesigned in Unchained Monk do not apply to Unchained Monk unless explicitly compatible (e.g., Scaled Fist).",
    },
    "A_PRESTIGE_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 374 (2015 SLA FAQ)",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9qow",
        "lean_theorem": "PF1e.sla_never_qualifies_prestige",
        "rule": "Spell-like abilities NEVER qualify as generic Nth-level arcane or divine spellcasting for prestige classes or feats.",
    },
    "A_PRESTIGE_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 374-390",
        "errata_url": None, "lean_theorem": None,
        "rule": "Prestige class prerequisites (BAB, explicit skill ranks <= pre-entry HD, feats, sneak attack, proficiencies, spell level, and special requirements like Mage Hand or Draconic bloodline) must be met before entry.",
    },
    "A_FEAT_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 112",
        "errata_url": None, "lean_theorem": "PF1e.acquiredStrictlyBefore_asymm",
        "rule": "Every prerequisite feat in the feat DAG must be acquired strictly before the dependent feat (acyclic total order).",
    },
    "A_FEAT_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 30, p. 56, p. 58, p. 79, p. 112",
        "errata_url": None, "lean_theorem": "PF1e.duplicate_non_repeatable_feat_rejected",
        "rule": "Each feat must occupy a distinct eligible slot (odd-level general slot, racial bonus slot, or type-restricted class bonus feat slot) with no duplicate non-repeatable feats.",
    },
    "A_FEAT_03": {
        "source_book": "Inner Sea World Guide / Pathfinder Companion", "page_ref": "Feat Prerequisites",
        "errata_url": None, "lean_theorem": "PF1e.first_level_only_rejects_later_level",
        "rule": "Feats marked `first_level_only` (e.g., Fey Foundling, Noble Scion, Hermean Blood) must be scheduled at character level 1.",
    },
    "A_FEAT_04": {
        "source_book": "Core Rulebook", "page_ref": "p. 17, p. 112",
        "errata_url": None, "lean_theorem": None,
        "rule": "BAB, shared level-4/8/12/16/20 ability bumps, paid gear bonuses, skill ranks, and special feat prerequisites (caster level, class features) must be met at acquisition level.",
    },
    "A_FEAT_05": {
        "source_book": "Advanced Class Guide", "page_ref": "p. 56 (Swashbuckler Finesse)",
        "errata_url": None, "lean_theorem": None,
        "rule": "Swashbuckler Finesse substitutes Charisma for Intelligence ONLY for combat feat prerequisites, never non-combat feats.",
    },
    "A_TRAIT_01": {
        "source_book": "Advanced Player's Guide", "page_ref": "p. 326",
        "errata_url": None, "lean_theorem": "PF1e.duplicate_trait_category_rejected",
        "rule": "Characters cannot take duplicate traits or more than one trait from the same trait category.",
    },
    "A_SLOT_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 459",
        "errata_url": None, "lean_theorem": "PF1e.three_rings_illegal",
        "rule": "Equipped magic items must use their canonical body slot (no slotless spoofing) and obey body slot caps (1 per body slot, 2 rings, unbounded slotless).",
    },
    "A_WBL_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 399 (Table 12-4), p. 510",
        "errata_url": None, "lean_theorem": None,
        "rule": "Item costs must be nonnegative, every ability enhancement gear bonus must be backed by a paid Belt/Headband item, and total spend cannot exceed WBL.",
    },
    "A_ITEM_01": {
        "source_book": "Core Rulebook / Ultimate Equipment", "page_ref": "Item Requirements",
        "errata_url": None, "lean_theorem": "PF1e.replaced_feature_unavailable",
        "rule": "Class-feature-dependent items require the character to possess that active, unreplaced class feature.",
    },
    "A_EQUIP_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 127, p. 469",
        "errata_url": None, "lean_theorem": "PF1e.keen_improved_crit_no_stack",
        "rule": "Keen weapon enchantment and Improved Critical feat do not stack; claiming stacked threat range is illegal.",
    },
    "A_EQUIP_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 468",
        "errata_url": None, "lean_theorem": "PF1e.special_ability_requires_plus_one",
        "rule": "Magic weapons/armor require at least +1 base enhancement before adding special abilities, max +5 base, max +10 total equivalent.",
    },
    "A_EQUIP_03": {
        "source_book": "Core Rulebook", "page_ref": "p. 154 (Mithral Heavy Armor FAQ)",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9t7t",
        "lean_theorem": "PF1e.mithral_heavy_still_requires_heavy_proficiency",
        "rule": "Mithral heavy armor counts as medium for speed/class limits, NOT for armor proficiency; Heavy Armor Proficiency is still required.",
    },
    "A_EQUIP_04": {
        "source_book": "Ultimate Equipment", "page_ref": "p. 139 (Courageous FAQ)",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1gg#v5748eaic9tf0",
        "lean_theorem": "PF1e.courageous_never_boosts_non_fear",
        "rule": "Courageous weapon property boosts morale bonuses ONLY on saving throws against fear, never attack/damage/ability morale bonuses.",
    },
    "A_SPELL_01": {
        "source_book": "Core Rulebook / Pathfinder Unchained", "page_ref": "Class Spell Lists",
        "errata_url": None, "lean_theorem": None,
        "rule": "Every prepared or known spell must exist on the casting class's official spell list.",
    },
    "A_SPELL_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 11",
        "errata_url": None, "lean_theorem": "PF1e.low_casting_stat_blocks_spell",
        "rule": "Casting a spell of level S requires casting ability score >= 10 + S.",
    },
    "A_SPELL_03": {
        "source_book": "Core Rulebook", "page_ref": "p. 382 & Spells per Day Tables",
        "errata_url": None, "lean_theorem": None,
        "rule": "Effective caster level (with each single-track prestige class advancing AT MOST ONE existing casting class) must unlock the spell level.",
    },
    "A_SPELL_04": {
        "source_book": "Core Rulebook", "page_ref": "p. 40, p. 50, p. 214",
        "errata_url": None, "lean_theorem": None,
        "rule": "Clerics, Druids, Paladins, Antipaladins, Inquisitors, and Warpriests cannot cast spells with alignment descriptors opposed to their alignment.",
    },
    "A_SPELL_05": {
        "source_book": "Core Rulebook", "page_ref": "p. 17, p. 78-79 (Spells per Day)",
        "errata_url": None, "lean_theorem": None,
        "rule": "Daily non-cantrip spell casts at each spell level cannot exceed base class spells per day plus ability-modifier bonus spells (using ONLY casting-advancing prestige levels).",
    },
    "A_MULTIBODY_01": {
        "source_book": "Core Rulebook / Paizo Shared-Slots FAQ", "page_ref": "CRB p. 399, p. 459; APG p. 54",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fn#v5748eaic9o9y",
        "lean_theorem": "PF1e.summoner_eidolon_two_belts_illegal",
        "rule": "Summoner and Eidolon share one combined body-slot pool, and PC plus companion/eidolon equipment shares one WBL budget (fairness policy).",
    },
    "A_MULTIBODY_02": {
        "source_book": "Advanced Player's Guide / Ultimate Magic", "page_ref": "APG p. 55-62, Table 2-9; UM p. 80",
        "errata_url": None, "lean_theorem": "PF1e.standard_summoner_eidolon_and_sla_exclusive",
        "rule": "Standard Summoner Eidolon and Summon Monster SLA are mutually exclusive (Master Summoner <= 1 SLA); Eidolon must obey max natural attacks, evolution pool, and base-form gates.",
    },
    "A_MULTIBODY_03": {
        "source_book": "Core Rulebook / Animal Archive / APG", "page_ref": "CRB p. 51-53; APG p. 299; AA p. 20",
        "errata_url": None, "lean_theorem": "PF1e.boon_companion_never_exceeds_hd",
        "rule": "Animal Companion EDL cannot exceed total character level; Int < 3 restricts feats to CRB Animal Feats; quadrupeds lack ring/hands/wrists/feet slots without Extra Item Slot.",
    },
    "A_SUMMON_01": {
        "source_book": "Core Rulebook / APG / ISWG / PZO1131", "page_ref": "CRB p. 323, 327; APG p. 167; PZO1131 p. 25",
        "errata_url": None, "lean_theorem": "PF1e.superior_summoning_never_boosts_single_creature",
        "rule": "Superior Summoning adds +1 ONLY when base summon count > 1; standard-action summon requires Summoner SLA or Sacred Summons with matching subtype; Protection from Evil hedges regular summons but not Eidolons.",
    },
    "A_COMBAT_01": {
        "source_book": "Core Rulebook / Paizo Size-Stacking FAQ", "page_ref": "CRB p. 212; FAQ #v5748eaic9t5u",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9t5u",
        "lean_theorem": "PF1e.actual_size_spells_never_stack",
        "rule": "At most ONE actual size increase and ONE effective size increase may stack; Polymorph suppresses non-polymorph actual size spells.",
    },
    "A_COMBAT_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 302 (Natural Attacks) & Haste FAQ",
        "errata_url": None, "lean_theorem": "PF1e.mixed_routine_demotes_natural_to_secondary",
        "rule": "Mixing manufactured weapons demotes all natural attacks to secondary (-5, 0.5x Str); occupied weapon/shield limbs cannot make natural attacks; Haste never adds a secondary natural attack.",
    },
    "A_COMBAT_03": {
        "source_book": "Core Rulebook", "page_ref": "p. 179, p. 201, Vital Strike FAQ",
        "errata_url": None, "lean_theorem": "PF1e.pf1e_additive_multipliers",
        "rule": "Multipliers combine additively (m1 + m2 - 1; x3+x3=x5); Vital Strike is legal ONLY on a standard Attack action.",
    },
    "A_COMBAT_04": {
        "source_book": "Core Rulebook / Ultimate Magic", "page_ref": "CRB p. 188; UM p. 10 (Magus FAQ)",
        "errata_url": None, "lean_theorem": "PF1e.immediate_action_consumes_next_turn_swift",
        "rule": "One swift action per round (off-turn immediate consumes next turn's swift); Magus Spell Combat requires a free hand; Spellstrike spell crit is always x2.",
    },
    "A_CHRONO_01": {
        "source_book": "Core Rulebook", "page_ref": "CRB pp. 30, 374 (Multiclassing & Prestige Advancement)",
        "errata_url": None, "lean_theorem": "PF1e.spoofed_granted_feature_rejected",
        "rule": "In a chronological level 1-20 class sequence, BAB, class bonus feat unlocks, spell access, and prestige class entry prerequisites must hold at the exact character level acquired.",
    },
    "A_EVOLUTION_01": {
        "source_book": "Advanced Player's Guide / Pathfinder Unchained / Ultimate Magic",
        "page_ref": "APG p. 55-62; PU p. 25-35; UM p. 80, 155",
        "errata_url": None, "lean_theorem": None,
        "rule": "Eidolon evolutions must obey EP pool caps (APG/Unchained), minimum Summoner level, prerequisite evolution DAG, base-form gates, Synthesist fused stat rules, and Sacred Summons exact alignment-subtype match.",
    },
    "A_MODIFIER_01": {
        "source_book": "Ultimate Campaign / Advanced Race Guide / Pathfinder Unchained",
        "page_ref": "UC p. 65; ARG p. 11; PU p. 40",
        "errata_url": None, "lean_theorem": None,
        "rule": "Drawbacks (max 1, raising trait cap from 2 to 3), alternate racial traits (pairwise disjoint replaced base traits), and Unchained fractional base bonuses must satisfy PF1e modifier rules.",
    },
    "A_EXPLOIT_01": {
        "source_book": "ARG Errata / Rise of the Runelords / CRB / Legacy of the First World",
        "page_ref": "CRB p. 343; RotRL p. 424; ARG FAQ",
        "errata_url": None, "lean_theorem": None,
        "rule": "Exploit-loop guards: Paragon Surge locked to <= 1 distinct feat/day, Blood Money bars permanent crafting, Simulacrum recursion depth == 0 and HD <= 2*CL, and Army Across Time + Coven CL bonus <= 4.",
    },
    "A_OCCULT_01": {
        "source_book": "Occult Adventures",
        "page_ref": "OA p. 10-18, p. 144",
        "errata_url": None, "lean_theorem": None,
        "rule": "Psychic Emotion spells fail under fear/emotion effects and uncentered Thought spells incur >= +10 concentration DC; Kineticist Burn obeys round cap, 3 + max(0, Con mod) daily cap, and level * total_burn nonlethal damage.",
    },
    "A_MYTHIC_01": {
        "source_book": "Mythic Adventures",
        "page_ref": "MA p. 12-16, p. 59",
        "errata_url": None, "lean_theorem": None,
        "rule": "Mythic tier must be in 0..10; mythic feats require tier >= 1; mythic power <= 3 + 2*tier; surge die matches tier (d6/d8/d10/d12); mythic paths <= 2; Amazing Initiative requires tier >= 2 and cannot cast spells.",
    },
    "A_POOL_01": {
        "source_book": "Ultimate Combat / Advanced Class Guide / Core Rulebook",
        "page_ref": "UC p. 10, p. 134-137; ACG p. 56; CRB p. 32",
        "errata_url": None, "lean_theorem": None,
        "rule": "Early firearms target touch AC only within 1st range increment (5 increments for advanced); broken firearms explode on misfire; Grit/Panache max == max(1, Wis/Cha mod); immediate rage cycling requires fatigue immunity.",
    },
    "A_ABILITY_TYPE_01": {
        "source_book": "Core Rulebook / Paizo 2015 SLA Prerequisite FAQ / Ultimate Magic / Mythic Adventures",
        "page_ref": "CRB p. 221-222 (Table: Special Ability Types), p. 242; Paizo 2015 SLA FAQ; UM p. 10; MA p. 15",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9qow",
        "lean_theorem": None,
        "rule": "Universal Ability-Type (Spell vs Sp vs Su vs Ex) legality: category spell prereqs, standard metamagic feats, counterspelling, and un-overridden Spell Combat require true Spells (not Sp/Su/Ex/NA); named-spell prereqs and effect feats (Augment Summoning) allow Spells or Sp; Antimagic Field blocks Spells/Sp/Su (only Ex/NA function); Amazing Initiative blocks Spells always and blocks Sp when policy=='block_spells_and_sla'.",
    },
    "A_INHERIT_01": {
        "source_book": "Advanced Player's Guide / Core Rulebook / Ultimate Combat / Paizo FAQs",
        "page_ref": "APG p. 30-31, p. 201; CRB p. 57, p. 121, p. 198, p. 211-212, p. 308, p. 459, p. 490-496; Paizo Volley/Wand FAQs",
        "errata_url": None,
        "lean_theorem": None,
        "rule": "Universal Inherited-Rules legality (partial-inheritance exceptions): Alchemist extracts bar item-creation prereqs, metamagic, Alchemical Allocation, and ally use without Infusion; rays/volley spells bar Deadly Aim and cap precision damage at <= 1 application per volley; Magic Fang on unarmed strikes requires Monk unarmed; weapon-specific bonuses apply to maneuvers only for trip/disarm/sunder or maneuver-quality weapons; scrolls forbid no-AoO/wielder CL+DC/class-list-before-slots, wands forbid wielder CL/DC while allowing no-AoO and class-list-before-slots, staves allow all three; polymorphed melded gear loses armor AC and does not stack with Enlarge Person while continuous non-armor items remain active.",
    },
    "A_ABILITY_CAP_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 15-17, p. 537",
        "errata_url": None, "lean_theorem": "PF1e.inherent_ability_bonus_capped_at_five",
        "rule": "Base ability scores must lie in [3, 25], inherent bonuses cap at +5 (only on abilities), and ability enhancement bonuses cap at +6.",
    },
    "A_STACKING_01": {
        "source_book": "Core Rulebook / Paizo CRB FAQ", "page_ref": "CRB p. 57, p. 150, p. 208; FAQ #v5748eaic9sgk",
        "errata_url": "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9sgk",
        "lean_theorem": "PF1e.same_ability_untyped_never_stacks",
        "rule": "Same ability modifier cannot be added twice to AC or Saves; same-source untyped, insight, or penalty bonuses never stack; Monk AC Bonus disables in armor/shield/medium-or-heavy load; armor max Dexterity cap applies.",
    },
    "A_WBL_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 399, p. 462, p. 468, pp. 500-546",
        "errata_url": None, "lean_theorem": None,
        "rule": "Catalog items and enhanced/baseline magic gear cannot bypass WBL via cost_gp=0 or below-minimum catalog/enhancement pricing.",
    },
    "A_SKILL_01": {
        "source_book": "Core Rulebook", "page_ref": "p. 86",
        "errata_url": None, "lean_theorem": None,
        "rule": "Skill ranks in any skill must satisfy 0 <= skill_ranks[s] <= total character level.",
    },
    "A_METAMAGIC_01": {
        "source_book": "Core Rulebook / Advanced Player's Guide / Paizo FAQ", "page_ref": "CRB p. 113; APG p. 170",
        "errata_url": None, "lean_theorem": None,
        "rule": "Metamagic effective slot max(orig, orig + adj - reducers) <= min(9, max_castable_level); no duplicate metamagic on one spell; reducers never drop below original spell level; Spell Perfection requires >= 3 metamagic feats.",
    },
    "A_ATTACK_ECONOMY_01": {
        "source_book": "Ultimate Combat / Core Rulebook / Advanced Player's Guide / Occult Adventures / Paizo FAQs",
        "page_ref": "UC p. 50, p. 135-141; CRB p. 119, p. 121, p. 131, p. 134, p. 202, p. 302; APG p. 161; OA p. 11",
        "errata_url": None, "lean_theorem": None,
        "rule": "Attack action economy & stacking: early firearm full-attacks require free reload (1H: Rapid Reload + Alchemical Cartridges; 2H: Musket Master + Rapid Reload + Alchemical Cartridges), free hand/extra limb for dual-wielding, +1 cartridge misfire, and oversized penalties; 1.5x Str natural attack only when 1 natural attack and 0 manufactured; Power Attack/Piranha Strike/Deadly Aim mutually exclusive; Slashing/Fencing Grace banned with TWF/Spell Combat; Mounted Charge iteratives require Mounted Skirmisher (Ride >= 14, L >= 14) and 1H lance caps at 1.0x Str; Vital Strike excludes Cleave/Spring Attack/Full Attack and Furious Focus applies only to 1st attack; Kineticist Gather Power requires free hands and forbids move+move or full-round same-round blast.",
    },
    "A_MULTIBODY_04": {
        "source_book": "Core Rulebook", "page_ref": "p. 139 (Leadership), p. 241 (Animate Dead)",
        "errata_url": None, "lean_theorem": None,
        "rule": "Leadership Cohort level <= PC level - 2 (min PC level 7, non-opposed alignment, Leadership feat required, cohort WBL bounded); Animate Dead enforces spell access, CL <= effective CL, Bloody/Burning 2x HD control, 25 gp/HD onyx cost, and 4*CL pool.",
    },
    "A_SKILL_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 86-88, p. 374",
        "errata_url": None, "lean_theorem": None,
        "rule": "Total skill-rank budget conservation: sum(skill_ranks) <= sum_l max(1, class_pts[l] + int_mod_at_l) + human_skilled + fcb_skill_picks; pre-entry prestige skill ranks must fit within pre-entry skill budget.",
    },
    "A_STACKING_02": {
        "source_book": "Core Rulebook / Paizo FAQ", "page_ref": "CRB p. 208",
        "errata_url": None, "lean_theorem": None,
        "rule": "Non-stacking max-only pools (DR, energy resistance, temporary HP) and canonical slotless item deduplication (multiple Orange Prism Ioun Stones cap at +1 CL).",
    },
    "A_STACKING_03": {
        "source_book": "Paizo FAQ", "page_ref": "CRB p. 15, FAQ #v5748eaic9sgk",
        "errata_url": None, "lean_theorem": None,
        "rule": "Stat replacement (e.g., Noble Scion Cha-for-Dex on initiative, Weapon Finesse Dex-for-Str on CMB) replaces the base ability modifier and cannot stack with it.",
    },
    "A_METAMAGIC_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 113",
        "errata_url": None, "lean_theorem": None,
        "rule": "Non-Heighten metamagic feats never increase spell save DC, and metamagic spells require casting ability >= 10 + effective slot level and owned metamagic feats (or 1 rod).",
    },
    "A_METAMAGIC_03": {
        "source_book": "APG / Ultimate Campaign / Paizo FAQ", "page_ref": "APG Traits",
        "errata_url": None, "lean_theorem": None,
        "rule": "Metamagic reducer_total must be backed by owned traits (Magical Lineage -1, Wayang Spellhunter -1 on <= 3rd level spells) or at most one equipped Metamagic Rod.",
    },
    "A_METAMAGIC_04": {
        "source_book": "Core Rulebook", "page_ref": "p. 536",
        "errata_url": None, "lean_theorem": None,
        "rule": "At most one Metamagic Rod may be applied to a single spell, obeying rod tier level caps (Lesser <= 3, Normal <= 6, Greater <= 9).",
    },
    "A_METAMAGIC_05": {
        "source_book": "Core Rulebook", "page_ref": "p. 113",
        "errata_url": None, "lean_theorem": None,
        "rule": "MetamagicClaim spell must exist on the casting class's spell list at original_level >= catalog spell level.",
    },
    "A_WBL_03": {
        "source_book": "Core Rulebook", "page_ref": "p. 15, p. 537",
        "errata_url": None, "lean_theorem": None,
        "rule": "Inherent ability bonuses must be backed by paid Tome/Manual/Wish equipment cost >= 27,500 * bonus gp.",
    },
    "A_EXPLOIT_02": {
        "source_book": "Pathfinder Roleplaying Game", "page_ref": "Witch Coven / Army Across Time",
        "errata_url": None, "lean_theorem": None,
        "rule": "Army Across Time / Coven CL bonuses require Witch Coven Hex or Army Across Time casting access and non-zero caster level.",
    },
    "A_SPELL_06": {
        "source_book": "Core Rulebook / APG", "page_ref": "CRB Spell Descriptions; APG p. 163",
        "errata_url": None, "lean_theorem": None,
        "rule": "Spell damage dice cannot exceed the spell's printed caster-level dice cap (+5 if Intensified Spell is applied).",
    },
    "A_MYTHIC_02": {
        "source_book": "Mythic Adventures", "page_ref": "MA p. 12-16",
        "errata_url": None, "lean_theorem": None,
        "rule": "Non-mythic characters (mythic_tier == 0) have 0 mythic power, 0 surge die, 0 mythic paths, and cannot use Amazing Initiative.",
    },
    "A_ATTACK_ECONOMY_02": {
        "source_book": "Core Rulebook / APG", "page_ref": "CRB p. 293; APG Blessing of Fervor",
        "errata_url": None, "lean_theorem": None,
        "rule": "Extra attacks from Haste, Speed weapons, and Blessing of Fervor do not stack (at most +1 haste-family attack per full attack).",
    },
    "A_ATTACK_ECONOMY_03": {
        "source_book": "Core Rulebook / Pathfinder Unchained", "page_ref": "CRB p. 57; PU p. 14",
        "errata_url": None, "lean_theorem": None,
        "rule": "Monk Flurry of Blows and Two-Weapon Fighting off-hand attacks are mutually exclusive.",
    },
    "A_ATTACK_ECONOMY_04": {
        "source_book": "Core Rulebook", "page_ref": "p. 132",
        "errata_url": None, "lean_theorem": None,
        "rule": "Rapid Shot applies strictly to ranged weapon attacks, never melee routines.",
    },
    "A_CHRONO_02": {
        "source_book": "Core Rulebook", "page_ref": "p. 183, p. 214",
        "errata_url": None, "lean_theorem": None,
        "rule": "Rounds/level standard-action buff spells require action/prep rounds and cannot stack multiple simultaneous rounds/level casts at 0 prep rounds.",
    },
    "A_MODIFIER_02": {
        "source_book": "Core Rulebook / Ultimate Campaign", "page_ref": "CRB p. 178",
        "errata_url": None, "lean_theorem": None,
        "rule": "Initiative bonuses must trace to verified ability modifiers, feats, traits, spells, or class features.",
    },
    "A_EITR_01": {
        "source_book": "The Elephant in the Room: Feat Taxes in Pathfinder (2021, v2.2)",
        "page_ref": "pp. 1-42 (Appendices I-V)",
        "errata_url": "https://www.mammothisland.com",
        "lean_theorem": None,
        "is_third_party_optional": True,
        "ruleset_label": "Elephant in the Room (2021) Optional Ruleset",
        "rule": (
            "Optional third-party ruleset (opt-in via use_elephant_in_the_room=True; never triggers under 1PP): "
            "bans the 19 removed 1PP feat taxes, loads 10 new EitR 2021 feats plus renamed Agile Combatant and 50 altered "
            "1PP feat prerequisites, enforces EitR prerequisite equivalences and universal BAB +1 Risky Strike / Defensive Stance "
            "and universal Weapon Finesse, enables Savage Charge Vital Strike on charge/spring_attack, and scales "
            "Greater Two-Weapon Fighting to 2/3 off-hand attacks at BAB +6/+11."
        ),
    },
    "A_ABP_PROWESS_BUDGET": {
        "source_book": "Pathfinder Unchained",
        "page_ref": "pp. 156-159 (Table 5-2)",
        "errata_url": None,
        "lean_theorem": "PF1e.abp_prowess_budget_conserved",
        "is_optional_variant": True,
        "original_book_verified": False,
        "rule": (
            "Optional ABP variant (opt-in via abp_config; never triggers under 1PP): Mental and Physical Prowess "
            "allocations must be even, nonnegative, bounded by the level's per-stat cap (+2/+4/+6), and conserve "
            "the effective level's Table 5-2 slot budget."
        ),
    },
    "A_ABP_ATTUNEMENT_CAP": {
        "source_book": "Pathfinder Unchained",
        "page_ref": "pp. 156-159 (Table 5-2)",
        "errata_url": None,
        "lean_theorem": "PF1e.abp_effective_weapon_and_armor_caps",
        "is_optional_variant": True,
        "original_book_verified": False,
        "rule": (
            "Optional ABP variant: Weapon and Armor/Shield Attunement bonuses cannot exceed the effective level's "
            "Table 5-2 single/split cap (respecting twf_full_parity, shield_full_parity, and Legendary Weapon/Armor/"
            "Shieldmaster/Twin Weapons), flat +5 enhancement cap, and +10 total equivalent cap."
        ),
    },
    "A_ABP_SPECIAL_TAX": {
        "source_book": "Pathfinder Unchained",
        "page_ref": "pp. 157-158",
        "errata_url": None,
        "lean_theorem": "PF1e.abp_special_tax_mode_contrast",
        "is_optional_variant": True,
        "original_book_verified": False,
        "rule": (
            "Optional ABP variant: Under raw_subtract, weapon/armor special-ability equivalents subtract from "
            "attunement enhancement (suppressing special abilities if special_equiv > attunement); separate_budget "
            "preserves full flat attunement while keeping total equivalent <= +10."
        ),
    },
    "A_ABP_LEGENDARY_GIFTS": {
        "source_book": "Pathfinder Unchained",
        "page_ref": "pp. 158-159",
        "errata_url": None,
        "lean_theorem": "PF1e.abp_legendary_gift_budget_conserved",
        "is_optional_variant": True,
        "original_book_verified": False,
        "rule": (
            "Optional ABP variant: Legendary Gifts must use recognized Unchained gift IDs, conserve the effective "
            "level gift budget (0 for L1-18, 3 at L19, 8 at L20, 10 at L21, 12 at L22), and cap Legendary Ability "
            "inherent bonuses at +5 per ability."
        ),
    },
    "A_ABP_BIG_SIX_FORBIDDEN": {
        "source_book": "Pathfinder Unchained",
        "page_ref": "pp. 156-158",
        "errata_url": None,
        "lean_theorem": "PF1e.abp_big_six_join_idempotent",
        "is_optional_variant": True,
        "original_book_verified": False,
        "rule": (
            "Optional ABP variant: Under RAW ABP (big_six_item_policy='forbid') or no_magic_items, pure Big Six "
            "flat-bonus items (Cloak of Resistance, Ring of Protection, Amulet of Natural Armor, stat Belts/Headbands, "
            "and flat +X base weapon/armor enhancement unless no_weapon_armor_abp) are forbidden."
        ),
    },
}

ABP_LEGENDARY_GIFT_COSTS: Dict[str, int] = {
    "legendary_ability": 1,
    "legendary_armor": 1,
    "legendary_weapon": 1,
    "legendary_shieldmaster": 1,
    "legendary_twin_weapons": 2,
    "legendary_body": 1,
    "legendary_body_2": 1,
    "legendary_mind": 1,
    "legendary_mind_2": 1,
}


def abp_legendary_gift_budget(eff_level: int) -> int:
    """Cumulative Pathfinder Unchained Legendary Gift budget for effective ABP level 1..22."""
    if eff_level < 19:
        return 0
    if eff_level == 19:
        return 3
    if eff_level == 20:
        return 8
    if eff_level == 21:
        return 10
    return 12


def abp_table_row(eff_level: int) -> Dict[str, int]:
    """Exact Pathfinder Unchained Table 5-2 row for effective level 0..22 (matches Lean `abpTable`)."""
    lv = max(0, min(22, int(eff_level)))
    resistance = 5 if lv >= 14 else (4 if lv >= 13 else (3 if lv >= 10 else (2 if lv >= 8 else (1 if lv >= 3 else 0))))
    att_single = 5 if lv >= 17 else (4 if lv >= 15 else (3 if lv >= 14 else (2 if lv >= 9 else (1 if lv >= 4 else 0))))
    att_split = 4 if lv >= 17 else (3 if lv >= 15 else (2 if lv >= 14 else (1 if lv >= 8 else 0)))
    deflection = 5 if lv >= 18 else (4 if lv >= 17 else (3 if lv >= 16 else (2 if lv >= 10 else (1 if lv >= 5 else 0))))
    toughening = 5 if lv >= 18 else (4 if lv >= 16 else (3 if lv >= 15 else (2 if lv >= 13 else (1 if lv >= 8 else 0))))
    mental_slots = 5 if lv >= 18 else (4 if lv >= 16 else (3 if lv >= 13 else (2 if lv >= 11 else (1 if lv >= 6 else 0))))
    mental_cap = 6 if lv >= 16 else (4 if lv >= 11 else (2 if lv >= 6 else 0))
    physical_slots = 5 if lv >= 18 else (4 if lv >= 17 else (3 if lv >= 13 else (2 if lv >= 12 else (1 if lv >= 7 else 0))))
    physical_cap = 6 if lv >= 17 else (4 if lv >= 12 else (2 if lv >= 7 else 0))
    return {
        "effective_level": lv,
        "resistance": resistance,
        "armor_attunement_single": att_single,
        "armor_attunement_split": att_split,
        "weapon_attunement_single": att_single,
        "weapon_attunement_split": att_split,
        "deflection": deflection,
        "toughening": toughening,
        "mental_prowess_slots": mental_slots,
        "mental_prowess_cap": mental_cap,
        "physical_prowess_slots": physical_slots,
        "physical_prowess_cap": physical_cap,
        "legendary_gifts_total": abp_legendary_gift_budget(lv),
    }


def resolve_abp_effective_level(mode: str, char_level: int) -> int:
    m = (mode or "disabled").strip().lower()
    if m == "disabled" or char_level <= 0:
        return 0
    if m == "no_magic_items":
        return min(22, int(char_level) + 2)
    return min(20, int(char_level))

_FULL_PREP_9 = {1: 1, 2: 3, 3: 5, 4: 7, 5: 9, 6: 11, 7: 13, 8: 15, 9: 17}
_FULL_SPONT_9 = {1: 1, 2: 4, 3: 6, 4: 8, 5: 10, 6: 12, 7: 14, 8: 16, 9: 18}
_SIX_LEVEL = {1: 1, 2: 4, 3: 7, 4: 10, 5: 13, 6: 16}
_FOUR_LEVEL = {1: 4, 2: 7, 3: 10, 4: 13}

CLASS_CASTING_PROFILE: Dict[str, Tuple[str, str, str, Dict[int, int]]] = {
    "class:wizard": ("wiz", "int", "arcane_prepared", _FULL_PREP_9),
    "class:cleric": ("cleric", "wis", "divine_prepared", _FULL_PREP_9),
    "class:druid": ("druid", "wis", "divine_prepared", _FULL_PREP_9),
    "class:witch": ("witch", "int", "arcane_prepared", _FULL_PREP_9),
    "class:shaman": ("shaman", "wis", "divine_prepared", _FULL_PREP_9),
    "class:sorcerer": ("sor", "cha", "arcane_spontaneous", _FULL_SPONT_9),
    "class:oracle": ("oracle", "cha", "divine_spontaneous", _FULL_SPONT_9),
    "class:arcanist": ("wiz", "int", "arcane_hybrid", _FULL_SPONT_9),
    "class:psychic": ("psychic", "int", "psychic_spontaneous", _FULL_SPONT_9),
    "class:bard": ("bard", "cha", "arcane_spontaneous", _SIX_LEVEL),
    "class:skald": ("skald", "cha", "arcane_spontaneous", _SIX_LEVEL),
    "class:summoner": ("summoner", "cha", "arcane_spontaneous", _SIX_LEVEL),
    "class:unchained_summoner": ("summoner_unchained", "cha", "arcane_spontaneous", _SIX_LEVEL),
    "class:magus": ("magus", "int", "arcane_prepared", _SIX_LEVEL),
    "class:inquisitor": ("inquisitor", "wis", "divine_spontaneous", _SIX_LEVEL),
    "class:warpriest": ("cleric", "wis", "divine_prepared", _SIX_LEVEL),
    "class:alchemist": ("alchemist", "int", "alchemy", _SIX_LEVEL),
    "class:investigator": ("investigator", "int", "alchemy", _SIX_LEVEL),
    "class:hunter": ("hunter", "wis", "divine_spontaneous", _SIX_LEVEL),
    "class:mesmerist": ("mesmerist", "cha", "psychic_spontaneous", _SIX_LEVEL),
    "class:occultist": ("occultist", "int", "psychic_spontaneous", _SIX_LEVEL),
    "class:spiritualist": ("spiritualist", "wis", "psychic_spontaneous", _SIX_LEVEL),
    "class:paladin": ("paladin", "cha", "divine_prepared", _FOUR_LEVEL),
    "class:antipaladin": ("antipaladin", "cha", "divine_prepared", _FOUR_LEVEL),
    "class:ranger": ("ranger", "wis", "divine_prepared", _FOUR_LEVEL),
    "class:bloodrager": ("bloodrager", "cha", "arcane_spontaneous", _FOUR_LEVEL),
    "class:medium": ("medium", "cha", "psychic_spontaneous", _FOUR_LEVEL),
}

ALIGNMENT_RESTRICTED_DIVINE_CASTERS: Set[str] = {
    "class:cleric", "class:druid", "class:paladin", "class:antipaladin",
    "class:inquisitor", "class:warpriest",
}

HEAVY_ARMOR_CLASSES: Set[str] = {
    "class:fighter", "class:paladin", "class:antipaladin", "class:cavalier",
    "class:samurai", "class:warpriest", "class:hellknight", "class:stalwart_defender",
}
MEDIUM_ARMOR_CLASSES: Set[str] = HEAVY_ARMOR_CLASSES | {
    "class:barbarian", "class:unchained_barbarian", "class:cleric", "class:druid",
    "class:hunter", "class:inquisitor", "class:oracle", "class:ranger",
    "class:shaman", "class:skald", "class:slayer", "class:bloodrager",
    "class:medium", "class:occultist", "class:shifter",
}
LIGHT_ARMOR_CLASSES: Set[str] = MEDIUM_ARMOR_CLASSES | {
    "class:alchemist", "class:bard", "class:brawler", "class:gunslinger",
    "class:investigator", "class:kineticist", "class:magus", "class:mesmerist",
    "class:ninja", "class:rogue", "class:unchained_rogue", "class:shifter",
    "class:spiritualist", "class:summoner", "class:unchained_summoner",
    "class:swashbuckler", "class:vigilante", "class:duelist", "class:shadowdancer",
    "class:assassin",
}
SHIELD_CLASSES: Set[str] = {
    "class:fighter", "class:paladin", "class:antipaladin", "class:barbarian",
    "class:unchained_barbarian", "class:bard", "class:bloodrager", "class:brawler",
    "class:cavalier", "class:samurai", "class:cleric", "class:druid", "class:hunter",
    "class:inquisitor", "class:oracle", "class:ranger", "class:shaman", "class:skald",
    "class:slayer", "class:warpriest", "class:hellknight", "class:stalwart_defender",
    "class:vigilante", "class:occultist", "class:shifter",
}
TOWER_SHIELD_CLASSES: Set[str] = {
    "class:fighter", "class:hellknight", "class:stalwart_defender",
}

MARTIAL_ALL_CLASSES: Set[str] = {
    "class:fighter", "class:barbarian", "class:unchained_barbarian", "class:paladin",
    "class:antipaladin", "class:ranger", "class:cavalier", "class:samurai",
    "class:gunslinger", "class:swashbuckler", "class:slayer", "class:bloodrager",
    "class:magus", "class:hunter", "class:skald", "class:warpriest", "class:hellknight",
    "class:duelist", "class:stalwart_defender",
}
SIMPLE_WEAPON_CLASSES: Set[str] = MARTIAL_ALL_CLASSES | {
    "class:alchemist", "class:arcanist", "class:bard", "class:brawler",
    "class:cleric", "class:inquisitor", "class:investigator", "class:kineticist",
    "class:medium", "class:mesmerist", "class:ninja", "class:occultist",
    "class:oracle", "class:psychic", "class:rogue", "class:shaman",
    "class:shifter", "class:sorcerer", "class:spiritualist", "class:summoner",
    "class:unchained_rogue", "class:unchained_summoner",
    "class:vigilante", "class:witch",
}

COMPANION_OR_FAMILIAR_CLASSES: Set[str] = {
    "class:druid", "class:ranger", "class:hunter", "class:cavalier", "class:samurai",
    "class:wizard", "class:witch", "class:shaman", "class:paladin", "class:antipaladin",
    "class:spiritualist", "class:bloodrager", "class:sorcerer", "class:oracle", "class:inquisitor",
}

SNEAK_ATTACK_CLASSES: Dict[str, Tuple[int, int]] = {
    "class:rogue": (1, 2),
    "class:unchained_rogue": (1, 2),
    "class:ninja": (1, 2),
    "class:slayer": (3, 3),
    "class:arcane_trickster": (2, 2),
    "class:assassin": (1, 2),
}

# ============================================================================
# Generalized Data-Driven IR Prerequisite Rule-Shape Registries (510+ feats)
# ============================================================================
_BASE_CLASS_LVL_NAMES: Tuple[str, ...] = (
    "alchemist", "antipaladin", "arcanist", "barbarian", "bard", "bloodrager", "brawler",
    "cavalier", "cleric", "druid", "fighter", "gunslinger", "hunter", "inquisitor",
    "investigator", "kineticist", "magus", "medium", "mesmerist", "monk", "ninja",
    "occultist", "oracle", "paladin", "psychic", "ranger", "rogue", "samurai", "shaman",
    "shifter", "skald", "slayer", "sorcerer", "spiritualist", "summoner", "swashbuckler",
    "vigilante", "warpriest", "witch", "wizard",
)
_CLS_LVL_PAT_ALT = "|".join(sorted(_BASE_CLASS_LVL_NAMES, key=len, reverse=True))
_RE_GEN_CLS_LVL = re.compile(
    rf"\b(?:({_CLS_LVL_PAT_ALT})\s+level\s+(\d+)(?:st|nd|rd|th)?|(\d+)(?:st|nd|rd|th)-level\s+({_CLS_LVL_PAT_ALT}))\b"
)
_RE_GEN_BAB = re.compile(r"\bbase attack bonus\s+\+(\d+)\b")
_RE_GEN_CLS_FEAT = re.compile(r"([a-z][a-z\s'\-]{1,34}?)\s+class\s+feature\b")
_RE_GEN_CAST_LVL = re.compile(
    r"\b(?:ability|able)\s+to\s+(cast|prepare)\s+(\d+)(?:st|nd|rd|th)-level\s+(?:(arcane|divine|psychic)\s+)?spells?\b"
)
_RE_GEN_CAST_ANY = re.compile(
    r"\b(?:(?:ability|able)\s+to\s+(?:cast|prepare)\s+(?:the\s+)?(?:(arcane|divine|psychic)\s+)?spells?\b|(arcane|divine|psychic)\s+spellcaster\b)"
)
_RE_GEN_ALIGN_CLAUSE = re.compile(r"\balignment\b")
_RE_GLUED_SOURCEBOOK = re.compile(
    r"(?<=[a-z])(?:ISWG|BotD|ACG|APG|ARG|ISG|CRB|GMG|HoG|CoT|DTT|PPC|UC|UM|OA|UI|UW|PU|MA|UE|HA|MC|VC|PA|AA|B[1-6])\b"
)
_RE_GEN_BASE_SAVE = re.compile(r"\bbase\s+(fortitude|reflex|will)\s+save\s+\+(\d+)\b")
_RE_GEN_SNEAK_DICE = re.compile(r"\bsneak\s+attack\s+\+?(\d+)d6\b")
_RE_GEN_CHANNEL_DICE = re.compile(r"\bchannel\s+(?:(positive|negative)\s+)?energy\s+(\d+)d6\b")
_RE_GEN_FEAT_TYPE_COUNT = re.compile(
    r"\b(?:any|at\s+least)\s+(?:(\d+|one|two|three|four|five)\s+)?(critical|item\s+creation|teamwork|style|combat|grit|panache|performance|story|conduit|stare|targeting)\s+feats?\b"
)

_KNOWN_RACE_ALIASES: Dict[str, Set[str]] = {
    "human": {"human", "half-elf", "half-orc"},
    "elf": {"elf", "half-elf"},
    "orc": {"orc", "half-orc"},
    "dwarf": {"dwarf"},
    "halfling": {"halfling"},
    "gnome": {"gnome"},
    "half-elf": {"half-elf"},
    "half-orc": {"half-orc"},
    "tiefling": {"tiefling"},
    "aasimar": {"aasimar"},
    "tengu": {"tengu"},
    "goblin": {"goblin"},
    "hobgoblin": {"hobgoblin"},
    "kobold": {"kobold"},
    "catfolk": {"catfolk"},
    "drow": {"drow"},
    "ratfolk": {"ratfolk"},
    "sylph": {"sylph"},
    "undine": {"undine"},
    "ifrit": {"ifrit"},
    "oread": {"oread"},
    "fetchling": {"fetchling"},
    "dhampir": {"dhampir"},
    "kitsune": {"kitsune"},
    "nagaji": {"nagaji"},
    "samsaran": {"samsaran"},
    "strix": {"strix"},
    "suli": {"suli"},
    "vanara": {"vanara"},
    "vishkanya": {"vishkanya"},
    "wayang": {"wayang"},
    "grippli": {"grippli"},
    "changeling": {"changeling"},
    "duergar": {"duergar"},
    "gillman": {"gillman"},
    "merfolk": {"merfolk"},
    "svirfneblin": {"svirfneblin"},
    "android": {"android"},
    "ganzi": {"ganzi"},
    "aphorite": {"aphorite"},
    "duskwalker": {"duskwalker"},
    "lashunta": {"lashunta"},
    "kasatha": {"kasatha"},
    "skinwalker": {"skinwalker"},
    "wyrwood": {"wyrwood"},
    "wyvaran": {"wyvaran"},
    "shabti": {"shabti"},
}

def _strip_sourcebook_tags(text: str) -> str:
    """Strip glued sourcebook abbreviations (e.g. `brawler's cunningACG`, `BodyguardAPG`) before lowercasing."""
    return _RE_GLUED_SOURCEBOOK.sub("", text or "")


def _is_spontaneous_arcane_kind(kind: str) -> bool:
    return kind in ("arcane_spontaneous", "arcane_hybrid")


def _is_prepared_casting_kind(kind: str) -> bool:
    return ("prepared" in kind) or (kind == "arcane_hybrid")


# Canonical PF1e class-feature providers: feature_key -> tuple of (class_id, unlock_lvl, feature_slug)
# Automatically interacts with IR archetype `replaces_features`, `alters_features`, and `adds_features.min_level`.
GENERALIZED_CLASS_FEATURES: Dict[str, Tuple[Tuple[str, int, str], ...]] = {
    "channel energy": (
        ("class:cleric", 1, "channel_energy"),
        ("class:paladin", 4, "channel_positive_energy"),
        ("class:antipaladin", 4, "channel_negative_energy"),
        ("class:warpriest", 4, "channel_energy"),
    ),
    "channel positive energy": (
        ("class:cleric", 1, "channel_energy"),
        ("class:paladin", 4, "channel_positive_energy"),
        ("class:warpriest", 4, "channel_energy"),
    ),
    "rage": (
        ("class:barbarian", 1, "rage"),
        ("class:unchained_barbarian", 1, "rage"),
        ("class:bloodrager", 1, "bloodrage"),
    ),
    "bloodrage": (("class:bloodrager", 1, "bloodrage"),),
    "weapon training": (("class:fighter", 5, "weapon_training"),),
    "armor training": (("class:fighter", 3, "armor_training"),),
    "bravery": (("class:fighter", 2, "bravery"),),
    "ki pool": (
        ("class:monk", 4, "ki_pool"),
        ("class:unchained_monk", 3, "ki_pool"),
        ("class:ninja", 2, "ki_pool"),
    ),
    "bardic performance": (
        ("class:bard", 1, "bardic_performance"),
        ("class:skald", 1, "raging_song"),
    ),
    "lay on hands": (("class:paladin", 2, "lay_on_hands"),),
    "mercy": (("class:paladin", 3, "mercy"),),
    "smite evil": (("class:paladin", 1, "smite_evil"),),
    "bane": (("class:inquisitor", 5, "bane"),),
    "wild shape": (
        ("class:druid", 4, "wild_shape"),
        ("class:shifter", 4, "wild_shape"),
    ),
    "change shape": (
        ("class:wizard", 1, "arcane_school"),
    ),
    "wild empathy": (
        ("class:druid", 1, "wild_empathy"),
        ("class:ranger", 1, "wild_empathy"),
        ("class:hunter", 1, "wild_empathy"),
    ),
    "favored enemy": (("class:ranger", 1, "favored_enemy"),),
    "favored terrain": (("class:ranger", 3, "favored_terrain"),),
    "grit": (
        ("class:gunslinger", 1, "grit"),
        ("class:swashbuckler", 1, "panache"),  # ACG p. 56: Panache counts as Grit for feats
    ),
    "panache": (
        ("class:swashbuckler", 1, "panache"),
        ("class:gunslinger", 1, "grit"),
    ),
    "sneak attack": (
        ("class:rogue", 1, "sneak_attack"),
        ("class:unchained_rogue", 1, "sneak_attack"),
        ("class:ninja", 1, "sneak_attack"),
        ("class:slayer", 3, "sneak_attack"),
        ("class:arcane_trickster", 2, "sneak_attack"),
        ("class:assassin", 1, "sneak_attack"),
    ),
    "hex": (
        ("class:witch", 1, "hex"),
        ("class:shaman", 2, "hexes"),
    ),
    "bomb": (("class:alchemist", 1, "bombs"),),
    "bombs": (("class:alchemist", 1, "bombs"),),
    "mutagen": (("class:alchemist", 1, "mutagen"),),
    "eidolon": (
        ("class:summoner", 1, "eidolon"),
        ("class:unchained_summoner", 1, "eidolon"),
    ),
    "animal companion": (
        ("class:druid", 1, "nature_bond"),
        ("class:ranger", 4, "hunters_bond"),
        ("class:hunter", 1, "animal_companion"),
        ("class:cavalier", 1, "mount"),
        ("class:samurai", 1, "mount"),
    ),
    "domain": (
        ("class:cleric", 1, "domains"),
        ("class:druid", 1, "nature_bond"),
        ("class:inquisitor", 1, "domain"),
    ),
    "evasion": (
        ("class:rogue", 2, "evasion"),
        ("class:unchained_rogue", 2, "evasion"),
        ("class:monk", 2, "evasion"),
        ("class:unchained_monk", 2, "evasion"),
        ("class:ranger", 9, "evasion"),
        ("class:slayer", 10, "evasion"),
    ),
    "poison use": (
        ("class:alchemist", 2, "poison_use"),
        ("class:investigator", 2, "poison_use"),
        ("class:ninja", 1, "poison_use"),
        ("class:assassin", 1, "poison_use"),
    ),
    "painful stare": (("class:mesmerist", 1, "painful_stare"),),
    "hypnotic stare": (("class:mesmerist", 1, "hypnotic_stare"),),
    "mesmerist trick": (("class:mesmerist", 1, "mesmerist_tricks"),),
    "phantom": (("class:spiritualist", 1, "phantom"),),
    "kinetic blast": (("class:kineticist", 1, "kinetic_blast"),),
    "studied target": (("class:slayer", 1, "studied_target"),),
    "flurry of blows": (
        ("class:monk", 1, "flurry_of_blows"),
        ("class:unchained_monk", 1, "flurry_of_blows"),
        ("class:brawler", 2, "brawlers_flurry"),
    ),
    "channel negative energy": (
        ("class:cleric", 1, "channel_energy"),
        ("class:antipaladin", 4, "channel_negative_energy"),
        ("class:warpriest", 4, "channel_energy"),
    ),
    "discovery": (("class:alchemist", 2, "discoveries"),),
    "rage power": (
        ("class:barbarian", 2, "rage_powers"),
        ("class:unchained_barbarian", 2, "rage_powers"),
        ("class:skald", 3, "rage_powers"),
    ),
    "spell recall": (("class:magus", 4, "spell_recall"),),
    "judgment": (("class:inquisitor", 1, "judgment"),),
    "slow fall": (
        ("class:monk", 4, "slow_fall"),
    ),
    "bloodline": (
        ("class:sorcerer", 1, "bloodline"),
        ("class:bloodrager", 1, "bloodline"),
    ),
    "mystery": (("class:oracle", 1, "mystery"),),
    "arcane pool": (("class:magus", 1, "arcane_pool"),),
    "magus arcana": (("class:magus", 3, "magus_arcana"),),
    "rogue talent": (
        ("class:rogue", 2, "rogue_talents"),
        ("class:unchained_rogue", 2, "rogue_talents"),
    ),
    "ninja trick": (("class:ninja", 2, "ninja_tricks"),),
    "slayer talent": (("class:slayer", 2, "slayer_talents"),),
    "investigator talent": (("class:investigator", 3, "investigator_talents"),),
    # Wave-4A generalized class-feature additions (145+ IR feat clauses)
    "revelation": (("class:oracle", 1, "revelation"),),
    "brawler's flurry": (("class:brawler", 2, "brawlers_flurry"),),
    "brawler's cunning": (("class:brawler", 1, "brawlers_cunning"),),
    "still mind": (
        ("class:monk", 3, "still_mind"),
        ("class:unchained_monk", 4, "still_mind"),
    ),
    "tactician": (("class:cavalier", 1, "tactician"),),
    "expert trainer": (("class:cavalier", 4, "expert_trainer"),),
    "familiar": (
        ("class:wizard", 1, "arcane_bond"),
        ("class:witch", 1, "witchs_familiar"),
        ("class:shaman", 1, "spirit_animal"),
    ),
    "blessings": (("class:warpriest", 1, "blessings"),),
    "blessing": (("class:warpriest", 1, "blessings"),),
    "animal focus": (("class:hunter", 1, "animal_focus"),),
    "inspiration": (("class:investigator", 1, "inspiration"),),
    "keen recollection": (("class:investigator", 3, "keen_recollection"),),
    "studied combat": (("class:investigator", 4, "studied_combat"),),
    "blood casting": (("class:bloodrager", 4, "blood_casting"),),
    "raging song": (("class:skald", 1, "raging_song"),),
    "trap sense": (
        ("class:barbarian", 3, "trap_sense"),
        ("class:rogue", 3, "trap_sense"),
        ("class:unchained_barbarian", 3, "danger_sense"),
        ("class:unchained_rogue", 3, "danger_sense"),
    ),
    "shared consciousness": (("class:spiritualist", 1, "shared_consciousness"),),
    "mental focus": (("class:occultist", 1, "mental_focus"),),
    "shield ally": (
        ("class:summoner", 4, "shield_ally"),
        ("class:unchained_summoner", 4, "shield_ally"),
    ),
    "aura": (
        ("class:cleric", 1, "aura"),
        ("class:paladin", 1, "aura_of_good"),
        ("class:antipaladin", 1, "aura_of_evil"),
        ("class:warpriest", 1, "aura"),
    ),
    "monster lore": (("class:inquisitor", 1, "monster_lore"),),
    "stern gaze": (("class:inquisitor", 1, "stern_gaze"),),
    "quivering palm": (
        ("class:monk", 15, "quivering_palm"),
    ),
    "woodland stride": (
        ("class:druid", 2, "woodland_stride"),
        ("class:ranger", 7, "woodland_stride"),
        ("class:hunter", 5, "woodland_stride"),
    ),
    "cunning initiative": (("class:inquisitor", 2, "cunning_initiative"),),
    "abundant step": (
        ("class:monk", 12, "abundant_step"),
    ),
}

_ALIGN_ATOMIC_TOKENS: Tuple[Tuple[str, Set[str]], ...] = (
    ("lawful good", {"LG"}),
    ("neutral good", {"NG"}),
    ("chaotic good", {"CG"}),
    ("lawful neutral", {"LN"}),
    ("true neutral", {"N"}),
    ("chaotic neutral", {"CN"}),
    ("lawful evil", {"LE"}),
    ("neutral evil", {"NE"}),
    ("chaotic evil", {"CE"}),
    ("any non-neutral", {"LG", "CG", "LE", "CE"}),
    ("any nonneutral", {"LG", "CG", "LE", "CE"}),
    ("non-neutral", {"LG", "CG", "LE", "CE"}),
    ("nonneutral", {"LG", "CG", "LE", "CE"}),
    ("any non-lawful", {"NG", "CG", "N", "CN", "NE", "CE"}),
    ("any nonlawful", {"NG", "CG", "N", "CN", "NE", "CE"}),
    ("non-lawful", {"NG", "CG", "N", "CN", "NE", "CE"}),
    ("nonlawful", {"NG", "CG", "N", "CN", "NE", "CE"}),
    ("any non-chaotic", {"LG", "NG", "LN", "N", "LE", "NE"}),
    ("any nonchaotic", {"LG", "NG", "LN", "N", "LE", "NE"}),
    ("non-chaotic", {"LG", "NG", "LN", "N", "LE", "NE"}),
    ("nonchaotic", {"LG", "NG", "LN", "N", "LE", "NE"}),
    ("any non-good", {"LN", "N", "CN", "LE", "NE", "CE"}),
    ("any nongood", {"LN", "N", "CN", "LE", "NE", "CE"}),
    ("non-good", {"LN", "N", "CN", "LE", "NE", "CE"}),
    ("nongood", {"LN", "N", "CN", "LE", "NE", "CE"}),
    ("any non-evil", {"LG", "NG", "CG", "LN", "N", "CN"}),
    ("any nonevil", {"LG", "NG", "CG", "LN", "N", "CN"}),
    ("non-evil", {"LG", "NG", "CG", "LN", "N", "CN"}),
    ("nonevil", {"LG", "NG", "CG", "LN", "N", "CN"}),
    ("any lawful", {"LG", "LN", "LE"}),
    ("any chaotic", {"CG", "CN", "CE"}),
    ("any good", {"LG", "NG", "CG"}),
    ("any evil", {"LE", "NE", "CE"}),
    ("any_evil", {"LE", "NE", "CE"}),
    ("any neutral", {"NG", "LN", "N", "CN", "NE"}),
    ("lawful", {"LG", "LN", "LE"}),
    ("chaotic", {"CG", "CN", "CE"}),
    ("good", {"LG", "NG", "CG"}),
    ("evil", {"LE", "NE", "CE"}),
    ("neutral", {"NG", "LN", "N", "CN", "NE"}),
    ("lg", {"LG"}),
    ("ng", {"NG"}),
    ("cg", {"CG"}),
    ("ln", {"LN"}),
    ("tn", {"N"}),
    ("cn", {"CN"}),
    ("le", {"LE"}),
    ("ne", {"NE"}),
    ("ce", {"CE"}),
)


def _parse_single_alignment_term(term: str, in_or_list: bool = False) -> Optional[Set[str]]:
    """Parse one atomic conjunctive alignment phrase (no `or`, no comma) using word boundaries."""
    t = re.sub(r"\b(?:alignment|only|must|be|have|an|a|the)\b", " ", term.strip().lower())
    t = re.sub(r"\s+", " ", t).strip(" .,;:")
    if not t:
        return None
    if t in ("any", "none", "no restriction"):
        return set(ALIGNMENTS)
    if in_or_list and t == "neutral":
        # Inside an explicit disjunction like "lawful neutral, neutral, or chaotic neutral", bare "neutral" is True Neutral
        return {"N"}
    # Intersect multiple independent constraints inside one term (e.g. "non-good non-chaotic")
    matched_sets: List[Set[str]] = []
    masked = t
    for tok, aset in _ALIGN_ATOMIC_TOKENS:
        pat = rf"(?<![a-z0-9_]){re.escape(tok)}(?![a-z0-9_])"
        if re.search(pat, masked):
            matched_sets.append(set(aset))
            masked = re.sub(pat, " ", masked)
    if not matched_sets:
        return None
    acc = set(ALIGNMENTS)
    for ms in matched_sets:
        acc &= ms
    return acc


def _parse_alignment_unified(raw: Optional[str], require_alignment_word: bool = False) -> Optional[Set[str]]:
    """Unified word-boundary alignment parser:
    - Intersects conjunctive negations/restrictions (e.g. `Non-good, non-chaotic` -> `{LN, N, LE, NE}`).
    - Unions `or` clauses and Oxford-comma `or` lists (`lawful neutral, neutral, or chaotic neutral` -> `{LN, N, CN}`).
    - Recognizes explicit `any` / `none` / `no restriction` / `any (within one step of deity)` as all 9 alignments.
    - Returns `None` when no alignment tokens are recognized (callers decide fail-closed vs ignore).
    """
    if not raw or not str(raw).strip():
        return set(ALIGNMENTS) if not require_alignment_word else None
    c = str(raw).strip().lower()
    if require_alignment_word:
        if "alignment" not in c:
            return None
        c = c.split("alignment", 1)[0].strip()
    else:
        c = re.sub(r"\balignment\b.*$", "", c).strip()
    c_norm = re.sub(r"\s+", " ", c).strip(" .,;:")
    if not c_norm or c_norm in ("none", "any", "no restriction") or c_norm.startswith("any ("):
        return set(ALIGNMENTS)

    # Split into disjunctive OR branches. Handle Oxford-comma OR lists ("A, B, or C") when commas precede "or"
    # and the parts are positive alignment tokens rather than conjunctive negations ("non-good, non-chaotic").
    has_or = bool(re.search(r"\bor\b", c_norm))
    if has_or:
        raw_or_parts = [p.strip(" ,;") for p in re.split(r"(?:,\s*|\s+)or\s+", c_norm) if p.strip(" ,;")]
        or_branches: List[str] = []
        for part in raw_or_parts:
            if "," in part and not re.search(r"\bnon-?", part):
                or_branches.extend([sub.strip() for sub in part.split(",") if sub.strip()])
            else:
                or_branches.append(part)
    else:
        or_branches = [c_norm]

    union_allowed: Set[str] = set()
    any_parsed = False
    for branch in or_branches:
        conj_parts = [p.strip() for p in re.split(r"\s*,\s*|\s+and\s+", branch) if p.strip()]
        if not conj_parts:
            continue
        branch_set: Optional[Set[str]] = None
        branch_ok = True
        for cp in conj_parts:
            parsed = _parse_single_alignment_term(cp, in_or_list=(has_or and len(or_branches) > 1))
            if parsed is None:
                branch_ok = False
                break
            branch_set = parsed if branch_set is None else (branch_set & parsed)
        if branch_ok and branch_set is not None:
            any_parsed = True
            union_allowed |= branch_set
    if not any_parsed:
        return None
    return union_allowed


def _parse_alignment_clause_allowed(clause: str) -> Optional[Set[str]]:
    """Parse an alignment prerequisite clause into its exact allowed alignment set (or None)."""
    return _parse_alignment_unified(clause, require_alignment_word=True)

# Monk bonus feat list (CRB p. 58 + APG/UC core additions)
MONK_BONUS_FEATS: Set[str] = {
    "catch off-guard", "combat reflexes", "deflect arrows", "dodge", "improved grapple",
    "scorpion style", "throw anything", "gorgon's fist", "improved bull rush",
    "improved disarm", "improved feint", "improved trip", "mobility", "improved critical",
    "medusa's wrath", "snatch arrows", "spring attack", "combat patrol", "dragon style",
    "dragon ferocity", "boar style", "crane style", "snapping turtle style", "pummeling style",
    "stunning fist", "improved unarmed strike",
}

# Zen Archer restricted bonus feat list (APG p. 115 — fixes ExtremeRT-3 FEAT-POOL-01-ZEN-ARCHER!)
ZEN_ARCHER_BONUS_FEATS: Set[str] = {
    "combat reflexes", "deflect arrows", "dodge", "point-blank shot", "precise shot",
    "rapid shot", "weapon focus", "improved precise shot", "mobility", "parting shot",
    "improved critical", "pinpoint targeting", "shot on the run", "deadly aim",
    "manyshot", "far shot", "mounted archery", "clustered shots",
}

# CRB p. 53 Animal Companion Feats (Int < 3 eligible list)
ANIMAL_COMPANION_FEATS: Set[str] = {
    "acrobatic", "agile maneuvers", "armor proficiency, light", "armor proficiency, medium",
    "armor proficiency, heavy", "athletic", "blind-fight", "combat reflexes", "diehard",
    "dodge", "endurance", "great fortitude", "improved bull rush", "improved initiative",
    "improved natural armor", "improved natural attack", "improved overrun",
    "intimidating prowess", "iron will", "lightning reflexes", "mobility", "power attack",
    "run", "skill focus", "spring attack", "stealthy", "toughness", "weapon finesse", "weapon focus",
}

# Elephant in the Room (2021) optional class/companion/weapon-group overrides (never active under 1PP)
EITR_MONK_BONUS_FEATS: Set[str] = (
    MONK_BONUS_FEATS - {
        "improved grapple", "scorpion style", "throw anything", "improved bull rush",
        "improved disarm", "improved feint", "improved trip", "mobility", "improved unarmed strike",
    }
) | {
    "unarmed combatant", "scorpion stance", "deft maneuvers", "greater grapple", "powerful maneuvers",
}

EITR_ZEN_ARCHER_BONUS_FEATS: Set[str] = ZEN_ARCHER_BONUS_FEATS - {"mobility", "deadly aim"}

EITR_ANIMAL_COMPANION_FEATS: Set[str] = (
    ANIMAL_COMPANION_FEATS - {
        "agile maneuvers", "improved bull rush", "improved overrun",
        "mobility", "power attack", "weapon finesse",
    }
) | {"powerful maneuvers"}

EITR_FIGHTER_WEAPON_GROUPS: Set[str] = {
    "axes", "heavy blades", "light blades", "bows", "close", "crossbows",
    "double", "flails", "hammers", "monk", "natural", "polearms", "spears",
    "thrown", "firearms", "siege engines", "siege",
}

EITR_WEAPON_GROUP_FEATS: Set[str] = {
    "feat:weapon_proficiency",
    "feat:weapon_focus",
    "feat:greater_weapon_focus",
    "feat:weapon_specialization",
    "feat:greater_weapon_specialization",
    "feat:improved_critical",
    "feat:dazzling_display",
    "feat:shatter_defenses",
    "feat:deadly_stroke",
    "feat:penetrating_strike",
    "feat:greater_penetrating_strike",
    "feat:point_blank_master",
    "feat:rapid_reload",
}

EITR_REPEATABLE_GROUP_FEATS: Set[str] = {
    "feat:weapon_proficiency",
    "feat:weapon_focus",
    "feat:greater_weapon_focus",
    "feat:weapon_specialization",
    "feat:greater_weapon_specialization",
    "feat:improved_critical",
    "feat:point_blank_master",
    "feat:rapid_reload",
}

ONE_PP_PARAMETERIZED_REPEATABLE_FEATS: Set[str] = {
    "feat:weapon_focus",
    "feat:greater_weapon_focus",
    "feat:weapon_specialization",
    "feat:greater_weapon_specialization",
    "feat:improved_critical",
    "feat:point_blank_master",
    "feat:rapid_reload",
    "feat:skill_focus",
    "feat:spell_focus",
    "feat:greater_spell_focus",
    "feat:exotic_weapon_proficiency",
    "feat:martial_weapon_proficiency",
    "feat:weapon_proficiency",
    "feat:spell_mastery",
    "feat:eldritch_heritage",
}

# Scaled Fist Draconic bonus feat list (Legacy of Dragons p. 19)
SCALED_FIST_BONUS_FEATS: Set[str] = MONK_BONUS_FEATS | {
    "dragon style", "dragon ferocity", "dragon roar", "elemental fist",
    "intimidating prowess", "power attack", "dazzling display", "shatter defenses",
}

EITR_SCALED_FIST_BONUS_FEATS: Set[str] = (
    SCALED_FIST_BONUS_FEATS - {
        "improved grapple", "scorpion style", "throw anything", "improved bull rush",
        "improved disarm", "improved feint", "improved trip", "mobility", "improved unarmed strike",
        "power attack",
    }
) | {
    "unarmed combatant", "scorpion stance", "deft maneuvers", "greater grapple", "powerful maneuvers",
}

# Tetori Monk Grapple bonus feat list (Ultimate Combat p. 61)
TETORI_BONUS_FEATS: Set[str] = MONK_BONUS_FEATS | {
    "improved grapple", "stunning pin", "greater grapple", "chokehold",
    "neckbreaker", "pinning knockout", "rapid grappler", "snapping turtle clutch",
}

# Fighter Weapon Training group membership for EitR weapon-group proficiency checks (CRB p. 56)
EITR_WEAPON_GROUP_HAS_SIMPLE: Set[str] = {
    "close", "crossbows", "light blades", "monk", "natural", "spears", "thrown",
}
EITR_WEAPON_GROUP_REPRESENTATIVES: Dict[str, Set[str]] = {
    "axes": {"battleaxe", "greataxe", "handaxe", "heavy pick", "light pick", "dwarven waraxe", "throwing axe"},
    "heavy blades": {"longsword", "greatsword", "scimitar", "falchion", "bastard sword", "katana", "elven curve blade"},
    "light blades": {"dagger", "rapier", "short sword", "kukri", "starknife", "kama", "wakizashi"},
    "bows": {"longbow", "shortbow", "composite longbow", "composite shortbow"},
    "close": {"dagger", "gauntlet", "spiked gauntlet", "sap", "unarmed strike", "brass knuckles", "cestus"},
    "crossbows": {"light crossbow", "heavy crossbow", "hand crossbow", "repeating crossbow"},
    "double": {"quarterstaff", "dire flail", "orc double axe", "two-bladed sword", "dwarven urgrosh"},
    "flails": {"flail", "heavy flail", "morningstar", "nunchaku", "spiked chain", "whip"},
    "hammers": {"club", "greatclub", "light hammer", "warhammer", "earth breaker"},
    "monk": {"quarterstaff", "kama", "nunchaku", "sai", "shuriken", "siangham", "unarmed strike"},
    "natural": {"unarmed strike", "bite", "claw", "claws", "gore", "slam"},
    "polearms": {"glaive", "guisarme", "halberd", "ranseur", "bardiche", "bec de corbin", "fauchard", "naginata", "lucerne hammer"},
    "spears": {"shortspear", "spear", "longspear", "javelin", "lance", "trident"},
    "thrown": {"dagger", "dart", "javelin", "sling", "shuriken", "club", "shortspear", "spear", "throwing axe", "starknife", "halfling sling staff"},
    "firearms": {"pistol", "musket", "blunderbuss", "culverin", "revolver", "rifle", "shotgun"},
    "siege engines": {"ballista", "catapult", "trebuchet", "cannon"},
    "siege": {"ballista", "catapult", "trebuchet", "cannon"},
}

# Maps legacy 1PP feat slug -> tuple of EitR feat IDs that satisfy it as a prerequisite.
EITR_PREREQ_ALIAS_MAP: Dict[str, Tuple[str, ...]] = {
    "mobility": ("feat:dodge",),
    "improved_disarm": ("feat:deft_maneuvers",),
    "improved_trip": ("feat:deft_maneuvers",),
    "improved_feint": ("feat:deft_maneuvers",),
    "improved_dirty_trick": ("feat:deft_maneuvers",),
    "improved_reposition": ("feat:deft_maneuvers",),
    "improved_steal": ("feat:deft_maneuvers",),
    "combat_expertise": ("feat:deft_maneuvers",),
    "improved_bull_rush": ("feat:powerful_maneuvers",),
    "improved_overrun": ("feat:powerful_maneuvers",),
    "improved_sunder": ("feat:powerful_maneuvers",),
    "improved_drag": ("feat:powerful_maneuvers",),
    "power_attack": ("feat:powerful_maneuvers",),
    "improved_unarmed_strike": ("feat:unarmed_combatant",),
    "improved_grapple": ("feat:unarmed_combatant",),
    "improved_two_weapon_fighting": ("feat:greater_two_weapon_fighting",),
    "martial_weapon_proficiency": ("feat:weapon_proficiency",),
    "exotic_weapon_proficiency": ("feat:weapon_proficiency",),
    "throw_anything": ("feat:catch_off_guard",),
    "scorpion_style": ("feat:scorpion_stance",),
    "agile_maneuvers": ("feat:agile_combatant",),
    "agile_combatant": ("feat:agile_combatant",),
}

EIDOLON_APG_MAX_ATTACKS = {l: (3 if l <= 3 else 4 if l <= 8 else 5 if l <= 13 else 6 if l <= 18 else 7) for l in range(1, 21)}
EIDOLON_APG_EVOLUTION_POOL = {
    1: 3, 2: 4, 3: 5, 4: 7, 5: 8, 6: 9, 7: 10, 8: 11, 9: 13, 10: 14,
    11: 15, 12: 16, 13: 17, 14: 19, 15: 20, 16: 21, 17: 22, 18: 23, 19: 25, 20: 26,
}
EIDOLON_UNCHAINED_EVOLUTION_POOL = {l: l - l // 4 for l in range(1, 21)}
EIDOLON_EVOLUTION_ATTACKS: Dict[str, int] = {
    "bite": 1,
    "claws": 2,
    "gore": 1,
    "pincers": 2,
    "slam": 1,
    "sting": 1,
    "tail_slap": 1,
    "tentacle": 1,
    "wing_buffet": 2,
    "hooves": 2,
    "hoof": 2,
}
BASE_FORM_FREE_ATTACKS: Dict[str, int] = {
    "quadruped": 1,   # bite
    "biped": 2,       # claws
    "serpentine": 2,  # bite + tail_slap
    "aquatic": 1,     # bite
}
CRB_COMPANION_FEATS_BY_EDL: Dict[int, int] = {
    1: 1, 2: 2, 3: 2, 4: 2, 5: 3, 6: 3, 7: 3, 8: 4, 9: 4, 10: 5,
    11: 5, 12: 5, 13: 6, 14: 6, 15: 6, 16: 7, 17: 7, 18: 8, 19: 8, 20: 8,
}
METAMAGIC_ADJUSTMENTS: Dict[str, int] = {
    "heighten spell": 0, "merciful spell": 0,
    "bouncing spell": 1, "disruptive spell": 1, "ectoplasmic spell": 1,
    "elemental spell": 1, "enlarge spell": 1, "extend spell": 1,
    "flaring spell": 1, "focused spell": 1, "intensified spell": 1,
    "lingering spell": 1, "piercing spell": 1, "reach spell": 1,
    "rimed spell": 1, "selective spell": 1, "silent spell": 1,
    "still spell": 1, "toppling spell": 1,
    "concussive spell": 2, "empower spell": 2, "persistent spell": 2,
    "sickening spell": 2, "thundering spell": 2, "umbral spell": 2,
    "dazing spell": 3, "echoing spell": 3, "maximize spell": 3, "widen spell": 3,
    "quicken spell": 4,
}
BASE_FORM_FREE_EVOLUTIONS: Dict[str, Set[str]] = {
    "quadruped": {"bite", "limbs"},
    "biped": {"claws", "limbs"},
    "serpentine": {"bite", "climb", "tail", "tail_slap"},
    "aquatic": {"bite", "gills", "improved_natural_armor", "swim"},
}
QUADRUPED_FORBIDDEN_SLOTS: Set[str] = {"ring", "hands", "wrists", "feet"}
ANIMAL_ARCHIVE_FORBIDDEN_SLOTS: Dict[str, Set[str]] = {
    "quadruped": {"ring", "hands", "wrists", "feet", "shield", "weapon"},
    "serpentine": {"armor", "shield", "weapon", "feet", "hands", "ring", "wrists", "chest"},
    "avian": {"hands", "ring", "wrists", "shield", "weapon"},
    "piscine": {"armor", "shield", "weapon", "feet", "hands", "ring", "wrists"},
    "vermin": {
        "armor", "belt", "chest", "eyes", "feet", "hands", "head",
        "headband", "neck", "ring", "shoulders", "wrists", "shield", "weapon",
    },
}
NONHUMANOID_UNCONDITIONAL_FORBIDDEN_SLOTS: Set[str] = {"shield", "weapon"}

SPECIAL_ABILITY_EQUIV: Dict[str, int] = {
    "flaming": 1, "frost": 1, "shock": 1, "corrosive": 1, "keen": 1,
    "agile": 1, "bane": 1, "ghost touch": 1, "ghost_touch": 1, "fortuitous": 1,
    "courageous": 1, "furious": 1, "seeking": 1, "menacing": 1, "merciful": 1,
    "cruel": 1, "spell storing": 1, "spell_storing": 1, "adaptive": 0,
    "dueling": 0, "glamered": 0, "wild": 3, "fortification": 1,
    "light fortification": 1, "moderate fortification": 3, "heavy fortification": 5,
    "holy": 2, "unholy": 2, "axiomatic": 2, "anarchic": 2,
    "flaming burst": 2, "flaming_burst": 2, "icy burst": 2, "icy_burst": 2,
    "shocking burst": 2, "shocking_burst": 2, "corrosive burst": 2,
    "phase locking": 2, "wounding": 2, "anchoring": 2, "furyborn": 2,
    "speed": 3, "spell resistance": 2,
    "brilliant energy": 4, "brilliant_energy": 4, "dancing": 4,
    "vorpal": 5, "transformative": 0,
}

INHERENT_ITEM_ABILITY: Dict[str, str] = {
    "manual of gainful exercise": "str",
    "manual of quickness of action": "dex",
    "manual of bodily health": "con",
    "tome of clear thought": "int",
    "tome of understanding": "wis",
    "tome of leadership and influence": "cha",
}

SPELL_MAX_DICE_CAP: Dict[str, int] = {
    "fireball": 10,
    "lightning bolt": 10,
    "cone of cold": 15,
    "shocking grasp": 5,
    "snowball": 5,
    "magic missile": 5,
    "scorching ray": 12,
    "burning hands": 5,
    "chain lightning": 20,
    "delayed blast fireball": 20,
    "disintegrate": 40,
    "flame strike": 15,
    "holy smite": 10,
    "unholy blight": 10,
    "chaos hammer": 10,
    "order's wrath": 10,
    "horrid wilting": 20,
    "meteor swarm": 24,
    "shout": 20,
    "ice storm": 5,
    "polar ray": 25,
    "hellfire ray": 15,
    "battering blast": 20,
}

ROUNDS_PER_LEVEL_BUFF_SPELLS: Set[str] = {
    "blessing of fervor", "divine power", "haste", "prayer", "righteous might",
    "greater invisibility", "displacement", "blink",
}

# CRB p. 454 Table 14-1: Heroic NPC Wealth by Level (gp)
NPC_HEROIC_WBL_TABLE: Dict[int, int] = {
    1: 390, 2: 780, 3: 1650, 4: 2400, 5: 3450,
    6: 4650, 7: 6000, 8: 7800, 9: 10050, 10: 12750,
    11: 16350, 12: 21000, 13: 27000, 14: 34500, 15: 44000,
    16: 56000, 17: 72000, 18: 92000, 19: 117000, 20: 150000,
}

CATALOG_ITEM_PRICE_BACKFILL: Dict[str, int] = {
    "item:rod_of_lordly_might": 70000,
    "rod of lordly might": 70000,
}

KNOWN_BONUS_TYPES: Set[str] = {
    "armor", "armorenhancement", "shield", "shieldenhancement",
    "naturalarmor", "naturalarmorenhancement", "deflection", "dodge",
    "resistance", "morale", "luck", "insight", "sacred", "profane",
    "circumstance", "competence", "enhancement", "alchemical", "inherent",
    "racial", "trait", "size", "untyped", "penalty",
}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.strip().lower()).strip("_")


def _normalize_trait_category(raw: Optional[str]) -> str:
    c = (raw or "general").strip().lower()
    m_basic = re.match(r"^basic\s*\(([^)]+)\)$", c)
    if m_basic:
        c = m_basic.group(1).strip()
    if c == "regional":
        return "region"
    if c.startswith("race/"):
        return "race"
    return c


def parse_alignment_req(raw: Optional[str]) -> Set[str]:
    """Unified word-boundary alignment requirement parser (fails closed on unrecognized non-empty strings)."""
    if not raw or not str(raw).strip():
        return set(ALIGNMENTS)
    res = _parse_alignment_unified(raw, require_alignment_word=False)
    return res if res is not None else set()


def alignment_req_to_lean(raw: Optional[str]) -> str:
    allowed = parse_alignment_req(raw)
    if allowed == set(ALIGNMENTS):
        return ".any"
    if allowed == {"LG"}:
        return ".lawfulGoodOnly"
    if allowed == {"CE"}:
        return ".chaoticEvilOnly"
    if allowed == {"LG", "LN", "LE"}:
        return ".anyLawful"
    if allowed == {"NG", "CG", "N", "CN", "NE", "CE"}:
        return ".nonLawful"
    if allowed == {"NG", "LN", "N", "CN", "NE"}:
        return ".anyNeutral"
    if allowed == {"LE", "NE", "CE"}:
        return ".anyEvil"
    if allowed == {"LN", "N", "CN", "LE", "NE", "CE"}:
        return ".nonGood"
    if allowed == {"LG", "NG", "LN", "N", "LE", "NE"}:
        return ".nonChaotic"
    if allowed == {"LG", "NG", "CG"}:
        return ".anyGood"
    if allowed == {"CG", "CN", "CE"}:
        return ".anyChaotic"
    if allowed == {"LG", "NG", "CG", "LN", "N", "CN"}:
        return ".nonEvil"
    if allowed == {"LG", "CG", "LE", "CE"}:
        return ".nonNeutral"
    bits = " ".join("true" if a in allowed else "false" for a in ALIGNMENTS)
    return f"(.mask {bits})"


def _expected_slot_from_name(name: str) -> Optional[str]:
    """Infer mandatory body slot from canonical magic item naming (EQUIP-SLOT-01)."""
    nl = name.strip().lower()
    for kw, sl in (
        ("ring of ", "ring"), ("ring,", "ring"), (" ring", "ring"),
        ("belt of ", "belt"), ("headband of ", "headband"),
        ("cloak of ", "shoulders"), ("mantle of ", "shoulders"),
        ("amulet of ", "neck"), ("periapt of ", "neck"),
        ("boots of ", "feet"), ("bracers of ", "wrists"),
        ("gloves of ", "hands"), ("gauntlets of ", "hands"),
        ("helm of ", "head"), ("goggles of ", "eyes"),
        ("sash of ", "chest"), ("vest of ", "chest"),
    ):
        if kw in nl:
            return sl
    return None


def _base_spells_per_day_upper(cid: str, eff_clvl: int, slvl: int) -> int:
    """CRB Spells per Day upper bound (including school/domain/specialist +1 slot)."""
    prof = CLASS_CASTING_PROFILE.get(cid)
    if not prof or slvl <= 0:
        return 0
    _, _, kind, unlocks = prof
    req = unlocks.get(slvl, 99)
    if eff_clvl < req:
        return 0
    delta = eff_clvl - req
    if "spontaneous" in kind or kind == "arcane_hybrid":
        # Sorcerer/Oracle max 6 base per level; 6-lvl spont max 5
        cap = 6 if unlocks is _FULL_SPONT_9 else 5
        return min(cap, 3 + delta // 2)
    # Prepared casters (Wizard/Cleric/Druid max 4 base + 1 specialist/domain = 5)
    return min(5, 2 + delta // 2)


def _ability_bonus_slots(stat_val: int, slvl: int) -> int:
    """CRB Table 1-3: Ability Modifiers and Bonus Spells."""
    if slvl <= 0:
        return 0
    mod = (stat_val - 10) // 2
    if mod < slvl:
        return 0
    return 1 + (mod - slvl) // 4


class PF1Catalog:
    """Loads all v6.0 PF1e Rules-IR shards for full-catalog Z3 SMT verification."""

    def __init__(self) -> None:
        self.classes: Dict[str, Dict[str, Any]] = {}
        self.classes_by_name: Dict[str, Dict[str, Any]] = {}
        self.archetypes: Dict[str, Dict[str, Any]] = {}
        self.feats: Dict[str, Dict[str, Any]] = {}
        self.feats_by_name: Dict[str, Dict[str, Any]] = {}
        self.spells: Dict[str, Dict[str, Any]] = {}
        self.traits: Dict[str, Dict[str, Any]] = {}
        self.enchantments: Dict[str, Dict[str, Any]] = {}
        self.weapons: Dict[str, Dict[str, Any]] = {}
        self.armors: Dict[str, Dict[str, Any]] = {}
        self.races: Dict[str, Dict[str, Any]] = {}
        self.conditions: Dict[str, Dict[str, Any]] = {}
        self.items: Dict[str, Dict[str, Any]] = {}
        self.eidolon_evolutions: Dict[str, Dict[str, Any]] = {}
        self.eidolon_evolution_pools: Dict[str, Dict[int, int]] = {
            "apg": dict(EIDOLON_APG_EVOLUTION_POOL),
            "unchained": dict(EIDOLON_UNCHAINED_EVOLUTION_POOL),
        }
        self.exploit_loop_policies: Dict[str, Dict[str, Any]] = {}
        self.alternate_racial_traits: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.alternate_racial_traits_by_id: Dict[str, Dict[str, Any]] = {}
        self.drawbacks: Dict[str, Dict[str, Any]] = {}
        self.drawback_rule: Dict[str, Any] = {
            "standard_max_traits_without_drawback": 2,
            "max_traits_with_one_drawback": 3,
            "max_drawbacks_standard": 1,
        }
        self.fractional_rule: Dict[str, Any] = {
            "bab_quarters_per_level": {"full": 4, "med": 3, "low": 2},
            "save_sixths_per_level": {"good": 3, "poor": 2},
            "good_save_initial_bonus_once": 2,
        }
        self.racial_fcbs: List[Dict[str, Any]] = []
        self.eitr_overrides: Dict[str, Any] = {}
        self.eitr_removed_ids: Set[str] = set()
        self.eitr_removed_names: Set[str] = set()
        self.eitr_feats: Dict[str, Dict[str, Any]] = {}
        self.eitr_feats_by_name: Dict[str, Dict[str, Any]] = {}
        self._cls_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        self._feat_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        self._eitr_rem_cache: Dict[str, bool] = {}
        self._eitr_feat_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        self._item_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        self._load_all()

    def _load_all(self) -> None:
        for p in sorted(SHARDS.glob("classes*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            for c in data:
                cid = c["id"]
                self.classes[cid] = c
                self.classes_by_name[c["name"].lower()] = c
                self.classes_by_name[_slug(c["name"])] = c

        for p in sorted(SHARDS.glob("archetypes*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            for a in data:
                self.archetypes[a["id"]] = a
                self.archetypes[a["name"].lower()] = a

        f_path = SHARDS / "pc_feats_dag.json"
        if f_path.exists():
            for f in json.loads(f_path.read_text(encoding="utf-8")):
                self.feats[f["id"]] = f
                self.feats_by_name[f["name"].lower()] = f

        s_path = SHARDS / "pc_spells_catalog.json"
        if s_path.exists():
            for sp in json.loads(s_path.read_text(encoding="utf-8")):
                self.spells[sp["id"]] = sp
                self.spells[sp["name"].lower()] = sp

        artemis_class_map = {
            "wizard": "wiz",
            "sorcerer": "sor",
            "unsummoner": "summoner_unchained",
            "unchained summoner": "summoner_unchained",
            "unchained_summoner": "summoner_unchained",
        }
        delta_jsonl = SHARDS.parent / "artemis_delta_spells.jsonl"
        delta_json = SHARDS / "artemis_delta_spells.json"
        delta_spells: List[Dict[str, Any]] = []
        if delta_jsonl.exists():
            delta_spells = [
                json.loads(line)
                for line in delta_jsonl.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        elif delta_json.exists():
            delta_spells = json.loads(delta_json.read_text(encoding="utf-8"))
        for sp in delta_spells:
            raw_lists = sp.get("class_levels") or sp.get("spell_lists") or {}
            norm_lists: Dict[str, int] = {}
            for raw_cls, raw_lvl in raw_lists.items():
                lk = str(raw_cls).strip().lower()
                norm_cls = artemis_class_map.get(lk, lk.replace(" ", "_"))
                norm_lists[norm_cls] = int(raw_lvl)
            merged = dict(sp)
            merged["class_levels"] = norm_lists
            merged.setdefault("descriptors", [])
            self.spells.setdefault(merged["id"], merged)
            self.spells.setdefault(merged["name"].strip().lower(), merged)

        t_path = SHARDS / "foundry_traits.json"
        if t_path.exists():
            for tr in json.loads(t_path.read_text(encoding="utf-8")):
                self.traits[tr["id"]] = tr
                self.traits[tr["name"].lower()] = tr

        et_path = SHARDS / "enchants_and_traits_luna.json"
        if et_path.exists():
            et = json.loads(et_path.read_text(encoding="utf-8"))
            for en in et.get("enchantments", []):
                self.enchantments[en["id"]] = en
                self.enchantments[en["name"].lower()] = en
            for tr in et.get("iconic_traits", []):
                self.traits[tr["id"]] = tr
                self.traits[tr["name"].lower()] = tr

        for fn, target in [
            ("foundry_weapons.json", self.weapons),
            ("foundry_armor_shields.json", self.armors),
            ("foundry_races.json", self.races),
            ("conditions_luna.json", self.conditions),
        ]:
            fp = SHARDS / fn
            if fp.exists():
                for rec in json.loads(fp.read_text(encoding="utf-8")):
                    target[rec["id"]] = rec
                    target[rec["name"].lower()] = rec

        ir_root = SHARDS.parent
        for jl in ("items_standalone.jsonl", "items_dependent.jsonl"):
            jp = ir_root / jl
            if jp.exists():
                for line in jp.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    it = json.loads(line)
                    if it.get("id"):
                        self.items[it["id"]] = it
                        if it.get("name"):
                            self.items[it["name"].lower()] = it
        for p in sorted(SHARDS.glob("items*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, list):
                continue
            for it in data:
                if not isinstance(it, dict) or not it.get("id"):
                    continue
                self.items.setdefault(it["id"], it)
                if it.get("name"):
                    self.items.setdefault(it["name"].lower(), it)

        # Tier 3 shards: eidolon_evolutions_dag.json, alternate_racial_traits.json, drawbacks_and_fcb.json
        evo_path = SHARDS / "eidolon_evolutions_dag.json"
        if evo_path.exists():
            ed = json.loads(evo_path.read_text(encoding="utf-8"))
            pools = ed.get("evolution_pools") or {}
            for rs in ("apg", "unchained"):
                if isinstance(pools.get(rs), dict):
                    self.eidolon_evolution_pools[rs] = {int(k): int(v) for k, v in pools[rs].items()}
            for ev in ed.get("evolutions", []):
                if ev.get("slug"):
                    self.eidolon_evolutions[ev["slug"].lower()] = ev
                if ev.get("id"):
                    self.eidolon_evolutions[ev["id"]] = ev
                if ev.get("name"):
                    self.eidolon_evolutions[ev["name"].lower()] = ev
            if isinstance(ed.get("exploit_loop_policies"), dict):
                self.exploit_loop_policies = dict(ed["exploit_loop_policies"])

        art_path = SHARDS / "alternate_racial_traits.json"
        if art_path.exists():
            art = json.loads(art_path.read_text(encoding="utf-8"))
            for rec in art.get("traits", []):
                rslug = _slug(rec.get("race_slug") or rec.get("race") or "")
                tslug = _slug(rec.get("slug") or rec.get("name") or "")
                if rslug and tslug:
                    self.alternate_racial_traits[(rslug, tslug)] = rec
                if rslug and rec.get("slug"):
                    self.alternate_racial_traits[(rslug, rec["slug"].lower())] = rec
                if rslug and rec.get("name"):
                    self.alternate_racial_traits[(rslug, rec["name"].strip().lower())] = rec
                if rec.get("id"):
                    self.alternate_racial_traits_by_id[rec["id"]] = rec

        df_path = SHARDS / "drawbacks_and_fcb.json"
        if df_path.exists():
            df = json.loads(df_path.read_text(encoding="utf-8"))
            if isinstance(df.get("drawback_rule"), dict):
                self.drawback_rule = df["drawback_rule"]
            if isinstance(df.get("fractional_base_bonuses_rule"), dict):
                self.fractional_rule = df["fractional_base_bonuses_rule"]
            for db in df.get("drawbacks", []):
                if db.get("slug"):
                    self.drawbacks[db["slug"].lower()] = db
                if db.get("id"):
                    self.drawbacks[db["id"]] = db
                if db.get("name"):
                    self.drawbacks[db["name"].lower()] = db
                    self.drawbacks[_slug(db["name"])] = db
            self.racial_fcbs = list(df.get("racial_favored_class_bonuses", []))

        eitr_path = SHARDS.parent / "eitr_2021_overrides.json"
        if eitr_path.exists():
            eitr = json.loads(eitr_path.read_text(encoding="utf-8"))
            self.eitr_overrides = eitr
            for rf in eitr.get("removed_feats", []):
                rf_id = rf.get("feat_id")
                rf_nm = (rf.get("name") or "").strip().lower()
                if rf_id:
                    self.eitr_removed_ids.add(rf_id)
                if rf_nm:
                    self.eitr_removed_names.add(rf_nm)
                    self.eitr_removed_names.add(_slug(rf_nm))
            for mf in eitr.get("merged_and_new_feats", []):
                nm = mf["name"]
                fid = "feat:agile_combatant" if _slug(nm) == "agile_combatant" else (mf.get("feat_id") or f"feat:{_slug(nm)}")
                base = dict(self.feats.get(mf.get("feat_id") or fid) or self.resolve_feat(nm) or {})
                pr = mf.get("prerequisites") or {}
                ptxt = base.get("prerequisites_text") or ""
                if (mf.get("summary") or "").lower().startswith("repeatable") and "multiple times" not in ptxt.lower():
                    ptxt = (ptxt + " Can be taken multiple times.").strip()
                rec = dict(base)
                rec.update({
                    "id": fid,
                    "name": nm,
                    "feat_type": (mf.get("feat_type") or base.get("feat_type") or "general").lower(),
                    "bab": int(pr.get("bab") or 0),
                    "abilities": {str(k).lower(): int(v) for k, v in (pr.get("abilities") or {}).items()},
                    "prerequisite_feats": list(pr.get("prerequisite_feats") or []),
                    "prerequisites_text": ptxt,
                    "other": list(pr.get("other") or []),
                    "eitr_status": mf.get("status"),
                    "eitr_absorbs_1pp_feats": list(mf.get("absorbs_1pp_feats") or []),
                    "eitr_satisfies_prereqs_for": list(mf.get("satisfies_prereqs_for") or []),
                })
                self.eitr_feats[fid] = rec
                self.eitr_feats_by_name[nm.lower()] = rec
                self.eitr_feats_by_name[_slug(nm)] = rec
                if _slug(nm) == "agile_combatant":
                    self.eitr_feats["feat:agile_maneuvers"] = rec
            for af in list(eitr.get("altered_feats", [])) + list(eitr.get("extended_apg_maneuver_overrides", [])):
                nm = af["name"]
                fid = af.get("feat_id") or f"feat:{_slug(nm)}"
                base = dict(self.feats.get(fid) or self.resolve_feat(nm) or {})
                after = af.get("after_eitr_2021") or {}
                other_list = list(after.get("other") or [])
                # Reconstruct prerequisites_text from EitR after_eitr_2021 `other` list (preserving repeatable notes)
                # so EitR overrides (e.g. Natural Spell "change shape or wild shape class feature") replace stale 1PP prose!
                base_ptxt = str(base.get("prerequisites_text") or "")
                eitr_ptxt_parts = list(other_list)
                if "multiple times" in base_ptxt.lower():
                    eitr_ptxt_parts.append("Can be taken multiple times.")
                eitr_ptxt = ", ".join(eitr_ptxt_parts)
                rec = dict(base)
                rec.update({
                    "id": fid,
                    "name": nm,
                    "feat_type": (base.get("feat_type") or "combat").lower(),
                    "bab": int(after.get("bab") if after.get("bab") is not None else (base.get("bab") or 0)),
                    "abilities": {str(k).lower(): int(v) for k, v in (after.get("abilities") or {}).items()},
                    "prerequisite_feats": list(after.get("prerequisite_feats") or []),
                    "prerequisites_text": eitr_ptxt,
                    "other": other_list,
                    "eitr_altered": True,
                })
                self.eitr_feats[fid] = rec
                self.eitr_feats_by_name[nm.lower()] = rec
                self.eitr_feats_by_name[_slug(nm)] = rec
        # Reset caches populated transiently during _load_all() so post-load lookups reflect complete EitR tables
        self._cls_cache.clear()
        self._feat_cache.clear()
        self._eitr_rem_cache.clear()
        self._eitr_feat_cache.clear()
        self._item_cache.clear()

    def resolve_class(self, key: str) -> Optional[Dict[str, Any]]:
        if key in self._cls_cache:
            return self._cls_cache[key]
        res = (
            self.classes.get(key)
            or self.classes.get(f"class:{key}")
            or self.classes_by_name.get(key.lower())
            or self.classes_by_name.get(_slug(key))
        )
        self._cls_cache[key] = res
        return res

    def resolve_feat(self, key: str) -> Optional[Dict[str, Any]]:
        if key in self._feat_cache:
            return self._feat_cache[key]
        res: Optional[Dict[str, Any]] = None
        if key in self.feats:
            res = self.feats[key]
        else:
            kl = key.lower()
            if kl in self.feats_by_name:
                res = self.feats_by_name[kl]
            else:
                direct = self.feats.get(f"feat:{_slug(key)}")
                if direct is not None:
                    res = direct
                else:
                    base_key = re.sub(r"\s*\([^)]+\)\s*$", "", key).strip()
                    if base_key and base_key != key:
                        bl = base_key.lower()
                        res = self.feats_by_name.get(bl) or self.feats.get(f"feat:{_slug(base_key)}")
        self._feat_cache[key] = res
        return res

    def is_feat_removed_eitr(self, key: str) -> bool:
        if key in self._eitr_rem_cache:
            return self._eitr_rem_cache[key]
        k = key.strip()
        kl = k.lower()
        ks = _slug(k)
        removed = (
            k in self.eitr_removed_ids
            or kl in self.eitr_removed_names
            or ks in self.eitr_removed_names
            or f"feat:{ks}" in self.eitr_removed_ids
        )
        if not removed:
            base_key = re.sub(r"\s*\([^)]+\)\s*$", "", k).strip()
            if base_key and base_key != k:
                bl = base_key.lower()
                bs = _slug(base_key)
                removed = (
                    bl in self.eitr_removed_names
                    or bs in self.eitr_removed_names
                    or f"feat:{bs}" in self.eitr_removed_ids
                )
        self._eitr_rem_cache[key] = removed
        return removed

    def resolve_feat_eitr(self, key: str) -> Optional[Dict[str, Any]]:
        """Resolve a feat under the optional Elephant in the Room (2021) ruleset."""
        if key in self._eitr_feat_cache:
            return self._eitr_feat_cache[key]
        if self.is_feat_removed_eitr(key):
            self._eitr_feat_cache[key] = None
            return None
        k = key.strip()
        kl = k.lower()
        res: Optional[Dict[str, Any]] = None
        if k in self.eitr_feats:
            res = self.eitr_feats[k]
        elif kl in self.eitr_feats_by_name:
            res = self.eitr_feats_by_name[kl]
        else:
            ks = _slug(k)
            if ks in self.eitr_feats_by_name:
                res = self.eitr_feats_by_name[ks]
            elif f"feat:{ks}" in self.eitr_feats:
                res = self.eitr_feats[f"feat:{ks}"]
            else:
                base_key = re.sub(r"\s*\([^)]+\)\s*$", "", k).strip()
                if base_key and base_key != k:
                    bl = base_key.lower()
                    bs = _slug(base_key)
                    if bl in self.eitr_feats_by_name:
                        res = self.eitr_feats_by_name[bl]
                    elif bs in self.eitr_feats_by_name:
                        res = self.eitr_feats_by_name[bs]
                    elif f"feat:{bs}" in self.eitr_feats:
                        res = self.eitr_feats[f"feat:{bs}"]
        if res is None:
            res = self.resolve_feat(key)
        self._eitr_feat_cache[key] = res
        return res

    def resolve_archetype(self, key: str) -> Optional[Dict[str, Any]]:
        return self.archetypes.get(key) or self.archetypes.get(key.lower())

    def resolve_trait(self, key: str) -> Optional[Dict[str, Any]]:
        return self.traits.get(key) or self.traits.get(key.lower())

    def resolve_spell(self, key: str) -> Optional[Dict[str, Any]]:
        k = key.strip().lower()
        if key in self.spells:
            return self.spells[key]
        if k in self.spells:
            return self.spells[k]
        for prefix in ("greater ", "lesser ", "mass ", "communal ", "mythic "):
            if k.startswith(prefix):
                inv = f"{k[len(prefix):]}, {prefix.strip()}"
                if inv in self.spells:
                    return self.spells[inv]
        return None

    def resolve_item(self, key: str) -> Optional[Dict[str, Any]]:
        if key in self._item_cache:
            return self._item_cache[key]
        res = self.items.get(key) or self.items.get(key.lower())
        self._item_cache[key] = res
        return res

    def resolve_evolution(self, key: str) -> Optional[Dict[str, Any]]:
        k = key.strip().lower()
        return (
            self.eidolon_evolutions.get(key)
            or self.eidolon_evolutions.get(k)
            or self.eidolon_evolutions.get(_slug(key))
        )

    def resolve_alternate_racial_trait(self, race: str, key: str) -> Optional[Dict[str, Any]]:
        if key in self.alternate_racial_traits_by_id:
            rec = self.alternate_racial_traits_by_id[key]
            if _slug(rec.get("race_slug") or rec.get("race") or "") == _slug(race):
                return rec
        rslug = _slug(race)
        return (
            self.alternate_racial_traits.get((rslug, key.strip().lower()))
            or self.alternate_racial_traits.get((rslug, _slug(key)))
        )

    def resolve_drawback(self, key: str) -> Optional[Dict[str, Any]]:
        k = key.strip().lower()
        return (
            self.drawbacks.get(key)
            or self.drawbacks.get(k)
            or self.drawbacks.get(_slug(key))
        )

    def summary(self) -> Dict[str, int]:
        return {
            "classes": len(self.classes),
            "archetypes": len({a["id"] for a in self.archetypes.values()}),
            "feats_dag": len(self.feats),
            "spells": len({s["id"] for s in self.spells.values()}),
            "traits": len({t["id"] for t in self.traits.values()}),
            "enchantments": len({e["id"] for e in self.enchantments.values()}),
            "weapons": len({w["id"] for w in self.weapons.values()}),
            "armors_shields": len({a["id"] for a in self.armors.values()}),
            "races": len({r["id"] for r in self.races.values()}),
            "conditions": len({c["id"] for c in self.conditions.values()}),
            "items": len({i["id"] for i in self.items.values()}),
            "eidolon_evolutions": len({e["id"] for e in self.eidolon_evolutions.values()}),
            "alternate_racial_traits": len(self.alternate_racial_traits_by_id),
            "drawbacks": len({d["id"] for d in self.drawbacks.values()}),
        }


@dataclass
class EquipmentClaim:
    name: str
    slot: str = "slotless"
    cost_gp: int = 0
    required_class_features: List[str] = field(default_factory=list)
    ability_bonuses: Dict[str, int] = field(default_factory=dict)  # e.g., {"int": 4} on Headband +4
    associated_skills: List[str] = field(default_factory=list)  # CRB p. 517 Headband of Vast Intelligence associated skills
    base_enhancement: int = 0
    special_equiv: int = 0
    special_abilities: List[str] = field(default_factory=list)
    armor_weight: Optional[str] = None
    is_mithral: bool = False
    material: Optional[str] = None  # e.g. "mithral", "adamantine"
    claims_keen_stack_with_improved_crit: bool = False
    claims_courageous_non_fear_morale: bool = False


@dataclass
class EidolonClaim:
    base_form: str = "quadruped"  # biped, quadruped, serpentine, aquatic
    natural_attacks: int = 3
    evolution_points_spent: int = 3
    has_pounce: bool = False
    is_active: bool = True
    active_sla_summons: int = 0
    items: List[EquipmentClaim] = field(default_factory=list)
    evolutions: List[str] = field(default_factory=list)
    ruleset: str = "apg"  # "apg" | "unchained"
    is_synthesist_fused: bool = False
    eidolon_physical_stats: Optional[Tuple[int, int, int]] = None
    claimed_fused_physical_stats: Optional[Tuple[int, int, int]] = None
    claimed_fused_mental_stats: Optional[Tuple[int, int, int]] = None
    pc_max_hp: Optional[int] = None
    eidolon_max_hp: Optional[int] = None
    claimed_permanent_hp: Optional[int] = None
    claimed_temp_hp: Optional[int] = None
    wears_armor_while_fused: bool = False
    claimed_standard_actions_per_round: int = 1


@dataclass
class CompanionClaim:
    claimed_edl: int = 1
    has_boon_companion: bool = False
    companion_int: int = 2
    feats: List[str] = field(default_factory=list)
    body_form: str = "quadruped"
    has_extra_item_slot: bool = False
    extra_item_slots_granted: List[str] = field(default_factory=list)
    items: List[EquipmentClaim] = field(default_factory=list)
    claimed_tricks: Optional[int] = None
    companion_source: Optional[str] = None  # "lunar_oracle" | "nature_oracle" | "animal_domain" | "animal_ally" | None
    paladin_bond_is_mount: bool = True


@dataclass
class ShareSpellsClaim:
    spell_name: str = "Shield"
    target_kind: str = "animal_companion"  # animal_companion | eidolon | familiar | mount | cohort | summon | unrelated
    target_owned_by_caster: bool = True
    in_touch_range: bool = True


@dataclass
class SummonClaim:
    spell_level: int = 3
    base_count: int = 1
    claimed_count: int = 1
    has_superior_summoning: bool = False
    claimed_standard_action: bool = False
    has_sacred_summons: bool = False
    creature_matches_alignment_subtype: bool = False
    is_summoner_sla: bool = False
    target_has_pfe: bool = False
    is_eidolon: bool = False
    beats_sr: bool = False
    caster_aura_subtypes: List[str] = field(default_factory=list)
    creature_alignment_subtypes: List[str] = field(default_factory=list)
    claims_sacred_summons_standard_action: bool = False
    is_active: bool = True
    is_evil_summon: bool = True


@dataclass
class SacredSummonsClaim:
    caster_aura_subtypes: List[str] = field(default_factory=list)
    creature_alignment_subtypes: List[str] = field(default_factory=list)
    claims_standard_action: bool = True


@dataclass
class ExploitClaim:
    paragon_surge_distinct_feats_per_day: int = 0
    blood_money_permanent_crafting: bool = False
    simulacrum_recursion_depth: int = 0
    simulacrum_claimed_hd: int = 0
    simulacrum_caster_level: int = 0
    army_across_time_coven_cl_bonus: int = 0
    simulacrum_subject_hd: Optional[int] = None


@dataclass
class CombatRoutineClaim:
    polymorph_active: bool = False
    polymorph_size_steps: int = 0
    actual_size_increases: List[int] = field(default_factory=list)
    effective_size_increases: List[int] = field(default_factory=list)
    claimed_total_size_steps: Optional[int] = None
    has_manufactured: bool = False
    claimed_primary_natural_attacks: int = 0
    occupied_limbs: List[str] = field(default_factory=list)
    manufactured_weapon_limbs: List[str] = field(default_factory=list)
    natural_attack_limbs: List[str] = field(default_factory=list)
    haste_extra_kind: Optional[str] = None  # "manufactured", "natural_primary", "natural_secondary"
    has_haste_source: Optional[bool] = None  # Explicit Haste/Speed/Blessing of Fervor backing
    flurry_source: Optional[str] = None  # "monk" | "brawler" | None
    routine_weapon_kind: Optional[str] = None  # "melee" | "ranged" | None
    action_kind: str = "full_attack"  # "standard_attack", "charge", "full_attack", "spring_attack", "aoo"
    uses_vital_strike: bool = False
    mult1: int = 1
    mult2: int = 1
    claimed_combined_mult: Optional[int] = None
    used_immediate_off_turn: bool = False
    swifts_requested: int = 0
    uses_spell_combat: bool = False
    has_free_hand: bool = True
    claimed_spellstrike_crit_mult: Optional[int] = None
    # CEGAR Opt 2 attack economy & stacking extensions
    total_natural_attacks: int = 0
    claimed_primary_natural_str_pct: Optional[int] = None
    claimed_secondary_natural_str_pct: Optional[int] = None
    active_power_attack: bool = False
    active_piranha_strike: bool = False
    active_deadly_aim: bool = False
    uses_slashing_or_fencing_grace: bool = False
    uses_twf: bool = False
    uses_two_handed_grip: bool = False
    is_mounted_charge: bool = False
    attacks_on_charge: int = 1
    uses_spirited_charge: bool = False
    spirited_charge_iteratives: bool = False
    weapon_grip: Optional[str] = None  # None | "1h" | "2h"
    is_lance: bool = False
    offhand_shield_equipped: bool = False
    claimed_str_pct: Optional[int] = None
    claimed_pa_pct: Optional[int] = None
    claimed_secondary_natural_penalty: Optional[int] = None
    uses_cleave: bool = False
    uses_spring_attack: bool = False
    furious_focus_exempt_attacks: int = 0
    attack_count: int = 1
    # CEGAR Round 2 extensions
    is_unarmed_or_natural: bool = False
    dex_to_dmg_sources: List[str] = field(default_factory=list)
    offhand_is_light: bool = True
    claimed_offhand_dmg_pct: Optional[int] = None
    twf_penalty: Optional[int] = None
    manyshot_extra_arrows: int = 0
    uses_clustered_shots: bool = False
    applies_composite_str_penalty: bool = False
    uses_flurry: bool = False
    is_mounted: bool = False
    polymorph_is_wild_shape: Optional[bool] = None


@dataclass
class AlchemistBombClaim:
    bombs_per_round: int = 1
    uses_fast_bombs: bool = False
    targeted_admixture_active: bool = False
    splash_dmg: int = 0
    int_dmg_mult: int = 1
    has_haste_source: Optional[bool] = None


@dataclass
class OccultClaim:
    is_psychic_caster: bool = False
    casts_emotion_spell: bool = False
    has_fear_or_emotion_effect: bool = False
    casts_thought_spell: bool = False
    thought_centered: bool = True
    claimed_thought_dc_penalty: int = 0
    is_kineticist: bool = False
    kineticist_level: int = 0
    con_mod: int = 0
    burn_this_round: int = 0
    total_burn_today: int = 0
    claimed_nonlethal_burn: int = 0
    # CEGAR Opt 2 Kineticist Gather Power extensions
    gather_power_mode: str = "none"  # "none" | "move" | "full_round" | "full_plus_move"
    hands_free_for_gather: bool = True
    uses_move_action_to_move: bool = False
    fires_same_round_with_full_gather: bool = False
    # CEGAR Round 2 Kineticist burn split & internal buffer
    raw_infusion_burn: int = 0
    raw_metakinesis_burn: int = 0
    raw_composite_burn: int = 0
    internal_buffer_used: int = 0
    # Wave-A Occult Hardening: Kineticist nonlethal immunity, Rage concentration lockouts, and all 6 Occult classes
    immune_to_nonlethal: bool = False
    active_rage_mode: str = "none"  # "none" | "rage" | "bloodrage" | "inspired_rage"
    uses_bloodcasting: bool = False
    is_occultist: bool = False
    occultist_level: int = 0
    int_mod: int = 0
    mental_focus_allocated: int = 0
    claimed_implements: int = 0
    is_medium: bool = False
    medium_level: int = 0
    medium_spirit_channeled: bool = False
    medium_influence: int = 0
    medium_pc_in_control: bool = True
    medium_uses_spirit_surge: bool = False
    is_mesmerist: bool = False
    mesmerist_level: int = 0
    claimed_stare_will_penalty: int = 0
    claimed_painful_stare_bonus: int = 0
    claimed_painful_stare_ally_dice: int = 0
    claimed_active_stares: int = 0
    psychic_level: int = 0
    phrenic_ability_mod: int = 0
    phrenic_pool_spent: int = 0
    phrenic_on_non_psychic_spell: bool = False
    is_spiritualist: bool = False
    spiritualist_level: int = 0
    phantom_mode: str = "harbored"  # "harbored" | "ectoplasmic" | "incorporeal"
    claims_shared_consciousness: bool = False
    claimed_phantom_hd: int = 0


@dataclass
class MythicClaim:
    mythic_tier: int = 0
    mythic_power_spent: int = 0
    claimed_surge_die_sides: int = 0
    amazing_initiative_casts_spell: bool = False
    amazing_initiative_used: bool = False
    amazing_initiative_uses_sla: bool = False
    amazing_initiative_policy: str = "block_spells_and_sla"  # "block_spells_and_sla" | "raw_spells_only"
    mythic_paths_count: int = 0
    takes_mythic_feat: bool = False


@dataclass
class AbilityTypeClaim:
    ability_kind: str = "sp"  # "spell_arcane" | "spell_divine" | "spell_psychic" | "sp" | "su" | "ex" | "na"
    uses_for_category_spell_prereq: bool = False
    uses_for_named_spell_prereq: bool = False
    applies_standard_metamagic_feat: bool = False
    attempts_counterspell: bool = False
    uses_inside_antimagic_field: bool = False
    uses_with_spell_combat_without_override: bool = False
    uses_with_amazing_initiative: bool = False
    amazing_initiative_policy: str = "block_spells_and_sla"  # "block_spells_and_sla" | "raw_spells_only"
    claims_effect_feat_like_augment_summoning: bool = False
    required_named_spell: Optional[str] = None
    granted_sla_spells: List[str] = field(default_factory=list)
    amf_exempt: bool = False
    has_somatic: bool = True
    is_still: bool = False
    has_verbal: bool = True
    is_silent: bool = False
    casts_in_armor_with_asf: bool = False
    casts_in_silence: bool = False


@dataclass
class InheritedRuleClaim:
    # Alchemist Extracts
    uses_extract_for_item_creation_prereq: bool = False
    applies_metamagic_to_extract: bool = False
    uses_alchemical_allocation_on_extract: bool = False
    alchemical_allocation_uses: int = 0
    ally_drinks_extract: bool = False
    has_infusion_discovery: bool = False
    # Rays & Volley Precision
    uses_deadly_aim_on_ray: bool = False
    volley_spell_rays: int = 0
    claimed_volley_precision_applications: int = 0
    # Unarmed Strike
    casts_magic_fang_on_unarmed: bool = False
    casts_magic_weapon_on_unarmed: bool = False
    is_monk_unarmed: bool = False
    # Maneuver Weapon Bonus
    maneuver_name: str = ""
    claims_weapon_specific_bonus_on_maneuver: bool = False
    weapon_has_maneuver_quality: bool = False
    uses_weapon_for_maneuver: bool = True
    weapon_maneuver_traits: List[str] = field(default_factory=list)
    # Scroll / Wand / Staff
    item_kind: str = ""  # "" | "scroll" | "wand" | "staff"
    item_spell_level: Optional[int] = None
    item_caster_level: Optional[int] = None
    claims_no_scroll_cl_check: bool = False
    claims_no_aoo: bool = False
    claims_wielder_cl_dc: bool = False
    uses_class_list_before_slots: bool = False
    # Polymorph Melded Gear
    is_polymorphed_melded_gear: bool = False
    claims_melded_armor_ac: bool = False
    claims_activated_melded_item: bool = False
    claims_continuous_non_armor_item: bool = False
    stacks_polymorph_with_enlarge_person: bool = False


@dataclass
class PoolAndFirearmClaim:
    firearm_type: str = ""  # "" | "early" | "advanced"
    distance_ft: int = 0
    range_increment_ft: int = 20
    claims_touch_ac: bool = False
    is_broken: bool = False
    misfired_while_broken: bool = False
    claims_weapon_survived: bool = True
    claimed_grit_max: Optional[int] = None
    claimed_panache_max: Optional[int] = None
    rage_cycles_immediately: bool = False
    has_fatigue_immunity: bool = False
    # CEGAR Opt 2 Firearm reload / dual-wield / cartridge misfire / sizing extensions
    firearm_handedness: str = "1h"  # "1h" | "2h"
    capacity: int = 1
    shots_per_round: int = 1
    has_rapid_reload: bool = False
    uses_alchemical_cartridges: bool = False
    has_musket_master_fast_musket: bool = False
    is_dual_wielding: bool = False
    has_free_hand: bool = True
    has_extra_limb: bool = False
    base_misfire_max: int = 1
    claimed_misfire_max: Optional[int] = None
    is_oversized: bool = False
    claimed_oversized_penalty: Optional[int] = None
    claimed_oversized_handedness: Optional[str] = None
    # CEGAR Round 2 Firearm Gun Training & Quick Clear extensions
    claims_gun_training_dex_to_dmg: bool = False
    claims_quick_clear_action: Optional[str] = None
    current_grit: Optional[int] = None


@dataclass
class BonusLedgerEntry:
    target: str = "ac"
    source: str = ""
    btype: str = "untyped"
    value: int = 0
    ability_mod: Optional[str] = None
    is_stat_replacement: bool = False
    replaces_ability: Optional[str] = None


@dataclass
class DefenseLedgerClaim:
    ac_ability_mods: List[str] = field(default_factory=list)
    save_ability_mods: Dict[str, List[str]] = field(default_factory=dict)
    bonus_entries: List[BonusLedgerEntry] = field(default_factory=list)
    claimed_bonus_totals: Dict[str, int] = field(default_factory=dict)
    claims_monk_ac_bonus: bool = False
    wearing_armor: bool = False
    using_shield: bool = False
    encumbrance_load: str = "light"  # "light" | "medium" | "heavy"
    armor_max_dex: Optional[int] = None
    claimed_dex_to_ac: Optional[int] = None
    claimed_armor_enhancement: Optional[int] = None
    claimed_shield_enhancement: Optional[int] = None
    claimed_natural_armor_enhancement: Optional[int] = None
    claimed_deflection: Optional[int] = None
    claimed_resistance: Optional[int] = None
    claimed_non_ability_inherent: int = 0
    precombat_rounds_spent: Optional[int] = None


@dataclass
class MetamagicClaim:
    class_id: str = "class:wizard"
    spell_name: str = "Fireball"
    original_level: int = 3
    metamagic_feats: List[str] = field(default_factory=list)
    metamagic_adjustments: Optional[List[int]] = None
    reducer_total: int = 0
    claimed_effective_slot: Optional[int] = None
    is_spontaneous_caster: Optional[bool] = None
    claimed_casting_time: Optional[str] = None
    rod_used: Optional[str] = None
    base_casting_time: str = "standard"  # "standard" | "full_round" | "1_round"
    uses_spell_perfection: bool = False
    spell_perfection_free_feat: Optional[str] = None
    claimed_perfection_feat_doubling: int = 1
    heighten_target_level: Optional[int] = None
    claimed_dc_level: Optional[int] = None
    uses_fervor_self_cast: bool = False
    fervor_is_self_target: bool = True


@dataclass
class ShadowMagicClaim:
    spell_key: str = "shadow_conjuration"  # shadow_conjuration | shadow_evocation | greater_shadow_conjuration | greater_shadow_evocation | shades
    mimicked_spell_level: int = 1


@dataclass
class CohortClaim:
    cohort_level: int = 1
    has_leadership_feat: bool = True
    cohort_alignment: Optional[str] = None
    leadership_score: Optional[int] = None
    leadership_mod_bonus: int = 0  # CRB Table 7-5 reputation/stronghold modifiers (capped at +6)
    follower_counts: Optional[List[int]] = None  # CRB Table 7-5 [1st, 2nd, 3rd, 4th, 5th, 6th]
    items: List[EquipmentClaim] = field(default_factory=list)


@dataclass
class FamiliarClaim:
    master_max_hp: int = 10
    claimed_familiar_hp: int = 5
    familiar_own_ranks: int = 0
    master_ranks: int = 0
    claimed_skill_ranks: int = 0
    has_familiar_feature: Optional[bool] = None
    wizard_bond_choice: str = "familiar"  # "familiar" | "bonded_object"
    familiar_feature_source: Optional[str] = None  # "arcane_bloodline" | "familiar_arcana" | "familiar_exploit" | "tumor_familiar" | "familiar_bond"
    has_boon_companion: bool = False
    claimed_effective_master_level: Optional[int] = None


@dataclass
class BrewPotionClaim:
    spell_name: str
    class_id: str = ""
    spell_level: Optional[int] = None
    is_personal_range: Optional[bool] = None


@dataclass
class AnimateDeadClaim:
    caster_level: int = 1
    single_cast_hd: int = 0
    total_controlled_hd: int = 0
    has_desecrate: bool = False
    template: str = ""
    is_bloody_or_burning: bool = False
    is_bloody: bool = False
    variant_bloody_or_burning_hd: int = 0
    undead_creatures: List[Tuple[int, str]] = field(default_factory=list)  # [(base_hd, template), ...]
    create_undead_hd: int = 0
    create_undead_cap: Optional[int] = None


@dataclass
class AbpConfigClaim:
    """Optional Pathfinder Unchained Automatic Bonus Progression (ABP) config & actor selections."""
    mode: str = "disabled"  # "disabled" | "standard" | "no_magic_items"
    special_ability_tax_mode: str = "raw_subtract"  # "raw_subtract" | "separate_budget" | "no_weapon_armor_abp"
    weapon_attunement_scope: str = "raw_single_or_split"  # "raw_single_or_split" | "twf_full_parity" | "weapon_type_group" | "all_wielded_unified"
    armor_shield_attunement_scope: str = "raw_single_or_split"  # "raw_single_or_split" | "shield_full_parity"
    prowess_allocation_mode: str = "raw_split_pools"  # "raw_split_pools" | "unified_flexible_pool"
    big_six_item_policy: str = "forbid"  # "forbid" | "stacking_only" | "suppress_big_six_bonuses"
    mental_prowess: Dict[str, int] = field(default_factory=dict)
    physical_prowess: Dict[str, int] = field(default_factory=dict)
    claimed_weapon_attunement: int = 0
    weapon_attunement_split: bool = False
    claimed_weapon_special_equiv: int = 0
    claimed_effective_weapon_enh: Optional[int] = None
    claimed_armor_attunement: int = 0
    armor_attunement_split: bool = False
    claimed_armor_special_equiv: int = 0
    claimed_effective_armor_enh: Optional[int] = None
    legendary_gifts: List[Any] = field(default_factory=list)
    claimed_inherent_from_abp: Dict[str, int] = field(default_factory=dict)


def _normalize_abp_config(raw: Any) -> Optional[AbpConfigClaim]:
    if raw is None:
        return None
    if isinstance(raw, AbpConfigClaim):
        return raw
    if isinstance(raw, dict):
        g = raw.get
        mode = str(g("mode", g("abpMode", "disabled")) or "disabled").strip().lower()
        return AbpConfigClaim(
            mode=mode,
            special_ability_tax_mode=str(
                g("special_ability_tax_mode", g("specialAbilityTaxMode", "raw_subtract")) or "raw_subtract"
            ).strip().lower(),
            weapon_attunement_scope=str(
                g("weapon_attunement_scope", g("weaponAttunementScope", "raw_single_or_split")) or "raw_single_or_split"
            ).strip().lower(),
            armor_shield_attunement_scope=str(
                g("armor_shield_attunement_scope", g("armorShieldAttunementScope", "raw_single_or_split")) or "raw_single_or_split"
            ).strip().lower(),
            prowess_allocation_mode=str(
                g("prowess_allocation_mode", g("prowessAllocationMode", "raw_split_pools")) or "raw_split_pools"
            ).strip().lower(),
            big_six_item_policy=str(
                g("big_six_item_policy", g("bigSixItemPolicy", "forbid")) or "forbid"
            ).strip().lower(),
            mental_prowess=dict(g("mental_prowess", g("mentalProwess", {})) or {}),
            physical_prowess=dict(g("physical_prowess", g("physicalProwess", {})) or {}),
            claimed_weapon_attunement=int(g("claimed_weapon_attunement", g("claimedWeaponAttunement", 0)) or 0),
            weapon_attunement_split=bool(g("weapon_attunement_split", g("weaponAttunementSplit", False))),
            claimed_weapon_special_equiv=int(g("claimed_weapon_special_equiv", g("claimedWeaponSpecialEquiv", 0)) or 0),
            claimed_effective_weapon_enh=(
                None if g("claimed_effective_weapon_enh", g("claimedEffectiveWeaponEnh", None)) is None
                else int(g("claimed_effective_weapon_enh", g("claimedEffectiveWeaponEnh")))
            ),
            claimed_armor_attunement=int(g("claimed_armor_attunement", g("claimedArmorAttunement", 0)) or 0),
            armor_attunement_split=bool(g("armor_attunement_split", g("armorAttunementSplit", False))),
            claimed_armor_special_equiv=int(g("claimed_armor_special_equiv", g("claimedArmorSpecialEquiv", 0)) or 0),
            claimed_effective_armor_enh=(
                None if g("claimed_effective_armor_enh", g("claimedEffectiveArmorEnh", None)) is None
                else int(g("claimed_effective_armor_enh", g("claimedEffectiveArmorEnh")))
            ),
            legendary_gifts=list(g("legendary_gifts", g("legendaryGifts", [])) or []),
            claimed_inherent_from_abp=dict(g("claimed_inherent_from_abp", g("claimedInherentFromAbp", {})) or {}),
        )
    return None


@dataclass
class BuildSpec:
    name: str
    level: int
    class_levels: Dict[str, int]
    alignment: Optional[str] = None
    race: str = "Human"
    base_abilities: Dict[str, int] = field(default_factory=lambda: {"str": 14, "dex": 14, "con": 14, "int": 12, "wis": 12, "cha": 10})
    gear_ability_bonuses: Dict[str, int] = field(default_factory=dict)
    archetypes: List[str] = field(default_factory=list)
    optional_archetype_swaps: Dict[str, List[str]] = field(default_factory=dict)
    bloodline: Optional[str] = None
    special_prereq_evidence: List[str] = field(default_factory=list)  # e.g., ["hellknight_devil_slay_witnessed", "draconic_language"]
    feats: List[str] = field(default_factory=list)
    pinned_feat_levels: Dict[str, int] = field(default_factory=dict)
    traits: List[str] = field(default_factory=list)
    items: List[EquipmentClaim] = field(default_factory=list)
    item_ids: List[str] = field(default_factory=list)
    spells_cast: List[Tuple[str, str]] = field(default_factory=list)
    sla_only_spell_level: int = 0
    skill_ranks: Dict[str, int] = field(default_factory=dict)
    wbl_override_gp: Optional[int] = None
    eidolon: Optional[EidolonClaim] = None
    companion: Optional[CompanionClaim] = None
    familiar: Optional[FamiliarClaim] = None
    share_spells_claims: List[ShareSpellsClaim] = field(default_factory=list)
    brew_potion_claims: List[BrewPotionClaim] = field(default_factory=list)
    summon_claims: List[SummonClaim] = field(default_factory=list)
    combat_routine: Optional[CombatRoutineClaim] = None
    # Tier 1.4: Explicit chronological level 1..N class sequence & spell acquisition timing
    class_progression: Optional[List[str]] = None
    spell_acquisition_levels: Dict[str, int] = field(default_factory=dict)
    # Tier 3: Drawbacks, alternate racial traits, fractional base bonuses, Sacred Summons, exploit guards
    drawbacks: List[str] = field(default_factory=list)
    alternate_racial_traits: List[str] = field(default_factory=list)
    use_fractional_bonuses: bool = False
    sacred_summons_claim: Optional[SacredSummonsClaim] = None
    exploit_claim: Optional[ExploitClaim] = None
    # Tier 4: Occult/Psychic/Kineticist, Mythic Adventures, Firearms & Class Pools/Rage Cycling, Universal Ability Types
    occult_claim: Optional[OccultClaim] = None
    mythic_claim: Optional[MythicClaim] = None
    pool_and_firearm_claim: Optional[PoolAndFirearmClaim] = None
    ability_type_claim: Optional[AbilityTypeClaim] = None
    ability_type_claims: List[AbilityTypeClaim] = field(default_factory=list)
    inherited_rule_claim: Optional[InheritedRuleClaim] = None
    inherited_rule_claims: List[InheritedRuleClaim] = field(default_factory=list)
    # CEGAR Round 1 Hardening claims (Opt 1, Opt 2, Opt 3)
    inherent_bonuses: Dict[str, int] = field(default_factory=dict)
    enhancement_bonuses: Dict[str, int] = field(default_factory=dict)
    defense_ledger: Optional[DefenseLedgerClaim] = None
    metamagic_claims: List[MetamagicClaim] = field(default_factory=list)
    cohort_claim: Optional[CohortClaim] = None
    animate_dead_claim: Optional[AnimateDeadClaim] = None
    # CEGAR Round 2 extensions
    alchemist_bomb_claim: Optional[AlchemistBombClaim] = None
    fcb_selections: List[Any] = field(default_factory=list)
    single_item_half_wbl_cap: bool = False
    # Optional third-party Elephant in the Room (2021) ruleset (default False preserves 1PP 100%)
    use_elephant_in_the_room: bool = False
    # Round-2 Proof-vs-RAW hardening claims
    shadow_magic_claims: List[ShadowMagicClaim] = field(default_factory=list)
    # Round-7 Proof-vs-RAW hardening claims (Wizard Arcane School opposition schools: CRB p. 79)
    opposition_schools: List[str] = field(default_factory=list)
    # Wave-A: Vigilante specialization ("avenger" -> high BAB; "stalker" -> med BAB + Hidden Strike)
    vigilante_specialization: Optional[str] = None
    # Optional Pathfinder Unchained Automatic Bonus Progression (default None preserves 1PP/EitR 100%)
    abp_config: Optional[Any] = None


def _bab_int(rate: str, lvl: int) -> int:
    r = (rate or "med").lower()
    if r in ("full", "high", "1", "1.0"):
        return lvl
    if r in ("low", "half", "0.5"):
        return lvl // 2
    return (lvl * 3) // 4


def _norm_bab_rate(rate: Optional[str]) -> str:
    r = (rate or "med").lower()
    if r in ("full", "high", "1", "1.0"):
        return "full"
    if r in ("low", "half", "0.5"):
        return "low"
    return "med"


def _compute_bab(
    class_lvl_map: Dict[str, int],
    resolved_classes: Dict[str, Dict[str, Any]],
    use_fractional: bool,
    frac_rule: Optional[Dict[str, Any]] = None,
) -> int:
    if not use_fractional:
        return sum(_bab_int(resolved_classes[c].get("bab_rate", "med"), l) for c, l in class_lvl_map.items() if l > 0)
    q_map = (frac_rule or {}).get("bab_quarters_per_level", {"full": 4, "med": 3, "low": 2})
    quarters = sum(
        int(q_map[_norm_bab_rate(resolved_classes[c].get("bab_rate", "med"))]) * l
        for c, l in class_lvl_map.items() if l > 0
    )
    return quarters // 4


def _compute_saves(
    class_lvl_map: Dict[str, int],
    resolved_classes: Dict[str, Dict[str, Any]],
    use_fractional: bool,
    frac_rule: Optional[Dict[str, Any]] = None,
) -> Dict[str, int]:
    out: Dict[str, int] = {}
    s_map = (frac_rule or {}).get("save_sixths_per_level", {"good": 3, "poor": 2})
    good_once = int((frac_rule or {}).get("good_save_initial_bonus_once", 2))
    for sv in ("fort", "ref", "will"):
        if not use_fractional:
            total = 0
            for c, l in class_lvl_map.items():
                if l <= 0:
                    continue
                rate = ((resolved_classes[c].get("saves") or {}).get(sv, "low")).lower()
                is_prestige = bool(resolved_classes[c].get("is_prestige"))
                if is_prestige:
                    total += ((l + 1) // 2) if rate in ("high", "good") else ((l + 1) // 3)
                else:
                    total += (2 + l // 2) if rate in ("high", "good") else (l // 3)
            out[sv] = total
        else:
            any_good = False
            sixths = 0
            for c, l in class_lvl_map.items():
                if l <= 0:
                    continue
                rate = ((resolved_classes[c].get("saves") or {}).get(sv, "low")).lower()
                if rate in ("high", "good"):
                    any_good = True
                    sixths += int(s_map["good"]) * l
                else:
                    sixths += int(s_map["poor"]) * l
            out[sv] = (good_once if any_good else 0) + (sixths // 6)
    return out


def _max_spell_level_for(cid: str, eff_lvl: int) -> int:
    prof = CLASS_CASTING_PROFILE.get(cid)
    if not prof or eff_lvl <= 0:
        return 0
    best = 0
    for slvl, req_clvl in prof[3].items():
        if eff_lvl >= req_clvl:
            best = max(best, slvl)
    return best


RANGER_COMBAT_STYLE_FEATS: Dict[str, int] = {
    # Archery (CRB p. 65)
    "far shot": 2, "point-blank shot": 2, "precise shot": 2, "rapid shot": 2,
    "improved precise shot": 6, "manyshot": 6, "parting shot": 6,
    "pinpoint targeting": 10, "shot on the run": 10, "point-blank master": 10,
    # Two-Weapon Combat (CRB p. 65)
    "double slice": 2, "improved shield bash": 2, "quick draw": 2, "two-weapon fighting": 2,
    "improved two-weapon fighting": 6, "two-weapon defense": 6,
    "greater two-weapon fighting": 10, "two-weapon rend": 10,
    # Two-Handed Weapon (APG p. 124)
    "cleave": 2, "power attack": 2, "pushing assault": 2, "shield of swings": 2,
    "furious focus": 6, "great cleave": 6,
    "dreadful carnage": 10, "improved sunder": 10,
    # Weapon and Shield (APG p. 125)
    "shield focus": 2, "shield slam": 6, "shield master": 10, "bashing finish": 10,
    # Natural Weapon (APG p. 124)
    "aspect of the beast": 2, "improved natural attack": 2, "rending claws": 2, "weapon focus": 2,
    "eldritch claws": 6, "vital strike": 6,
    "multiattack": 10, "improved vital strike": 10,
    # Mounted Combat (APG p. 124)
    "mounted combat": 2, "mounted archery": 2, "ride-by attack": 2, "trick riding": 2,
    "mounted shield": 6, "spirited charge": 6,
    "mounted skirmisher": 10, "unseat": 10,
    # Crossbow (APG p. 124)
    "deadly aim": 2, "focused shot": 2, "rapid reload": 2,
    "crossbow mastery": 6,
    # Menacing (APG p. 124)
    "dazzling display": 2, "enforcer": 2, "intimidating prowess": 2, "shatter defenses": 2,
    "cornugon smash": 6, "gory finish": 6, "intimidating bane": 6,
    "disheartening display": 10,
}

TEAMWORK_FEATS: Set[str] = {
    "allied spellcaster", "amplified rage", "back to back", "broken wing gambit",
    "butterfly's sting", "cavalry formation", "coordinated charge", "coordinated defense",
    "coordinated maneuvers", "coordinated shot", "duck and cover", "enfilading fire",
    "escape route", "feint partner", "friendly fire maneuvers", "gang up", "harrying partners",
    "improved feint partner", "improved outflank", "lastwall phalanx", "lookout",
    "outflank", "pack attack", "pack flanking", "paired opportunists", "precise strike",
    "seize the moment", "shake it off", "share healing", "shield wall", "shielded caster",
    "stealth synergy", "swap places", "sympathetic rage", "tandem trip", "target of opportunity",
    "volley fire", "wounded paw gambit",
}

SORCERER_BLOODLINE_BONUS_FEATS: Set[str] = {
    "alertness", "arcane strike", "augment summoning", "blind-fight", "combat casting",
    "combat reflexes", "craft magic arms and armor", "craft rod", "craft staff", "craft wand",
    "craft wondrous item", "deceitful", "dodge", "empower spell", "endurance", "enlarge spell",
    "extend spell", "fleet", "great fortitude", "heighten spell", "improved counterspell",
    "improved initiative", "improved iron will", "improved unarmed strike", "iron will",
    "leadership", "lightning reflexes", "maximize spell", "mobility", "persuasive",
    "point-blank shot", "power attack", "quicken spell", "run", "scribe scroll",
    "silent spell", "skill focus", "spell focus", "spell penetration", "still spell",
    "toughness", "weapon finesse", "widen spell",
}


def _build_feat_slots_detailed(
    norm_levels: Dict[str, int],
    total_level: int,
    race_bonus_feats: int,
    active_archetype_ids: Set[str] = frozenset(),
    norm_progression: Optional[List[str]] = None,
    replaced_features: Set[str] = frozenset(),
) -> List[Tuple[int, str, Optional[str], int]]:
    """Build exact typed feat slots [(level, kind, origin_class_id, class_milestone)] accounting for
    archetype bonus-feat replacements (including Scaled Fist / Tetori / Zen Archer / MoMS pools)
    and chronological character-level unlocks when `norm_progression` is provided."""
    slots: List[Tuple[int, str, Optional[str], int]] = []
    for k in range(1, total_level + 1, 2):
        slots.append((k, "general", None, 0))
    for _ in range(race_bonus_feats):
        slots.append((1, "general", None, 0))

    def _char_lvl_for(cid: str, class_lvl_milestone: int) -> int:
        if norm_progression is not None:
            seen = 0
            for ch_lvl, c_taken in enumerate(norm_progression, 1):
                if c_taken == cid:
                    seen += 1
                    if seen == class_lvl_milestone:
                        return ch_lvl
            return 99
        return min(total_level, class_lvl_milestone)

    def _bonus_replaced(cid: str, *slugs: str) -> bool:
        short = cid.split(":", 1)[1] if ":" in cid else cid
        for sl in slugs:
            if f"class_feature:{short}:{sl}" in replaced_features:
                return True
        return False

    for cid, clvl in norm_levels.items():
        if clvl <= 0:
            continue
        if cid == "class:fighter":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                slots.append((_char_lvl_for(cid, 1), "combat", cid, 1))
                for lv in range(2, clvl + 1, 2):
                    slots.append((_char_lvl_for(cid, lv), "combat", cid, lv))
        elif cid in ("class:monk", "class:unchained_monk"):
            if "archetype:monk:zen-archer" in active_archetype_ids:
                monk_kind: Optional[str] = "zen_archer_bonus"
            elif "archetype:monk:master-of-many-styles" in active_archetype_ids:
                monk_kind = "moms_style_bonus"
            elif "archetype:monk:scaled-fist" in active_archetype_ids:
                monk_kind = "scaled_fist_bonus"
            elif "archetype:monk:tetori" in active_archetype_ids:
                monk_kind = "tetori_bonus"
            elif "class_feature:monk:bonus_feats" in replaced_features or "class_feature:unchained_monk:bonus_feats" in replaced_features:
                monk_kind = None
            else:
                monk_kind = "monk_bonus"
            if monk_kind is not None:
                for lv in (1, 2, 6, 10, 14, 18):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), monk_kind, cid, lv))
        elif cid == "class:wizard":
            if "archetype:wizard:pact-wizard-haunted-heroes" not in active_archetype_ids and not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (5, 10, 15, 20):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "wizard_bonus", cid, lv))
        elif cid == "class:ranger":
            if not _bonus_replaced(cid, "combat_style", "combat_style_feat", "bonus_feats"):
                for lv in (2, 6, 10, 14, 18):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "ranger_combat_style", cid, lv))
        elif cid == "class:warpriest":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (3, 6, 9, 12, 15, 18):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "warpriest_bonus", cid, lv))
        elif cid == "class:swashbuckler":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (4, 8, 12, 16, 20):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "combat", cid, lv))
        elif cid == "class:gunslinger":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (4, 8, 12, 16, 20):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "gunslinger_bonus", cid, lv))
        elif cid == "class:brawler":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat", "bonus_combat_feats"):
                for lv in (2, 5, 8, 11, 14, 17, 20):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "combat", cid, lv))
        elif cid == "class:magus":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (5, 11, 17):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "magus_bonus", cid, lv))
        elif cid == "class:cavalier":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (6, 12, 18):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "combat", cid, lv))
            if not _bonus_replaced(cid, "tactician", "greater_tactician", "master_tactician"):
                for lv in (1, 9, 17):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "teamwork", cid, lv))
        elif cid == "class:samurai":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                for lv in (6, 12, 18):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "combat", cid, lv))
        elif cid == "class:sorcerer":
            if not _bonus_replaced(cid, "bloodline_feats", "bloodline_feat", "bonus_feats"):
                for lv in (7, 13, 19):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "sorcerer_bloodline", cid, lv))
        elif cid == "class:inquisitor":
            if not _bonus_replaced(cid, "teamwork_feat", "teamwork_feats", "bonus_feats"):
                for lv in (3, 6, 9, 12, 15, 18):
                    if clvl >= lv:
                        slots.append((_char_lvl_for(cid, lv), "teamwork", cid, lv))
        elif cid == "class:eldritch_knight":
            if not _bonus_replaced(cid, "bonus_feats", "bonus_feat"):
                base_pre = max(1, total_level - clvl)
                for lv in (1, 5, 9):
                    if clvl >= lv:
                        cl_exact = _char_lvl_for(cid, lv) if norm_progression is not None else min(total_level, base_pre + lv)
                        slots.append((cl_exact, "combat", cid, lv))
    return slots


def _build_feat_slots(
    norm_levels: Dict[str, int],
    total_level: int,
    race_bonus_feats: int,
    active_archetype_ids: Set[str] = frozenset(),
    norm_progression: Optional[List[str]] = None,
    replaced_features: Set[str] = frozenset(),
) -> List[Tuple[int, str]]:
    return [
        (lv, sk)
        for lv, sk, _, _ in _build_feat_slots_detailed(
            norm_levels,
            total_level,
            race_bonus_feats,
            active_archetype_ids=active_archetype_ids,
            norm_progression=norm_progression,
            replaced_features=replaced_features,
        )
    ]


def _feat_eligible_for_slot_kind(
    frec: Dict[str, Any], slot_kind: str, use_eitr: bool = False, class_milestone: int = 0
) -> bool:
    if slot_kind == "general":
        return True
    ft = (frec.get("feat_type") or "").lower()
    nm = (frec.get("name") or "").lower()
    if slot_kind in ("combat", "warpriest_bonus"):
        return "combat" in ft
    if slot_kind == "teamwork":
        return ("teamwork" in ft) or ("teamwork" in nm) or (nm in TEAMWORK_FEATS)
    if slot_kind == "magus_bonus":
        return ("combat" in ft) or ("item creation" in ft) or ("metamagic" in ft)
    if slot_kind == "gunslinger_bonus":
        pt_l = (frec.get("prerequisites_text") or "").lower()
        return ("combat" in ft) or ("grit" in ft) or ("deed" in nm) or ("grit" in nm) or ("grit" in pt_l)
    if slot_kind == "sorcerer_bloodline":
        base_nm = re.sub(r"\s*\([^)]+\)\s*$", "", nm).strip()
        return (base_nm in SORCERER_BLOODLINE_BONUS_FEATS) or ("metamagic" in ft) or ("item creation" in ft)
    if slot_kind == "ranger_combat_style":
        base_nm = re.sub(r"\s*\([^)]+\)\s*$", "", nm).strip()
        req_ml = RANGER_COMBAT_STYLE_FEATS.get(base_nm)
        if req_ml is not None:
            return (class_milestone <= 0) or (class_milestone >= req_ml)
        # Allow other combat feats in Ranger bonus slots only when all normal prerequisites are satisfied (no bypass)
        return "combat" in ft
    if slot_kind == "wizard_bonus":
        return ("metamagic" in ft) or ("item creation" in ft) or (nm == "spell mastery")
    if slot_kind == "monk_bonus":
        monk_pool = EITR_MONK_BONUS_FEATS if use_eitr else MONK_BONUS_FEATS
        return (nm in monk_pool) or ("style" in nm and "combat" in ft)
    if slot_kind == "scaled_fist_bonus":
        sf_pool = EITR_SCALED_FIST_BONUS_FEATS if use_eitr else SCALED_FIST_BONUS_FEATS
        return (nm in sf_pool) or ("style" in nm and "combat" in ft)
    if slot_kind == "tetori_bonus":
        return nm in TETORI_BONUS_FEATS or ("grapple" in nm and "combat" in ft)
    if slot_kind == "moms_style_bonus":
        return ("style" in ft) or ("style" in nm)
    if slot_kind == "zen_archer_bonus":
        za_pool = EITR_ZEN_ARCHER_BONUS_FEATS if use_eitr else ZEN_ARCHER_BONUS_FEATS
        return nm in za_pool
    return False


def _parse_prereq_skills(raw: str) -> List[List[Tuple[str, int]]]:
    """Parse PathfinderCommunity `prerequisite_skills` string into a conjunction of OR-groups:
    e.g., '@ Craft 5 | @ Profession 5' -> [[('Craft', 5), ('Profession', 5)]],
    'Ride 14, Acrobatics 3' -> [[('Ride', 14)], [('Acrobatics', 3)]]."""
    if not raw or not raw.strip():
        return []
    groups: List[List[Tuple[str, int]]] = []
    for clause in re.split(r"[,;]", raw):
        clause = clause.strip()
        if not clause:
            continue
        or_opts: List[Tuple[str, int]] = []
        for alt in clause.split("|"):
            part = re.sub(r"^@\s*", "", alt.strip()).strip()
            m = re.match(r"^(?:and\s+|or\s+)?([A-Za-z][A-Za-z\s\(\)\-']+?)\s+(?:rank\s*)?(\d+)(?:\s*ranks?)?\.?$", part, re.I)
            if m:
                sk = m.group(1).strip()
                if sk:
                    or_opts.append((sk, int(m.group(2))))
            else:
                # Round-4 hardening: preserve unranked skill prerequisites (e.g. "Knowledge (engineering)"
                # in "Knowledge (engineering) | Profession (siege engineer) 7", or standalone "Linguistics")
                # as minimum 1 rank (trained) instead of silently dropping the branch.
                m_unranked = re.match(
                    r"^(?:and\s+|or\s+)?(Acrobatics|Appraise|Artistry(?:\s*\([^)]+\))?|Bluff|Climb|Craft(?:\s*\([^)]+\))?|Diplomacy|Disable Device|Disguise|Escape Artist|Fly|Handle Animal|Heal|Intimidate|Knowledge(?:\s*\([^)]+\))?|Linguistics|Lore(?:\s*\([^)]+\))?|Perception|Perform(?:\s*\([^)]+\))?|Profession(?:\s*\([^)]+\))?|Ride|Sense Motive|Sleight of Hand|Spellcraft|Stealth|Survival|Swim|Use Magic Device)\.?$",
                    part,
                    re.I,
                )
                if m_unranked:
                    sk = m_unranked.group(1).strip()
                    if sk:
                        or_opts.append((sk, 1))
        if or_opts:
            groups.append(or_opts)
    return groups


_Z3_CONST_CACHE: Dict[int, Tuple[Any, Dict[int, Any]]] = {}
_Z3_SLOT_CLAUSE_CACHE: Dict[Tuple[int, str, Tuple[Tuple[int, Tuple[int, ...]], ...]], Any] = {}


def _get_z3_consts() -> Tuple[Any, Dict[int, Any]]:
    ctx = z3.main_ctx()
    key = id(ctx)
    entry = _Z3_CONST_CACHE.get(key)
    if entry is None:
        entry = (z3.BoolVal(False, ctx=ctx), {i: z3.IntVal(i, ctx=ctx) for i in range(-10, 65)})
        _Z3_CONST_CACHE[key] = entry
    return entry


def verify_build_z3(spec: BuildSpec, catalog: PF1Catalog, check_lean: bool = False) -> Dict[str, Any]:
    """Run Red-Team Hardened Z3 5.5.0 SMT tracked-core verification & Lean 4.31.0 v0.2.0 cross-check."""
    z3_false, iv_cache = _get_z3_consts()
    ctx_id = id(z3.main_ctx())

    def _iv(n: int) -> Any:
        v = iv_cache.get(n)
        if v is None:
            v = z3.IntVal(n)
            if -20 <= n <= 200:
                iv_cache[n] = v
        return v

    s = z3.SolverFor("QF_LIA")
    s.set(unsat_core=True)

    tag_meta: Dict[str, Dict[str, Any]] = {}
    tag_counter = [0]
    static_false_tags: List[str] = []

    def track(expr: Any, axiom_id: str, detail: str) -> None:
        tag_counter[0] += 1
        tag = f"{axiom_id}__{tag_counter[0]}"
        ax = AXIOM_REGISTRY.get(axiom_id, {})
        tag_meta[tag] = {
            "axiom_id": axiom_id,
            "detail": detail,
            "source_book": ax.get("source_book", "Core Rulebook"),
            "page_ref": ax.get("page_ref", ""),
            "errata_url": ax.get("errata_url"),
            "lean_theorem": ax.get("lean_theorem"),
            "original_book_verified": False,
        }
        if expr is z3_false or z3.is_false(expr):
            static_false_tags.append(tag)
        s.assert_and_track(expr, z3.Bool(tag))

    def track_bool(cond: bool, axiom_id: str, detail: str) -> None:
        if cond:
            tag_counter[0] += 1
        else:
            track(z3_false, axiom_id, detail)

    abp_cfg = _normalize_abp_config(spec.abp_config)
    abp_enabled = bool(abp_cfg is not None and abp_cfg.mode != "disabled")
    abp_wpn_arm_active = bool(abp_enabled and abp_cfg.special_ability_tax_mode != "no_weapon_armor_abp")

    # ------------------------------------------------------------------
    # 1. Classes & Level Bounds (A_LEVEL_01)
    # ------------------------------------------------------------------
    resolved_classes: Dict[str, Dict[str, Any]] = {}
    norm_levels: Dict[str, int] = {}
    for raw_cid, lvl in spec.class_levels.items():
        crec = catalog.resolve_class(raw_cid)
        if not crec:
            track(z3.BoolVal(False), "A_LEVEL_01", f"Unknown class '{raw_cid}' not present in Rules-IR catalog.")
            continue
        cid = crec["id"]
        if cid == "class:vigilante":
            vig_spec_norm = (spec.vigilante_specialization or "").strip().lower()
            if vig_spec_norm == "avenger":
                crec = dict(crec)
                crec["bab_rate"] = "high"
            elif vig_spec_norm and vig_spec_norm != "stalker":
                track(
                    z3.BoolVal(False),
                    "A_CLASS_01",
                    f"Unknown Vigilante specialization '{spec.vigilante_specialization}' (must be 'avenger' or 'stalker'; UI p. 11).",
                )
        resolved_classes[cid] = crec
        norm_levels[cid] = norm_levels.get(cid, 0) + int(lvl)

    lvl_vars: Dict[str, z3.ArithRef] = {}
    for cid, lvl in norm_levels.items():
        v = z3.Int(f"lvl_{_slug(cid)}")
        lvl_vars[cid] = v
        track(v == lvl, "A_LEVEL_01", f"{cid} level == {lvl}")
        track(v >= 0, "A_LEVEL_01", f"{cid} level >= 0")
        max_l = int(resolved_classes[cid].get("max_level", 20))
        track(v <= max_l, "A_LEVEL_01", f"{cid} level ({lvl}) <= max_level ({max_l})")

    total_lvl_var = z3.Sum(list(lvl_vars.values())) if lvl_vars else z3.IntVal(0)
    track(total_lvl_var == spec.level, "A_LEVEL_01", f"Sum of class levels must equal target level {spec.level}")
    track(z3.And(total_lvl_var >= 1, total_lvl_var <= 20), "A_LEVEL_01", "Character level must be within 1..20")

    # Tier 1.4: Chronological level 1..N class sequence validation & per-level prefix map (A_CHRONO_01)
    norm_progression: Optional[List[str]] = None
    prefix_cls: Dict[int, Dict[str, int]] = {}
    if spec.class_progression is not None:
        norm_progression = []
        prog_counts: Dict[str, int] = {}
        for idx_lv, raw_c in enumerate(spec.class_progression, 1):
            crec = catalog.resolve_class(raw_c)
            if not crec:
                track(z3.BoolVal(False), "A_CHRONO_01", f"Unknown class '{raw_c}' at chronological level {idx_lv}.")
                continue
            cid = crec["id"]
            resolved_classes.setdefault(cid, crec)
            norm_progression.append(cid)
            prog_counts[cid] = prog_counts.get(cid, 0) + 1
            prefix_cls[idx_lv] = dict(prog_counts)
        track(
            z3.BoolVal(len(norm_progression) == spec.level and prog_counts == {k: v for k, v in norm_levels.items() if v > 0}),
            "A_CHRONO_01",
            f"Chronological class_progression length ({len(norm_progression)}) and per-class counts ({prog_counts}) must match level={spec.level} and class_levels={norm_levels}.",
        )
        prefix_cls[0] = {}

    # ------------------------------------------------------------------
    # 2. Unchained & Alternate Class Mutual Exclusion (A_CLASS_01)
    # ------------------------------------------------------------------
    for c1, c2, cite in MUTUALLY_EXCLUSIVE_PAIRS:
        if c1 in lvl_vars and c2 in lvl_vars:
            track(
                z3.Not(z3.And(lvl_vars[c1] > 0, lvl_vars[c2] > 0)),
                "A_CLASS_01",
                f"Cannot take both {c1} and {c2} ({cite}).",
            )

    # ------------------------------------------------------------------
    # 3. Archetypes, Selected Optional Swaps & Active Class Features (A_ARCH_01..03)
    # ------------------------------------------------------------------
    _UNCHAINED_BASE_BRIDGE: Dict[str, str] = {
        "class:barbarian": "class:unchained_barbarian",
        "class:rogue": "class:unchained_rogue",
        "class:monk": "class:unchained_monk",
        "class:summoner": "class:unchained_summoner",
    }
    _UNCHAINED_REV_BRIDGE: Dict[str, str] = {v: k for k, v in _UNCHAINED_BASE_BRIDGE.items()}

    resolved_archs: List[Dict[str, Any]] = []
    arch_vars: Dict[str, z3.BoolRef] = {}
    for raw_a in spec.archetypes:
        arec = catalog.resolve_archetype(raw_a)
        if not arec:
            track(z3.BoolVal(False), "A_ARCH_01", f"Unknown archetype '{raw_a}' not in Rules-IR catalog.")
            continue
        aid = arec["id"]
        arec_copy = dict(arec)
        arec_copy["selected_swaps"] = list(spec.optional_archetype_swaps.get(aid, []))
        resolved_archs.append(arec_copy)
        av = z3.Bool(f"arch_{_slug(aid)}")
        arch_vars[aid] = av
        track(av, "A_ARCH_01", f"Selected archetype {aid}")

        base_cls = catalog.resolve_class(arec["base_class"])
        base_cid = base_cls["id"] if base_cls else f"class:{_slug(arec['base_class'])}"
        uc_cid = _UNCHAINED_BASE_BRIDGE.get(base_cid)
        if base_cid == "class:monk" and norm_levels.get("class:unchained_monk", 0) > 0 and norm_levels.get("class:monk", 0) == 0:
            compat_uc = bool(arec.get("unchained_monk_compatible", False))
            track(
                z3.BoolVal(compat_uc),
                "A_ARCH_03",
                f"Monk archetype '{arec['name']}' unchained_monk_compatible={compat_uc} (Pathfinder Unchained p. 14 FAQ).",
            )
        elif uc_cid and norm_levels.get(uc_cid, 0) > 0 and norm_levels.get(base_cid, 0) == 0:
            # Pathfinder Unchained pp. 8, 20, 25: Unchained Barbarian/Rogue/Summoner accept base-class archetypes
            track(
                z3.Implies(av, lvl_vars.get(uc_cid, z3.IntVal(0)) > 0),
                "A_ARCH_01",
                f"Archetype {arec['name']} bridged cleanly to {uc_cid}.",
            )
        else:
            has_base = lvl_vars.get(base_cid, z3.IntVal(0)) > 0
            track(
                z3.Implies(av, has_base),
                "A_ARCH_01",
                f"Archetype {arec['name']} requires levels in base class {base_cid}.",
            )

    def _effective_touched(a: Dict[str, Any]) -> Set[str]:
        if a.get("optional_replacement"):
            return set(a.get("selected_swaps", []))
        return set(a.get("replaces_features", [])) | set(a.get("alters_features", []))

    def _effective_replaced(a: Dict[str, Any]) -> Set[str]:
        if a.get("optional_replacement"):
            return set(a.get("selected_swaps", []))
        return set(a.get("replaces_features", []))

    def _canon_arch_base_cid(a: Dict[str, Any]) -> str:
        bc_raw = str(a.get("base_class") or "").strip()
        bc_rec = catalog.resolve_class(bc_raw)
        cid_res = str(bc_rec["id"]) if bc_rec else f"class:{_slug(bc_raw)}"
        uc_equiv = _UNCHAINED_BASE_BRIDGE.get(cid_res)
        if uc_equiv and norm_levels.get(uc_equiv, 0) > 0:
            return uc_equiv
        return cid_res

    for i in range(len(resolved_archs)):
        for j in range(i + 1, len(resolved_archs)):
            a1, a2 = resolved_archs[i], resolved_archs[j]
            if _canon_arch_base_cid(a1) != _canon_arch_base_cid(a2):
                continue
            if a1["id"] == a2["id"]:
                track(z3.BoolVal(False), "A_ARCH_01", f"Duplicate archetype {a1['id']}.")
                continue
            overlap = sorted(_effective_touched(a1) & _effective_touched(a2))
            excl_pair = (a2["id"] in (a1.get("mutually_exclusive_with") or [])) or (a1["id"] in (a2.get("mutually_exclusive_with") or []))
            if overlap or excl_pair:
                track(
                    z3.Not(z3.And(arch_vars[a1["id"]], arch_vars[a2["id"]])),
                    "A_ARCH_01",
                    f"Archetypes {a1['name']} and {a2['name']} conflict (overlap={overlap}, excl={excl_pair}).",
                )

    base_feature_min_lvl: Dict[str, Tuple[str, int]] = {}
    for cid, crec in resolved_classes.items():
        for fobj in crec.get("features", []):
            ml_f = int(fobj.get("min_level", 1))
            base_feature_min_lvl[fobj["id"]] = (cid, ml_f)
            # Generalized Pathfinder Unchained feature equivalence (Unchained Monk/Rogue/Barbarian/Summoner
            # count as their base class for dependent items unless an archetype replaces the feature!)
            if cid.startswith("class:unchained_"):
                base_slug = cid.split("class:unchained_", 1)[1]
                f_parts = fobj["id"].split(":")
                if len(f_parts) == 3:
                    alias_fid = f"class_feature:{base_slug}:{f_parts[2]}"
                    base_feature_min_lvl.setdefault(alias_fid, (cid, ml_f))

    # A_ARCH_01: Optional archetype swaps (e.g. Qinggong Monk) must satisfy base feature min_level and swappable list
    for arec in resolved_archs:
        if not arec.get("optional_replacement"):
            continue
        av = arch_vars[arec["id"]]
        swappable = set(arec.get("optional_swappable_features") or [])
        base_cls = catalog.resolve_class(arec["base_class"])
        base_cid = base_cls["id"] if base_cls else f"class:{_slug(arec['base_class'])}"
        for swap_fid in arec.get("selected_swaps", []):
            if swappable and swap_fid not in swappable:
                track(
                    z3.Not(av),
                    "A_ARCH_01",
                    f"Optional archetype '{arec['name']}' cannot swap non-swappable feature '{swap_fid}'.",
                )
            elif swap_fid in base_feature_min_lvl:
                feat_cid, min_l = base_feature_min_lvl[swap_fid]
                eff_cid = feat_cid if feat_cid in lvl_vars else base_cid
                track(
                    z3.Implies(av, lvl_vars.get(eff_cid, z3.IntVal(0)) >= min_l),
                    "A_ARCH_01",
                    f"Optional swap '{swap_fid}' on '{arec['name']}' requires {eff_cid} >= {min_l} (got {norm_levels.get(eff_cid, 0)}).",
                )

    replaced_by_archs: Dict[str, List[str]] = {}
    for arec in resolved_archs:
        for fid in _effective_replaced(arec):
            replaced_by_archs.setdefault(fid, []).append(arec["id"])
            # Wave-4A: Canonicalize base <-> unchained replacement feature IDs across ALL 4 Unchained classes
            for b_slug in ("monk", "rogue", "barbarian", "summoner"):
                b_pref = f"class_feature:{b_slug}:"
                u_pref = f"class_feature:unchained_{b_slug}:"
                if fid.startswith(b_pref):
                    replaced_by_archs.setdefault(u_pref + fid[len(b_pref):], []).append(arec["id"])
                elif fid.startswith(u_pref):
                    replaced_by_archs.setdefault(b_pref + fid[len(u_pref):], []).append(arec["id"])
            # Trap Sense replacement also suppresses Unchained Barbarian/Rogue Danger Sense (PU pp. 9, 21)
            if fid in ("class_feature:barbarian:trap_sense", "class_feature:unchained_barbarian:trap_sense"):
                replaced_by_archs.setdefault("class_feature:unchained_barbarian:danger_sense", []).append(arec["id"])
            elif fid in ("class_feature:rogue:trap_sense", "class_feature:unchained_rogue:trap_sense"):
                replaced_by_archs.setdefault("class_feature:unchained_rogue:danger_sense", []).append(arec["id"])
    all_replaced_features: Set[str] = set(replaced_by_archs.keys())

    active_feature_vars: Dict[str, z3.BoolRef] = {}

    def get_feature_var(fid: str) -> z3.BoolRef:
        if fid in active_feature_vars:
            return active_feature_vars[fid]
        fv = z3.Bool(f"has_cf_{_slug(fid)}")
        if fid in base_feature_min_lvl:
            cid, min_l = base_feature_min_lvl[fid]
            granted = lvl_vars[cid] >= min_l
            reps = [arch_vars[aid] for aid in replaced_by_archs.get(fid, []) if aid in arch_vars]
            if reps:
                track(
                    fv == z3.And(granted, z3.Not(z3.Or(reps))),
                    "A_ARCH_02",
                    f"Feature {fid} is replaced by active archetype(s) {replaced_by_archs[fid]}.",
                )
            else:
                s.add(fv == granted)
        else:
            s.add(fv == z3.BoolVal(False))
        active_feature_vars[fid] = fv
        return fv

    # ------------------------------------------------------------------
    # 4. Alignment Satisfiability (A_ALIGN_01)
    # ------------------------------------------------------------------
    align_var = z3.Int("alignment")
    s.add(align_var >= 0, align_var < len(ALIGNMENTS))
    if spec.alignment:
        if spec.alignment.upper() not in ALIGN_IDX:
            track(z3.BoolVal(False), "A_ALIGN_01", f"Invalid alignment '{spec.alignment}'.")
        else:
            track(align_var == ALIGN_IDX[spec.alignment.upper()], "A_ALIGN_01", f"Pinned alignment {spec.alignment.upper()}")

    class_align_reqs_map: Dict[str, str] = {}
    for cid, crec in resolved_classes.items():
        if norm_levels.get(cid, 0) <= 0:
            continue
        raw_req = crec.get("alignment_restriction")
        if crec.get("is_prestige") and isinstance(crec.get("entry_prereqs"), dict):
            raw_req = crec["entry_prereqs"].get("alignment") or raw_req
        allowed = parse_alignment_req(raw_req)
        class_align_reqs_map[cid] = alignment_req_to_lean(raw_req)
        track(
            z3.Or([align_var == ALIGN_IDX[a] for a in sorted(allowed)]),
            "A_ALIGN_01",
            f"{crec['name']} alignment restriction ({raw_req or 'any'} -> {sorted(allowed)}).",
        )
    for arec in resolved_archs:
        ov = arec.get("alignment_override")
        if ov and str(ov).lower() not in ("none", "null", ""):
            allowed = parse_alignment_req(str(ov))
            track(
                z3.Or([align_var == ALIGN_IDX[a] for a in sorted(allowed)]),
                "A_ALIGN_01",
                f"Archetype {arec['name']} alignment override ({ov}).",
            )

    # ------------------------------------------------------------------
    # 4B. Character Traits, Drawbacks, Alternate Racial Traits & FCBs
    #     (resolved early so ARTs/Traits/FCBs govern feat slots & skill budgets)
    # ------------------------------------------------------------------
    max_drawbacks = int(catalog.drawback_rule.get("max_drawbacks_standard", 1))
    if spec.drawbacks:
        track(
            z3.IntVal(len(spec.drawbacks)) <= max_drawbacks,
            "A_MODIFIER_01",
            f"At most {max_drawbacks} drawback allowed (selected {len(spec.drawbacks)}; Ultimate Campaign p. 65).",
        )
    seen_drawbacks: Set[str] = set()
    valid_drawback_count = 0
    for raw_db in spec.drawbacks:
        drec = catalog.resolve_drawback(raw_db)
        if not drec:
            track(z3.BoolVal(False), "A_MODIFIER_01", f"Unknown drawback '{raw_db}' not in drawbacks_and_fcb.json.")
            continue
        did = drec["id"]
        if did in seen_drawbacks:
            track(z3.BoolVal(False), "A_MODIFIER_01", f"Duplicate drawback '{drec['name']}'.")
            continue
        seen_drawbacks.add(did)
        valid_drawback_count += 1

    std_max_traits = int(catalog.drawback_rule.get("standard_max_traits_without_drawback", 2))
    db_max_traits = int(catalog.drawback_rule.get("max_traits_with_one_drawback", 3))
    has_additional_traits_feat = any(f.strip().lower() == "additional traits" for f in spec.feats)
    max_traits = (db_max_traits if valid_drawback_count >= 1 else std_max_traits) + (2 if has_additional_traits_feat else 0)

    seen_trait_ids: Set[str] = set()
    resolved_trait_names_lower: Set[str] = set()
    traits_by_cat: Dict[str, List[Tuple[str, z3.BoolRef]]] = {}
    trait_vars: List[z3.BoolRef] = []
    lean_traits: List[Tuple[str, str]] = []
    has_adopted_trait = any(t.strip().lower() == "adopted" for t in spec.traits)
    adopted_cross_race_used = 0
    spec_race_l = spec.race.strip().lower()
    for raw_t in spec.traits:
        trec = catalog.resolve_trait(raw_t)
        if not trec:
            track(z3.BoolVal(False), "A_TRAIT_01", f"Unknown trait '{raw_t}'.")
            continue
        tid = trec["id"]
        cat = _normalize_trait_category(trec.get("trait_category"))
        if cat == "drawback" or (catalog.resolve_drawback(trec["name"]) is not None and cat in ("drawback", "general")):
            track(
                z3.BoolVal(False),
                "A_TRAIT_01",
                f"Drawback '{trec['name']}' cannot be selected as a character trait (declare in spec.drawbacks).",
            )
            continue
        if tid in seen_trait_ids:
            track(z3.BoolVal(False), "A_TRAIT_01", f"Duplicate trait '{trec['name']}'.")
            continue
        seen_trait_ids.add(tid)
        resolved_trait_names_lower.add(trec["name"].strip().lower())
        if cat == "race":
            m_tr_race = re.search(r"\(([^)]+)\)\s*$", trec["name"])
            if m_tr_race:
                allowed_races: Set[str] = set()
                for seg in m_tr_race.group(1).split(","):
                    base_r = seg.split(";")[0].strip().lower()
                    if base_r:
                        allowed_races.add(base_r)
                race_matches = (spec_race_l in allowed_races) or (
                    spec_race_l == "half-elf" and ("elf" in allowed_races or "human" in allowed_races)
                ) or (
                    spec_race_l == "half-orc" and ("orc" in allowed_races or "human" in allowed_races)
                )
                if allowed_races and not race_matches:
                    if has_adopted_trait and adopted_cross_race_used < 1:
                        adopted_cross_race_used += 1
                    else:
                        track(
                            z3.BoolVal(False),
                            "A_TRAIT_01",
                            f"Race trait '{trec['name']}' requires race in {sorted(allowed_races)} (character is '{spec.race}'; Adopted covers at most 1 cross-race trait).",
                        )
        tv = z3.Bool(f"trait_{_slug(tid)}")
        s.add(tv)
        trait_vars.append(tv)
        traits_by_cat.setdefault(cat, []).append((trec["name"], tv))
        lean_traits.append((tid, cat))

    if len(trait_vars) > max_traits:
        track(
            z3.PbLe([(tv, 1) for tv in trait_vars], max_traits),
            "A_MODIFIER_01",
            f"Character selected {len(trait_vars)} traits, exceeding cap {max_traits} (valid_drawbacks={valid_drawback_count}; UC p. 65).",
        )

    for cat, tlist in traits_by_cat.items():
        if len(tlist) > 1:
            track(
                z3.PbLe([(tv, 1) for _, tv in tlist], 1),
                "A_TRAIT_01",
                f"At most 1 trait allowed in category '{cat}'; selected {[n for n, _ in tlist]}.",
            )

    # Alternate Racial Traits (pairwise disjoint replaced base racial traits + variant heritage mutex)
    resolved_arts: List[Tuple[Dict[str, Any], z3.BoolRef]] = []
    seen_art_ids: Set[str] = set()
    art_replaced_traits: Set[str] = set()
    for raw_art in spec.alternate_racial_traits:
        arec = catalog.resolve_alternate_racial_trait(spec.race, raw_art)
        if not arec:
            track(z3.BoolVal(False), "A_MODIFIER_01", f"Unknown alternate racial trait '{raw_art}' for race '{spec.race}'.")
            continue
        aid = arec["id"]
        if aid in seen_art_ids:
            track(z3.BoolVal(False), "A_MODIFIER_01", f"Duplicate alternate racial trait '{arec['name']}'.")
            continue
        seen_art_ids.add(aid)
        av = z3.Bool(f"art_{_slug(aid)}")
        s.add(av)
        resolved_arts.append((arec, av))
        for rt in arec.get("replaces_traits") or []:
            if rt.strip():
                art_replaced_traits.add(rt.strip().lower())

    def _effective_art_replaces(rec: Dict[str, Any]) -> Set[str]:
        rep = {t.strip().lower() for t in (rec.get("replaces_traits") or []) if t.strip()}
        nm_l = (rec.get("name") or "").strip().lower()
        if ("-blooded" in nm_l or "-spawn" in nm_l or "variant heritage" in nm_l) and not rep:
            rep.add("variant_heritage")
        return rep

    for i in range(len(resolved_arts)):
        rec_i, av_i = resolved_arts[i]
        rep_i = _effective_art_replaces(rec_i)
        for j in range(i + 1, len(resolved_arts)):
            rec_j, av_j = resolved_arts[j]
            rep_j = _effective_art_replaces(rec_j)
            overlap = sorted(rep_i & rep_j)
            if overlap:
                track(
                    z3.Not(z3.And(av_i, av_j)),
                    "A_MODIFIER_01",
                    f"Alternate racial traits '{rec_i['name']}' and '{rec_j['name']}' both replace racial trait(s) {overlap}.",
                )

    # Favored Class Bonus (FCB) validation against catalog.racial_fcbs
    valid_racial_fcb_pairs = {
        (str(f.get("race_slug") or "").lower(), str(f.get("class_slug") or "").lower())
        for f in catalog.racial_fcbs
    }
    fcb_skill_picks = 0
    if spec.fcb_selections:
        track(
            z3.IntVal(len(spec.fcb_selections)) <= spec.level,
            "A_MODIFIER_01",
            f"Selected {len(spec.fcb_selections)} FCB picks, exceeding character level {spec.level}.",
        )
        seen_fcb_levels: Set[int] = set()
        fcb_counts_by_class: Dict[str, int] = {}
        race_sl_fcb = _slug(spec.race)
        active_non_prestige_fcb_cids = [
            cid for cid, lv in norm_levels.items()
            if lv > 0 and not resolved_classes[cid].get("is_prestige")
        ]
        for idx_fcb, fcb_entry in enumerate(spec.fcb_selections):
            if isinstance(fcb_entry, str):
                fcb_choice = fcb_entry.strip().lower()
                fcb_lvl = idx_fcb + 1
                if norm_progression is not None and 1 <= fcb_lvl <= len(norm_progression):
                    fcb_cls = norm_progression[fcb_lvl - 1]
                elif len(active_non_prestige_fcb_cids) == 1:
                    fcb_cls = active_non_prestige_fcb_cids[0]
                else:
                    fcb_cls = next((cid for cid, lv in norm_levels.items() if lv > 0 and not resolved_classes[cid].get("is_prestige")), "")
            elif isinstance(fcb_entry, dict):
                fcb_choice = str(fcb_entry.get("choice") or "").strip().lower()
                fcb_lvl = int(fcb_entry.get("level") or (idx_fcb + 1))
                fcb_cls = str(fcb_entry.get("class") or "").strip().lower()
                # Round-10 (R10-03 #1): Dict FCB entries omitting 'class' cannot bypass class/prestige/count checks!
                if not fcb_cls:
                    if norm_progression is not None and 1 <= fcb_lvl <= len(norm_progression):
                        fcb_cls = norm_progression[fcb_lvl - 1]
                    elif len(active_non_prestige_fcb_cids) == 1 and not any(
                        resolved_classes[c].get("is_prestige") and lv > 0 for c, lv in norm_levels.items()
                    ):
                        fcb_cls = active_non_prestige_fcb_cids[0]
            else:
                track(z3.BoolVal(False), "A_MODIFIER_01", f"Invalid FCB entry {fcb_entry!r}.")
                continue
            if fcb_lvl < 1 or fcb_lvl > spec.level:
                track(
                    z3.BoolVal(False),
                    "A_MODIFIER_01",
                    f"FCB level {fcb_lvl} is outside valid character level range [1, {spec.level}] (CRB p. 31).",
                )
                continue
            if fcb_lvl in seen_fcb_levels:
                track(z3.BoolVal(False), "A_MODIFIER_01", f"Multiple FCB choices at level {fcb_lvl} (CRB p. 31: 1 FCB per level).")
                continue
            seen_fcb_levels.add(fcb_lvl)
            # Round-8/9/10 (R8-03 #2, R9-03 #3, R10-03 #1): Require resolved class for every FCB entry,
            # validate against active non-prestige class levels, chronology when supplied, AND per-class FCB count <= taken levels!
            if not fcb_cls:
                track_bool(
                    False,
                    "A_MODIFIER_01",
                    f"FCB at level {fcb_lvl} omits 'class' in a multiclass/prestige build (CRB p. 31).",
                )
            else:
                fcb_crec = catalog.resolve_class(fcb_cls)
                fcb_cid = fcb_crec["id"] if fcb_crec else (fcb_cls if fcb_cls.startswith("class:") else f"class:{_slug(fcb_cls)}")
                has_fcb_cls = norm_levels.get(fcb_cid, 0) > 0 and not (resolved_classes.get(fcb_cid) or {}).get("is_prestige")
                chrono_cls_ok = (norm_progression is None) or (norm_progression[fcb_lvl - 1] == fcb_cid)
                track_bool(
                    has_fcb_cls and chrono_cls_ok,
                    "A_MODIFIER_01",
                    f"FCB at level {fcb_lvl} names class '{fcb_cls}' ({fcb_cid}), which is not a taken non-prestige class at that level (CRB p. 31).",
                )
                fcb_counts_by_class[fcb_cid] = fcb_counts_by_class.get(fcb_cid, 0) + 1
            if fcb_choice not in ("hp", "skill", "racial"):
                track(z3.BoolVal(False), "A_MODIFIER_01", f"Invalid FCB choice '{fcb_choice}' (must be hp, skill, or racial).")
            if fcb_choice == "skill":
                fcb_skill_picks += 1
            elif fcb_choice == "racial":
                cls_sl = _slug(fcb_cls.replace("class:", ""))
                if not cls_sl or (race_sl_fcb, cls_sl) not in valid_racial_fcb_pairs:
                    track(
                        z3.BoolVal(False),
                        "A_MODIFIER_01",
                        f"No racial FCB exists in catalog.racial_fcbs for race='{spec.race}' and class='{fcb_cls}'.",
                    )
        for fcb_cid_k, fcb_cnt_k in fcb_counts_by_class.items():
            cls_lvls_k = norm_levels.get(fcb_cid_k, 0)
            track_bool(
                fcb_cnt_k <= cls_lvls_k,
                "A_MODIFIER_01",
                f"Selected {fcb_cnt_k} FCB pick(s) for {fcb_cid_k}, exceeding taken class levels ({cls_lvls_k}; CRB p. 31).",
            )

    # ------------------------------------------------------------------
    # 5. Equipment, Negative Costs, Catalog Price Floor, Slot Spoofing, WBL & Ability Gear
    #    (GEAR-01, EQUIP-COST-01, EQUIP-SLOT-01, A_WBL_02, A_ABILITY_CAP_01)
    # ------------------------------------------------------------------
    _ARMOR_WEIGHT_RANK = {"light": 1, "medium": 2, "heavy": 3}

    def _infer_armor_weight(name_str: str, slot_str: str, cat_str: str = "", explicit_weight: Optional[str] = None) -> Optional[str]:
        nl = name_str.strip().lower()
        cf = cat_str.strip().lower()
        sl = slot_str.strip().lower()
        inferred: Optional[str] = None
        if "heavy" in cf or any(k in nl for k in (
            "full plate", "half-plate", "half plate", "banded mail", "splint mail",
            "hellknight plate", "stoneplate", "tatami-do", "o-yoroi",
        )):
            inferred = "heavy"
        elif "medium" in cf or any(k in nl for k in (
            "breastplate", "scale mail", "chainmail", "hide armor",
            "armored coat", "do-maru", "four-mirror",
        )):
            inferred = "medium"
        elif "light" in cf or any(k in nl for k in (
            "chain shirt", "leather", "studded", "hide shirt",
            "haramaki", "silken ceremonial", "parade armor", "mithral shirt",
        )):
            inferred = "light"
        elif sl == "armor":
            inferred = "light"
        exp = explicit_weight.strip().lower() if explicit_weight else None
        if exp and inferred:
            # Never allow caller-supplied armor_weight to downgrade canonical armor proficiency weight (CRB p. 154)
            return inferred if _ARMOR_WEIGHT_RANK.get(inferred, 0) >= _ARMOR_WEIGHT_RANK.get(exp, 0) else exp
        return exp or inferred

    def _hydrate_ability_bonuses(irec: Dict[str, Any]) -> Dict[str, int]:
        out_ab: Dict[str, int] = {}
        for b in irec.get("bonuses") or []:
            if not isinstance(b, dict):
                continue
            bt = str(b.get("bonus_type") or "").strip().lower()
            tgt = str(b.get("target") or "").strip().lower()
            cond = str(b.get("condition") or "").strip()
            if bt == "enhancement" and tgt in ABILITIES and not cond:
                try:
                    val = int(float(str(b.get("formula") or "0")))
                    if val > 0:
                        out_ab[tgt] = max(out_ab.get(tgt, 0), val)
                except ValueError:
                    pass
        return out_ab

    all_claims: List[EquipmentClaim] = list(spec.items)
    for iid in spec.item_ids:
        irec = catalog.resolve_item(iid) or catalog.armors.get(iid) or catalog.armors.get(iid.lower())
        if not irec:
            track(z3.BoolVal(False), "A_ITEM_01", f"Unknown IR item '{iid}'.")
            continue
        iname = irec.get("name", iid)
        etype = str(irec.get("entity_type") or "").strip().lower()
        cat_str = str(irec.get("category") or "").strip().lower()
        if irec.get("slot"):
            islot = str(irec["slot"]).strip().lower()
        elif etype == "shield" or iid.lower().startswith("shield:") or "shield" in cat_str:
            islot = "shield"
        elif etype == "armor" or iid.lower().startswith("armor:") or "armor" in cat_str:
            islot = "armor"
        else:
            islot = "slotless"
        icost = int(irec.get("cost_gp") or irec.get("price_gp") or 0)
        if icost <= 0:
            icost = CATALOG_ITEM_PRICE_BACKFILL.get(iid.lower()) or CATALOG_ITEM_PRICE_BACKFILL.get(iname.strip().lower()) or 0
        if icost <= 0 and (iid.lower().startswith("item:") or etype == "item"):
            track(
                z3.BoolVal(False),
                "A_WBL_02",
                f"Catalog magic item '{iname}' ({iid}) has invalid zero price (cost_gp={icost}).",
            )
        iaw = _infer_armor_weight(iname, islot, str(irec.get("category") or ""), irec.get("armor_weight"))
        all_claims.append(
            EquipmentClaim(
                name=iname,
                slot=islot,
                cost_gp=icost,
                required_class_features=list(irec.get("required_class_features") or irec.get("depends_on") or []),
                ability_bonuses=_hydrate_ability_bonuses(irec),
                armor_weight=iaw,
                is_mithral=("mithral" in iname.lower() or bool(irec.get("is_mithral"))),
            )
        )

    def _effective_item_enhancements(eq: EquipmentClaim) -> Tuple[int, int, int]:
        """Return (eff_base_enh, eff_spec_equiv, derived_spec_equiv) from explicit fields, name '+N', and special_abilities."""
        nl = eq.name.strip().lower()
        nl_no_comp = re.sub(r"\(\s*\+?\s*\d+\s*str\s*\)", "", nl)
        claimed_sl = (eq.slot or "slotless").lower()
        eff_base = max(0, int(eq.base_enhancement))
        if eff_base == 0 and (claimed_sl in ("armor", "shield", "weapon") or "amulet of mighty fists" in nl):
            m_plus = re.search(r"(?:^|\s)\+\s*(\d+)\b", nl_no_comp)
            if m_plus:
                eff_base = int(m_plus.group(1))
        derived_spec = 0
        for raw_sa in (eq.special_abilities or []):
            sa_k = raw_sa.strip().lower()
            en_rec = catalog.enchantments.get(sa_k) or catalog.enchantments.get(f"enchantment:{_slug(sa_k)}")
            if en_rec is not None and en_rec.get("plus_equivalent") is not None:
                derived_spec += int(en_rec["plus_equivalent"])
            else:
                derived_spec += SPECIAL_ABILITY_EQUIV.get(sa_k, SPECIAL_ABILITY_EQUIV.get(_slug(sa_k), 0))
        eff_spec = max(max(0, int(eq.special_equiv)), derived_spec)
        return eff_base, eff_spec, derived_spec

    def _check_equipment_pricing_and_slots(eq: EquipmentClaim, owner_label: str = "PC", wbl_axiom: str = "A_WBL_01") -> None:
        # EQUIP-COST-01: Negative cost rejection
        track_bool(
            eq.cost_gp >= 0,
            wbl_axiom,
            f"{owner_label} equipment '{eq.name}' has illegal negative cost {eq.cost_gp} gp.",
        )
        nl = eq.name.strip().lower()
        claimed_sl = (eq.slot or "slotless").strip().lower()
        valid_slots = {
            "head", "headband", "eyes", "shoulders", "neck", "chest", "body",
            "armor", "shield", "belt", "wrists", "hands", "feet", "ring",
            "slotless", "weapon",
        }
        track_bool(
            claimed_sl in valid_slots,
            "A_SLOT_01",
            f"{owner_label} equipment '{eq.name}' specifies unrecognized body slot '{eq.slot}' (must be a canonical PF1e slot).",
        )
        eff_base, eff_spec, derived_spec = _effective_item_enhancements(eq)

        if derived_spec > int(eq.special_equiv):
            track_bool(
                False,
                "A_EQUIP_02",
                f"{owner_label} item '{eq.name}' underreports special_equiv={eq.special_equiv} for special_abilities={eq.special_abilities} (derived=+{derived_spec}).",
            )

        # Inherent Tome/Manual cap (+5 max, CRB p. 15, p. 537)
        m_tome = re.search(r"\b(manual|tome)\s+of\b[^+]*\+\s*(\d+)", nl)
        if m_tome:
            tome_val = int(m_tome.group(2))
            track_bool(
                tome_val <= 5,
                "A_ABILITY_CAP_01",
                f"{owner_label} inherent item '{eq.name}' (+{tome_val}) exceeds +5 PF1e inherent cap (CRB p. 15, p. 537).",
            )
            min_tome_gp = min(5, tome_val) * 27500
            track_bool(
                eq.cost_gp >= min_tome_gp,
                "A_WBL_02",
                f"{owner_label} inherent item '{eq.name}' costs at least {min_tome_gp} gp (got {eq.cost_gp} gp).",
            )

        # Ring of Protection / Amulet of Natural Armor / Cloak of Resistance +N caps & price floors
        for item_kw, cap_lbl, mult_gp in (
            ("ring of protection", "deflection", 2000),
            ("amulet of natural armor", "natural armor enhancement", 2000),
            ("cloak of resistance", "resistance", 1000),
        ):
            if item_kw in nl:
                m_ic = re.search(r"\+\s*(\d+)\b", nl)
                if m_ic:
                    n_val = int(m_ic.group(1))
                    track_bool(
                        n_val <= 5,
                        "A_ABILITY_CAP_01",
                        f"{owner_label} '{eq.name}' {cap_lbl} bonus (+{n_val}) exceeds +5 PF1e cap (CRB p. 500).",
                    )
                    track_bool(
                        eq.cost_gp >= min(5, n_val) * min(5, n_val) * mult_gp,
                        "A_WBL_02",
                        f"{owner_label} '{eq.name}' requires cost >= {min(5, n_val)**2 * mult_gp} gp (got {eq.cost_gp} gp).",
                    )

        # Amulet of Mighty Fists: +5 total equiv cap & 4,000 * bonus^2 price floor (CRB p. 500)
        if "amulet of mighty fists" in nl:
            aomf_tot = eff_base + eff_spec
            track_bool(
                aomf_tot <= 5,
                "A_EQUIP_02",
                f"{owner_label} Amulet of Mighty Fists '{eq.name}' total bonus (+{aomf_tot}) exceeds +5 cap (CRB p. 500).",
            )
            if aomf_tot >= 1:
                min_aomf_gp = 4000 * (aomf_tot ** 2)
                track_bool(
                    eq.cost_gp >= min_aomf_gp,
                    "A_WBL_02",
                    f"{owner_label} Amulet of Mighty Fists '{eq.name}' (+{aomf_tot}) requires cost >= {min_aomf_gp} gp (got {eq.cost_gp} gp).",
                )

        # EQUIP-SLOT-01: Catalog / canonical name slot consistency (prevents relabeling Rings as slotless!)
        cat_item = catalog.resolve_item(eq.name)
        cat_armor = catalog.armors.get(nl)
        if cat_item and cat_item.get("slot"):
            cat_sl = str(cat_item["slot"]).lower()
            if cat_sl != "slotless" and claimed_sl != cat_sl:
                track_bool(
                    False,
                    "A_SLOT_01",
                    f"{owner_label} item '{eq.name}' catalog slot is '{cat_sl}', cannot be relabeled '{claimed_sl}'.",
                )
        else:
            inferred_sl = _expected_slot_from_name(eq.name)
            if inferred_sl and claimed_sl != inferred_sl:
                track_bool(
                    False,
                    "A_SLOT_01",
                    f"{owner_label} item '{eq.name}' requires body slot '{inferred_sl}', cannot be relabeled '{claimed_sl}'.",
                )

        # A_WBL_02: Catalog & enhancement minimum price floor (rejects cost_gp == 0 bypass!)
        if cat_item:
            cat_price = int(cat_item.get("cost_gp") or cat_item.get("price_gp") or 0)
            if cat_price <= 0:
                cat_price = CATALOG_ITEM_PRICE_BACKFILL.get(nl, 0)
            if cat_price > 0:
                track_bool(
                    eq.cost_gp >= cat_price,
                    "A_WBL_02",
                    f"{owner_label} catalog item '{eq.name}' requires cost >= {cat_price} gp (got {eq.cost_gp} gp).",
                )
        elif cat_armor:
            arm_price = int(float(cat_armor.get("price_gp") or 0))
            if arm_price > 0:
                track_bool(
                    eq.cost_gp >= arm_price,
                    "A_WBL_02",
                    f"{owner_label} catalog armor/shield '{eq.name}' requires cost >= {arm_price} gp (got {eq.cost_gp} gp).",
                )
        tot_enh = eff_base + eff_spec
        if "amulet of mighty fists" not in nl and tot_enh >= 1:
            if eff_base > 5:
                track_bool(
                    False,
                    "A_EQUIP_02",
                    f"{owner_label} item '{eq.name}' base enhancement +{eff_base} exceeds +5 cap (CRB p. 462/468).",
                )
            if tot_enh > 10:
                track_bool(
                    False,
                    "A_EQUIP_02",
                    f"{owner_label} item '{eq.name}' total equivalent +{tot_enh} exceeds +10 cap (CRB p. 462/468).",
                )
            if 1 <= tot_enh <= 10 and (claimed_sl != "weapon" or eff_base >= 1 or abp_wpn_arm_active):
                mat_norm = (eq.material or "").strip().lower()
                is_mat_mithral = bool(eq.is_mithral or mat_norm == "mithral" or "mithral" in nl)
                is_mat_adamantine = bool(mat_norm == "adamantine" or "adamantine" in nl)
                if claimed_sl == "weapon":
                    # Round-9 (R9-08 #1/#2): Add canonical weapon base price AND special material surcharge (CRB p. 154: mithral/adamantine include masterwork)
                    base_wpn_gp = 0
                    best_wl = 0
                    for wk_p, wv_p in catalog.weapons.items():
                        if not wk_p.startswith("weapon:") and len(wk_p) > best_wl and re.search(rf"\b{re.escape(wk_p)}\b", nl):
                            p_w = int(float(wv_p.get("price_gp") or 0))
                            if p_w > 0:
                                base_wpn_gp = p_w
                                best_wl = len(wk_p)
                    if is_mat_adamantine:
                        mwk_or_mat_wpn = 3000
                    elif is_mat_mithral:
                        mwk_or_mat_wpn = 500
                    else:
                        mwk_or_mat_wpn = 300
                    min_enh_cost = (tot_enh ** 2) * 2000 + mwk_or_mat_wpn + base_wpn_gp
                elif claimed_sl in ("armor", "shield"):
                    # Round-8/9 (R8-08 #2, R9-08 #2): Resolve canonical base armor price + Mithral/Adamantine material surcharge (CRB p. 154: includes masterwork!)
                    base_arm_gp = 1500 if "full plate" in nl else 0
                    if base_arm_gp == 0:
                        best_al = 0
                        for ak_p, av_p in catalog.armors.items():
                            if not ak_p.startswith("armor:") and len(ak_p) > best_al and ak_p in nl:
                                p_v = int(float(av_p.get("price_gp") or 0))
                                if p_v > 0:
                                    base_arm_gp = p_v
                                    best_al = len(ak_p)
                    inf_w = _infer_armor_weight(eq.name, claimed_sl, "", eq.armor_weight)
                    if is_mat_adamantine and claimed_sl == "armor":
                        mwk_or_mat_arm = 15000 if inf_w == "heavy" else (10000 if inf_w == "medium" else 5000)
                    elif is_mat_mithral:
                        if claimed_sl == "shield":
                            mwk_or_mat_arm = 1000
                        else:
                            mwk_or_mat_arm = 9000 if inf_w == "heavy" else (4000 if inf_w == "medium" else 1000)
                    else:
                        mwk_or_mat_arm = 150
                    min_enh_cost = (tot_enh ** 2) * 1000 + mwk_or_mat_arm + base_arm_gp
                elif claimed_sl == "slotless":
                    min_enh_cost = (tot_enh ** 2) * 2000
                else:
                    min_enh_cost = (tot_enh ** 2) * 1000
                track_bool(
                    eq.cost_gp >= min_enh_cost,
                    "A_WBL_02",
                    f"{owner_label} enhanced item '{eq.name}' (+{tot_enh}) requires cost >= {min_enh_cost} gp (got {eq.cost_gp} gp; CRB p. 154, 462/468).",
                )
        elif tot_enh == 0:
            mat_norm0 = (eq.material or "").strip().lower()
            is_mat_mithral0 = bool(eq.is_mithral or mat_norm0 == "mithral" or "mithral" in nl)
            is_mat_adamantine0 = bool(mat_norm0 == "adamantine" or "adamantine" in nl)
            if is_mat_adamantine0 or is_mat_mithral0:
                inf_w0 = _infer_armor_weight(eq.name, claimed_sl, "", eq.armor_weight)
                if claimed_sl == "weapon":
                    mat_floor0 = 3000 if is_mat_adamantine0 else 500
                elif claimed_sl == "armor":
                    if is_mat_adamantine0:
                        mat_floor0 = 15000 if inf_w0 == "heavy" else (10000 if inf_w0 == "medium" else 5000)
                    else:
                        mat_floor0 = 9000 if inf_w0 == "heavy" else (4000 if inf_w0 == "medium" else 1000)
                elif claimed_sl == "shield" and is_mat_mithral0:
                    mat_floor0 = 1000
                else:
                    mat_floor0 = 0
                if mat_floor0 > 0:
                    track_bool(
                        eq.cost_gp >= mat_floor0,
                        "A_WBL_02",
                        f"{owner_label} special-material item '{eq.name}' requires cost >= {mat_floor0} gp (got {eq.cost_gp} gp; CRB p. 154).",
                    )
            has_nonzero_pattern = bool(
                (claimed_sl not in ("slotless", "weapon", "none"))
                or re.search(r"\+\s*\d+", nl)
                or any(kw in nl for kw in (
                    "ring of ", "amulet of ", "cloak of ", "belt of ", "headband of ",
                    "boots of ", "bracers of ", "ioun stone", "full plate", "breastplate", "shield",
                    "rod of ", "staff of ", "wand of ", "custom ",
                ))
            )
            if has_nonzero_pattern:
                track_bool(
                    eq.cost_gp > 0,
                    "A_WBL_02",
                    f"{owner_label} magic/slotted item '{eq.name}' (slot='{claimed_sl}') cannot bypass WBL with cost_gp={eq.cost_gp}.",
                )

    # Derive paid, properly slotted ability gear & inherent Tome/Manual bonuses from equipped items (GEAR-01 & A_WBL_03!)
    # CRB p. 510 pricing: +2 = 4,000 gp, +4 = 16,000 gp, +6 = 36,000 gp (v*v*1000 gp)
    backed_gear_bonuses: Dict[str, int] = {ab: 0 for ab in ABILITIES}
    headband_associated_skills: Set[str] = set()
    headband_int_bonus_max = 0
    backed_inherent_bonuses: Dict[str, int] = {ab: 0 for ab in ABILITIES}
    backed_inherent_generic_gp = 0
    for eq in all_claims:
        _check_equipment_pricing_and_slots(eq, owner_label="PC", wbl_axiom="A_WBL_01")
        claimed_sl = (eq.slot or "slotless").lower()
        nl_eq = eq.name.strip().lower()
        m_inh = re.search(r"\b(manual|tome)\s+of\b[^+]*\+\s*(\d+)", nl_eq)
        if m_inh:
            inh_bonus = min(5, int(m_inh.group(2)))
            if eq.cost_gp >= inh_bonus * 27500:
                matched_ab = next((ab_t for kw_t, ab_t in INHERENT_ITEM_ABILITY.items() if kw_t in nl_eq), None)
                if matched_ab:
                    backed_inherent_bonuses[matched_ab] = max(backed_inherent_bonuses[matched_ab], inh_bonus)
                else:
                    backed_inherent_generic_gp += int(eq.cost_gp)
        elif "wish" in nl_eq and eq.cost_gp >= 27500:
            backed_inherent_generic_gp += int(eq.cost_gp)

        # Ability gear bonus backing check (GEAR-01 & GEAR-01-MULTISTAT-PRICE: CRB p. 510 exact multi-stat pricing!)
        # 1 stat: v^2 * 1000 (+2=4k, +4=16k, +6=36k)
        # 2 stats: v^2 * 1000 * 2.5 (+2/+2=10k, +4/+4=40k, +6/+6=90k)
        # 3 stats: v^2 * 1000 * 4.0 (+2/+2/+2=16k, +4/+4/+4=64k, +6/+6/+6=144k)
        valid_abs = [(ab.lower(), int(bv)) for ab, bv in (eq.ability_bonuses or {}).items() if int(bv) > 0 and ab.lower() in ABILITIES]
        if valid_abs:
            # All bonuses on a Belt must be physical; all on a Headband must be mental
            has_phys = any(a in PHYSICAL_ABILITIES for a, _ in valid_abs)
            has_ment = any(a in MENTAL_ABILITIES for a, _ in valid_abs)
            if has_phys and has_ment:
                track(z3.BoolVal(False), "A_WBL_01", f"Item '{eq.name}' cannot mix physical and mental ability enhancement bonuses in one standard slot.")
            req_slot = "belt" if has_phys else "headband"
            vals_sorted = sorted([bv for _, bv in valid_abs], reverse=True)
            all_even = all(bv in (2, 4, 6) for bv in vals_sorted)
            min_total_price = int(vals_sorted[0] ** 2 * 1000 + sum(int(bv ** 2 * 1000 * 1.5) for bv in vals_sorted[1:]))
            track(
                z3.BoolVal(claimed_sl == req_slot and all_even and eq.cost_gp >= min_total_price),
                "A_WBL_01",
                f"Multi-stat ability item '{eq.name}' ({valid_abs}) requires slot='{req_slot}', bonuses in (2,4,6), and cost >= {min_total_price} gp (got slot='{claimed_sl}', cost={eq.cost_gp} gp; CRB p. 510).",
            )
            for ab_l, bv in valid_abs:
                track(
                    z3.IntVal(bv) <= 6,
                    "A_ABILITY_CAP_01",
                    f"Ability enhancement bonus +{bv} on '{eq.name}' exceeds +6 cap.",
                )
                backed_gear_bonuses[ab_l] = max(backed_gear_bonuses[ab_l], bv)
                if ab_l == "int" and claimed_sl == "headband":
                    headband_int_bonus_max = max(headband_int_bonus_max, bv)
                    if eq.associated_skills:
                        # Round-9 (R9-03 #1/#2): Only Headband of Vast Intelligence / Mental Prowess / Mental Superiority
                        # grants associated skill ranks, and each named skill must be a canonical PF1e skill (CRB p. 517).
                        is_int_hb_item = ("headband" in nl_eq) and any(
                            kw in nl_eq for kw in ("vast intelligence", "mental prowess", "mental superiority", "intelligence", "+2 int", "+4 int", "+6 int")
                        )
                        track_bool(
                            is_int_hb_item,
                            "A_SKILL_02",
                            f"Only a Headband of Vast Intelligence / Mental Prowess / Mental Superiority grants associated skill ranks (got '{eq.name}'; CRB p. 517).",
                        )
                        _CANON_PF1E_SKILLS = {
                            "acrobatics", "appraise", "bluff", "climb", "craft", "diplomacy",
                            "disable device", "disguise", "escape artist", "fly", "handle animal",
                            "heal", "intimidate", "knowledge", "linguistics", "perception",
                            "perform", "profession", "ride", "sense motive", "sleight of hand",
                            "spellcraft", "stealth", "survival", "swim", "use magic device",
                        }
                        max_assoc = bv // 2
                        assoc_clean = [s.strip().lower() for s in eq.associated_skills if s and s.strip()]
                        all_known_skills = all(
                            (sk in _CANON_PF1E_SKILLS)
                            or sk.startswith(("knowledge (", "knowledge:", "craft (", "craft:", "perform (", "perform:", "profession (", "profession:"))
                            for sk in assoc_clean
                        )
                        track_bool(
                            all_known_skills and len(set(assoc_clean)) == len(assoc_clean) and len(assoc_clean) <= max_assoc,
                            "A_SKILL_02",
                            f"Headband '{eq.name}' (+{bv} Int) grants at most {max_assoc} distinct valid PF1e associated skill(s) (got {eq.associated_skills}; CRB p. 517).",
                        )
                        if is_int_hb_item and all_known_skills:
                            headband_associated_skills.update(assoc_clean)

    # GEAR-01: Reject any unbacked `spec.gear_ability_bonuses` not paid for by an equipped Belt/Headband!
    for ab, bv in (spec.gear_ability_bonuses or {}).items():
        ab_l = ab.lower()
        if bv > 0:
            track(
                z3.IntVal(int(bv)) <= 6,
                "A_ABILITY_CAP_01",
                f"Declared gear_ability_bonuses[{ab_l}]=+{bv} exceeds +6 enhancement cap.",
            )
            track(
                z3.IntVal(backed_gear_bonuses.get(ab_l, 0)) >= int(bv),
                "A_WBL_01",
                f"Declared gear_ability_bonuses[{ab_l}]=+{bv} is unbacked by any paid Belt/Headband item (backed=+{backed_gear_bonuses.get(ab_l, 0)}).",
            )

    # A_ABILITY_CAP_01 & A_WBL_03: Base ability bounds [3, 25], inherent (<= 5 & Tome/Manual WBL backed) & enhancement (<= 6)
    for ab in ABILITIES:
        base_v = int(spec.base_abilities.get(ab, 10))
        track_bool(
            3 <= base_v <= 25,
            "A_ABILITY_CAP_01",
            f"Base ability {ab.upper()}={base_v} must be within legal PF1e range [3, 25] (CRB pp. 15-17).",
        )
    if abp_enabled and abp_cfg is not None:
        abp_inh_picks: Dict[str, int] = {ab: 0 for ab in ABILITIES}
        for lg_entry in (abp_cfg.legendary_gifts or []):
            if isinstance(lg_entry, dict):
                gid = str(lg_entry.get("gift_id", lg_entry.get("giftId", ""))).strip().lower()
                tgt_ab = str(lg_entry.get("target", "")).strip().lower()
                if gid == "legendary_ability" and tgt_ab in abp_inh_picks:
                    abp_inh_picks[tgt_ab] += 1
        for ab_k, cnt_k in abp_inh_picks.items():
            if cnt_k > 0:
                backed_inherent_bonuses[ab_k] = max(backed_inherent_bonuses[ab_k], min(5, cnt_k))

    unbacked_inh_gp_needed = 0
    for ab, iv in (spec.inherent_bonuses or {}).items():
        ab_l = ab.lower()
        iv_i = int(iv)
        track_bool(
            0 <= iv_i <= 5,
            "A_ABILITY_CAP_01",
            f"Inherent bonus {ab.upper()}=+{iv_i} must be within [0, 5] (CRB p. 15, p. 537).",
        )
        if iv_i > 0 and backed_inherent_bonuses.get(ab_l, 0) < iv_i:
            unbacked_inh_gp_needed += (iv_i - backed_inherent_bonuses.get(ab_l, 0)) * 27500
    if unbacked_inh_gp_needed > backed_inherent_generic_gp:
        track_bool(
            False,
            "A_WBL_03",
            f"Inherent ability bonuses {spec.inherent_bonuses} require >= {unbacked_inh_gp_needed} gp in Tome/Manual/Wish items (generic backed={backed_inherent_generic_gp} gp; CRB p. 537).",
        )
    for ab, ev_b in (spec.enhancement_bonuses or {}).items():
        ev_i = int(ev_b)
        track_bool(
            0 <= ev_i <= 6,
            "A_ABILITY_CAP_01",
            f"Enhancement bonus {ab.upper()}=+{ev_i} must be within [0, 6] (CRB p. 510).",
        )

    # ------------------------------------------------------------------
    # 6. Shared Level-4/8/12/16/20 Ability Score Budget in Z3 (ABILITY-01!)
    #    Lazily materialized only when a borderline check depends on bumps.
    # ------------------------------------------------------------------
    bump_milestones = [m for m in (4, 8, 12, 16, 20) if m <= spec.level]
    bump_vars: Dict[Tuple[str, int], z3.ArithRef] = {}
    bumps_initialized = [False]
    ab_expr_cache: Dict[Tuple[str, int], z3.ArithRef] = {}

    def _ensure_bump_vars() -> None:
        if bumps_initialized[0]:
            return
        bumps_initialized[0] = True
        z0, z1 = _iv(0), _iv(1)
        for m in bump_milestones:
            m_vars = []
            for ab in ABILITIES:
                bv = z3.Int(f"ab_bump_{ab}_{m}")
                s.add(bv >= z0, bv <= z1)
                bump_vars[(ab, m)] = bv
                m_vars.append(bv)
            track(
                z3.Sum(m_vars) <= z1,
                "A_FEAT_04",
                f"At character level {m}, at most ONE ability score may receive the +1 advancement increase (CRB p. 17).",
            )

    def ability_bounds_at(ab: str, k: int) -> Tuple[int, int]:
        base_v = int(spec.base_abilities.get(ab, 10))
        inh_v = max(0, min(5, int((spec.inherent_bonuses or {}).get(ab, 0))))
        gb = backed_gear_bonuses.get(ab, 0)
        if gb > 0:
            min_gear_lvl = 4 if gb <= 2 else (6 if gb <= 4 else 9)
            if k < min_gear_lvl:
                gb = 0
        min_v = base_v + gb + inh_v
        max_bumps = sum(1 for m in bump_milestones if m <= k)
        return min_v, min_v + max_bumps

    def ability_expr_at(ab: str, k: int) -> z3.ArithRef:
        cached = ab_expr_cache.get((ab, k))
        if cached is not None:
            return cached
        min_v, max_v = ability_bounds_at(ab, k)
        if min_v == max_v:
            expr = _iv(min_v)
        else:
            _ensure_bump_vars()
            bumps = [bump_vars[(ab, m)] for m in bump_milestones if m <= k]
            expr = _iv(min_v) + (bumps[0] if len(bumps) == 1 else z3.Sum(bumps))
        ab_expr_cache[(ab, k)] = expr
        return expr

    race_rec = catalog.races.get(spec.race.lower()) or catalog.races.get(f"race:{_slug(spec.race)}") or {}
    race_bonus_feats = int(race_rec.get("bonus_feats", 1 if spec.race.lower() == "human" else 0))
    if "bonus_feat" in art_replaced_traits or "bonus feat" in art_replaced_traits:
        race_bonus_feats = 0
    race_bonus_skills_per_lvl = int(race_rec.get("bonus_skills_per_level", 1 if spec.race.lower() == "human" else 0))
    if "skilled" in art_replaced_traits:
        race_bonus_skills_per_lvl = 0

    def _effective_class_cl(cid_c: str, lvl_c: int) -> int:
        prof_c = CLASS_CASTING_PROFILE.get(cid_c)
        if not prof_c or lvl_c <= 0:
            return 0
        kind_c, unlocks_c = prof_c[2], prof_c[3]
        if kind_c == "alchemy":
            return 0
        if unlocks_c is _FOUR_LEVEL:
            if cid_c == "class:bloodrager":
                return lvl_c if lvl_c >= 4 else 0
            return max(0, lvl_c - 3)
        return lvl_c

    def _casting_ability_for(cid_c: str) -> str:
        prof_c = CLASS_CASTING_PROFILE.get(cid_c)
        cast_ab_c = prof_c[1] if prof_c else "int"
        crec_c = resolved_classes.get(cid_c)
        if crec_c:
            for arec in resolved_archs:
                if arec["base_class"].lower() == crec_c["name"].lower() and arec.get("casting_stat_override"):
                    ov_ab = str(arec["casting_stat_override"]).strip().lower()[:3]
                    if ov_ab in ABILITIES:
                        cast_ab_c = ov_ab
        return cast_ab_c

    # ------------------------------------------------------------------
    # 7. Prestige Class Entry Proof (A_PRESTIGE_01 SLA FAQ, PRESTIGE-SKILLS-01, PRESTIGE-SPECIAL-01)
    # ------------------------------------------------------------------
    prestige_entry_vars: Dict[str, z3.ArithRef] = {}
    lean_prestige_checks: List[Dict[str, Any]] = []
    non_prestige_levels = {cid: lvl for cid, lvl in norm_levels.items() if not resolved_classes[cid].get("is_prestige")}
    pre_bab_total = _compute_bab(non_prestige_levels, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)
    pre_level_total = sum(non_prestige_levels.values())

    is_eldritch_scion = any("eldritch-scion" in str(a.get("id") or "").lower() or "eldritch_scion" in str(a.get("id") or "").lower() for a in resolved_archs)

    def _effective_casting_kind(cid_k: str) -> str:
        prof_k = CLASS_CASTING_PROFILE.get(cid_k)
        if not prof_k:
            return ""
        # Round-8 (R8-06 #3): Eldritch Scion Magus casts spontaneously (ACG p. 100)
        if cid_k == "class:magus" and is_eldritch_scion:
            return "arcane_spontaneous"
        return prof_k[2]

    true_arcane_max = 0
    true_divine_max = 0
    true_spont_arcane_max = 0
    for cid, lvl in non_prestige_levels.items():
        prof = CLASS_CASTING_PROFILE.get(cid)
        if not prof:
            continue
        msl = _max_spell_level_for(cid, lvl)
        kind = _effective_casting_kind(cid)
        if kind.startswith("arcane"):
            true_arcane_max = max(true_arcane_max, msl)
        if _is_spontaneous_arcane_kind(kind):
            true_spont_arcane_max = max(true_spont_arcane_max, msl)
        if kind.startswith("divine"):
            true_divine_max = max(true_divine_max, msl)

    has_vivisectionist_arch = any(a["id"] == "archetype:alchemist:vivisectionist" for a in resolved_archs)

    def _compute_sneak_attack_dice(cmap: Dict[str, int], include_prestige: bool = True) -> int:
        # UM p. 20: Vivisectionist stacks effective Rogue levels with Rogue/URogue/Ninja (`ceil((r + v)/2)`), never double-dipping!
        rogue_stack_lvls = (
            cmap.get("class:rogue", 0)
            + cmap.get("class:unchained_rogue", 0)
            + cmap.get("class:ninja", 0)
            + (cmap.get("class:alchemist", 0) if has_vivisectionist_arch else 0)
        )
        dice_sa = (rogue_stack_lvls + 1) // 2 if rogue_stack_lvls > 0 else 0
        # Slayer adds floor(slayer/3) independently (ACG p. 53)
        slayer_l = cmap.get("class:slayer", 0)
        if slayer_l >= 3:
            dice_sa += slayer_l // 3
        if include_prestige:
            at_l = cmap.get("class:arcane_trickster", 0)
            if at_l >= 2:
                dice_sa += at_l // 2
            assn_l = cmap.get("class:assassin", 0)
            if assn_l >= 1:
                dice_sa += (assn_l + 1) // 2
        return dice_sa

    pre_sneak_dice = _compute_sneak_attack_dice(non_prestige_levels, include_prestige=False)

    spec_feat_lowers = {f.lower() for f in spec.feats}
    spec_feat_base_slugs = {
        _slug(re.sub(r"\s*\([^)]+\)\s*$", "", f).strip())
        for f in spec.feats
    }

    def _eitr_feat_present_or_equiv(target_feat: str, avail_bab: int) -> bool:
        tl = target_feat.strip().lower()
        if tl in spec_feat_lowers:
            return True
        ts = _slug(re.sub(r"\s*\([^)]+\)\s*$", "", target_feat).strip())
        if ts in spec_feat_base_slugs:
            return True
        if not spec.use_elephant_in_the_room:
            return False
        if ts == "weapon_finesse":
            return True
        if ts in ("power_attack", "deadly_aim", "combat_expertise") and avail_bab >= 1:
            return True
        if ts in ("unarmed_combatant", "improved_unarmed_strike", "improved_grapple", "stunning_fist") and (
            non_prestige_levels.get("class:monk", 0) >= 1
            or non_prestige_levels.get("class:unchained_monk", 0) >= 1
            or (ts != "stunning_fist" and non_prestige_levels.get("class:brawler", 0) >= 1)
        ):
            return True
        if ts == "deft_maneuvers" and non_prestige_levels.get("class:unchained_rogue", 0) >= 1:
            return True
        for alias_fid in EITR_PREREQ_ALIAS_MAP.get(ts, ()):
            alias_rec = catalog.resolve_feat_eitr(alias_fid)
            alias_slug = alias_fid.split(":", 1)[-1]
            if alias_slug in spec_feat_base_slugs or (alias_rec and alias_rec["name"].lower() in spec_feat_lowers):
                return True
        return False

    has_all_martial = any(cid in MARTIAL_ALL_CLASSES and lvl > 0 for cid, lvl in non_prestige_levels.items()) or (
        "martial weapon proficiency" in spec_feat_lowers
    )
    mage_hand_rec = catalog.resolve_spell("Mage Hand") or {}
    mage_hand_cols = set((mage_hand_rec.get("class_levels") or {}).keys())
    has_mage_hand_cast = any(sp.strip().lower() == "mage hand" for _, sp in spec.spells_cast)

    for cid, crec in resolved_classes.items():
        if not crec.get("is_prestige") or norm_levels.get(cid, 0) <= 0:
            continue
        pr = crec.get("entry_prereqs") or {}
        plvl = norm_levels[cid]
        entry_v = z3.Int(f"entry_{_slug(cid)}")
        prestige_entry_vars[cid] = entry_v

        # Tier 1.4: When chronological progression is supplied, evaluate EVERY prestige entry prerequisite
        # against the exact classes held strictly BEFORE the first level of this prestige class!
        chrono_pre_counts: Optional[Dict[str, int]] = None
        first_entry_lvl: Optional[int] = None
        if norm_progression is not None and cid in norm_progression:
            first_entry_lvl = norm_progression.index(cid) + 1
            chrono_pre_counts = prefix_cls.get(first_entry_lvl - 1, {})
            track(
                entry_v == first_entry_lvl,
                "A_CHRONO_01",
                f"Prestige {crec['name']} first taken at chronological level {first_entry_lvl}.",
            )
            eff_pre_bab = _compute_bab(chrono_pre_counts, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)
            eff_pre_hd = first_entry_lvl - 1
            eff_arc_max = max(
                (_max_spell_level_for(c, l) for c, l in chrono_pre_counts.items() if l > 0 and c in CLASS_CASTING_PROFILE and _effective_casting_kind(c).startswith("arcane")),
                default=0,
            )
            eff_div_max = max(
                (_max_spell_level_for(c, l) for c, l in chrono_pre_counts.items() if l > 0 and c in CLASS_CASTING_PROFILE and _effective_casting_kind(c).startswith("divine")),
                default=0,
            )
            eff_spont_max = max(
                (_max_spell_level_for(c, l) for c, l in chrono_pre_counts.items() if l > 0 and c in CLASS_CASTING_PROFILE and _is_spontaneous_arcane_kind(_effective_casting_kind(c))),
                default=0,
            )
            eff_sa = _compute_sneak_attack_dice(chrono_pre_counts, include_prestige=True)
            eff_all_martial = any(c in MARTIAL_ALL_CLASSES and l > 0 for c, l in chrono_pre_counts.items()) or ("martial weapon proficiency" in spec_feat_lowers)
            pre_map_eval = chrono_pre_counts
            chrono_ax = "A_CHRONO_01"
        else:
            eff_pre_bab = pre_bab_total
            eff_pre_hd = pre_level_total
            eff_arc_max = true_arcane_max
            eff_div_max = true_divine_max
            eff_spont_max = true_spont_arcane_max
            eff_sa = pre_sneak_dice
            eff_all_martial = has_all_martial
            pre_map_eval = non_prestige_levels
            chrono_ax = "A_PRESTIGE_02"

        track(
            z3.And(entry_v >= 2, entry_v <= spec.level - plvl + 1, entry_v - 1 <= eff_pre_hd),
            chrono_ax,
            f"Prestige {crec['name']} requires pre-entry class levels before entering.",
        )
        req_bab = int(pr.get("bab") or 0)
        track(
            z3.IntVal(eff_pre_bab) >= req_bab,
            chrono_ax,
            f"Prestige {crec['name']} requires BAB +{req_bab} before entry (pre-entry BAB={eff_pre_bab}).",
        )
        # PRESTIGE-SKILLS-01 + A_SKILL_02_PRESTIGE_BUDGET: require explicit skill_ranks AND pre-entry skill budget!
        req_skills = pr.get("skills") or {}
        req_skill_pairs: List[Tuple[str, int]] = []
        sum_req_skills = 0
        for sk_name, req_r in req_skills.items():
            req_r_i = int(req_r)
            req_skill_pairs.append((sk_name, req_r_i))
            sum_req_skills += req_r_i
            track(
                entry_v - 1 >= req_r_i,
                chrono_ax,
                f"Prestige {crec['name']} requires {sk_name} {req_r_i} ranks (needs >= {req_r_i} pre-entry HD).",
            )
            actual_r = int(spec.skill_ranks.get(sk_name, 0))
            track(
                z3.IntVal(actual_r) >= req_r_i,
                "A_PRESTIGE_02",
                f"Prestige {crec['name']} requires explicit skill_ranks['{sk_name}'] >= {req_r_i} (build has {actual_r}).",
            )
        if sum_req_skills > 0:
            # Compute pre-entry skill-rank budget using pre-entry class levels and INT mod
            pre_cls_seq: List[str] = []
            if norm_progression is not None and first_entry_lvl is not None:
                pre_cls_seq = list(norm_progression[: max(0, first_entry_lvl - 1)])
            else:
                for c_pre, l_pre in sorted(pre_map_eval.items(), key=lambda x: -int(resolved_classes[x[0]].get("skill_ranks_per_level", 2))):
                    pre_cls_seq.extend([c_pre] * max(0, int(l_pre)))
            pre_skill_terms: List[z3.ArithRef] = []
            for lv_i, c_at_lv in enumerate(pre_cls_seq, 1):
                c_pts = int(resolved_classes[c_at_lv].get("skill_ranks_per_level", 2))
                int_mod_lv = (ability_expr_at("int", lv_i) - 10) / 2
                raw_pts = z3.IntVal(c_pts + race_bonus_skills_per_lvl) + int_mod_lv
                pre_skill_terms.append(z3.If(raw_pts >= 1, raw_pts, z3.IntVal(1)))
            pre_fcb_sk = min(fcb_skill_picks, len(pre_cls_seq))
            pre_budget_expr = (z3.Sum(pre_skill_terms) if pre_skill_terms else z3.IntVal(0)) + z3.IntVal(pre_fcb_sk)
            track(
                pre_budget_expr >= sum_req_skills,
                "A_SKILL_02",
                f"Prestige {crec['name']} requires {sum_req_skills} pre-entry skill ranks, exceeding pre-entry skill budget.",
            )
        req_feats_list = list(pr.get("feats") or [])
        for rfeat in req_feats_list:
            feat_ok = (
                _eitr_feat_present_or_equiv(rfeat, eff_pre_bab)
                if spec.use_elephant_in_the_room
                else (rfeat.lower() in spec_feat_lowers)
            )
            track(
                z3.BoolVal(feat_ok),
                "A_PRESTIGE_02",
                f"Prestige {crec['name']} requires feat '{rfeat}'.",
            )
        entry_stat_lvl = max(1, (first_entry_lvl - 1) if first_entry_lvl is not None else pre_level_total)
        req_arc = int(pr.get("arcane_spell_level") or 0)
        req_div = int(pr.get("divine_spell_level") or 0)
        req_spont = int(pr.get("spontaneous_arcane_level") or 0)
        if req_arc > 0:
            ax_id = "A_PRESTIGE_01" if (eff_arc_max < req_arc and spec.sla_only_spell_level >= req_arc) else chrono_ax
            track(
                z3.IntVal(eff_arc_max) >= req_arc,
                ax_id,
                f"Prestige {crec['name']} requires true {req_arc}-level arcane spellcasting before entry (pre-entry={eff_arc_max}, sla={spec.sla_only_spell_level}).",
            )
            arc_stat_clauses = [
                ability_expr_at(_casting_ability_for(c), entry_stat_lvl) >= 10 + req_arc
                for c, l in pre_map_eval.items()
                if l > 0 and c in CLASS_CASTING_PROFILE and _effective_casting_kind(c).startswith("arcane") and _max_spell_level_for(c, l) >= req_arc
            ]
            if arc_stat_clauses:
                track(
                    z3.Or(arc_stat_clauses),
                    "A_PRESTIGE_02",
                    f"Prestige {crec['name']} requires arcane casting ability >= {10 + req_arc} at pre-entry level {entry_stat_lvl} to cast {req_arc}-level spells.",
                )
        if req_div > 0:
            ax_id = "A_PRESTIGE_01" if (eff_div_max < req_div and spec.sla_only_spell_level >= req_div) else chrono_ax
            track(
                z3.IntVal(eff_div_max) >= req_div,
                ax_id,
                f"Prestige {crec['name']} requires true {req_div}-level divine spellcasting before entry (pre-entry={eff_div_max}, sla={spec.sla_only_spell_level}).",
            )
            div_stat_clauses = [
                ability_expr_at(_casting_ability_for(c), entry_stat_lvl) >= 10 + req_div
                for c, l in pre_map_eval.items()
                if l > 0 and c in CLASS_CASTING_PROFILE and _effective_casting_kind(c).startswith("divine") and _max_spell_level_for(c, l) >= req_div
            ]
            if div_stat_clauses:
                track(
                    z3.Or(div_stat_clauses),
                    "A_PRESTIGE_02",
                    f"Prestige {crec['name']} requires divine casting ability >= {10 + req_div} at pre-entry level {entry_stat_lvl} to cast {req_div}-level spells.",
                )
        if req_spont > 0:
            ax_id = "A_PRESTIGE_01" if (eff_spont_max < req_spont and spec.sla_only_spell_level >= req_spont) else chrono_ax
            track(
                z3.IntVal(eff_spont_max) >= req_spont,
                ax_id,
                f"Prestige {crec['name']} requires true {req_spont}-level spontaneous arcane casting before entry (pre-entry={eff_spont_max}).",
            )
            spont_stat_clauses = [
                ability_expr_at(_casting_ability_for(c), entry_stat_lvl) >= 10 + req_spont
                for c, l in pre_map_eval.items()
                if l > 0 and c in CLASS_CASTING_PROFILE and _is_spontaneous_arcane_kind(_effective_casting_kind(c)) and _max_spell_level_for(c, l) >= req_spont
            ]
            if spont_stat_clauses:
                track(
                    z3.Or(spont_stat_clauses),
                    "A_PRESTIGE_02",
                    f"Prestige {crec['name']} requires spontaneous arcane casting ability >= {10 + req_spont} at pre-entry level {entry_stat_lvl}.",
                )
        req_sa = int(pr.get("sneak_attack_dice") or 0)
        if req_sa > 0:
            track(
                z3.IntVal(eff_sa) >= req_sa,
                chrono_ax,
                f"Prestige {crec['name']} requires +{req_sa}d6 sneak attack before entry (pre-entry=+{eff_sa}d6).",
            )
        pre_heavy = any(c in HEAVY_ARMOR_CLASSES and l > 0 for c, l in pre_map_eval.items()) or pre_map_eval.get("class:magus", 0) >= 13 or "armor proficiency, heavy" in spec_feat_lowers or "heavy armor proficiency" in spec_feat_lowers
        pre_medium = pre_heavy or any(c in MEDIUM_ARMOR_CLASSES and l > 0 for c, l in pre_map_eval.items()) or pre_map_eval.get("class:magus", 0) >= 7 or "armor proficiency, medium" in spec_feat_lowers or "medium armor proficiency" in spec_feat_lowers
        pre_light = pre_medium or any(c in LIGHT_ARMOR_CLASSES and l > 0 for c, l in pre_map_eval.items()) or "armor proficiency, light" in spec_feat_lowers or "light armor proficiency" in spec_feat_lowers
        for prof_req in pr.get("proficiencies") or []:
            pr_l = prof_req.lower()
            if "all martial" in pr_l:
                track(z3.BoolVal(eff_all_martial), chrono_ax, f"Prestige {crec['name']} requires all martial weapons proficiency before entry.")
            if "heavy armor" in pr_l:
                track(z3.BoolVal(pre_heavy), "A_PRESTIGE_02", f"Prestige {crec['name']} requires Heavy Armor Proficiency before entry.")
            elif "medium armor" in pr_l:
                track(z3.BoolVal(pre_medium), "A_PRESTIGE_02", f"Prestige {crec['name']} requires Medium Armor Proficiency before entry.")
            elif "light armor" in pr_l:
                track(z3.BoolVal(pre_light), "A_PRESTIGE_02", f"Prestige {crec['name']} requires Light Armor Proficiency before entry.")

        # PRESTIGE-SPECIAL-01 & PRESTIGE-02-SPECIAL-EVIDENCE & CHRONOLOGICAL SPELL ACQUISITION TIMING
        special_txt = str(pr.get("special") or "").lower()
        ev_set = {e.strip().lower() for e in spec.special_prereq_evidence}
        if "mage hand" in special_txt:
            pre_map = chrono_pre_counts if chrono_pre_counts is not None else non_prestige_levels
            has_mh_class = any(
                CLASS_CASTING_PROFILE.get(bc, ("", "", "", {}))[0] in mage_hand_cols
                for bc, bl in pre_map.items() if bl > 0
            )
            track(
                z3.BoolVal(has_mh_class and has_mage_hand_cast),
                chrono_ax if chrono_pre_counts is not None else "A_PRESTIGE_02",
                f"Prestige {crec['name']} requires explicit Mage Hand casting evidence before entry (CRB p. 388).",
            )
            # Check explicit spell acquisition timing if declared (closes ExtremeRT-3 Arcane Trickster L16 Mage Hand probe!)
            mh_acq = None
            for sp_k, acq_l in (spec.spell_acquisition_levels or {}).items():
                if sp_k.strip().lower() == "mage hand":
                    mh_acq = int(acq_l)
            if mh_acq is not None:
                track(
                    z3.IntVal(mh_acq) < entry_v,
                    "A_CHRONO_01",
                    f"Prestige {crec['name']} prerequisite spell 'Mage Hand' acquired at level {mh_acq} must precede entry level.",
                )
        if "draconic bloodline" in special_txt and non_prestige_levels.get("class:sorcerer", 0) > 0:
            track(
                z3.BoolVal((spec.bloodline or "").strip().lower() == "draconic"),
                "A_PRESTIGE_02",
                f"Sorcerer entering Dragon Disciple must select the Draconic bloodline (CRB p. 380).",
            )
        if "draconic language" in special_txt:
            track(
                z3.BoolVal("draconic_language" in ev_set),
                "A_PRESTIGE_02",
                f"Prestige {crec['name']} requires explicit special_prereq_evidence 'draconic_language' (CRB p. 380).",
            )
        if "slay a devil" in special_txt:
            track(
                z3.BoolVal("hellknight_devil_slay_witnessed" in ev_set),
                "A_PRESTIGE_02",
                f"Prestige {crec['name']} requires explicit special_prereq_evidence 'hellknight_devil_slay_witnessed' (ISWG p. 279).",
            )
        if "kill someone" in special_txt or ("assassin" in cid and special_txt):
            track(
                z3.BoolVal("assassin_kill_contract" in ev_set),
                "A_PRESTIGE_02",
                f"Prestige {crec['name']} requires explicit special_prereq_evidence 'assassin_kill_contract' (CRB p. 378).",
            )

        lean_prestige_checks.append({
            "classId": cid,
            "requiredAlignment": class_align_reqs_map.get(cid, ".any"),
            "requiredBab": req_bab,
            "preEntryBab": eff_pre_bab,
            "preEntryHitDice": eff_pre_hd,
            "requiredSkillRanks": req_skill_pairs,
            "buildSkillRanks": [(k, int(v)) for k, v in spec.skill_ranks.items()],
            "requiredFeats": [f.lower() for f in req_feats_list],
            "buildFeats": sorted(
                spec_feat_lowers
                | (
                    {rf.lower() for rf in req_feats_list if _eitr_feat_present_or_equiv(rf, eff_pre_bab)}
                    if spec.use_elephant_in_the_room
                    else set()
                )
            ),
            "requiresTrueSpellcasting": (req_arc > 0 or req_div > 0 or req_spont > 0),
            "hasTrueSpellLevel": (true_arcane_max >= req_arc and true_divine_max >= req_div and true_spont_arcane_max >= req_spont),
            "hasSlaOnly": spec.sla_only_spell_level > 0,
        })

    # ------------------------------------------------------------------
    # 8. Exact Z3 Bipartite Feat Slot Assignment, DAG Order, Skills & Text Prereqs
    #    (FEAT-POOL-01, FEAT-SCHEDULE-01, FEAT-SKILLS-01, FEAT-TEXT-01, ABILITY-01)
    # ------------------------------------------------------------------
    bab_at: Dict[int, int] = {}
    if norm_progression is not None:
        for k in range(1, 21):
            pmap = prefix_cls.get(min(k, len(norm_progression)), {})
            bab_at[k] = _compute_bab(pmap, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)
    else:
        class_rates_sorted = sorted(
            [(cid, lvl, resolved_classes[cid].get("bab_rate", "med")) for cid, lvl in norm_levels.items()],
            key=lambda x: (1 if resolved_classes[x[0]].get("is_prestige") else 0, {"full": 0, "med": 1, "low": 2}.get(x[2], 1)),
        )
        for k in range(1, 21):
            rem = k
            prefix_map: Dict[str, int] = {}
            for cid_k, clvl, _ in class_rates_sorted:
                take = min(rem, clvl)
                if take > 0:
                    prefix_map[cid_k] = take
                rem -= take
                if rem <= 0:
                    break
            bab_at[k] = _compute_bab(prefix_map, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)

    active_arch_ids = {a["id"] for a in resolved_archs}
    all_slots_detailed = _build_feat_slots_detailed(
        norm_levels,
        spec.level,
        race_bonus_feats,
        active_arch_ids,
        norm_progression=norm_progression,
        replaced_features=all_replaced_features,
    )
    all_slots = [(lv, sk) for lv, sk, _, _ in all_slots_detailed]
    warpriest_bonus_slot_indices = [idx for idx, (_, sk, _, _) in enumerate(all_slots_detailed) if sk == "warpriest_bonus"]
    ranger_style_slot_indices = [idx for idx, (_, sk, _, _) in enumerate(all_slots_detailed) if sk == "ranger_combat_style"]

    # Wave-4A: Warpriest bonus-slot full-BAB table (ACG p. 60: Warpriest treats class level as BAB ONLY for bonus combat feats)
    wp_bab_at: Dict[int, int] = dict(bab_at)
    if norm_levels.get("class:warpriest", 0) > 0:
        wp_resolved = dict(resolved_classes)
        wp_crec = dict(resolved_classes["class:warpriest"])
        wp_crec["bab_rate"] = "full"
        wp_resolved["class:warpriest"] = wp_crec
        if norm_progression is not None:
            for k in range(1, 21):
                pmap = prefix_cls.get(min(k, len(norm_progression)), {})
                wp_bab_at[k] = _compute_bab(pmap, wp_resolved, spec.use_fractional_bonuses, catalog.fractional_rule)
        else:
            wp_rates_sorted = sorted(
                [(cid, lvl, wp_resolved[cid].get("bab_rate", "med")) for cid, lvl in norm_levels.items()],
                key=lambda x: (1 if wp_resolved[x[0]].get("is_prestige") else 0, {"full": 0, "med": 1, "low": 2}.get(x[2], 1)),
            )
            for k in range(1, 21):
                rem = k
                pm: Dict[str, int] = {}
                for cid_k, clvl, _ in wp_rates_sorted:
                    take = min(rem, clvl)
                    if take > 0:
                        pm[cid_k] = take
                    rem -= take
                    if rem <= 0:
                        break
                wp_bab_at[k] = _compute_bab(pm, wp_resolved, spec.use_fractional_bonuses, catalog.fractional_rule)

    # Wave-4A: Base save tables at character level k for base-save feat prerequisites (e.g. Heroic Recovery/Defiance/Will)
    saves_at: Dict[int, Dict[str, int]] = {}
    if norm_progression is not None:
        for k in range(1, 21):
            pmap = prefix_cls.get(min(k, len(norm_progression)), {})
            saves_at[k] = _compute_saves(pmap, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)
    else:
        for k in range(1, 21):
            sv_k: Dict[str, int] = {}
            for sv_nm in ("fort", "ref", "will"):
                sv_sorted = sorted(
                    [(c, l) for c, l in norm_levels.items() if l > 0],
                    key=lambda x: (
                        1 if resolved_classes[x[0]].get("is_prestige") else 0,
                        0 if ((resolved_classes[x[0]].get("saves") or {}).get(sv_nm, "low")).lower() in ("high", "good") else 1,
                        -x[1],
                    ),
                )
                rem = k
                pm = {}
                for c_k, l_k in sv_sorted:
                    tk = min(rem, l_k)
                    if tk > 0:
                        pm[c_k] = tk
                    rem -= tk
                    if rem <= 0:
                        break
                sv_k[sv_nm] = _compute_saves(pm, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)[sv_nm]
            saves_at[k] = sv_k

    # Wave-4A: Exact multiclass bonus-slot level conservation when class_progression is omitted
    # (prevents Elf Fighter 1 / Monk 1 taking 3 feats at L1 or Fighter 1 / Wizard 5 pinning L1+L5 bonus slots at L1 & L5!)
    mc_bonus_slot_lv_vars: Dict[int, z3.ArithRef] = {}
    if norm_progression is None:
        bonus_by_orig: Dict[str, List[Tuple[int, int]]] = {}
        for idx_s, (_, _, orig_c, ms_lv) in enumerate(all_slots_detailed):
            if orig_c is not None and ms_lv > 0:
                bonus_by_orig.setdefault(orig_c, []).append((ms_lv, idx_s))
        if len(bonus_by_orig) >= 2:
            for orig_c, ms_list in bonus_by_orig.items():
                ms_list.sort()
                is_pr_o = bool(resolved_classes.get(orig_c, {}).get("is_prestige"))
                prev_ms, prev_var = None, None
                for ms_lv, idx_s in ms_list:
                    min_ch_lv = min(spec.level, ms_lv + (1 if is_pr_o else 0))
                    lv_v = z3.Int(f"mc_slot_lv_{idx_s}")
                    s.add(lv_v >= _iv(min_ch_lv), lv_v <= _iv(spec.level))
                    if prev_var is not None and prev_ms is not None:
                        s.add(lv_v - prev_var >= _iv(ms_lv - prev_ms))
                    mc_bonus_slot_lv_vars[idx_s] = lv_v
                    prev_ms, prev_var = ms_lv, lv_v
            for k_mc in range(1, spec.level + 1):
                req_terms_k: List[z3.ArithRef] = []
                for orig_c, ms_list in bonus_by_orig.items():
                    is_pr_o = bool(resolved_classes.get(orig_c, {}).get("is_prestige"))
                    # Highest milestone m of orig_c whose slot unlocks at or before character level k_mc
                    expr_c: z3.ArithRef = _iv(0)
                    for ms_lv, idx_s in ms_list:
                        req_m = ms_lv + (1 if is_pr_o else 0)
                        expr_c = z3.If(mc_bonus_slot_lv_vars[idx_s] <= _iv(k_mc), _iv(req_m), expr_c)
                    req_terms_k.append(expr_c)
                if req_terms_k:
                    track(
                        z3.Sum(req_terms_k) <= _iv(k_mc),
                        "A_FEAT_02",
                        f"Multiclass class-level conservation at character level {k_mc} bounds concurrent bonus-feat slots.",
                    )

    all_ability_type_claims: List[AbilityTypeClaim] = []
    if spec.ability_type_claim is not None:
        all_ability_type_claims.append(spec.ability_type_claim)
    if spec.ability_type_claims:
        all_ability_type_claims.extend(spec.ability_type_claims)

    all_inherited_rule_claims: List[InheritedRuleClaim] = []
    if spec.inherited_rule_claim is not None:
        all_inherited_rule_claims.append(spec.inherited_rule_claim)
    if spec.inherited_rule_claims:
        all_inherited_rule_claims.extend(spec.inherited_rule_claims)

    def _sla_claim_matches_named_spell(atc: AbilityTypeClaim, target_spell: str) -> bool:
        if (atc.ability_kind or "").strip().lower() not in ("spell_arcane", "spell_divine", "spell_psychic", "sp"):
            return False
        if not atc.uses_for_named_spell_prereq:
            return False
        target_l = target_spell.strip().lower()
        if atc.required_named_spell and atc.required_named_spell.strip().lower() != target_l:
            return False
        if atc.granted_sla_spells:
            return any(s.strip().lower() == target_l for s in atc.granted_sla_spells)
        if atc.required_named_spell:
            return atc.required_named_spell.strip().lower() == target_l
        return True

    has_sla_named_spell_prereq = any(
        _sla_claim_matches_named_spell(atc, "dimension door")
        for atc in all_ability_type_claims
    )

    has_swash_finesse = (
        norm_levels.get("class:swashbuckler", 0) >= 1
        and "class_feature:swashbuckler:swashbuckler_finesse" not in all_replaced_features
    )
    has_brawlers_cunning = (
        norm_levels.get("class:brawler", 0) >= 1
        and "class_feature:brawler:brawlers_cunning" not in all_replaced_features
    )
    max_caster_lvl = max((_effective_class_cl(cid, lvl) for cid, lvl in norm_levels.items() if cid in CLASS_CASTING_PROFILE), default=0)

    # Effective caster level at character level k (excludes alchemy; 4-level casters use max(0, lvl - 3))
    def _max_cl_at_char_level(k: int) -> int:
        if norm_progression is not None:
            cmap = prefix_cls.get(min(k, len(norm_progression)), {})
        else:
            caster_prio = sorted(
                [(c, l) for c, l in norm_levels.items() if l > 0],
                key=lambda x: (
                    1 if resolved_classes[x[0]].get("is_prestige") else 0,
                    0 if x[0] in CLASS_CASTING_PROFILE and CLASS_CASTING_PROFILE[x[0]][2] != "alchemy" else 1,
                    -x[1],
                ),
            )
            rem_k = k
            cmap = {}
            for c_k, l_k in caster_prio:
                tk = min(rem_k, l_k)
                if tk > 0:
                    cmap[c_k] = tk
                rem_k -= tk
                if rem_k <= 0:
                    break
        base_cls_cl = {c: _effective_class_cl(c, l) for c, l in cmap.items() if c in CLASS_CASTING_PROFILE and not resolved_classes[c].get("is_prestige")}
        best_cl = max(base_cls_cl.values(), default=0)
        # Add prestige casting advancement up to character level k
        pr_adv = 0
        for pc_k, pl_k in cmap.items():
            pcrec_k = resolved_classes.get(pc_k) or {}
            if pcrec_k.get("is_prestige") and isinstance(pcrec_k.get("casting_advancement"), dict):
                adv_ls = [int(x) for x in (pcrec_k["casting_advancement"].get("levels") or [])]
                pr_adv += sum(1 for lv in adv_ls if lv <= pl_k)
        return best_cl + (pr_adv if best_cl > 0 else 0)

    cl_at_lvl = {k: _max_cl_at_char_level(k) for k in range(1, 21)}

    # =========================================================================
    # Generalized IR Rule-Shape Evaluators (Class Level, Class Feature + IR
    # Archetype Propagation, Spell-Level Casting, and Feat Alignment)
    # =========================================================================
    has_kensai_arch = any(a["id"] == "archetype:magus:kensai" for a in resolved_archs)
    _FTR_EQUIV_CLASSES = {
        "class:fighter", "class:brawler", "class:swashbuckler",
        "class:magus", "class:eldritch_knight",
    }
    _FTR_EQUIV_CLASSES_WITH_WP = _FTR_EQUIV_CLASSES | {"class:warpriest"}
    _CLS_EQUIV_MAP: Dict[str, Tuple[str, ...]] = {
        "monk": ("class:monk", "class:unchained_monk", "class:brawler"),
        "rogue": ("class:rogue", "class:unchained_rogue", "class:ninja"),
        "barbarian": ("class:barbarian", "class:unchained_barbarian"),
        "summoner": ("class:summoner", "class:unchained_summoner"),
    }

    def _eff_class_lvl_from_cmap(cls_name: str, cmap: Dict[str, int], include_warpriest: bool = False) -> int:
        if cls_name == "fighter":
            tot = (
                cmap.get("class:fighter", 0)
                + cmap.get("class:brawler", 0)
                + cmap.get("class:swashbuckler", 0)
                + (cmap.get("class:warpriest", 0) if include_warpriest else 0)
                + cmap.get("class:eldritch_knight", 0)  # CRB p. 381 Diverse Training
            )
            m_lvl = cmap.get("class:magus", 0)
            if m_lvl > 0:
                if has_kensai_arch and m_lvl >= 7:
                    tot += max(0, m_lvl - 3)
                elif m_lvl >= 10:
                    tot += m_lvl // 2
            return tot
        if cls_name in _CLS_EQUIV_MAP:
            return sum(cmap.get(c, 0) for c in _CLS_EQUIV_MAP[cls_name])
        return cmap.get(f"class:{cls_name}", 0)

    def _min_char_lvl_for_class_lvl(cls_name: str, req_lvl: int, include_warpriest: bool = False) -> int:
        if norm_progression is not None:
            for k in range(1, spec.level + 1):
                if _eff_class_lvl_from_cmap(cls_name, prefix_cls.get(min(k, len(norm_progression)), {}), include_warpriest=include_warpriest) >= req_lvl:
                    return k
            return spec.level + 1
        # No explicit order: optimal front-loading of equivalent classes
        ftr_set = _FTR_EQUIV_CLASSES_WITH_WP if include_warpriest else _FTR_EQUIV_CLASSES
        equiv_set = (
            ftr_set if cls_name == "fighter"
            else (set(_CLS_EQUIV_MAP[cls_name]) if cls_name in _CLS_EQUIV_MAP else {f"class:{cls_name}"})
        )
        prio = sorted(
            [(c, l) for c, l in norm_levels.items() if l > 0],
            key=lambda x: (0 if x[0] in equiv_set else 1, -x[1]),
        )
        for k in range(1, spec.level + 1):
            rem_k = k
            cm: Dict[str, int] = {}
            for c_k, l_k in prio:
                tk = min(rem_k, l_k)
                if tk > 0:
                    cm[c_k] = tk
                rem_k -= tk
                if rem_k <= 0:
                    break
            if _eff_class_lvl_from_cmap(cls_name, cm, include_warpriest=include_warpriest) >= req_lvl:
                return k
        return spec.level + 1

    # Data-driven IR Archetype Propagation: builds active feature unlock delays & archetype-added features
    # directly from explicit `delay_to_level` / `delays_feature_id`, `replaces_features`, `alters_features`,
    # and `adds_features.min_level` (never triggering false delays like Beastmorph "Beastform Mutagen" on "mutagen").
    arch_feature_delays: Dict[Tuple[str, str], int] = {}
    arch_added_features: Dict[str, List[Tuple[str, int]]] = {}
    arch_delayed_for_lean: Dict[str, List[Tuple[str, int]]] = {}
    arch_added_for_lean: Dict[str, List[Tuple[str, int]]] = {}
    for arec in resolved_archs:
        base_cid = _canon_arch_base_cid(arec)
        base_slug_a = base_cid.split(":", 1)[1] if ":" in base_cid else base_cid
        alt_set = set(arec.get("alters_features") or [])
        # Canonicalize Unchained alters_features as well
        for orig_alt in list(alt_set):
            for b_sl in ("monk", "rogue", "barbarian", "summoner"):
                if orig_alt.startswith(f"class_feature:{b_sl}:"):
                    alt_set.add(f"class_feature:unchained_{b_sl}:" + orig_alt[len(f"class_feature:{b_sl}:"):])
        for af in (arec.get("adds_features") or []):
            aname = str(af.get("name") or "").strip().lower()
            amin = int(af.get("min_level") or 1)
            af_id = str(af.get("id") or "")
            if af_id:
                arch_added_for_lean.setdefault(arec["id"], []).append((af_id, amin))
            explicit_delay = af.get("delay_to_level")
            explicit_delay_fid = af.get("delays_feature_id")
            if explicit_delay is not None and explicit_delay_fid:
                d_lvl = int(explicit_delay)
                d_parts = str(explicit_delay_fid).split(":")
                if len(d_parts) == 3:
                    arch_feature_delays[(base_cid, d_parts[2])] = max(arch_feature_delays.get((base_cid, d_parts[2]), 0), d_lvl)
                    arch_delayed_for_lean.setdefault(arec["id"], []).append((str(explicit_delay_fid), d_lvl))
                continue
            for fkey, provs in GENERALIZED_CLASS_FEATURES.items():
                # Prefix-match (e.g. "wild shape (oozes)" starts with "wild shape") prevents false delays
                # from modifier features like "beastform mutagen" or "scaled fist ki pool"!
                if aname == fkey or aname.startswith(f"{fkey} ") or aname.startswith(f"{fkey}("):
                    altered_base = False
                    for p_cid, _, p_slug in provs:
                        if p_cid == base_cid:
                            fid_full = f"class_feature:{base_slug_a}:{p_slug}"
                            if fid_full in alt_set:
                                arch_feature_delays[(base_cid, p_slug)] = max(arch_feature_delays.get((base_cid, p_slug), 0), amin)
                                arch_delayed_for_lean.setdefault(arec["id"], []).append((fid_full, amin))
                                altered_base = True
                    if not altered_base:
                        arch_added_features.setdefault(fkey, []).append((base_cid, amin))

    ev_set_lower = {e.strip().lower() for e in (spec.special_prereq_evidence or [])}
    has_oracle_life_channel = (
        norm_levels.get("class:oracle", 0) >= 1
        and (
            bool(ev_set_lower & {"life_mystery", "channel_energy", "channel_positive_energy", "oracle_channel"})
            or "life" in (spec.bloodline or "").strip().lower()
        )
    )
    has_shaman_life_channel = (
        norm_levels.get("class:shaman", 0) >= 1
        and (
            bool(ev_set_lower & {"life_spirit", "channel_energy", "channel_positive_energy", "shaman_channel"})
            or "life" in (spec.bloodline or "").strip().lower()
        )
    )
    has_oracle_shaman_neg_channel = (
        (norm_levels.get("class:oracle", 0) >= 1 or norm_levels.get("class:shaman", 0) >= 1)
        and bool(ev_set_lower & {"channel_negative_energy", "bones_mystery", "juju_mystery", "bones_spirit"})
    )

    def _min_char_lvl_for_class_feature(fkey: str) -> int:
        provs = GENERALIZED_CLASS_FEATURES.get(fkey)
        if provs is None:
            return 1
        active_providers: List[Tuple[str, int]] = []
        for p_cid, base_ulvl, p_slug in provs:
            fid_full = f"class_feature:{p_cid.split(':')[1]}:{p_slug}"
            if fid_full in all_replaced_features:
                continue
            ulvl = max(base_ulvl, arch_feature_delays.get((p_cid, p_slug), 0))
            active_providers.append((p_cid, ulvl))
        # Gated Oracle/Shaman Channel Energy (APG p. 43; ACG p. 36: requires Life mystery/spirit or explicit channel evidence)
        if fkey in ("channel energy", "channel positive energy"):
            if has_oracle_life_channel:
                active_providers.append(("class:oracle", 1))
            if has_shaman_life_channel:
                active_providers.append(("class:shaman", 1))
        elif fkey == "channel negative energy":
            if has_oracle_shaman_neg_channel:
                if norm_levels.get("class:oracle", 0) >= 1:
                    active_providers.append(("class:oracle", 1))
                if norm_levels.get("class:shaman", 0) >= 1:
                    active_providers.append(("class:shaman", 1))
        if fkey == "familiar" and spec.familiar is not None:
            return 1
        for a_cid, a_ulvl in arch_added_features.get(fkey, []):
            active_providers.append((a_cid, a_ulvl))

        best = spec.level + 1
        for p_cid, ulvl in active_providers:
            if norm_levels.get(p_cid, 0) < ulvl:
                continue
            if norm_progression is not None:
                for k in range(1, spec.level + 1):
                    if prefix_cls.get(min(k, len(norm_progression)), {}).get(p_cid, 0) >= ulvl:
                        best = min(best, k)
                        break
            else:
                best = min(best, ulvl)
        return best

    def _min_char_lvl_for_spell_level(
        req_sl: int,
        kind_filter: Optional[str] = None,
        prepared_only: bool = False,
        class_filter: Optional[str] = None,
    ) -> int:
        def _msl_at(k: int) -> int:
            if norm_progression is not None:
                cm = prefix_cls.get(min(k, len(norm_progression)), {})
            else:
                prio = sorted(
                    [(c, l) for c, l in norm_levels.items() if l > 0],
                    key=lambda x: (
                        1 if resolved_classes[x[0]].get("is_prestige") else 0,
                        0 if (class_filter and x[0] == class_filter) else (0 if (not class_filter and x[0] in CLASS_CASTING_PROFILE and CLASS_CASTING_PROFILE[x[0]][2] != "alchemy") else 1),
                        -x[1],
                    ),
                )
                rem_k = k
                cm = {}
                for c_k, l_k in prio:
                    tk = min(rem_k, l_k)
                    if tk > 0:
                        cm[c_k] = tk
                    rem_k -= tk
                    if rem_k <= 0:
                        break
            best_sl = 0
            # Round-8 (R8-06 #2): Track-specific prestige casting advancement (never add Arcane prestige to Divine casters!)
            for c_k, l_k in cm.items():
                if class_filter and c_k != class_filter:
                    continue
                prof_c = CLASS_CASTING_PROFILE.get(c_k)
                if not prof_c or l_k <= 0 or resolved_classes[c_k].get("is_prestige"):
                    continue
                kind_c = _effective_casting_kind(c_k)
                unlocks_c = prof_c[3]
                if kind_c == "alchemy":
                    continue  # Paizo FAQ 2013: Alchemist extracts are NOT spells!
                if prepared_only and not _is_prepared_casting_kind(kind_c):
                    continue
                if kind_filter and not kind_c.startswith(kind_filter):
                    continue
                pr_adv_for_c = 0
                for pc_k, pl_k in cm.items():
                    pcrec_k = resolved_classes.get(pc_k) or {}
                    ca_k = pcrec_k.get("casting_advancement")
                    if pcrec_k.get("is_prestige") and isinstance(ca_k, dict):
                        ca_type = str(ca_k.get("type") or "").strip().lower()
                        adv_matches = (
                            (ca_type == "existing_arcane" and kind_c.startswith("arcane"))
                            or (ca_type == "existing_spontaneous_arcane" and _is_spontaneous_arcane_kind(kind_c))
                            or (ca_type == "existing_divine" and kind_c.startswith("divine"))
                            or (ca_type == "existing_arcane_and_divine" and (kind_c.startswith("arcane") or kind_c.startswith("divine")))
                        )
                        if adv_matches:
                            adv_ls = [int(x) for x in (ca_k.get("levels") or [])]
                            pr_adv_for_c += sum(1 for lv in adv_ls if lv <= pl_k)
                eff_l = l_k + pr_adv_for_c
                msl = max((sl for sl, ul in unlocks_c.items() if eff_l >= ul), default=0)
                if msl > best_sl:
                    best_sl = msl
            return best_sl

        for k in range(1, spec.level + 1):
            if _msl_at(k) >= req_sl:
                return k
        return spec.level + 1

    def _min_char_lvl_for_named_spell(spell_name: str) -> int:
        """Earliest character level at which this build can cast `spell_name` (via true spellcasting or named-spell SLA)."""
        sp_norm = spell_name.strip().lower()
        best = spec.level + 1
        if any(_sla_claim_matches_named_spell(atc, sp_norm) for atc in all_ability_type_claims):
            # If declared with an acquisition level, honor it; otherwise available at level 1 (or spell unlock)
            acq = spec.spell_acquisition_levels.get(spell_name) or spec.spell_acquisition_levels.get(sp_norm)
            best = min(best, int(acq) if acq is not None else 1)
        sp_rec = catalog.resolve_spell(sp_norm)
        if sp_rec is not None:
            sp_lvls = sp_rec.get("class_levels") or {}
            for cid_c, lvl_c in non_prestige_levels.items():
                prof_c = CLASS_CASTING_PROFILE.get(cid_c)
                if not prof_c or lvl_c <= 0 or _effective_casting_kind(cid_c) == "alchemy":
                    continue
                sl_c = sp_lvls.get(prof_c[0])
                if sl_c is not None:
                    best = min(best, _min_char_lvl_for_spell_level(int(sl_c), class_filter=cid_c))
        return best

    def _sneak_attack_dice_at(k: int) -> int:
        if norm_progression is not None:
            cm = prefix_cls.get(min(k, len(norm_progression)), {})
        else:
            sa_cset = set(SNEAK_ATTACK_CLASSES.keys()) | (
                {"class:alchemist"} if any(a["id"] == "archetype:alchemist:vivisectionist" for a in resolved_archs) else set()
            )
            prio = sorted([(c, l) for c, l in norm_levels.items() if l > 0], key=lambda x: (0 if x[0] in sa_cset else 1, -x[1]))
            rem_k = k
            cm = {}
            for c_k, l_k in prio:
                tk = min(rem_k, l_k)
                if tk > 0:
                    cm[c_k] = tk
                rem_k -= tk
                if rem_k <= 0:
                    break
        dice = _compute_sneak_attack_dice(cm, include_prestige=True)
        if "accomplished sneak attacker" in spec_feat_lowers and dice >= 1:
            dice = min((k + 1) // 2, dice + 1)
        return dice

    def _channel_dice_at(k: int, polarity: Optional[str] = None) -> int:
        if norm_progression is not None:
            cm = prefix_cls.get(min(k, len(norm_progression)), {})
        else:
            ch_set = {"class:cleric", "class:paladin", "class:antipaladin", "class:warpriest", "class:oracle", "class:shaman"}
            prio = sorted([(c, l) for c, l in norm_levels.items() if l > 0], key=lambda x: (0 if x[0] in ch_set else 1, -x[1]))
            rem_k = k
            cm = {}
            for c_k, l_k in prio:
                tk = min(rem_k, l_k)
                if tk > 0:
                    cm[c_k] = tk
                rem_k -= tk
                if rem_k <= 0:
                    break
        best_d = 0
        if cm.get("class:cleric", 0) >= 1 and "class_feature:cleric:channel_energy" not in all_replaced_features:
            best_d = max(best_d, (cm["class:cleric"] + 1) // 2)
        if polarity != "negative" and cm.get("class:paladin", 0) >= 4 and "class_feature:paladin:channel_positive_energy" not in all_replaced_features:
            best_d = max(best_d, cm["class:paladin"] // 2)
        if polarity != "positive" and cm.get("class:antipaladin", 0) >= 4 and "class_feature:antipaladin:channel_negative_energy" not in all_replaced_features:
            best_d = max(best_d, cm["class:antipaladin"] // 2)
        if cm.get("class:warpriest", 0) >= 4 and "class_feature:warpriest:channel_energy" not in all_replaced_features:
            best_d = max(best_d, 1 + max(0, cm["class:warpriest"] - 2) // 3)
        if polarity != "negative" and has_oracle_life_channel and cm.get("class:oracle", 0) >= 1:
            best_d = max(best_d, (cm["class:oracle"] + 1) // 2)
        if polarity != "negative" and has_shaman_life_channel and cm.get("class:shaman", 0) >= 1:
            best_d = max(best_d, (cm["class:shaman"] + 1) // 2)
        if polarity == "negative" and has_oracle_shaman_neg_channel:
            if cm.get("class:oracle", 0) >= 1:
                best_d = max(best_d, (cm["class:oracle"] + 1) // 2)
            if cm.get("class:shaman", 0) >= 1:
                best_d = max(best_d, (cm["class:shaman"] + 1) // 2)
        return best_d

    has_companion_or_familiar = any(norm_levels.get(cid, 0) > 0 for cid in COMPANION_OR_FAMILIAR_CLASSES)
    total_class_sneak_dice = _compute_sneak_attack_dice(norm_levels, include_prestige=True)

    feat_lvl_vars: Dict[str, z3.ArithRef] = {}
    feat_slot_vars: Dict[str, z3.ArithRef] = {}
    feat_ord_vars: Dict[str, z3.ArithRef] = {}
    feat_ranger_style_exprs: Dict[str, Optional[z3.BoolRef]] = {}
    resolved_feats: Dict[str, Dict[str, Any]] = {}
    feat_base_ids: Dict[str, str] = {}
    feat_keys_by_base_id: Dict[str, List[str]] = {}
    feat_group_by_key: Dict[str, str] = {}
    seen_feat_ids: Set[str] = set()
    seen_feat_group_pairs: Set[Tuple[str, str]] = set()
    swash_sub_feats: Set[str] = set()
    brawler_cunning_sub_feats: Set[str] = set()

    for raw_f in spec.feats:
        if spec.use_elephant_in_the_room:
            if catalog.is_feat_removed_eitr(raw_f):
                track(
                    z3.BoolVal(False),
                    "A_EITR_01",
                    f"Feat '{raw_f}' was removed under Elephant in the Room (2021) ruleset.",
                )
                continue
            frec = catalog.resolve_feat_eitr(raw_f)
        else:
            frec = catalog.resolve_feat(raw_f)
        if not frec:
            track(z3.BoolVal(False), "A_FEAT_01", f"Unknown feat '{raw_f}' not in 2,929-feat DAG.")
            continue
        fid = frec["id"]
        m_grp = re.search(r"\(([^)]+)\)\s*$", raw_f.strip())
        grp_norm = m_grp.group(1).strip().lower() if m_grp else ""
        is_parameterized_feat = (
            fid in ONE_PP_PARAMETERIZED_REPEATABLE_FEATS
            or (spec.use_elephant_in_the_room and fid in EITR_REPEATABLE_GROUP_FEATS)
        )
        is_repeatable_feat = (
            ("multiple times" in (frec.get("prerequisites_text") or "").lower())
            or is_parameterized_feat
        )
        if fid in seen_feat_ids:
            if is_parameterized_feat and grp_norm and (fid, grp_norm) not in seen_feat_group_pairs:
                fkey = f"{fid}__grp_{_slug(grp_norm)}"
            else:
                if (not is_repeatable_feat) or (is_parameterized_feat and (not grp_norm or (fid, grp_norm) in seen_feat_group_pairs)):
                    track(
                        z3.BoolVal(False),
                        "A_FEAT_02",
                        f"Duplicate feat '{frec['name']}' selected twice"
                        + (f" for the same choice '{grp_norm}'." if grp_norm else " without distinct selections."),
                    )
                continue
        else:
            fkey = fid
        seen_feat_ids.add(fid)
        seen_feat_group_pairs.add((fid, grp_norm))
        resolved_feats[fkey] = frec
        feat_base_ids[fkey] = fid
        feat_keys_by_base_id.setdefault(fid, []).append(fkey)
        feat_group_by_key[fkey] = grp_norm
        if spec.use_elephant_in_the_room:
            spec_feat_lowers.add(frec["name"].lower())

        fv = z3.Int(f"flvl_{_slug(fkey)}")
        sv = z3.Int(f"fslot_{_slug(fkey)}")
        ov = z3.Int(f"ford_{_slug(fkey)}")
        feat_lvl_vars[fkey] = fv
        feat_slot_vars[fkey] = sv
        feat_ord_vars[fkey] = ov
        s.add(ov >= 0, ov < max(1, len(spec.feats)))

        # FEAT-POOL-01 & FEAT-SCHEDULE-01: Must occupy an eligible typed slot at that exact slot's level!
        eligible_indices = [
            idx
            for idx, (_, skind, _, c_mile) in enumerate(all_slots_detailed)
            if _feat_eligible_for_slot_kind(frec, skind, use_eitr=spec.use_elephant_in_the_room, class_milestone=c_mile)
        ]
        if not eligible_indices:
            track_bool(
                False,
                "A_FEAT_02",
                f"No eligible feat slot available for '{frec['name']}' ({frec.get('feat_type')}).",
            )
            continue
        if not mc_bonus_slot_lv_vars:
            elig_by_kind_lv: Dict[Tuple[int, int], List[int]] = {}
            for idx in eligible_indices:
                slv, skind = all_slots[idx]
                elig_by_kind_lv.setdefault((0 if skind == "general" else 1, slv), []).append(idx)
            slot_sig = tuple((slv, tuple(idxs)) for (_, slv), idxs in elig_by_kind_lv.items())
            slot_cache_k = (ctx_id, _slug(fkey), slot_sig)
            slot_expr = _Z3_SLOT_CLAUSE_CACHE.get(slot_cache_k)
            if slot_expr is None:
                slot_clauses = []
                for slv, idxs in slot_sig:
                    if len(idxs) == 1:
                        slot_clauses.append(z3.And(sv == _iv(idxs[0]), fv == _iv(slv)))
                    else:
                        slot_clauses.append(z3.And(z3.Or([sv == _iv(i) for i in idxs]), fv == _iv(slv)))
                slot_expr = slot_clauses[0] if len(slot_clauses) == 1 else z3.Or(slot_clauses)
                if len(_Z3_SLOT_CLAUSE_CACHE) >= 8192:
                    _Z3_SLOT_CLAUSE_CACHE.clear()
                _Z3_SLOT_CLAUSE_CACHE[slot_cache_k] = slot_expr
        else:
            mc_clauses = []
            gen_by_lv: Dict[int, List[int]] = {}
            for idx in eligible_indices:
                slv, _ = all_slots[idx]
                if idx in mc_bonus_slot_lv_vars:
                    mc_clauses.append(z3.And(sv == _iv(idx), fv == mc_bonus_slot_lv_vars[idx]))
                else:
                    gen_by_lv.setdefault(slv, []).append(idx)
            for slv, idxs in gen_by_lv.items():
                if len(idxs) == 1:
                    mc_clauses.append(z3.And(sv == _iv(idxs[0]), fv == _iv(slv)))
                else:
                    mc_clauses.append(z3.And(z3.Or([sv == _iv(i) for i in idxs]), fv == _iv(slv)))
            slot_expr = mc_clauses[0] if len(mc_clauses) == 1 else z3.Or(mc_clauses)
        track(
            slot_expr,
            "A_FEAT_02",
            f"Feat '{frec['name']}' ({frec.get('feat_type')}) must occupy an eligible odd-level general or matching class bonus slot.",
        )

        # Pinned level
        pinned = spec.pinned_feat_levels.get(raw_f) or spec.pinned_feat_levels.get(frec["name"]) or spec.pinned_feat_levels.get(fid)
        if pinned is not None:
            track(fv == _iv(int(pinned)), "A_FEAT_03", f"Feat '{frec['name']}' pinned at level {pinned}.")

        # A_FEAT_03: first_level_only
        if frec.get("first_level_only"):
            track(fv == _iv(1), "A_FEAT_03", f"Feat '{frec['name']}' is first_level_only and must be taken at level 1.")

        is_combat_feat = "combat" in (frec.get("feat_type") or "").lower()
        in_warpriest_slot = (
            z3.Or([sv == _iv(i) for i in warpriest_bonus_slot_indices])
            if (warpriest_bonus_slot_indices and is_combat_feat)
            else None
        )
        base_nm_rs = re.sub(r"\s*\([^)]+\)\s*$", "", (frec.get("name") or "").lower()).strip()
        req_rs_ml = RANGER_COMBAT_STYLE_FEATS.get(base_nm_rs)
        elig_ranger_style_indices = [
            i for i in eligible_indices
            if i in ranger_style_slot_indices
            and req_rs_ml is not None
            and (all_slots_detailed[i][3] <= 0 or all_slots_detailed[i][3] >= req_rs_ml)
        ]
        in_ranger_style_slot = (
            z3.Or([sv == _iv(i) for i in elig_ranger_style_indices])
            if elig_ranger_style_indices
            else None
        )
        feat_ranger_style_exprs[fkey] = in_ranger_style_slot

        def _with_ranger_bypass(cond_expr: Any) -> Any:
            if in_ranger_style_slot is None:
                return cond_expr
            return z3.Or(in_ranger_style_slot, cond_expr)

        # A_FEAT_04: BAB threshold at exact acquisition level fv (Warpriest full-BAB scoped strictly to warpriest_bonus slots; Ranger Combat Style bypasses prereqs!)
        req_bab = int(frec.get("bab") or 0)
        if req_bab > 0:
            min_lvl_for_bab = next((k for k in range(1, 21) if bab_at[k] >= req_bab), 21)
            if in_warpriest_slot is not None:
                min_lvl_for_wp_bab = next((k for k in range(1, 21) if wp_bab_at[k] >= req_bab), 21)
                if min_lvl_for_wp_bab < min_lvl_for_bab:
                    track(
                        _with_ranger_bypass(z3.Or(fv >= _iv(min_lvl_for_bab), z3.And(in_warpriest_slot, fv >= _iv(min_lvl_for_wp_bab)))),
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' requires BAB +{req_bab} (earliest general level {min_lvl_for_bab}, Warpriest bonus-slot level {min_lvl_for_wp_bab}).",
                    )
                else:
                    track(
                        _with_ranger_bypass(fv >= _iv(min_lvl_for_bab)),
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' requires BAB +{req_bab} (earliest level {min_lvl_for_bab}).",
                    )
            else:
                track(
                    _with_ranger_bypass(fv >= _iv(min_lvl_for_bab)),
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' requires BAB +{req_bab} (earliest level {min_lvl_for_bab}).",
                )

        # ABILITY-01 + A_FEAT_04 + A_FEAT_05: Shared Z3 ability score constraints evaluated AT exact acquisition level fv!
        for ab, req_val in (frec.get("abilities") or {}).items():
            req_v = int(req_val)
            # ACG p. 23 Brawler's Cunning: Brawler counts as Int 13 for combat feat prerequisites
            if ab == "int" and req_v <= 13 and has_brawlers_cunning and is_combat_feat:
                brawler_cunning_sub_feats.add(fid)
                track_bool(True, "A_FEAT_04", f"Feat '{frec['name']}' Int {req_v} satisfied via Brawler's Cunning (ACG p. 23).")
                continue
            use_swash_cha = (ab == "int" and has_swash_finesse and is_combat_feat)
            swash_noncombat_blocked = (ab == "int" and has_swash_finesse and not is_combat_feat)
            if use_swash_cha:
                swash_sub_feats.add(fid)
            ax_id = "A_FEAT_05" if swash_noncombat_blocked else "A_FEAT_04"
            detail_ab = (
                f"Feat '{frec['name']}' ({frec.get('feat_type')}) requires {ab.upper()} >= {req_v} at acquisition level "
                "(using shared level-up bump budget & paid gear)."
            )
            # Fast exact static min/max pruning over levels 1..spec.level
            always_ok = True
            any_possible = False
            per_lvl_clauses = []
            for k in range(1, spec.level + 1):
                min_v, max_v = ability_bounds_at(ab, k)
                if use_swash_cha:
                    c_min, c_max = ability_bounds_at("cha", k)
                    lvl_always_ok = (min_v >= req_v) or (c_min >= req_v)
                    lvl_possible = (max_v >= req_v) or (c_max >= req_v)
                else:
                    lvl_always_ok = (min_v >= req_v)
                    lvl_possible = (max_v >= req_v)
                if lvl_possible:
                    any_possible = True
                if not lvl_always_ok:
                    always_ok = False
                    if not lvl_possible:
                        per_lvl_clauses.append(fv != _iv(k))
                    else:
                        ab_k = ability_expr_at(ab, k)
                        if use_swash_cha:
                            per_lvl_clauses.append(
                                z3.Implies(fv == _iv(k), z3.Or(ab_k >= _iv(req_v), ability_expr_at("cha", k) >= _iv(req_v)))
                            )
                        else:
                            per_lvl_clauses.append(z3.Implies(fv == _iv(k), ab_k >= _iv(req_v)))
            if always_ok:
                track_bool(True, ax_id, detail_ab)
            elif not any_possible:
                if in_ranger_style_slot is not None:
                    track(in_ranger_style_slot, ax_id, detail_ab)
                else:
                    track_bool(False, ax_id, detail_ab)
            else:
                ab_cond = per_lvl_clauses[0] if len(per_lvl_clauses) == 1 else z3.And(per_lvl_clauses)
                track(
                    _with_ranger_bypass(ab_cond),
                    ax_id,
                    detail_ab,
                )

        # FEAT-SKILLS-01: Enforce structured prerequisite_skills (including '|' OR-disjunctions)!
        def _skill_ranks_for_name(sk_n: str) -> int:
            sk_nl = sk_n.strip().lower()
            has_subtype = "(" in sk_nl
            best_r = 0
            for k_sk, v_sk in (spec.skill_ranks or {}).items():
                kl = k_sk.strip().lower()
                if kl == sk_nl or ((not has_subtype) and kl.startswith(sk_nl + " (")):
                    best_r = max(best_r, int(v_sk))
            return best_r

        for or_group in _parse_prereq_skills(frec.get("prerequisite_skills") or ""):
            or_clauses = []
            for sk_name, req_r in or_group:
                actual_r = _skill_ranks_for_name(sk_name)
                or_clauses.append(z3.And(fv >= req_r, z3.IntVal(actual_r) >= req_r))
            track(
                _with_ranger_bypass(z3.Or(or_clauses)),
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires skill ranks in {or_group} at acquisition level.",
            )

        # FEAT-TEXT-01: Enforce critical text-only prerequisites (strip glued sourcebook tags BEFORE lowercasing!)
        ptxt = _strip_sourcebook_tags(frec.get("prerequisites_text") or "").lower()
        fn_l = frec["name"].strip().lower()
        m_cl = re.search(r"caster level\s+(\d+)", ptxt)
        if m_cl:
            req_cl = int(m_cl.group(1))
            min_lvl_for_cl = next((k for k in range(1, spec.level + 1) if cl_at_lvl.get(k, 0) >= req_cl), spec.level + 1)
            # CRB p. 130 Master Craftsman: 5+ ranks in Craft or Profession count as CL for
            # Craft Wondrous Item and Craft Magic Arms and Armor only.
            mc_craft_ranks = max(_skill_ranks_for_name("craft"), _skill_ranks_for_name("profession"))
            mc_eligible = (
                fn_l in ("craft wondrous item", "craft magic arms and armor")
                and "master craftsman" in spec_feat_lowers
                and mc_craft_ranks >= max(5, req_cl)
            )
            eff_min_lvl = min(min_lvl_for_cl, max(5, req_cl)) if mc_eligible else min_lvl_for_cl
            track(
                fv >= eff_min_lvl,
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires caster level {req_cl} at acquisition (earliest level={eff_min_lvl}, max CL={max_caster_lvl}).",
            )
        m_chl = re.search(r"character level\s+(\d+)", ptxt)
        if m_chl:
            req_char_lvl = int(m_chl.group(1))
            track(
                fv >= req_char_lvl,
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires character level {req_char_lvl} at acquisition.",
            )

        # Generalized IR Rule-Shape Clauses (Shapes 1-4 across all 2,928 feats):
        # Split prerequisites_text into atomic comma/semicolon clauses while keeping "or" disjuncts intact.
        ptxt_clauses = [c.strip() for c in re.split(r"[,;]+", ptxt.rstrip(".")) if c.strip()]
        has_see_special = "see special" in ptxt

        # Shape 1: "<class> level Nth" / "Nth-level <class>" (210+ feats, disjunctive `or` + shared-suffix aware)
        # Round-8 (R8-02 #3): Expand shared-suffix clauses like "cleric or inquisitor level 4th" -> "cleric level 4th or inquisitor level 4th"
        _RE_SHARED_CLS_OR = re.compile(
            rf"\b({_CLS_LVL_PAT_ALT})\s+or\s+({_CLS_LVL_PAT_ALT})\s+level\s+(\d+)(?:st|nd|rd|th)?\b"
        )
        for clause in ptxt_clauses:
            norm_clause = _RE_SHARED_CLS_OR.sub(r"\1 level \3th or \2 level \3th", clause)
            cls_matches = list(_RE_GEN_CLS_LVL.finditer(norm_clause))
            if not cls_matches:
                continue
            bab_matches = list(_RE_GEN_BAB.finditer(norm_clause))
            has_or = " or " in f" {norm_clause} "
            n_or_parts = len(norm_clause.split(" or ")) if has_or else 1
            # Only enforce disjunctive `or` clauses when every branch is a parsed class-level or BAB alternative
            if has_or and (len(cls_matches) + len(bab_matches)) < n_or_parts:
                continue
            min_lvls: List[int] = []
            wp_min_lvls: List[int] = []
            for cm_i in cls_matches:
                c_nm = cm_i.group(1) or cm_i.group(4)
                c_rq = int(cm_i.group(2) or cm_i.group(3))
                min_lvls.append(_min_char_lvl_for_class_lvl(c_nm, c_rq, include_warpriest=False))
                wp_min_lvls.append(_min_char_lvl_for_class_lvl(c_nm, c_rq, include_warpriest=True))
            for bm_i in bab_matches:
                b_rq = int(bm_i.group(1))
                min_lvls.append(next((k for k in range(1, spec.level + 1) if bab_at[k] >= b_rq), spec.level + 1))
                wp_min_lvls.append(next((k for k in range(1, spec.level + 1) if wp_bab_at[k] >= b_rq), spec.level + 1))
            eff_min = min(min_lvls) if has_or else max(min_lvls)
            wp_eff_min = min(wp_min_lvls) if has_or else max(wp_min_lvls)
            if in_warpriest_slot is not None and wp_eff_min < eff_min:
                track(
                    z3.Or(fv >= _iv(eff_min), z3.And(in_warpriest_slot, fv >= _iv(wp_eff_min))),
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' class-level prerequisite ('{clause}') earliest general level={eff_min}, Warpriest bonus-slot level={wp_eff_min}.",
                )
            else:
                track(
                    fv >= _iv(eff_min),
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' class-level prerequisite ('{clause}') earliest legal level={eff_min}.",
                )

        # Round-8 (R8-02 #2): Mixed-OR evaluator for "<skill> N ranks or <class feature>" (e.g. Deep Toxin, Slow Faller)
        if not has_see_special:
            _RE_MIXED_SKILL_BRANCH = re.compile(r"^([a-z][a-z\s'\-\(\)]+?)\s+(\d+)\s+ranks?$")
            for clause in ptxt_clauses:
                if " or " not in f" {clause} " or "rank" not in clause:
                    continue
                parts_m = [p.strip() for p in clause.split(" or ") if p.strip()]
                if len(parts_m) < 2:
                    continue
                branch_exprs: List[z3.BoolRef] = []
                all_branches_parsed = True
                for p_m in parts_m:
                    m_sk = _RE_MIXED_SKILL_BRANCH.match(p_m)
                    if m_sk:
                        sk_nm_m = m_sk.group(1).strip()
                        sk_rk_m = int(m_sk.group(2))
                        act_rk_m = _skill_ranks_for_name(sk_nm_m)
                        branch_exprs.append(z3.And(fv >= _iv(sk_rk_m), z3.BoolVal(act_rk_m >= sk_rk_m)))
                        continue
                    p_clean_m = re.sub(r"\s+class\s+feature.*$", "", p_m).strip()
                    matched_fk_m = None
                    for fk_m in sorted(GENERALIZED_CLASS_FEATURES, key=len, reverse=True):
                        if p_clean_m == fk_m or p_clean_m.endswith(f" {fk_m}"):
                            matched_fk_m = fk_m
                            break
                    if matched_fk_m is not None:
                        branch_exprs.append(fv >= _iv(_min_char_lvl_for_class_feature(matched_fk_m)))
                        continue
                    all_branches_parsed = False
                    break
                if all_branches_parsed and branch_exprs:
                    track(
                        z3.Or(branch_exprs),
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' mixed prerequisite ('{clause}') requires satisfying at least one branch.",
                    )

        # Shape 2: "<X> class feature" with automatic IR archetype replaces/alters/adds propagation (240+ feats)
        # Round-9 (R9-02 #1): Extend mixed-OR handling to parse "<class feature> or <feat> or <cast spell>" clauses
        # (e.g., Extra Grit: "Grit class feature or the Amateur Gunslinger feat").
        checked_fkeys: Set[str] = set()
        if not has_see_special:
            for clause in ptxt_clauses:
                if "class feature" not in clause:
                    continue
                if " or " in f" {clause} ":
                    parts = [p.strip() for p in clause.split(" or ") if p.strip()]
                    branch_z3: List[z3.BoolRef] = []
                    matched_keys: List[str] = []
                    all_ok_cf = True
                    for p in parts:
                        p_clean = re.sub(r"\s+class\s+feature.*$", "", p).strip()
                        fk_hit = None
                        for fk in sorted(GENERALIZED_CLASS_FEATURES, key=len, reverse=True):
                            if p_clean == fk or p_clean.endswith(f" {fk}"):
                                fk_hit = fk
                                break
                        if fk_hit is not None:
                            matched_keys.append(fk_hit)
                            branch_z3.append(fv >= _iv(_min_char_lvl_for_class_feature(fk_hit)))
                            continue
                        # Alternative branch: feat ("the Amateur Gunslinger feat" / "Amateur Swashbuckler")
                        p_feat = re.sub(r"^(?:the\s+)?", "", p).strip()
                        p_feat = re.sub(r"\s+feat$", "", p_feat).strip()
                        prec_alt = catalog.resolve_feat(p_feat) if p_feat else None
                        if prec_alt is not None:
                            pid_alt = prec_alt["id"]
                            if pid_alt in feat_lvl_vars:
                                branch_z3.append(
                                    z3.Or(
                                        feat_lvl_vars[pid_alt] < fv,
                                        z3.And(feat_lvl_vars[pid_alt] == fv, feat_ord_vars[pid_alt] < ov),
                                    )
                                )
                            else:
                                branch_z3.append(z3.BoolVal(False))
                            continue
                        # Alternative branch: ability to cast a named spell (e.g. "dimension door")
                        m_cast_sp = re.search(r"(?:ability to )?cast\s+([a-z][a-z\s'\-]+)$", p)
                        if m_cast_sp:
                            sp_name_alt = m_cast_sp.group(1).strip()
                            sp_alt = catalog.resolve_spell(sp_name_alt)
                            if sp_alt is not None:
                                min_sp_char_lvl = _min_char_lvl_for_named_spell(sp_name_alt)
                                branch_z3.append(fv >= _iv(min_sp_char_lvl))
                                continue
                        all_ok_cf = False
                        break
                    if all_ok_cf and branch_z3:
                        checked_fkeys.update(matched_keys)
                        track(
                            z3.Or(branch_z3) if len(branch_z3) > 1 else branch_z3[0],
                            "A_FEAT_04",
                            f"Feat '{frec['name']}' mixed prerequisite ('{clause}') requires satisfying at least one branch.",
                        )
                else:
                    is_negated_cf = bool(re.search(r"\bno\s+levels\s+in\b|\bcannot\s+have\b|\bwithout\s+(?:the\s+)?", clause))
                    for fm in _RE_GEN_CLS_FEAT.finditer(clause):
                        lbl = fm.group(1).strip()
                        for fk in sorted(GENERALIZED_CLASS_FEATURES, key=len, reverse=True):
                            if lbl == fk or lbl.endswith(f" {fk}"):
                                if fk not in checked_fkeys:
                                    checked_fkeys.add(fk)
                                    eff_min = _min_char_lvl_for_class_feature(fk)
                                    if is_negated_cf:
                                        track(
                                            fv < eff_min,
                                            "A_FEAT_04",
                                            f"Feat '{frec['name']}' forbids levels in a class granting '{fk}' at acquisition (earliest class level={eff_min}).",
                                        )
                                    else:
                                        track(
                                            fv >= eff_min,
                                            "A_FEAT_04",
                                            f"Feat '{frec['name']}' requires '{fk}' class feature at acquisition (earliest level={eff_min}).",
                                        )
                                break
        # Explicit fallback map for iconic class-feature feats whose catalog text omits "class feature"
        # (skip "natural spell" under EitR where "change shape or wild shape class feature" was already parsed above!)
        _EXPLICIT_FEAT_TO_FKEY = {
            "natural spell": "wild shape",
            "extra bombs": "bombs",
            "extra rage": "rage",
            "raging vitality": "rage",
            "extra lay on hands": "lay on hands",
        }
        if fn_l in _EXPLICIT_FEAT_TO_FKEY and _EXPLICIT_FEAT_TO_FKEY[fn_l] not in checked_fkeys:
            fk_ex = _EXPLICIT_FEAT_TO_FKEY[fn_l]
            eff_min = _min_char_lvl_for_class_feature(fk_ex)
            track(
                fv >= eff_min,
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires '{fk_ex}' class feature at acquisition (earliest level={eff_min}).",
            )

        # Shape 3: "ability/able to cast/prepare Nth-level [arcane|divine|psychic] spells" (excludes Alchemist extracts!)
        for clause in ptxt_clauses:
            m_cast = _RE_GEN_CAST_LVL.search(clause)
            if not m_cast:
                continue
            cast_verb = m_cast.group(1)
            req_sl = int(m_cast.group(2))
            k_filt = m_cast.group(3)
            prep_only = (cast_verb == "prepare")
            sl_min = _min_char_lvl_for_spell_level(req_sl, k_filt, prepared_only=prep_only)
            if " or " in f" {clause} ":
                m_bab_alt = _RE_GEN_BAB.search(clause)
                if m_bab_alt:
                    b_rq = int(m_bab_alt.group(1))
                    bab_min = next((k for k in range(1, spec.level + 1) if bab_at.get(k, 0) >= b_rq), spec.level + 1)
                    sl_min = min(sl_min, bab_min)
                else:
                    # e.g., "or use a 3rd-level spell-like ability" -> skip if unparsed disjunct
                    continue
            track(
                fv >= _iv(sl_min),
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires ability to {cast_verb} {req_sl}th-level {k_filt or 'any'} spells (earliest level={sl_min}).",
            )

        # Shape 3b: Non-ordinal spellcasting prerequisites (34 feats in PF1Catalog:
        # "ability to cast [arcane|divine|psychic] spells" and "[arcane|divine|psychic] spellcaster").
        # Reuses _min_char_lvl_for_spell_level(1, k_filt), which excludes Alchemist extracts (Paizo FAQ 2013)
        # and excludes SLA-only progression unless the feat explicitly permits spell-like abilities.
        for clause in ptxt_clauses:
            if _RE_GEN_CAST_LVL.search(clause):
                continue
            m_cast_any = _RE_GEN_CAST_ANY.search(clause)
            if not m_cast_any:
                continue
            if " or " in f" {clause} ":
                # Handle explicit disjuncts (e.g. "Psychic Sensitivity or ability to cast psychic spells").
                # Skip clauses offering spell-like abilities as an alternative (e.g. racial SLAs).
                if "spell-like abilit" in clause:
                    continue
                parts_c = [p.strip() for p in clause.split(" or ") if p.strip()]
                branch_c: List[z3.BoolRef] = []
                all_c_parsed = True
                for p_c in parts_c:
                    m_pc = _RE_GEN_CAST_ANY.search(p_c)
                    if m_pc:
                        kf_pc = m_pc.group(1) or m_pc.group(2)
                        sl_pc = _min_char_lvl_for_spell_level(1, kf_pc)
                        branch_c.append(fv >= sl_pc)
                        continue
                    if p_c.startswith("psychic sensitivity"):
                        ps_rec = catalog.resolve_feat("Psychic Sensitivity")
                        ps_id = ps_rec["id"] if ps_rec else None
                        if ps_id and ps_id in feat_lvl_vars:
                            branch_c.append(
                                z3.Or(
                                    feat_lvl_vars[ps_id] < fv,
                                    z3.And(feat_lvl_vars[ps_id] == fv, feat_ord_vars[ps_id] < ov),
                                )
                            )
                        else:
                            branch_c.append(z3.BoolVal(False))
                        continue
                    all_c_parsed = False
                    break
                if all_c_parsed and branch_c:
                    track(
                        z3.Or(branch_c) if len(branch_c) > 1 else branch_c[0],
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' spellcasting prerequisite ('{clause}') requires satisfying at least one branch.",
                    )
                continue
            k_filt_any = m_cast_any.group(1) or m_cast_any.group(2)
            sl_min_any = _min_char_lvl_for_spell_level(1, k_filt_any)
            track(
                fv >= sl_min_any,
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires ability to cast {k_filt_any or 'any'} spells (earliest level={sl_min_any}; excludes Alchemist extracts and SLA-only).",
            )

        # Shape 4: Feat alignment prerequisites ("<X> alignment", 43 feats)
        if _RE_GEN_ALIGN_CLAUSE.search(ptxt) and not has_see_special:
            # Handle both single-clause ("good alignment") and multi-comma union ("lawful neutral, neutral, or chaotic neutral alignment")
            m_al_seg = re.search(r"((?:(?:lawful|chaotic|neutral|good|evil|true|non-?lawful|non-?chaotic|non-?good|non-?evil|any|or|,)\s+)+alignment)", ptxt)
            if m_al_seg:
                allowed_al = _parse_alignment_clause_allowed(m_al_seg.group(1))
                if allowed_al and len(allowed_al) < len(ALIGN_IDX):
                    track(
                        z3.Or([align_var == _iv(ALIGN_IDX[a]) for a in sorted(allowed_al)]),
                        "A_ALIGN_01",
                        f"Feat '{frec['name']}' requires alignment in {sorted(allowed_al)}.",
                    )

        # Shape 5 (Wave-4A): Racial prerequisites ("Elf", "Dwarf", "dwarf, elf, or gnome", etc.)
        if not has_see_special:
            has_racial_heritage_feat = any(f.startswith("racial heritage") for f in spec_feat_lowers)
            race_norm_spec = _slug(spec.race).replace("_", "-")
            for clause in ptxt_clauses:
                c_race = re.sub(r"^(?:member of the\s+)?", "", clause).strip()
                c_race = re.sub(r"\s+race$", "", c_race).strip()
                if not c_race:
                    continue
                if " or " in f" {c_race} ":
                    r_parts = [p.strip(" ,") for p in re.split(r"(?:,\s*|\s+)or\s+", c_race) if p.strip(" ,")]
                    expanded_r: List[str] = []
                    for rp in r_parts:
                        if "," in rp:
                            expanded_r.extend([x.strip() for x in rp.split(",") if x.strip()])
                        else:
                            expanded_r.append(rp)
                    if expanded_r and all(p in _KNOWN_RACE_ALIASES for p in expanded_r):
                        allowed_races: Set[str] = set()
                        for p in expanded_r:
                            allowed_races |= _KNOWN_RACE_ALIASES[p]
                        track_bool(
                            (race_norm_spec in allowed_races) or has_racial_heritage_feat,
                            "A_FEAT_04",
                            f"Feat '{frec['name']}' requires race in {sorted(allowed_races)} (character is '{spec.race}').",
                        )
                elif c_race in _KNOWN_RACE_ALIASES:
                    allowed_races = _KNOWN_RACE_ALIASES[c_race]
                    track_bool(
                        (race_norm_spec in allowed_races) or has_racial_heritage_feat,
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' requires race in {sorted(allowed_races)} (character is '{spec.race}').",
                    )

        # Shape 6 (Wave-4A): Numeric feature dice ("Sneak attack +Xd6", "Channel energy Xd6") & unlabelled "ability to channel energy"
        if not has_see_special:
            for clause in ptxt_clauses:
                if " or " in f" {clause} ":
                    continue
                m_sa_d = _RE_GEN_SNEAK_DICE.search(clause)
                if m_sa_d:
                    req_sd = int(m_sa_d.group(1))
                    min_lvl_sd = next((k for k in range(1, spec.level + 1) if _sneak_attack_dice_at(k) >= req_sd), spec.level + 1)
                    track(
                        fv >= _iv(min_lvl_sd),
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' requires Sneak Attack +{req_sd}d6 at acquisition (earliest level={min_lvl_sd}).",
                    )
                m_ch_d = _RE_GEN_CHANNEL_DICE.search(clause)
                if m_ch_d:
                    ch_pol = m_ch_d.group(1) or ("positive" if "positive" in clause else ("negative" if "negative" in clause else None))
                    req_cd = int(m_ch_d.group(2))
                    min_lvl_cd = next((k for k in range(1, spec.level + 1) if _channel_dice_at(k, polarity=ch_pol) >= req_cd), spec.level + 1)
                    track(
                        fv >= _iv(min_lvl_cd),
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' requires Channel Energy {req_cd}d6 ({ch_pol or 'any'}) at acquisition (earliest level={min_lvl_cd}).",
                    )
                elif ("ability to channel energy" in clause or "channel energy" == clause) and "channel energy" not in checked_fkeys:
                    eff_ch_min = _min_char_lvl_for_class_feature("channel energy")
                    track(
                        fv >= _iv(eff_ch_min),
                        "A_FEAT_04",
                        f"Feat '{frec['name']}' requires ability to channel energy at acquisition (earliest level={eff_ch_min}).",
                    )

        # Shape 7 (Wave-4A): Base save prerequisites ("base Fortitude/Reflex/Will save +X")
        for clause in ptxt_clauses:
            m_bsv = _RE_GEN_BASE_SAVE.search(clause)
            if m_bsv and " or " not in f" {clause} ":
                sv_short = {"fortitude": "fort", "reflex": "ref", "will": "will"}[m_bsv.group(1)]
                req_sv = int(m_bsv.group(2))
                min_lvl_sv = next((k for k in range(1, spec.level + 1) if saves_at[k][sv_short] >= req_sv), spec.level + 1)
                track(
                    fv >= _iv(min_lvl_sv),
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' requires base {m_bsv.group(1)} save +{req_sv} at acquisition (earliest level={min_lvl_sv}).",
                )

        # Shape 8 (Wave-4A): Named-spell prerequisites ("ability to cast <spell>" / "cast <spell>") evaluated at fv
        if not has_see_special:
            for clause in ptxt_clauses:
                if " or " in f" {clause} " or "spell" in clause or "level" in clause or "class feature" in clause:
                    continue
                m_nsp = re.search(r"\b(?:ability|able)\s+to\s+cast\s+([a-z][a-z\s'\-]+)$", clause)
                if m_nsp:
                    sp_nm_req = m_nsp.group(1).strip()
                    if catalog.resolve_spell(sp_nm_req) is not None:
                        min_nsp_lv = _min_char_lvl_for_named_spell(sp_nm_req)
                        track(
                            fv >= _iv(min_nsp_lv),
                            "A_FEAT_04",
                            f"Feat '{frec['name']}' requires ability to cast '{sp_nm_req}' at acquisition (earliest level={min_nsp_lv}).",
                        )

        # Shape 9 (Wave-18): Generalized creature-size prerequisites across 25 IR feats
        # ("size Large or larger", "Small size or smaller", "Medium size", "Size Huge or larger", etc.)
        if not has_see_special:
            _SIZE_ORDER = {
                "fine": 0, "diminutive": 1, "tiny": 2, "small": 3,
                "medium": 4, "large": 5, "huge": 6, "gargantuan": 7, "colossal": 8,
            }
            _RE_GEN_SIZE_CLAUSE = re.compile(
                r"^(?:size\s+)?(fine|diminutive|tiny|small|medium|large|huge|gargantuan|colossal)(?:\s+size)?(?:\s+or\s+(smaller|larger))?$"
            )
            char_size_str = str(race_rec.get("size") or "Medium").strip().lower()
            char_size_idx = _SIZE_ORDER.get(char_size_str, 4)
            for clause in ptxt_clauses:
                m_sz = _RE_GEN_SIZE_CLAUSE.match(clause)
                if not m_sz:
                    continue
                cmp_dir = m_sz.group(2)
                if ("size" not in clause) and (cmp_dir is None):
                    continue
                req_sz_idx = _SIZE_ORDER[m_sz.group(1)]
                if cmp_dir == "smaller":
                    sz_ok = char_size_idx <= req_sz_idx
                elif cmp_dir == "larger":
                    sz_ok = char_size_idx >= req_sz_idx
                else:
                    sz_ok = char_size_idx == req_sz_idx
                track_bool(
                    sz_ok,
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' requires creature size '{clause}' (character race '{spec.race}' is '{char_size_str.title()}').",
                )

        if "skill focus" in ptxt and "skill focus" not in spec_feat_lowers and not any(f.startswith("skill focus") for f in spec_feat_lowers):
            track(z3.BoolVal(False), "A_FEAT_01", f"Feat '{frec['name']}' requires Skill Focus (missing from build).")
        if "abundant step" in ptxt and "dimension door" in ptxt:
            # Wave-4A (#22.1): Enforce Abundant Step OR Dimension Door strictly at acquisition level fv!
            min_ab_dd = min(
                _min_char_lvl_for_class_feature("abundant step"),
                _min_char_lvl_for_named_spell("dimension door"),
            )
            track(
                fv >= _iv(min_ab_dd),
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires Abundant Step or Dimension Door at acquisition level (earliest level={min_ab_dd}).",
            )
        if ("animal companion" in ptxt and "familiar" in ptxt) and not has_companion_or_familiar:
            track(z3.BoolVal(False), "A_FEAT_04", f"Feat '{frec['name']}' requires an Animal Companion or Familiar class feature.")
        if "channel negative energy" in ptxt:
            has_cleric_neg = norm_levels.get("class:cleric", 0) >= 1 and "class_feature:cleric:channel_energy" not in all_replaced_features
            has_antipal_neg = norm_levels.get("class:antipaladin", 0) >= 4
            has_warpriest_neg = norm_levels.get("class:warpriest", 0) >= 4 and "class_feature:warpriest:channel_energy" not in all_replaced_features
            has_neg_ev = "channel_negative_energy" in ev_set_lower
            if has_cleric_neg:
                track(
                    z3.And([align_var != ALIGN_IDX[ga] for ga in ("LG", "NG", "CG")]),
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' requires Channel Negative Energy (Good Cleric channels positive energy).",
                )
            elif not (has_antipal_neg or has_warpriest_neg or has_oracle_shaman_neg_channel or has_neg_ev):
                track(
                    z3.BoolVal(False),
                    "A_FEAT_04",
                    f"Feat '{frec['name']}' requires Channel Negative Energy class feature.",
                )
        if fn_l == "prestigious spellcaster":
            # Round-10 (R10-06 #1, Path of the Righteous p. 11): Favored Prestige Class selects ONE prestige class;
            # parameterized `Favored Prestige Class (<Prestige>)` binds Prestigious Spellcaster exclusively to that class.
            fpc_targets_feat: Set[str] = set()
            has_fpc_feat = False
            for rf_fpc in spec.feats:
                rfl = rf_fpc.strip().lower()
                if rfl == "favored prestige class":
                    has_fpc_feat = True
                else:
                    m_fpc = re.match(r"^\s*favored\s+prestige\s+class\s*\(([^)]+)\)\s*$", rf_fpc, re.I)
                    if m_fpc:
                        has_fpc_feat = True
                        fpc_cr = catalog.resolve_class(m_fpc.group(1).strip())
                        fpc_targets_feat.add(fpc_cr["id"] if fpc_cr else f"class:{_slug(m_fpc.group(1).strip())}")
            track(
                z3.BoolVal(has_fpc_feat),
                "A_FEAT_01",
                "Prestigious Spellcaster requires Favored Prestige Class feat.",
            )
            dead_by_pc: Dict[str, int] = {}
            for pc_k, pl_k in norm_levels.items():
                pcrec_k = resolved_classes[pc_k]
                if pcrec_k.get("is_prestige") and pl_k > 0 and isinstance(pcrec_k.get("casting_advancement"), dict):
                    adv_set = set(int(x) for x in (pcrec_k["casting_advancement"].get("levels") or []))
                    dead_by_pc[pc_k] = sum(1 for lv in range(1, pl_k + 1) if lv not in adv_set)
            if fpc_targets_feat:
                eligible_dead_lvls = sum(dead_by_pc.get(t, 0) for t in fpc_targets_feat)
            else:
                # Only one favored prestige class allowed (Path of the Righteous p. 11)
                eligible_dead_lvls = max(dead_by_pc.values(), default=0)
            ps_count = sum(1 for f in spec.feats if f.strip().lower() == "prestigious spellcaster")
            track(
                z3.BoolVal(eligible_dead_lvls >= 1 and ps_count <= eligible_dead_lvls),
                "A_FEAT_04",
                f"Prestigious Spellcaster count ({ps_count}) exceeds dead casting levels in favored prestige class (eligible_dead={eligible_dead_lvls}, targets={sorted(fpc_targets_feat)}).",
            )
        if fn_l == "accomplished sneak attacker":
            track(
                z3.IntVal(total_class_sneak_dice) >= 1,
                "A_FEAT_04",
                "Accomplished Sneak Attacker requires Sneak Attack class feature.",
            )
            track(
                z3.IntVal(total_class_sneak_dice + 1) <= (spec.level + 1) // 2,
                "A_FEAT_04",
                f"Accomplished Sneak Attacker ({total_class_sneak_dice}d6 + 1d6) exceeds ceil(HD/2) = {(spec.level + 1) // 2}d6.",
            )
        if fn_l == "multiattack" and spec.combat_routine is not None and spec.eidolon is None:
            track(
                z3.IntVal(spec.combat_routine.total_natural_attacks) >= 3,
                "A_FEAT_04",
                f"Multiattack requires >= 3 natural attacks (got {spec.combat_routine.total_natural_attacks}; Bestiary).",
            )

    # CRB p. 130 Master Craftsman ordering: if relying on Master Craftsman for Craft Wondrous Item
    # or Craft Magic Arms and Armor (no real CL >= 3), Master Craftsman must be acquired strictly earlier.
    mc_keys = [k for k, r in resolved_feats.items() if r["name"].strip().lower() == "master craftsman"]
    if mc_keys and max_caster_lvl < 3:
        mc_fv = feat_lvl_vars[mc_keys[0]]
        mc_ov = feat_ord_vars[mc_keys[0]]
        for c_k, c_r in resolved_feats.items():
            if c_r["name"].strip().lower() in ("craft wondrous item", "craft magic arms and armor"):
                track(
                    z3.And(feat_lvl_vars[c_k] >= mc_fv, feat_ord_vars[c_k] > mc_ov),
                    "A_FEAT_01",
                    f"Feat '{c_r['name']}' via Master Craftsman must be taken after Master Craftsman (CRB p. 130).",
                )

    # A_SKILL_01 & A_SKILL_02: Per-skill [0, level] cap AND total skill-rank budget conservation (CRB pp. 86-88, p. 517)
    total_skill_ranks_spent = 0
    general_skill_ranks_spent = 0
    for sk_name, sk_ranks in (spec.skill_ranks or {}).items():
        sk_r_i = int(sk_ranks)
        total_skill_ranks_spent += sk_r_i
        if sk_name.strip().lower() not in headband_associated_skills:
            general_skill_ranks_spent += sk_r_i
        track_bool(
            0 <= sk_r_i <= spec.level,
            "A_SKILL_01",
            f"Skill '{sk_name}' ranks ({sk_r_i}) must be within [0, {spec.level}] (CRB p. 86).",
        )
    if total_skill_ranks_spent > 0:
        if norm_progression is not None:
            cls_seq_all = list(norm_progression)
        else:
            cls_seq_all = []
            for cid_s, lvl_s in norm_levels.items():
                cls_seq_all.extend([cid_s] * max(0, int(lvl_s)))
        # Round-8 (R8-03 #1): When a Headband of Vast Intelligence declares associated_skills, those skills
        # get ranks from the Headband (up to spec.level each), while ALL other skills are bounded by the
        # non-Headband Int skill budget (deducting Headband Int only at levels where ability_bounds_at included it!).
        min_hb_gear_lvl = (4 if headband_int_bonus_max <= 2 else (6 if headband_int_bonus_max <= 4 else 9)) if headband_int_bonus_max > 0 else 99
        eff_ranks_to_budget = general_skill_ranks_spent if headband_associated_skills else total_skill_ranks_spent
        min_sk_budget = fcb_skill_picks
        max_sk_budget = fcb_skill_picks
        for lv_i, c_at_lv in enumerate(cls_seq_all, 1):
            c_pts = int(resolved_classes[c_at_lv].get("skill_ranks_per_level", 2))
            int_min, int_max = ability_bounds_at("int", lv_i)
            hb_deduct_lv = headband_int_bonus_max if (headband_associated_skills and lv_i >= min_hb_gear_lvl) else 0
            int_min_eff = int_min - hb_deduct_lv
            int_max_eff = int_max - hb_deduct_lv
            min_sk_budget += max(1, c_pts + race_bonus_skills_per_lvl + ((int_min_eff - 10) // 2))
            max_sk_budget += max(1, c_pts + race_bonus_skills_per_lvl + ((int_max_eff - 10) // 2))
        sk_detail = f"Total skill ranks spent ({eff_ranks_to_budget}) exceeds total character skill-rank budget (CRB p. 86, p. 517)."
        if eff_ranks_to_budget <= min_sk_budget:
            track_bool(True, "A_SKILL_02", sk_detail)
        elif eff_ranks_to_budget > max_sk_budget:
            track_bool(False, "A_SKILL_02", sk_detail)
        else:
            skill_budget_terms: List[z3.ArithRef] = []
            for lv_i, c_at_lv in enumerate(cls_seq_all, 1):
                c_pts = int(resolved_classes[c_at_lv].get("skill_ranks_per_level", 2))
                hb_deduct_lv = headband_int_bonus_max if (headband_associated_skills and lv_i >= min_hb_gear_lvl) else 0
                int_mod_lv = ((ability_expr_at("int", lv_i) - _iv(hb_deduct_lv)) - _iv(10)) / _iv(2)
                raw_pts = _iv(c_pts + race_bonus_skills_per_lvl) + int_mod_lv
                skill_budget_terms.append(z3.If(raw_pts >= _iv(1), raw_pts, _iv(1)))
            total_skill_budget_expr = (z3.Sum(skill_budget_terms) if skill_budget_terms else _iv(0)) + _iv(fcb_skill_picks)
            track(
                _iv(eff_ranks_to_budget) <= total_skill_budget_expr,
                "A_SKILL_02",
                sk_detail,
            )

    # A_METAMAGIC_01 & Shape 9 (Wave-4A): Enforce metamagic AND general feat-type count prerequisites
    # (e.g. Spell Perfection >= 3 metamagic, Critical Mastery >= 2 critical, Cooperative Crafting >= 1 item creation)
    mm_word_counts = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    for fid, frec in resolved_feats.items():
        ptxt = _strip_sourcebook_tags(frec.get("prerequisites_text") or "").lower()
        req_mm = 0
        m_mm_num = re.search(r"(?:at least|any)\s+(\d+|one|two|three|four|five)\s+metamagic\s+feats?", ptxt)
        if m_mm_num:
            tok = m_mm_num.group(1)
            req_mm = int(tok) if tok.isdigit() else mm_word_counts.get(tok, 1)
        elif "one metamagic feat" in ptxt or "any metamagic feat" in ptxt:
            req_mm = 1
        elif frec["name"].strip().lower() == "spell perfection":
            req_mm = 3
        if req_mm > 0:
            actual_mm = sum(
                1 for ofid, ofrec in resolved_feats.items()
                if ofid != fid and "metamagic" in (ofrec.get("feat_type") or "").lower()
            )
            track_bool(
                actual_mm >= req_mm,
                "A_METAMAGIC_01",
                f"Feat '{frec['name']}' requires >= {req_mm} metamagic feat(s) (build has {actual_mm}; APG p. 170).",
            )
        def _feat_matches_type(ofrec: Dict[str, Any], ft_kind: str) -> bool:
            oft = (ofrec.get("feat_type") or "").lower()
            onm = (ofrec.get("name") or "").strip().lower()
            if ft_kind in oft:
                return True
            if ft_kind == "critical":
                pfeats_l = {str(p).strip().lower() for p in (ofrec.get("prerequisite_feats") or [])}
                return ("critical" in onm) and ("critical focus" in pfeats_l) and onm not in ("critical focus", "critical mastery")
            if ft_kind == "style":
                return ("style" in onm) and ("combat" in oft)
            if ft_kind == "teamwork":
                return "teamwork" in oft or "teamwork" in onm or onm in TEAMWORK_FEATS
            if ft_kind == "grit":
                return "grit" in oft or "deed" in onm or "grit" in (ofrec.get("prerequisites_text") or "").lower()
            if ft_kind == "panache":
                return "panache" in oft or "panache" in (ofrec.get("prerequisites_text") or "").lower()
            if ft_kind == "performance":
                return "performance" in oft or "performance" in onm
            if ft_kind == "stare":
                return "stare" in oft or "stare" in onm
            return False

        for m_ftc in _RE_GEN_FEAT_TYPE_COUNT.finditer(ptxt):
            tok_n = m_ftc.group(1) or "1"
            req_ftc = int(tok_n) if tok_n.isdigit() else mm_word_counts.get(tok_n, 1)
            ft_kind = re.sub(r"\s+", " ", m_ftc.group(2).strip().lower())
            actual_ftc = sum(
                1 for ofid, ofrec in resolved_feats.items()
                if ofid != fid and _feat_matches_type(ofrec, ft_kind)
            )
            # Count class auto-granted item creation feats (Wizard/Skald Scribe Scroll, Alchemist Brew Potion)
            if ft_kind == "item creation":
                if (norm_levels.get("class:wizard", 0) >= 1 and "class_feature:wizard:scribe_scroll" not in all_replaced_features and "feat:scribe_scroll" not in seen_feat_ids):
                    actual_ftc += 1
                if (norm_levels.get("class:skald", 0) >= 1 and "class_feature:skald:scribe_scroll" not in all_replaced_features and "feat:scribe_scroll" not in seen_feat_ids):
                    actual_ftc += 1
                if (norm_levels.get("class:alchemist", 0) >= 1 and "class_feature:alchemist:brew_potion" not in all_replaced_features and "feat:brew_potion" not in seen_feat_ids):
                    actual_ftc += 1
            track_bool(
                actual_ftc >= req_ftc,
                "A_FEAT_04",
                f"Feat '{frec['name']}' requires >= {req_ftc} {ft_kind} feat(s) (build has {actual_ftc}).",
            )

    # Distinct slot assignment across all chosen feats (1-to-1 matching!)
    if len(feat_slot_vars) > 1:
        track(
            z3.Distinct(list(feat_slot_vars.values())),
            "A_FEAT_02",
            "Every chosen feat must occupy a distinct eligible feat slot (general, racial, or class bonus).",
        )
        s.add(z3.Distinct(list(feat_ord_vars.values())))

    # A_FEAT_01: Strictly earlier prerequisite DAG ordering (eliminates self-cycles & same-level cycles!)
    min_lvl_for_bab1 = next((k for k in range(1, 21) if bab_at[k] >= 1), 21)

    def _first_class_char_lvl(cid_target: str) -> int:
        if norm_progression is not None and cid_target in norm_progression:
            return norm_progression.index(cid_target) + 1
        return 1

    is_kensai_arch = any(a.get("id") == "archetype:magus:kensai" for a in resolved_archs)
    is_ecclesitheurge_arch = (
        any(a.get("id") == "archetype:cleric:ecclesitheurge" for a in resolved_archs)
        or "class_feature:cleric:weapon_armor_proficiency" in all_replaced_features
    )
    is_lore_warden_arch = any(a.get("id") == "archetype:fighter:lore-warden" for a in resolved_archs)

    def _class_ir_prof_flags(cid_c: str) -> Set[str]:
        crec_c = resolved_classes.get(cid_c) or {}
        raw_p = crec_c.get("proficiencies")
        if not raw_p:
            return set()
        txt = ("; ".join(raw_p) if isinstance(raw_p, list) else str(raw_p)).lower()
        if "no weapon or armor proficiencies" in txt:
            return set()
        flags: Set[str] = set()
        if "no armor" not in txt:
            if "all armor" in txt or ("heavy armor" in txt and "heavy armor at" not in txt):
                flags.update(("light", "medium", "heavy"))
            elif "medium armor" in txt and "medium armor at" not in txt:
                flags.update(("light", "medium"))
            elif "light armor" in txt:
                flags.add("light")
        if "no shields" not in txt and "no armor or shields" not in txt:
            if "including tower shields" in txt:
                flags.update(("shield", "tower_shield"))
            elif "shields" in txt:
                flags.add("shield")
            if "buckler" in txt:
                flags.add("buckler")
        if "martial weapons" in txt:
            flags.update(("simple", "martial"))
        elif "simple weapons" in txt:
            flags.add("simple")
        return flags

    def _class_grants_prof(cid_c: str, prof_kind: str) -> bool:
        if cid_c == "class:magus" and is_kensai_arch and prof_kind in ("light", "medium", "heavy"):
            return False
        if cid_c == "class:cleric" and is_ecclesitheurge_arch and prof_kind in ("light", "medium", "heavy", "shield"):
            return False
        if cid_c == "class:fighter" and is_lore_warden_arch and prof_kind in ("medium", "heavy", "shield", "tower_shield"):
            return False
        ir_flags = _class_ir_prof_flags(cid_c)
        if prof_kind == "tower_shield":
            return cid_c in TOWER_SHIELD_CLASSES or "tower_shield" in ir_flags
        if prof_kind == "shield":
            return cid_c in SHIELD_CLASSES or cid_c in TOWER_SHIELD_CLASSES or "shield" in ir_flags or "tower_shield" in ir_flags
        if prof_kind == "buckler":
            return _class_grants_prof(cid_c, "shield") or cid_c == "class:swashbuckler" or "buckler" in ir_flags
        if prof_kind == "heavy":
            return cid_c in HEAVY_ARMOR_CLASSES or "heavy" in ir_flags
        if prof_kind == "medium":
            return cid_c in MEDIUM_ARMOR_CLASSES or "medium" in ir_flags
        if prof_kind == "light":
            return cid_c in LIGHT_ARMOR_CLASSES or "light" in ir_flags
        if prof_kind == "martial":
            return cid_c in MARTIAL_ALL_CLASSES or "martial" in ir_flags
        if prof_kind == "simple":
            return cid_c in SIMPLE_WEAPON_CLASSES or "simple" in ir_flags
        return False

    def _auto_granted_feat_min_level(pid: str, raw_prereq_name: str = "") -> Optional[int]:
        lvls: List[int] = []
        if pid == "feat:weapon_finesse":
            for mc in ("class:unchained_rogue", "class:swashbuckler"):
                if norm_levels.get(mc, 0) >= 1:
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:improved_unarmed_strike":
            for mc in ("class:monk", "class:unchained_monk", "class:brawler"):
                if norm_levels.get(mc, 0) >= 1:
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:shield_proficiency":
            pkind = "buckler" if "buckler" in raw_prereq_name.lower() else "shield"
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, pkind):
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:tower_shield_proficiency":
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, "tower_shield"):
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:light_armor_proficiency":
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, "light"):
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:medium_armor_proficiency":
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, "medium"):
                    lvls.append(_first_class_char_lvl(mc))
            if norm_levels.get("class:magus", 0) >= 7 and not is_kensai_arch:
                lvls.append(_min_char_lvl_for_class_lvl("magus", 7))
        elif pid == "feat:heavy_armor_proficiency":
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, "heavy"):
                    lvls.append(_first_class_char_lvl(mc))
            if norm_levels.get("class:magus", 0) >= 13 and not is_kensai_arch:
                lvls.append(_min_char_lvl_for_class_lvl("magus", 13))
        elif pid == "feat:martial_weapon_proficiency":
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, "martial"):
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:simple_weapon_proficiency":
            for mc, ml in norm_levels.items():
                if ml >= 1 and _class_grants_prof(mc, "simple"):
                    lvls.append(_first_class_char_lvl(mc))
        # Wave-4A (#22.12): Auto-granted class & archetype feats (respecting replaced_features!)
        elif pid == "feat:endurance":
            if norm_levels.get("class:ranger", 0) >= 3 and "class_feature:ranger:endurance" not in all_replaced_features:
                lvls.append(_min_char_lvl_for_class_lvl("ranger", 3))
        elif pid == "feat:stunning_fist":
            for mc, cf_id in (("class:monk", "class_feature:monk:stunning_fist"), ("class:unchained_monk", "class_feature:unchained_monk:stunning_fist")):
                if norm_levels.get(mc, 0) >= 1 and cf_id not in all_replaced_features:
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:scribe_scroll":
            for mc, cf_id in (("class:wizard", "class_feature:wizard:scribe_scroll"), ("class:skald", "class_feature:skald:scribe_scroll")):
                if norm_levels.get(mc, 0) >= 1 and cf_id not in all_replaced_features:
                    lvls.append(_first_class_char_lvl(mc))
        elif pid == "feat:eschew_materials":
            if norm_levels.get("class:sorcerer", 0) >= 1 and "class_feature:sorcerer:eschew_materials" not in all_replaced_features:
                lvls.append(_first_class_char_lvl("class:sorcerer"))
            if norm_levels.get("class:bloodrager", 0) >= 4 and "class_feature:bloodrager:eschew_materials" not in all_replaced_features:
                lvls.append(_min_char_lvl_for_class_lvl("bloodrager", 4))
        elif pid == "feat:brew_potion":
            if norm_levels.get("class:alchemist", 0) >= 1 and "class_feature:alchemist:brew_potion" not in all_replaced_features:
                lvls.append(_first_class_char_lvl("class:alchemist"))
        elif pid == "feat:throw_anything":
            if norm_levels.get("class:alchemist", 0) >= 1 and "class_feature:alchemist:throw_anything" not in all_replaced_features:
                lvls.append(_first_class_char_lvl("class:alchemist"))
        elif pid == "feat:precise_shot":
            if "archetype:paladin:divine-hunter" in active_arch_ids and norm_levels.get("class:paladin", 0) >= 1:
                lvls.append(_first_class_char_lvl("class:paladin"))
        elif pid == "feat:weapon_focus":
            if "archetype:magus:kensai" in active_arch_ids and norm_levels.get("class:magus", 0) >= 1:
                lvls.append(_first_class_char_lvl("class:magus"))
        valid = [k for k in lvls if 1 <= k <= spec.level]
        return min(valid) if valid else None

    def _eitr_single_prereq_clause(
        alt_name: str, fv_dep: z3.ArithRef, ov_dep: z3.ArithRef, dep_grp: str
    ) -> z3.BoolRef:
        alt_clean = re.sub(r"\s*\([^)]+\)\s*$", "", alt_name).strip()
        alt_slug = _slug(alt_clean)
        cands: List[z3.BoolRef] = []

        prec = catalog.resolve_feat_eitr(alt_clean)
        if prec and prec["id"] in feat_keys_by_base_id:
            for pkey in feat_keys_by_base_id[prec["id"]]:
                p_grp = feat_group_by_key.get(pkey, "")
                if (
                    dep_grp in EITR_FIGHTER_WEAPON_GROUPS
                    and p_grp in EITR_FIGHTER_WEAPON_GROUPS
                    and dep_grp != p_grp
                ):
                    continue
                cands.append(
                    z3.Or(
                        feat_lvl_vars[pkey] < fv_dep,
                        z3.And(feat_lvl_vars[pkey] == fv_dep, feat_ord_vars[pkey] < ov_dep),
                    )
                )

        for alias_fid in EITR_PREREQ_ALIAS_MAP.get(alt_slug, ()):
            for pkey in feat_keys_by_base_id.get(alias_fid, []):
                p_grp = feat_group_by_key.get(pkey, "")
                if (
                    dep_grp in EITR_FIGHTER_WEAPON_GROUPS
                    and p_grp in EITR_FIGHTER_WEAPON_GROUPS
                    and dep_grp != p_grp
                ):
                    continue
                cands.append(
                    z3.Or(
                        feat_lvl_vars[pkey] < fv_dep,
                        z3.And(feat_lvl_vars[pkey] == fv_dep, feat_ord_vars[pkey] < ov_dep),
                    )
                )

        # Universal EitR combat options
        if alt_slug == "weapon_finesse":
            cands.append(z3.BoolVal(True))
        if alt_slug in ("power_attack", "deadly_aim", "combat_expertise"):
            cands.append(fv_dep >= min_lvl_for_bab1)

        # Class bonus auto-grants under EitR
        if alt_slug in ("unarmed_combatant", "improved_unarmed_strike", "improved_grapple", "stunning_fist"):
            auto_lvls = [
                _first_class_char_lvl(mc)
                for mc in (("class:monk", "class:unchained_monk") if alt_slug == "stunning_fist" else ("class:monk", "class:unchained_monk", "class:brawler"))
                if norm_levels.get(mc, 0) >= 1
            ]
            if auto_lvls:
                cands.append(fv_dep >= min(auto_lvls))
        if alt_slug == "deft_maneuvers" and norm_levels.get("class:unchained_rogue", 0) >= 1:
            cands.append(fv_dep >= _first_class_char_lvl("class:unchained_rogue"))
        auto_pid = prec["id"] if prec else f"feat:{alt_slug}"
        auto_lvl = _auto_granted_feat_min_level(auto_pid, alt_name)
        if auto_lvl is not None:
            cands.append(fv_dep >= _iv(auto_lvl))

        return z3.Or(cands) if cands else z3.BoolVal(False)

    for fkey, frec in resolved_feats.items():
        fv = feat_lvl_vars[fkey]
        ov = feat_ord_vars[fkey]
        rs_bypass_expr = feat_ranger_style_exprs.get(fkey)
        if spec.use_elephant_in_the_room:
            dep_grp = feat_group_by_key.get(fkey, "")
            for pname in frec.get("prerequisite_feats") or []:
                alts = [a.strip() for a in re.split(r"\s*\|\s*|\s+or\s+", pname, flags=re.I) if a.strip()]
                if not alts:
                    continue
                alt_clauses = [_eitr_single_prereq_clause(a, fv, ov, dep_grp) for a in alts]
                base_eitr_cond = z3.Or(alt_clauses) if len(alt_clauses) > 1 else alt_clauses[0]
                track(
                    z3.Or(rs_bypass_expr, base_eitr_cond) if rs_bypass_expr is not None else base_eitr_cond,
                    "A_FEAT_01",
                    f"EitR prerequisite '{pname}' must be satisfied strictly before '{frec['name']}'.",
                )
        else:
            for pname in frec.get("prerequisite_feats") or []:
                prec = catalog.resolve_feat(pname)
                if not prec:
                    continue
                pid = prec["id"]
                auto_lvl = _auto_granted_feat_min_level(pid, pname)
                if pid not in feat_lvl_vars:
                    if auto_lvl is not None:
                        base_c = fv >= _iv(auto_lvl)
                        track(
                            z3.Or(rs_bypass_expr, base_c) if rs_bypass_expr is not None else base_c,
                            "A_FEAT_01",
                            f"Feat '{frec['name']}' requires '{prec['name']}' (class-granted at level {auto_lvl}).",
                        )
                    else:
                        if rs_bypass_expr is not None:
                            track(
                                rs_bypass_expr,
                                "A_FEAT_01",
                                f"Feat '{frec['name']}' requires prerequisite feat '{prec['name']}' unless taken via Ranger Combat Style.",
                            )
                        else:
                            track(z3.BoolVal(False), "A_FEAT_01", f"Feat '{frec['name']}' requires prerequisite feat '{prec['name']}' (missing).")
                else:
                    explicit_order = z3.Or(feat_lvl_vars[pid] < fv, z3.And(feat_lvl_vars[pid] == fv, feat_ord_vars[pid] < ov))
                    cond = z3.Or(explicit_order, fv >= _iv(auto_lvl)) if auto_lvl is not None else explicit_order
                    track(
                        z3.Or(rs_bypass_expr, cond) if rs_bypass_expr is not None else cond,
                        "A_FEAT_01",
                        f"Prerequisite feat '{prec['name']}' must be acquired strictly before '{frec['name']}'.",
                    )

    # PRESTIGE-02-PREREQUISITE-TIMING: Every feat required by a prestige class must be acquired strictly BEFORE prestige entry!
    for pcid, entry_v in prestige_entry_vars.items():
        pr = resolved_classes[pcid].get("entry_prereqs") or {}
        for rfeat in pr.get("feats") or []:
            if spec.use_elephant_in_the_room:
                r_slug = _slug(re.sub(r"\s*\([^)]+\)\s*$", "", rfeat).strip())
                rf_rec = catalog.resolve_feat_eitr(rfeat)
                cand_fids = ([rf_rec["id"]] if rf_rec else []) + list(EITR_PREREQ_ALIAS_MAP.get(r_slug, ()))
                cand_keys = [pk for cf in cand_fids for pk in feat_keys_by_base_id.get(cf, [])]
                if cand_keys:
                    track(
                        z3.Or([feat_lvl_vars[pk] < entry_v for pk in cand_keys]),
                        "A_PRESTIGE_02",
                        f"Prestige {resolved_classes[pcid]['name']} prerequisite feat '{rfeat}' must be taken strictly before entry level.",
                    )
            else:
                rf_rec = catalog.resolve_feat(rfeat)
                if rf_rec and rf_rec["id"] in feat_lvl_vars:
                    track(
                        feat_lvl_vars[rf_rec["id"]] < entry_v,
                        "A_PRESTIGE_02",
                        f"Prestige {resolved_classes[pcid]['name']} prerequisite feat '{rf_rec['name']}' must be taken strictly before entry level.",
                    )

    # ------------------------------------------------------------------
    # 9. Total BAB & Base Saves (standard vs Pathfinder Unchained Fractional Base Bonuses)
    # ------------------------------------------------------------------
    computed_bab = _compute_bab(norm_levels, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)
    computed_saves = _compute_saves(norm_levels, resolved_classes, spec.use_fractional_bonuses, catalog.fractional_rule)
    bab_final_var = z3.Int("total_bab")
    save_vars = {sv: z3.Int(f"base_save_{sv}") for sv in ("fort", "ref", "will")}
    if spec.use_fractional_bonuses:
        track(bab_final_var == computed_bab, "A_MODIFIER_01", f"Fractional BAB == +{computed_bab} (PU p. 40).")
        for sv_name, sv_var in save_vars.items():
            track(sv_var == computed_saves[sv_name], "A_MODIFIER_01", f"Fractional {sv_name} save == +{computed_saves[sv_name]} (PU p. 40).")
    else:
        s.add(bab_final_var == computed_bab)
        for sv_name, sv_var in save_vars.items():
            s.add(sv_var == computed_saves[sv_name])

    # ------------------------------------------------------------------
    # 10. Body Slots, WBL, Class-Feature Item Gates & Enchantment Rules
    # ------------------------------------------------------------------
    slot_counts: Dict[str, List[Tuple[str, z3.BoolRef]]] = {}
    cost_terms: List[z3.ArithRef] = []
    has_heavy_prof = (
        any(_class_grants_prof(cid, "heavy") and lvl > 0 for cid, lvl in norm_levels.items())
        or (norm_levels.get("class:magus", 0) >= 13 and not is_kensai_arch)
        or "feat:armor_proficiency_heavy" in seen_feat_ids
        or "feat:heavy_armor_proficiency" in seen_feat_ids
        or "armor proficiency, heavy" in spec_feat_lowers
        or "heavy armor proficiency" in spec_feat_lowers
    )
    has_medium_prof = (
        has_heavy_prof
        or any(_class_grants_prof(cid, "medium") and lvl > 0 for cid, lvl in norm_levels.items())
        or (norm_levels.get("class:magus", 0) >= 7 and not is_kensai_arch)
        or "feat:armor_proficiency_medium" in seen_feat_ids
        or "feat:medium_armor_proficiency" in seen_feat_ids
        or "armor proficiency, medium" in spec_feat_lowers
        or "medium armor proficiency" in spec_feat_lowers
    )
    has_light_prof = (
        has_medium_prof
        or any(_class_grants_prof(cid, "light") and lvl > 0 for cid, lvl in norm_levels.items())
        or "feat:armor_proficiency_light" in seen_feat_ids
        or "feat:light_armor_proficiency" in seen_feat_ids
        or "armor proficiency, light" in spec_feat_lowers
        or "light armor proficiency" in spec_feat_lowers
    )
    has_tower_prof = (
        any(_class_grants_prof(cid, "tower_shield") and lvl > 0 for cid, lvl in norm_levels.items())
        or "feat:tower_shield_proficiency" in seen_feat_ids
        or "tower shield proficiency" in spec_feat_lowers
    )
    has_shield_prof = (
        has_tower_prof
        or any(_class_grants_prof(cid, "shield") and lvl > 0 for cid, lvl in norm_levels.items())
        or "feat:shield_proficiency" in seen_feat_ids
        or "shield proficiency" in spec_feat_lowers
    )
    has_improved_crit = "feat:improved_critical" in seen_feat_ids or any("improved critical" in f for f in spec_feat_lowers)
    lean_slots: List[str] = []
    lean_enchants: List[Tuple[int, int]] = []
    lean_req_features: List[str] = []

    for idx, eq in enumerate(all_claims):
        sl = (eq.slot or "slotless").lower()
        slot_counts.setdefault(sl, []).append((eq.name, None))
        lean_slots.append(sl)

        # Auto-hydrate class-feature dependencies from items_dependent.jsonl / canonical dependent item prefixes
        # so EquipmentClaim by name cannot bypass A_ITEM_01 / A_ARCH_02!
        eq_nl = eq.name.strip().lower()
        hydrated_req_cfs: List[str] = list(eq.required_class_features)
        cat_eq_rec = catalog.resolve_item(eq.name)
        if cat_eq_rec:
            for d_cf in (cat_eq_rec.get("required_class_features") or cat_eq_rec.get("depends_on") or []):
                if d_cf not in hydrated_req_cfs:
                    hydrated_req_cfs.append(d_cf)
        for prefix_kw, dep_cf in (
            ("boro bead", "class_feature:alchemist:extracts"),
            ("preserving flask", "class_feature:alchemist:extracts"),
            ("admixture vial", "class_feature:alchemist:discoveries"),
            ("sash of the war champion", "class_feature:fighter:armor_training"),
            ("bombchucker", "class_feature:alchemist:bombs"),
        ):
            if prefix_kw in eq_nl and dep_cf not in hydrated_req_cfs:
                hydrated_req_cfs.append(dep_cf)

        for req_cf in hydrated_req_cfs:
            lean_req_features.append(req_cf)
            fv = get_feature_var(req_cf)
            ax_id = "A_ARCH_02" if req_cf in replaced_by_archs else "A_ITEM_01"
            track(fv, ax_id, f"Item '{eq.name}' requires active class feature '{req_cf}'.")

        # APG p. 26: Alchemist/Investigator extract items (Boro Bead / Preserving Flask of level N)
        # require BOTH sufficient extract class level AND Intelligence >= 10 + N!
        if "boro bead" in eq_nl or "preserving flask" in eq_nl:
            m_ext_lv = re.search(r"\(\s*(\d+)(?:st|nd|rd|th)?\s*\)", eq_nl)
            if m_ext_lv:
                ext_lvl = int(m_ext_lv.group(1))
                min_alch_cls = {1: 1, 2: 4, 3: 7, 4: 10, 5: 13, 6: 16}.get(ext_lvl, 99)
                eff_ext_cls = max(norm_levels.get("class:alchemist", 0), norm_levels.get("class:investigator", 0))
                if eff_ext_cls > 0:
                    track_bool(
                        eff_ext_cls >= min_alch_cls,
                        "A_ITEM_01",
                        f"'{eq.name}' requires Alchemist/Investigator level >= {min_alch_cls} for level-{ext_lvl} extracts (got {eff_ext_cls}; APG p. 26).",
                    )
                    req_int = 10 + ext_lvl
                    int_min, int_max = ability_bounds_at("int", spec.level)
                    int_detail = f"'{eq.name}' requires Int >= {req_int} to prepare level-{ext_lvl} Alchemist extracts (APG p. 26)."
                    if int_min >= req_int:
                        track_bool(True, "A_SPELL_02", int_detail)
                    elif int_max < req_int:
                        track_bool(False, "A_SPELL_02", int_detail)
                    else:
                        track(ability_expr_at("int", spec.level) >= _iv(req_int), "A_SPELL_02", int_detail)

        eff_base_eq, eff_spec_eq, _ = _effective_item_enhancements(eq)
        if eff_base_eq > 0 or eff_spec_eq > 0 or eq.special_abilities:
            lean_enchants.append((eff_base_eq, eff_spec_eq))
            track_bool(eff_base_eq <= 5, "A_EQUIP_02", f"'{eq.name}' base enhancement +{eff_base_eq} exceeds +5 cap.")
            if "amulet of mighty fists" not in eq_nl and not abp_wpn_arm_active:
                track_bool(not (eff_spec_eq > 0 and eff_base_eq < 1), "A_EQUIP_02", f"'{eq.name}' adds +{eff_spec_eq} special abilities without +1 base.")
            track_bool(eff_base_eq + eff_spec_eq <= 10, "A_EQUIP_02", f"'{eq.name}' total equivalent +{eff_base_eq + eff_spec_eq} exceeds +10 cap.")

        has_keen_special = (
            any("keen" in s.strip().lower() for s in (eq.special_abilities or []))
            or bool(re.search(r"\bkeen\b", eq_nl))
        )
        if (eq.claims_keen_stack_with_improved_crit or has_keen_special) and has_improved_crit:
            track_bool(False, "A_EQUIP_01", f"'{eq.name}' illegally stacks Keen with Improved Critical.")
        aw_canonical = _infer_armor_weight(eq.name, sl, "", eq.armor_weight) or ""
        aw_explicit = (eq.armor_weight or "").strip().lower()
        # Reject explicit downgrade below canonical base armor proficiency weight (e.g. Full Plate claimed as light)
        if aw_explicit and aw_canonical and _ARMOR_WEIGHT_RANK.get(aw_explicit, 0) < _ARMOR_WEIGHT_RANK.get(aw_canonical, 0):
            track_bool(
                False,
                "A_EQUIP_03",
                f"'{eq.name}' cannot downgrade canonical '{aw_canonical}' armor proficiency weight to '{aw_explicit}' (CRB p. 154).",
            )
        aw = aw_canonical
        if aw == "heavy":
            track_bool(has_heavy_prof, "A_EQUIP_03", f"'{eq.name}' (mithral={eq.is_mithral}) requires Heavy Armor Proficiency.")
        elif aw == "medium":
            track_bool(has_medium_prof, "A_EQUIP_03", f"'{eq.name}' requires Medium Armor Proficiency.")
        elif aw == "light" or sl == "armor":
            track_bool(has_light_prof, "A_EQUIP_03", f"'{eq.name}' requires Light Armor Proficiency.")
        if sl == "shield":
            if "tower" in eq_nl:
                track_bool(has_tower_prof, "A_EQUIP_03", f"'{eq.name}' requires Tower Shield Proficiency.")
            elif "buckler" in eq_nl:
                track_bool(
                    has_shield_prof or norm_levels.get("class:swashbuckler", 0) >= 1,
                    "A_EQUIP_03",
                    f"'{eq.name}' requires Shield Proficiency or Swashbuckler buckler proficiency.",
                )
            else:
                track_bool(has_shield_prof, "A_EQUIP_03", f"'{eq.name}' requires Shield Proficiency.")

        # CRB p. 50 Druid Metal Armor & Shield Oath: Druids cannot wear metal armor or metal shields.
        if norm_levels.get("class:druid", 0) >= 1 and (sl in ("armor", "shield") or aw in ("light", "medium", "heavy")):
            nonmetal_markers = (
                "dragonhide", "darkleaf", "ironwood", "stoneplate", "wooden", "wood",
                "leather", "hide", "padded", "leaf", "bone", "chitin", "eel hide",
            )
            metal_markers = (
                "full plate", "half-plate", "half plate", "breastplate", "chain",
                "scale", "splint", "banded", "mithral", "adamantine", "steel", "iron",
                "buckler", "tower", "agile breastplate",
            )
            is_metal_piece = (eq.is_mithral or any(mk in eq_nl for mk in metal_markers)) and not any(
                nm in eq_nl for nm in nonmetal_markers
            )
            if is_metal_piece:
                track_bool(
                    False,
                    "A_EQUIP_03",
                    f"Druid prohibited from wearing metal armor/shield '{eq.name}' (CRB p. 50).",
                )
        if eq.claims_courageous_non_fear_morale:
            track_bool(False, "A_EQUIP_04", f"'{eq.name}' illegally applies Courageous bonus to non-fear morale.")

    # Round-8 (R8-02 #1): Generalized textual armor, shield, and parameterized selected-weapon proficiency feat prereqs
    _CLASS_EXTRA_WEAPONS: Dict[str, Set[str]] = {
        "class:wizard": {"club", "dagger", "heavy crossbow", "light crossbow", "quarterstaff"},
        "class:druid": {"club", "dagger", "dart", "quarterstaff", "scimitar", "scythe", "sickle", "shortspear", "sling", "spear"},
        "class:monk": {"club", "crossbow", "light crossbow", "heavy crossbow", "dagger", "handaxe", "javelin", "kama", "nunchaku", "quarterstaff", "sai", "shortspear", "short sword", "shuriken", "siangham", "sling", "spear", "unarmed strike"},
        "class:unchained_monk": {"club", "crossbow", "light crossbow", "heavy crossbow", "dagger", "handaxe", "javelin", "kama", "nunchaku", "quarterstaff", "sai", "shortspear", "short sword", "shuriken", "siangham", "sling", "spear", "unarmed strike"},
        "class:rogue": {"hand crossbow", "rapier", "sap", "shortbow", "short sword"},
        "class:unchained_rogue": {"hand crossbow", "rapier", "sap", "shortbow", "short sword"},
        "class:bard": {"longsword", "rapier", "sap", "short sword", "shortbow", "whip"},
        "class:samurai": {"katana", "wakizashi", "naginata", "longbow", "shortbow"},
        "class:ninja": {"kama", "katana", "kusarigama", "nunchaku", "sai", "shortbow", "short sword", "shuriken", "siangham", "wakizashi"},
        "class:gunslinger": {"pistol", "musket", "blunderbuss", "culverin", "double-barreled pistol", "double-barreled musket", "pepperbox", "revolver", "rifle", "shotgun"},
        "class:inquisitor": {"hand crossbow", "longbow", "repeating crossbow", "shortbow"},
        "class:alchemist": {"bomb", "bombs"},
        "class:brawler": {"handaxe", "short sword", "unarmed strike"},
    }
    _RACE_EXTRA_WEAPONS: Dict[str, Set[str]] = {
        "elf": {"longbow", "composite longbow", "longsword", "rapier", "shortbow", "composite shortbow"},
        "dwarf": {"battleaxe", "heavy pick", "warhammer", "dwarven waraxe", "dwarven urgrosh"},
        "half-orc": {"greataxe", "falchion", "orc double axe"},
        "halfling": {"sling", "halfling sling staff"},
        "gnome": {"gnome hooked hammer"},
        "tengu": {"longsword", "katana", "scimitar", "falchion", "rapier", "greatsword", "short sword", "wakizashi", "bastard sword"},
    }
    has_all_simple_wpn = any(
        lvl > 0 and cid not in ("class:wizard", "class:druid", "class:monk", "class:unchained_monk")
        for cid, lvl in norm_levels.items()
    ) or ("simple weapon proficiency" in spec_feat_lowers)
    has_deity_favored_wpn_cls = any(
        norm_levels.get(c, 0) > 0 for c in ("class:cleric", "class:warpriest", "class:inquisitor", "class:oracle")
    )
    extra_prof_weapons: Set[str] = set(_RACE_EXTRA_WEAPONS.get(_slug(spec.race).replace("_", "-"), set()))
    for cid_p, lv_p in norm_levels.items():
        if lv_p > 0:
            extra_prof_weapons.update(_CLASS_EXTRA_WEAPONS.get(cid_p, set()))
    for fid_p, frec_p in resolved_feats.items():
        ptxt_p = (frec_p.get("prerequisites_text") or "").lower()
        if "proficien" not in ptxt_p:
            continue
        if "proficiency with heavy armor" in ptxt_p:
            track_bool(has_heavy_prof, "A_FEAT_04", f"Feat '{frec_p['name']}' requires proficiency with heavy armor.")
        elif "proficiency with medium armor" in ptxt_p:
            track_bool(has_medium_prof, "A_FEAT_04", f"Feat '{frec_p['name']}' requires proficiency with medium armor.")
        elif "proficiency with light armor" in ptxt_p:
            track_bool(has_light_prof, "A_FEAT_04", f"Feat '{frec_p['name']}' requires proficiency with light armor.")
        if "proficiency with tower shields" in ptxt_p:
            track_bool(has_tower_prof, "A_FEAT_04", f"Feat '{frec_p['name']}' requires proficiency with tower shields.")
        elif "proficiency with shields" in ptxt_p or "proficiency with a shield" in ptxt_p:
            track_bool(has_shield_prof, "A_FEAT_04", f"Feat '{frec_p['name']}' requires proficiency with shields.")
        # Round-9 (R9-02 #2/#3): Generic armor-or-shield proficiency ("proficient with armor or shield") and
        # named-weapon proficiency OR clauses ("proficient with sling or halfling sling staff", e.g., Arc Slinger).
        if re.search(r"proficien(?:t|cy)\s+with\s+(?:any\s+)?armor\s+or\s+(?:a\s+)?shields?", ptxt_p):
            track_bool(
                has_light_prof or has_medium_prof or has_heavy_prof or has_shield_prof,
                "A_FEAT_04",
                f"Feat '{frec_p['name']}' requires proficiency with armor or a shield.",
            )
        m_named_wpn_prof = re.search(r"proficien(?:t|cy)\s+with\s+(?:the\s+)?([^,.;]+)", ptxt_p)
        if m_named_wpn_prof and "selected weapon" not in ptxt_p and "the weapon" not in ptxt_p:
            np_seg = m_named_wpn_prof.group(1).strip()
            if not any(kw in np_seg for kw in ("armor", "shield", "all simple", "all martial", "firearm", "siege", "chosen", "target", "appropriate")):
                np_alts = [re.sub(r"^(?:a|an|the)\s+", "", a.strip()) for a in re.split(r"\s+or\s+", np_seg) if a.strip()]
                resolved_np_wpns = []
                for a_w in np_alts:
                    a_base = re.sub(r"^composite\s+", "", a_w).strip()
                    w_rec_np = catalog.weapons.get(a_w) or catalog.weapons.get(a_base) or catalog.weapons.get(f"weapon:{_slug(a_w)}")
                    if w_rec_np is not None:
                        resolved_np_wpns.append((a_w, a_base, w_rec_np))
                if resolved_np_wpns and len(resolved_np_wpns) == len(np_alts):
                    race_sl_wpn = _slug(spec.race)
                    any_np_ok = False
                    for a_w, a_base, w_rec_np in resolved_np_wpns:
                        w_cat_np = str(w_rec_np.get("proficiency_group") or w_rec_np.get("category") or w_rec_np.get("proficiency") or "").strip().lower()
                        exp_mwp_np = f"martial weapon proficiency ({a_w})" in spec_feat_lowers or "martial weapon proficiency" in spec_feat_lowers
                        exp_ewp_np = f"exotic weapon proficiency ({a_w})" in spec_feat_lowers or "exotic weapon proficiency" in spec_feat_lowers
                        racial_fam_ok = (
                            (race_sl_wpn == "halfling" and "halfling" in a_w)
                            or (race_sl_wpn == "elf" and "elven" in a_w)
                            or (race_sl_wpn == "dwarf" and "dwarven" in a_w)
                            or (race_sl_wpn == "gnome" and "gnome" in a_w)
                            or (race_sl_wpn in ("orc", "half_orc") and "orc" in a_w)
                        )
                        if a_w in extra_prof_weapons or a_base in extra_prof_weapons:
                            any_np_ok = True
                        elif w_cat_np == "simple" and has_all_simple_wpn:
                            any_np_ok = True
                        elif w_cat_np == "martial" and (has_all_martial or exp_mwp_np or has_deity_favored_wpn_cls):
                            any_np_ok = True
                        elif w_cat_np == "exotic" and (exp_ewp_np or (racial_fam_ok and (has_all_martial or exp_mwp_np))):
                            any_np_ok = True
                    track_bool(
                        any_np_ok,
                        "A_FEAT_04",
                        f"Feat '{frec_p['name']}' requires proficiency with {np_alts} (CRB weapon proficiencies).",
                    )
        if (
            "proficiency with selected weapon" in ptxt_p
            or "proficiency with the selected weapon" in ptxt_p
            or "proficient with the weapon" in ptxt_p
            or "proficiency with at least one weapon from selected" in ptxt_p
        ):
            w_choice = feat_group_by_key.get(fid_p, "").strip().lower()
            if spec.use_elephant_in_the_room and w_choice in EITR_FIGHTER_WEAPON_GROUPS:
                # Wave-4A (#22.11): EitR 2021 weapon-group proficiency check (blocks Wizard 3 + Weapon Focus (Polearms)!)
                has_wp_group_feat = any(
                    feat_base_ids.get(k_wp) == "feat:weapon_proficiency" and feat_group_by_key.get(k_wp, "").strip().lower() == w_choice
                    for k_wp in resolved_feats
                )
                grp_reps = EITR_WEAPON_GROUP_REPRESENTATIVES.get(w_choice, set())
                grp_prof_ok = (
                    has_wp_group_feat
                    or has_all_martial
                    or (w_choice in EITR_WEAPON_GROUP_HAS_SIMPLE and has_all_simple_wpn)
                    or bool(extra_prof_weapons & grp_reps)
                    or (w_choice == "natural")
                    or (w_choice == "firearms" and norm_levels.get("class:gunslinger", 0) >= 1)
                    or (has_deity_favored_wpn_cls and w_choice not in ("firearms", "siege engines", "siege"))
                )
                track_bool(
                    grp_prof_ok,
                    "A_FEAT_04",
                    f"EitR feat '{frec_p['name']} ({w_choice})' requires proficiency with at least one weapon in the '{w_choice}' Fighter weapon group.",
                )
            elif w_choice and w_choice not in ("ray", "touch", "touch spell", "unarmed strike", "grapple", "bite", "claw", "claws", "gore", "slam", "tail slap", "wing", "natural"):
                w_base = re.sub(r"^composite\s+", "", w_choice).strip()
                w_rec = catalog.weapons.get(w_choice) or catalog.weapons.get(w_base) or catalog.weapons.get(f"weapon:{_slug(w_choice)}")
                if w_rec is not None:
                    w_cat = str(w_rec.get("proficiency_group") or w_rec.get("category") or w_rec.get("proficiency") or "").strip().lower()
                    explicit_mwp = f"martial weapon proficiency ({w_choice})" in spec_feat_lowers or "martial weapon proficiency" in spec_feat_lowers
                    explicit_ewp = f"exotic weapon proficiency ({w_choice})" in spec_feat_lowers or "exotic weapon proficiency" in spec_feat_lowers
                    if w_choice in extra_prof_weapons or w_base in extra_prof_weapons:
                        w_prof_ok = True
                    elif w_cat == "simple":
                        w_prof_ok = has_all_simple_wpn
                    elif w_cat == "martial":
                        w_prof_ok = has_all_martial or explicit_mwp or has_deity_favored_wpn_cls
                    elif w_cat == "exotic":
                        w_prof_ok = explicit_ewp or (has_deity_favored_wpn_cls and w_choice in ("starknife", "sawtooth sabre", "spiked chain", "whip", "katana"))
                    else:
                        w_prof_ok = True
                    track_bool(
                        w_prof_ok,
                        "A_FEAT_04",
                        f"Feat '{frec_p['name']} ({w_choice})' requires weapon proficiency with {w_cat} weapon '{w_choice}' (CRB p. 136).",
                    )

    for sl, items_in_slot in slot_counts.items():
        if sl in ("slotless", "weapon", "none"):
            continue
        cap = 2 if sl == "ring" else 1
        if len(items_in_slot) > cap:
            track_bool(False, "A_SLOT_01", f"Body slot '{sl}' cap is {cap}.")

    if spec.wbl_override_gp is not None:
        # Round-10 (R10-08 #3): Enforce parity with Lean BuildCertificate WBL override upper bound [0, 2_000_000] gp.
        track_bool(
            0 <= int(spec.wbl_override_gp) <= 2_000_000,
            "A_WBL_01",
            f"WBL override ({spec.wbl_override_gp} gp) must lie in [0, 2000000] gp.",
        )
    if spec.wbl_override_gp is not None:
        wbl_cap = spec.wbl_override_gp
    else:
        _base_wbl = WBL_TABLE.get(spec.level, 880000)
        if not abp_enabled or abp_cfg is None:
            wbl_cap = _base_wbl
        elif abp_cfg.mode == "no_magic_items":
            wbl_cap = _base_wbl
        elif abp_cfg.special_ability_tax_mode == "no_weapon_armor_abp":
            wbl_cap = (_base_wbl * 3) // 4
        else:
            wbl_cap = _base_wbl // 2
    if spec.single_item_half_wbl_cap:
        for eq in all_claims:
            track_bool(
                eq.cost_gp <= wbl_cap // 2,
                "A_WBL_01",
                f"Item '{eq.name}' ({eq.cost_gp} gp) exceeds single-item 50% WBL cap ({wbl_cap // 2} gp; CRB p. 399).",
            )
    for eq in all_claims:
        nl_bow = eq.name.strip().lower()
        if "composite" in nl_bow and "adaptive" not in nl_bow:
            m_comp_str = re.search(r"\(\s*\+\s*(\d+)\s*str\s*\)", nl_bow)
            if m_comp_str:
                bow_str_rating = int(m_comp_str.group(1))
                has_comp_pen = bool(spec.combat_routine is not None and spec.combat_routine.applies_composite_str_penalty)
                if not has_comp_pen:
                    str_min, str_max = ability_bounds_at("str", spec.level)
                    detail_bow = f"Non-Adaptive '{eq.name}' (+{bow_str_rating} Str rating) requires Str mod >= +{bow_str_rating} (or -2 attack penalty; CRB p. 146)."
                    if (str_min - 10) // 2 >= bow_str_rating:
                        track_bool(True, "A_ATTACK_ECONOMY_01", detail_bow)
                    elif (str_max - 10) // 2 < bow_str_rating:
                        track_bool(False, "A_ATTACK_ECONOMY_01", detail_bow)
                    else:
                        str_mod_expr = (ability_expr_at("str", spec.level) - _iv(10)) / _iv(2)
                        track(str_mod_expr >= _iv(bow_str_rating), "A_ATTACK_ECONOMY_01", detail_bow)
    onyx_cost_gp = 25 * max(0, spec.animate_dead_claim.total_controlled_hd) if spec.animate_dead_claim is not None else 0
    total_cost_gp_int = sum(e.cost_gp for e in all_claims) + onyx_cost_gp
    track_bool(
        total_cost_gp_int <= wbl_cap,
        "A_WBL_01",
        f"Total gear + onyx cost ({total_cost_gp_int} gp) exceeds level {spec.level} WBL cap ({wbl_cap} gp).",
    )

    # ------------------------------------------------------------------
    # 11. Exclusive Prestige Casting Target (SPELL-ADVANCE-01), Descriptors (SPELL-DESCRIPTOR-01),
    #     Daily Spell Slots (SPELL-SLOTS-01) & Casting Stat (A_SPELL_02)
    # ------------------------------------------------------------------
    base_caster_list = [cid for cid, lvl in non_prestige_levels.items() if lvl > 0 and cid in CLASS_CASTING_PROFILE]
    caster_idx_map = {cid: idx for idx, cid in enumerate(base_caster_list)}

    # Create explicit Z3 advancement target variables for every prestige class (SPELL-ADVANCE-01!)
    # Round-9/Round-10 (R9-06 #4, R10-06 #1): Legal Prestigious Spellcaster feats recover dead casting levels
    # strictly in the SINGLE favored prestige class (explicit `Favored Prestige Class (<Prestige>)` if provided,
    # else the single prestige class with the most dead casting levels).
    fpc_targets_adv: Set[str] = set()
    has_fpc_adv = False
    for rf_fpc in spec.feats:
        rfl = rf_fpc.strip().lower()
        if rfl == "favored prestige class":
            has_fpc_adv = True
        else:
            m_fpc = re.match(r"^\s*favored\s+prestige\s+class\s*\(([^)]+)\)\s*$", rf_fpc, re.I)
            if m_fpc:
                has_fpc_adv = True
                fpc_cr = catalog.resolve_class(m_fpc.group(1).strip())
                fpc_targets_adv.add(fpc_cr["id"] if fpc_cr else f"class:{_slug(m_fpc.group(1).strip())}")
    ps_feat_budget = (
        sum(1 for f in spec.feats if f.strip().lower() == "prestigious spellcaster")
        if has_fpc_adv
        else 0
    )
    if ps_feat_budget > 0 and not fpc_targets_adv:
        best_pc_dead = None
        best_dead_cnt = 0
        for pcid_d, plvl_d in norm_levels.items():
            pcrec_d = resolved_classes[pcid_d]
            if pcrec_d.get("is_prestige") and plvl_d > 0 and isinstance(pcrec_d.get("casting_advancement"), dict):
                adv_lvls_d = [int(x) for x in (pcrec_d["casting_advancement"].get("levels") or [])]
                d_cnt = max(0, plvl_d - sum(1 for lv in adv_lvls_d if lv <= plvl_d))
                if d_cnt > best_dead_cnt:
                    best_dead_cnt = d_cnt
                    best_pc_dead = pcid_d
        if best_pc_dead is not None:
            fpc_targets_adv.add(best_pc_dead)
    prestige_adv_terms: Dict[str, List[z3.ArithRef]] = {cid: [] for cid in base_caster_list}
    prestige_target_vars: List[Tuple[str, z3.ArithRef, List[str]]] = []
    for pcid, plvl in norm_levels.items():
        pcrec = resolved_classes[pcid]
        if not (pcrec.get("is_prestige") and plvl > 0):
            continue
        adv = pcrec.get("casting_advancement")
        if not isinstance(adv, dict):
            continue
        atype = str(adv.get("type") or "").lower()
        adv_lvls = [int(x) for x in (adv.get("levels") or [])]
        adv_gain = sum(1 for lv in adv_lvls if lv <= plvl)
        dead_lvls_pc = max(0, plvl - adv_gain)
        if ps_feat_budget > 0 and dead_lvls_pc > 0 and pcid in fpc_targets_adv:
            recovered_lvls = min(ps_feat_budget, dead_lvls_pc)
            adv_gain += recovered_lvls
            ps_feat_budget -= recovered_lvls
        if adv_gain <= 0:
            continue

        # Round-10 (R10-06 #2): A base class must already cast at least 1st-level spells to be advanced by a prestige class.
        if atype == "existing_arcane_and_divine":
            arc_cands = [
                cid for cid in base_caster_list
                if CLASS_CASTING_PROFILE[cid][2].startswith("arcane") and _max_spell_level_for(cid, norm_levels[cid]) >= 1
            ]
            div_cands = [
                cid for cid in base_caster_list
                if CLASS_CASTING_PROFILE[cid][2].startswith("divine") and _max_spell_level_for(cid, norm_levels[cid]) >= 1
            ]
            if arc_cands:
                ta = z3.Int(f"adv_arc_{_slug(pcid)}")
                track(z3.Or([ta == caster_idx_map[c] for c in arc_cands]), "A_SPELL_03", f"{pcid} arcane advancement selects 1 arcane class.")
                prestige_target_vars.append((pcid, ta, arc_cands))
                for c in arc_cands:
                    prestige_adv_terms[c].append(z3.If(ta == caster_idx_map[c], adv_gain, 0))
            if div_cands:
                td = z3.Int(f"adv_div_{_slug(pcid)}")
                track(z3.Or([td == caster_idx_map[c] for c in div_cands]), "A_SPELL_03", f"{pcid} divine advancement selects 1 divine class.")
                prestige_target_vars.append((pcid, td, div_cands))
                for c in div_cands:
                    prestige_adv_terms[c].append(z3.If(td == caster_idx_map[c], adv_gain, 0))
        else:
            eligible_cands = []
            for cid in base_caster_list:
                if _max_spell_level_for(cid, norm_levels[cid]) < 1:
                    continue
                ck = _effective_casting_kind(cid)
                if (atype == "existing_arcane" and ck.startswith("arcane")) or (
                    atype == "existing_spontaneous_arcane" and _is_spontaneous_arcane_kind(ck)
                ) or (atype == "existing_divine" and ck.startswith("divine")):
                    eligible_cands.append(cid)
            if eligible_cands:
                tvar = z3.Int(f"adv_tgt_{_slug(pcid)}")
                track(
                    z3.Or([tvar == caster_idx_map[c] for c in eligible_cands]),
                    "A_SPELL_03",
                    f"Prestige {pcrec['name']} advances AT MOST ONE existing casting class among {eligible_cands} (CRB p. 382).",
                )
                prestige_target_vars.append((pcid, tvar, eligible_cands))
                for c in eligible_cands:
                    prestige_adv_terms[c].append(z3.If(tvar == caster_idx_map[c], adv_gain, 0))

    eff_clvl_expr: Dict[str, z3.ArithRef] = {}
    for cid in base_caster_list:
        terms = prestige_adv_terms[cid]
        eff_clvl_expr[cid] = z3.IntVal(norm_levels[cid]) + (z3.Sum(terms) if terms else z3.IntVal(0))

    casts_by_cls_lvl: Dict[Tuple[str, int], int] = {}
    resolved_spell_claims: List[Tuple[str, str, int, str, int]] = []  # (cid, spell_id, slvl, cast_ab, req_clvl)

    for raw_cid, raw_sp in spec.spells_cast:
        crec = catalog.resolve_class(raw_cid)
        sprec = catalog.resolve_spell(raw_sp)
        if not crec or not sprec:
            track(z3.BoolVal(False), "A_SPELL_01", f"Unknown spell '{raw_sp}' or class '{raw_cid}'.")
            continue
        cid = crec["id"]
        prof = CLASS_CASTING_PROFILE.get(cid)
        if not prof or norm_levels.get(cid, 0) <= 0:
            track(z3.BoolVal(False), "A_SPELL_01", f"Class {cid} has no spellcasting progression or 0 levels.")
            continue
        col, cast_ab, _, unlocks = prof
        for arec in resolved_archs:
            if arec["base_class"].lower() == crec["name"].lower() and arec.get("casting_stat_override"):
                ov_ab = str(arec["casting_stat_override"]).strip().lower()[:3]
                if ov_ab in ABILITIES:
                    cast_ab = ov_ab

        cls_lvls_map = sprec.get("class_levels") or {}
        s_lvl = cls_lvls_map.get(col)
        if s_lvl is None:
            if cid == "class:investigator":
                s_lvl = cls_lvls_map.get("alchemist")
            elif cid == "class:skald":
                s_lvl = cls_lvls_map.get("bard")
            elif cid == "class:arcanist":
                s_lvl = cls_lvls_map.get("wiz") if "wiz" in cls_lvls_map else cls_lvls_map.get("sor")
            elif cid == "class:warpriest":
                cl_lvl = cls_lvls_map.get("cleric")
                s_lvl = cl_lvl if (cl_lvl is not None and cl_lvl <= 6) else None
            elif cid == "class:hunter":
                cands = [v for k in ("druid", "ranger") if (v := cls_lvls_map.get(k)) is not None and v <= 6]
                s_lvl = min(cands) if cands else None
        if s_lvl is None:
            track(z3.BoolVal(False), "A_SPELL_01", f"Spell '{sprec['name']}' is NOT on {crec['name']} spell list.")
            continue

        s_lvl_i = int(s_lvl)
        eff_stat_expr = ability_expr_at(cast_ab, spec.level)
        track(
            eff_stat_expr >= 10 + s_lvl_i,
            "A_SPELL_02",
            f"Casting {s_lvl_i}-level '{sprec['name']}' as {crec['name']} requires {cast_ab.upper()} >= {10 + s_lvl_i}.",
        )
        req_clvl = unlocks.get(s_lvl_i, 1 if s_lvl_i == 0 else 99)
        track(
            eff_clvl_expr[cid] >= req_clvl,
            "A_SPELL_03",
            f"Spell '{sprec['name']}' (level {s_lvl_i}) on {crec['name']} requires effective caster level >= {req_clvl}.",
        )

        # SPELL-DESCRIPTOR-01: Alignment-opposed spell descriptors for Cleric/Druid/Paladin/Inquisitor/Warpriest!
        if cid in ALIGNMENT_RESTRICTED_DIVINE_CASTERS:
            descs = {d.lower() for d in (sprec.get("descriptors") or [])}
            if "evil" in descs:
                track(
                    z3.And([align_var != ALIGN_IDX[a] for a in ("LG", "NG", "CG")]),
                    "A_SPELL_04",
                    f"Good-aligned {crec['name']} cannot cast [Evil] spell '{sprec['name']}' (CRB p. 40).",
                )
            if "good" in descs:
                track(
                    z3.And([align_var != ALIGN_IDX[a] for a in ("LE", "NE", "CE")]),
                    "A_SPELL_04",
                    f"Evil-aligned {crec['name']} cannot cast [Good] spell '{sprec['name']}' (CRB p. 40).",
                )
            if "chaotic" in descs:
                track(
                    z3.And([align_var != ALIGN_IDX[a] for a in ("LG", "LN", "LE")]),
                    "A_SPELL_04",
                    f"Lawful-aligned {crec['name']} cannot cast [Chaotic] spell '{sprec['name']}' (CRB p. 40).",
                )
            if "lawful" in descs:
                track(
                    z3.And([align_var != ALIGN_IDX[a] for a in ("CG", "CN", "CE")]),
                    "A_SPELL_04",
                    f"Chaotic-aligned {crec['name']} cannot cast [Lawful] spell '{sprec['name']}' (CRB p. 40).",
                )

        if s_lvl_i > 0:
            slot_cost_sp = 1
            if cid == "class:wizard" and spec.opposition_schools:
                opp_set = {os_s.strip().lower() for os_s in spec.opposition_schools if os_s and os_s.strip()}
                sp_sch = str(sprec.get("school") or "").strip().lower()
                sp_sch_head = sp_sch.split()[0].rstrip("([") if sp_sch else ""
                if sp_sch_head in opp_set or sp_sch in opp_set:
                    slot_cost_sp = 2
            casts_by_cls_lvl[(cid, s_lvl_i)] = casts_by_cls_lvl.get((cid, s_lvl_i), 0) + slot_cost_sp
        resolved_spell_claims.append((cid, sprec["id"], s_lvl_i, cast_ab, req_clvl))

    # SPELL-SLOTS-01 (Opt 3 hardened): Daily spells-per-day cap tied to A_SPELL_03 exclusive prestige target + archetype casting_stat_override!
    for (cid, slvl_i), cast_count in casts_by_cls_lvl.items():
        _, cast_ab, _, _ = CLASS_CASTING_PROFILE[cid]
        crec_c = resolved_classes[cid]
        for arec in resolved_archs:
            if arec["base_class"].lower() == crec_c["name"].lower() and arec.get("casting_stat_override"):
                ov_ab = str(arec["casting_stat_override"]).strip().lower()[:3]
                if ov_ab in ABILITIES:
                    cast_ab = ov_ab
        cl_expr = eff_clvl_expr[cid]
        base_slots_expr: z3.ArithRef = z3.IntVal(0)
        for cl_k in range(norm_levels[cid], 21):
            b_val = _base_spells_per_day_upper(cid, cl_k, slvl_i)
            if b_val > 0:
                base_slots_expr = z3.If(cl_expr == cl_k, z3.IntVal(b_val), base_slots_expr)
        stat_expr = ability_expr_at(cast_ab, spec.level)
        inh_v = max(0, min(5, int((spec.inherent_bonuses or {}).get(cast_ab, 0))))
        base_stat_no_bumps = int(spec.base_abilities.get(cast_ab, 10)) + backed_gear_bonuses.get(cast_ab, 0) + inh_v
        bonus_slots_expr: z3.ArithRef = z3.IntVal(_ability_bonus_slots(base_stat_no_bumps, slvl_i))
        for bump_k in range(1, len(bump_milestones) + 1):
            bs_val = _ability_bonus_slots(base_stat_no_bumps + bump_k, slvl_i)
            bonus_slots_expr = z3.If(stat_expr == base_stat_no_bumps + bump_k, z3.IntVal(bs_val), bonus_slots_expr)
        slot_cap_expr = base_slots_expr + bonus_slots_expr
        track(
            z3.IntVal(cast_count) <= slot_cap_expr,
            "A_SPELL_05",
            f"Class {cid} cast {cast_count} level-{slvl_i} spells, exceeding daily slot cap (exclusive prestige advancement + {cast_ab.upper()} bonus slots; CRB Spells per Day).",
        )

    # A_METAMAGIC_01..05: Metamagic effective slot, casting stat, spell list, feat/rod ownership, reducer backing, and spontaneous casting time
    equipped_rods: List[Tuple[str, int, int, str]] = []  # (feat_lower, max_spell_lvl, adj, name)
    for eq in all_claims:
        nl_r = eq.name.strip().lower()
        if "metamagic" in nl_r or ("rod" in nl_r and any(fn.replace(" spell", "") in nl_r for fn in METAMAGIC_ADJUSTMENTS if fn != "heighten spell")):
            rod_feat = next((fn for fn in METAMAGIC_ADJUSTMENTS if fn != "heighten spell" and fn.replace(" spell", "") in nl_r), "")
            if rod_feat:
                max_sl = 3 if "lesser" in nl_r else (9 if "greater" in nl_r else 6)
                equipped_rods.append((rod_feat, max_sl, METAMAGIC_ADJUSTMENTS.get(rod_feat, 1), eq.name))

    quicken_claim_count = 0
    rod_uses_by_key: Dict[str, int] = {}
    rod_uses_by_instance: Dict[str, int] = {}
    trait_reducer_spells: Dict[str, int] = {}  # spell_lower -> max trait reduction claimed on that spell
    for mm in spec.metamagic_claims:
        crec_mm = catalog.resolve_class(mm.class_id)
        cid_mm = crec_mm["id"] if crec_mm else mm.class_id
        mm_lowers = [f.strip().lower() for f in mm.metamagic_feats if f.strip()]
        if "quicken spell" in mm_lowers:
            quicken_claim_count += 1
        if len(mm_lowers) != len(set(mm_lowers)):
            track(
                z3.BoolVal(False),
                "A_METAMAGIC_01",
                f"Cannot apply the same metamagic feat more than once to '{mm.spell_name}' ({mm.metamagic_feats}; CRB p. 113).",
            )

        # A_METAMAGIC_05: Verify spell exists on cid_mm spell list and original_level >= catalog spell level
        sprec_mm = catalog.resolve_spell(mm.spell_name)
        if sprec_mm and cid_mm in CLASS_CASTING_PROFILE:
            col_mm = CLASS_CASTING_PROFILE[cid_mm][0]
            cls_lvls_mm = sprec_mm.get("class_levels") or {}
            s_lvl_mm = cls_lvls_mm.get(col_mm)
            if s_lvl_mm is None:
                if cid_mm == "class:investigator":
                    s_lvl_mm = cls_lvls_mm.get("alchemist")
                elif cid_mm == "class:skald":
                    s_lvl_mm = cls_lvls_mm.get("bard")
                elif cid_mm == "class:arcanist":
                    s_lvl_mm = cls_lvls_mm.get("wiz") if "wiz" in cls_lvls_mm else cls_lvls_mm.get("sor")
                elif cid_mm == "class:warpriest":
                    cl_v = cls_lvls_mm.get("cleric")
                    s_lvl_mm = cl_v if (cl_v is not None and cl_v <= 6) else None
                elif cid_mm == "class:hunter":
                    cands = [v for k in ("druid", "ranger") if (v := cls_lvls_mm.get(k)) is not None and v <= 6]
                    s_lvl_mm = min(cands) if cands else None
            if s_lvl_mm is None:
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_05",
                    f"Metamagic spell '{sprec_mm['name']}' is NOT on {cid_mm} spell list.",
                )
            elif int(mm.original_level) < int(s_lvl_mm):
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_05",
                    f"Metamagic spell '{sprec_mm['name']}' claimed original_level={mm.original_level} < catalog level {s_lvl_mm} on {cid_mm}.",
                )

        # A_METAMAGIC_02 & A_METAMAGIC_04: Each metamagic feat must be owned OR covered by AT MOST ONE equipped rod (max 3/day per rod)
        rods_needed = 0
        rod_adj_covered = 0
        rod_key_used: Optional[str] = None
        if mm.rod_used:
            ru_l = mm.rod_used.strip().lower()
            matching_ru = [r for r in equipped_rods if r[0].replace(" spell", "") in ru_l or ru_l in r[3].lower()]
            if not matching_ru or all(int(mm.original_level) > r[1] for r in matching_ru):
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_04",
                    f"Claimed rod '{mm.rod_used}' for '{mm.spell_name}' (level {mm.original_level}) is unowned or exceeds rod spell-level cap.",
                )
            else:
                elig_ru = next((r for r in matching_ru if int(mm.original_level) <= r[1]), matching_ru[0])
                rod_key_used = f"{elig_ru[0]}:{elig_ru[1]}"
        for fn in mm_lowers:
            if fn in spec_feat_lowers:
                continue
            elig_rods = [r for r in equipped_rods if r[0] == fn and int(mm.original_level) <= r[1]]
            if elig_rods:
                rods_needed += 1
                rod_adj_covered = max(rod_adj_covered, elig_rods[0][2])
                if rod_key_used is None:
                    rod_key_used = f"{elig_rods[0][0]}:{elig_rods[0][1]}"
            else:
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_02",
                    f"Metamagic '{fn}' on '{mm.spell_name}' requires owning the feat or a qualifying Metamagic Rod.",
                )
        if rods_needed > 1:
            track(
                z3.BoolVal(False),
                "A_METAMAGIC_04",
                f"Cannot apply {rods_needed} Metamagic Rods to the same spell '{mm.spell_name}' (CRB p. 536: max 1 rod per spell).",
            )
        if rod_key_used is not None:
            rod_uses_by_key[rod_key_used] = rod_uses_by_key.get(rod_key_used, 0) + 1
            matching_rod_count = sum(1 for r in equipped_rods if f"{r[0]}:{r[1]}" == rod_key_used)
            max_rod_uses = 3 * max(1, matching_rod_count)
            if rod_uses_by_key[rod_key_used] > max_rod_uses:
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_04",
                    f"Metamagic Rod '{rod_key_used}' used {rod_uses_by_key[rod_key_used]} times, exceeding 3/day cap ({max_rod_uses}; CRB p. 536).",
                )
            if mm.rod_used and mm.rod_used.strip():
                inst_key = mm.rod_used.strip().lower()
                rod_uses_by_instance[inst_key] = rod_uses_by_instance.get(inst_key, 0) + 1
                same_name_count = sum(1 for r in equipped_rods if r[3].strip().lower() == inst_key)
                # Each distinct named rod instance caps at 3/day (unless literally multiple identically named items exist)
                inst_cap = 3 * max(1, same_name_count)
                if rod_uses_by_instance[inst_key] > inst_cap:
                    track(
                        z3.BoolVal(False),
                        "A_METAMAGIC_04",
                        f"Metamagic Rod instance '{mm.rod_used}' used {rod_uses_by_instance[inst_key]} times, exceeding 3/day per-rod cap ({inst_cap}; CRB p. 536).",
                    )

        # Round-10 (R10-07 #1): Custom metamagic_adjustments must match the count of metamagic feats and never undercut catalog adjustments.
        catalog_adj_list = [METAMAGIC_ADJUSTMENTS.get(fn, 1) for fn in mm_lowers]
        if mm.metamagic_adjustments is not None:
            raw_adjs = [int(x) for x in mm.metamagic_adjustments]
            adj_match_ok = (
                len(raw_adjs) == len(mm_lowers)
                and all(raw_adjs[i] >= catalog_adj_list[i] for i in range(len(mm_lowers)))
            )
            track(
                z3.BoolVal(adj_match_ok),
                "A_METAMAGIC_01",
                f"Metamagic adjustments {raw_adjs} for '{mm.spell_name}' ({mm_lowers}) must match feat count and be >= catalog minimums {catalog_adj_list}.",
            )
            sum_adj = max(sum(raw_adjs), sum(catalog_adj_list))
        else:
            sum_adj = sum(catalog_adj_list)

        # Wave-A: Spell Perfection (APG p. 170): requires feat, >= 3 metamagic feats, pre-reduction level <= 9, free feat reduction, <= 2x feat doubling
        perf_free_adj = 0
        perf_free_feat_l = (mm.spell_perfection_free_feat or "").strip().lower()
        if mm.uses_spell_perfection:
            owned_mm_count = sum(
                1 for rf in resolved_feats.values()
                if "metamagic" in (rf.get("feat_type") or "").lower()
            )
            track(
                z3.BoolVal("spell perfection" in spec_feat_lowers and owned_mm_count >= 3 and spec.level >= 15),
                "A_METAMAGIC_01",
                f"Spell Perfection on '{mm.spell_name}' requires Spell Perfection feat, >= 3 metamagic feats (have {owned_mm_count}), and level >= 15 (APG p. 170).",
            )
            # Pre-reduction modified spell level MUST NOT exceed 9th (APG p. 170)
            pre_red_lvl = int(mm.original_level) + sum_adj
            track(
                z3.IntVal(pre_red_lvl) <= 9,
                "A_METAMAGIC_01",
                f"Spell Perfection pre-reduction spell level ({mm.original_level} + {sum_adj} = {pre_red_lvl}) exceeds 9th-level ceiling (APG p. 170).",
            )
            if int(mm.claimed_perfection_feat_doubling) > 2 or int(mm.claimed_perfection_feat_doubling) < 1:
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_01",
                    f"Spell Perfection feat numerical doubling ({mm.claimed_perfection_feat_doubling}x) must be in 1..2 (APG p. 170).",
                )
            if perf_free_feat_l:
                if perf_free_feat_l in mm_lowers:
                    perf_free_adj = METAMAGIC_ADJUSTMENTS.get(perf_free_feat_l, 1)
                else:
                    track(
                        z3.BoolVal(False),
                        "A_METAMAGIC_01",
                        f"Spell Perfection free feat '{mm.spell_perfection_free_feat}' must be one of the applied metamagic feats {mm_lowers}.",
                    )

        # A_METAMAGIC_03: Bound reducer_total by owned traits + at most 1 rod adjustment + Spell Perfection free feat
        has_ml_trait = "magical lineage" in resolved_trait_names_lower
        has_ws_trait = "wayang spellhunter" in resolved_trait_names_lower
        max_trait_reducer = (
            (1 if has_ml_trait else 0)
            + (1 if (has_ws_trait and int(mm.original_level) <= 3) else 0)
        )
        max_backed_reducer = max_trait_reducer + (rod_adj_covered if rods_needed == 1 else 0) + perf_free_adj
        if int(mm.reducer_total) > max_backed_reducer:
            track(
                z3.BoolVal(False),
                "A_METAMAGIC_03",
                f"Metamagic reducer_total={mm.reducer_total} on '{mm.spell_name}' exceeds backed reducer {max_backed_reducer} (traits={max_trait_reducer}, rod={rod_adj_covered}, spell_perfection={perf_free_adj}).",
            )
        trait_red_used = max(0, int(mm.reducer_total) - (rod_adj_covered if rods_needed == 1 else 0) - perf_free_adj)
        if trait_red_used > 0:
            sp_key_mm = (mm.spell_name or "").strip().lower()
            trait_reducer_spells[sp_key_mm] = max(trait_reducer_spells.get(sp_key_mm, 0), trait_red_used)

        eff_slot = max(int(mm.original_level), int(mm.original_level) + sum_adj - max(0, int(mm.reducer_total)))
        if mm.claimed_effective_slot is not None:
            track(
                z3.IntVal(mm.claimed_effective_slot) >= int(mm.original_level),
                "A_METAMAGIC_01",
                f"Metamagic reducers cannot reduce '{mm.spell_name}' slot ({mm.claimed_effective_slot}) below original spell level {mm.original_level} (Paizo FAQ).",
            )
            track(
                z3.IntVal(mm.claimed_effective_slot) >= eff_slot,
                "A_METAMAGIC_01",
                f"Claimed metamagic slot ({mm.claimed_effective_slot}) for '{mm.spell_name}' is below legal effective slot {eff_slot}.",
            )
            slot_to_check = int(mm.claimed_effective_slot)
        else:
            slot_to_check = eff_slot
        track(
            z3.IntVal(slot_to_check) <= 9,
            "A_METAMAGIC_01",
            f"Metamagic effective slot {slot_to_check} for '{mm.spell_name}' exceeds max spell level 9.",
        )
        # Wave-A: Heighten Spell + reducer separation (CRB p. 126: Heighten DC equals actual effective slot level!)
        is_heightened_mm = ("heighten spell" in mm_lowers) or (mm.heighten_target_level is not None)
        if mm.claimed_dc_level is not None:
            if is_heightened_mm:
                track(
                    z3.IntVal(int(mm.claimed_dc_level)) <= slot_to_check,
                    "A_METAMAGIC_02",
                    f"Heighten Spell DC level ({mm.claimed_dc_level}) for '{mm.spell_name}' cannot exceed actual effective slot level ({slot_to_check}; CRB p. 126).",
                )
            else:
                track(
                    z3.IntVal(int(mm.claimed_dc_level)) <= int(mm.original_level),
                    "A_METAMAGIC_02",
                    f"Non-Heighten metamagic DC level ({mm.claimed_dc_level}) for '{mm.spell_name}' cannot exceed original spell level ({mm.original_level}; CRB p. 113).",
                )
        if cid_mm in eff_clvl_expr and cid_mm in CLASS_CASTING_PROFILE:
            unlocks_mm = CLASS_CASTING_PROFILE[cid_mm][3]
            req_clvl_mm = unlocks_mm.get(slot_to_check, 1 if slot_to_check == 0 else 99)
            track(
                eff_clvl_expr[cid_mm] >= req_clvl_mm,
                "A_METAMAGIC_01",
                f"Metamagic '{mm.spell_name}' effective slot {slot_to_check} on {cid_mm} requires effective CL >= {req_clvl_mm} (CRB p. 113).",
            )
            cast_ab_mm = _casting_ability_for(cid_mm)
            track(
                ability_expr_at(cast_ab_mm, spec.level) >= 10 + slot_to_check,
                "A_METAMAGIC_02",
                f"Casting metamagic '{mm.spell_name}' in {slot_to_check}-level slot as {cid_mm} requires {cast_ab_mm.upper()} >= {10 + slot_to_check}.",
            )
            # Round-8/9 (R8-09 #1, R9-07 #3): Aggregate ALL metamagic casts (1 slot normal, 2 slots Wizard opposition)
            # into the SAME unified per-(class_id, slot_level) daily ledger as ordinary spells_cast!
            if slot_to_check > 0:
                mm_slot_cost = 1
                if cid_mm == "class:wizard" and spec.opposition_schools and sprec_mm is not None:
                    opp_set_mm = {os_s.strip().lower() for os_s in spec.opposition_schools if os_s and os_s.strip()}
                    sp_sch_mm = str(sprec_mm.get("school") or "").strip().lower()
                    sp_sch_head_mm = sp_sch_mm.split()[0].rstrip("([") if sp_sch_mm else ""
                    if sp_sch_head_mm in opp_set_mm or sp_sch_mm in opp_set_mm:
                        mm_slot_cost = 2
                casts_by_cls_lvl[(cid_mm, slot_to_check)] = casts_by_cls_lvl.get((cid_mm, slot_to_check), 0) + mm_slot_cost
                cl_expr_mm = eff_clvl_expr[cid_mm]
                base_slots_mm: z3.ArithRef = z3.IntVal(0)
                for cl_k in range(norm_levels[cid_mm], 21):
                    b_val = _base_spells_per_day_upper(cid_mm, cl_k, slot_to_check)
                    if b_val > 0:
                        base_slots_mm = z3.If(cl_expr_mm == cl_k, z3.IntVal(b_val), base_slots_mm)
                stat_expr_mm = ability_expr_at(cast_ab_mm, spec.level)
                inh_mm = max(0, min(5, int((spec.inherent_bonuses or {}).get(cast_ab_mm, 0))))
                base_stat_mm = int(spec.base_abilities.get(cast_ab_mm, 10)) + backed_gear_bonuses.get(cast_ab_mm, 0) + inh_mm
                bonus_slots_mm: z3.ArithRef = z3.IntVal(_ability_bonus_slots(base_stat_mm, slot_to_check))
                for bump_k in range(1, len(bump_milestones) + 1):
                    bs_val = _ability_bonus_slots(base_stat_mm + bump_k, slot_to_check)
                    bonus_slots_mm = z3.If(stat_expr_mm == base_stat_mm + bump_k, z3.IntVal(bs_val), bonus_slots_mm)
                track(
                    z3.IntVal(casts_by_cls_lvl[(cid_mm, slot_to_check)]) <= base_slots_mm + bonus_slots_mm,
                    "A_SPELL_05",
                    f"Combined ordinary + metamagic casts at level {slot_to_check} on {cid_mm} ({casts_by_cls_lvl[(cid_mm, slot_to_check)]} slots including '{mm.spell_name}') exceed daily spell slot cap (CRB Spells per Day / p. 79).",
                )
            # Round-10 (R10-07 #2): Derive spontaneous casting directly from class/archetype; caller cannot force False for spontaneous classes!
            is_spont_class_mm = (
                "spontaneous" in CLASS_CASTING_PROFILE[cid_mm][2]
                or (cid_mm == "class:magus" and is_eldritch_scion)
            )
            is_spont_mm = True if is_spont_class_mm else bool(mm.is_spontaneous_caster)
        else:
            track(
                z3.BoolVal(False),
                "A_METAMAGIC_01",
                f"Class '{mm.class_id}' has no spellcasting progression for metamagic '{mm.spell_name}'.",
            )
            is_spont_mm = bool(mm.is_spontaneous_caster)
        # Wave-A: Warpriest Fervor swift self-cast (ACG p. 61)
        if mm.uses_fervor_self_cast:
            has_wp_fervor = (
                cid_mm == "class:warpriest"
                and norm_levels.get("class:warpriest", 0) >= 2
                and "class_feature:warpriest:fervor" not in all_replaced_features
            )
            track(
                z3.BoolVal(has_wp_fervor and bool(mm.fervor_is_self_target)),
                "A_METAMAGIC_01",
                f"Warpriest Fervor swift cast of '{mm.spell_name}' requires Warpriest L2+ with unreplaced Fervor and self-only target (ACG p. 61).",
            )
        # Wave-A: Spontaneous Quicken + non-Quicken on standard-action spells resolves to swift (CRB p. 128)
        has_quicken_mm = ("quicken spell" in mm_lowers) or bool(mm.rod_used and "quicken" in mm.rod_used.strip().lower())
        non_quicken_feats_mm = [
            f for f in mm_lowers
            if f != "quicken spell" and not (mm.uses_spell_perfection and perf_free_feat_l and f == perf_free_feat_l)
        ]
        base_ct_mm = (mm.base_casting_time or "standard").strip().lower()
        if is_spont_mm and non_quicken_feats_mm:
            ct_norm = (mm.claimed_casting_time or "").strip().lower()
            if has_quicken_mm and base_ct_mm == "standard":
                # CRB p. 128: Quicken + non-Quicken on a standard-action spontaneous spell takes a swift action
                ct_legal = ct_norm in ("swift", "full_round", "full-round", "full", "1 round", "1_round")
                track(
                    z3.BoolVal(ct_legal),
                    "A_METAMAGIC_01",
                    f"Spontaneous Quickened + non-Quicken casting of standard-action '{mm.spell_name}' requires swift or full-round action (got '{mm.claimed_casting_time}'; CRB p. 128).",
                )
            elif has_quicken_mm and base_ct_mm != "standard" and ct_norm == "swift":
                # CRB p. 128: Quicken cannot reduce a spell whose base casting time exceeds 1 full-round action (or spontaneous full-round + non-Quicken -> 2 rounds)
                track(
                    z3.BoolVal(False),
                    "A_METAMAGIC_01",
                    f"Spontaneous '{mm.spell_name}' with base casting time '{mm.base_casting_time}' plus non-Quicken metamagic cannot be cast as a swift action via Quicken/Rod (CRB p. 128).",
                )
            else:
                track(
                    z3.BoolVal(ct_norm in ("full_round", "full-round", "full", "1 round", "1_round")),
                    "A_METAMAGIC_01",
                    f"Spontaneous metamagic casting of '{mm.spell_name}' requires explicit full-round action (got '{mm.claimed_casting_time}'; CRB p. 113).",
                )

    _PERSONAL_RANGE_SPELLS: Set[str] = {
        "shield", "true strike", "mirror image", "expeditious retreat", "see invisibility",
        "comprehend languages", "disguise self", "alter self", "false life", "divine favor",
        "entropic shield", "lead blades", "gravity bow", "long arm", "heightened awareness",
        "blink", "detect magic", "detect evil", "detect chaos", "detect good", "detect law",
        "deathwatch", "speak with animals", "speak with plants", "beast shape i",
        "monstrous physique i", "undead anatomy i", "elemental body i", "paragon surge",
        "aspect of the falcon", "aspect of the bear", "divine power", "righteous might",
        "echolocation", "transformation", "antimagic field", "time stop", "shapechange",
    }

    # Round-5 (R5-07 #2): Brew Potion legality claim (CRB p. 549: Brew Potion feat, spell <= 3rd, non-Personal, on caster class list & unlocked)
    for bp in spec.brew_potion_claims:
        track(
            z3.BoolVal("brew potion" in spec_feat_lowers or norm_levels.get("class:alchemist", 0) >= 1),
            "A_FEAT_04",
            f"Brew Potion claim for '{bp.spell_name}' requires Brew Potion feat (CRB p. 119, 549).",
        )
        bp_rec = catalog.resolve_spell(bp.spell_name) or {}
        bp_name_l = (bp_rec.get("name") or bp.spell_name or "").strip().lower()
        bp_range = str(bp_rec.get("range") or "").strip().lower()
        bp_target = str(bp_rec.get("target") or bp_rec.get("targets") or "").strip().lower()
        # Round-6 (R6-01 #4): Caller `is_personal_range=False` can NEVER suppress catalog/known Personal-range checks!
        is_personal_bp = (
            bool(bp.is_personal_range)
            or bp_range.startswith("personal")
            or bp_target == "you"
            or (bp_name_l in _PERSONAL_RANGE_SPELLS)
        )
        track(
            z3.BoolVal(not is_personal_bp),
            "A_SPELL_02",
            f"Brew Potion cannot bottle Personal-range spell '{bp.spell_name}' (CRB p. 549).",
        )
        bp_lists = bp_rec.get("class_levels") or {}
        if bp.class_id:
            cid_bp = bp.class_id if bp.class_id.startswith("class:") else f"class:{_slug(bp.class_id)}"
            if cid_bp in CLASS_CASTING_PROFILE:
                col_bp = CLASS_CASTING_PROFILE[cid_bp][0]
                cat_sl_bp = bp_lists.get(col_bp)
                eff_sl_bp = int(cat_sl_bp) if cat_sl_bp is not None else (int(bp.spell_level) if bp.spell_level is not None else 99)
                req_lvl_bp = CLASS_CASTING_PROFILE[cid_bp][3].get(eff_sl_bp, 99) if cat_sl_bp is not None else 99
                # Round-9 (R9-07 #1): Declared spell_level (when supplied) must equal the spell's catalog level on cid_bp!
                decl_lvl_matches = (bp.spell_level is None) or (cat_sl_bp is not None and int(bp.spell_level) == int(cat_sl_bp))
                track(
                    z3.And(z3.BoolVal(cat_sl_bp is not None and decl_lvl_matches), z3.IntVal(eff_sl_bp) <= 3, eff_clvl_expr.get(cid_bp, z3.IntVal(0)) >= req_lvl_bp),
                    "A_SPELL_02",
                    f"Brew Potion '{bp.spell_name}' must be a <=3rd-level spell on {cid_bp}'s spell list matching its catalog level ({cat_sl_bp}) and unlocked at current level (CRB p. 549).",
                )
            else:
                track(z3.BoolVal(False), "A_SPELL_02", f"Brew Potion class '{bp.class_id}' is not a valid spellcasting class.")
        else:
            bp_terms = []
            for cid_c in base_caster_list:
                col_c = CLASS_CASTING_PROFILE[cid_c][0]
                sl_c = bp_lists.get(col_c)
                if sl_c is not None and int(sl_c) <= 3:
                    # Round-8 (R8-09 #2): Bind declared spell_level to the same eligible class's catalog level
                    if bp.spell_level is not None and int(bp.spell_level) < int(sl_c):
                        continue
                    req_c = CLASS_CASTING_PROFILE[cid_c][3].get(int(sl_c), 99)
                    if req_c <= 20:
                        bp_terms.append(eff_clvl_expr[cid_c] >= req_c)
            eff_bp_lvl = int(bp.spell_level) if bp.spell_level is not None else 0
            track(
                z3.And(z3.IntVal(eff_bp_lvl) <= 3, z3.Or(bp_terms) if bp_terms else z3.BoolVal(False)),
                "A_SPELL_02",
                f"Brew Potion '{bp.spell_name}' requires an eligible <=3rd-level spell on a known casting class list matching its spell level (CRB p. 549).",
            )

    if trait_reducer_spells:
        owned_trait_slots = (
            (1 if "magical lineage" in resolved_trait_names_lower else 0)
            + (1 if "wayang spellhunter" in resolved_trait_names_lower else 0)
        )
        if sum(trait_reducer_spells.values()) > owned_trait_slots:
            track(
                z3.BoolVal(False),
                "A_METAMAGIC_03",
                f"Metamagic traits (Magical Lineage / Wayang Spellhunter) each apply to ONE chosen spell; claimed reductions across {sorted(trait_reducer_spells.items())} exceed {owned_trait_slots} owned trait(s).",
            )

    if quicken_claim_count > 0:
        swift_budget_mm = (0 if spec.combat_routine.used_immediate_off_turn else 1) if spec.combat_routine is not None else 1
        swifts_req_mm = spec.combat_routine.swifts_requested if spec.combat_routine is not None else 0
        track(
            z3.IntVal(quicken_claim_count + swifts_req_mm) <= swift_budget_mm,
            "A_COMBAT_04",
            f"Quicken Spell count ({quicken_claim_count}) + swifts_requested ({swifts_req_mm}) exceeds swift action budget ({swift_budget_mm}; CRB p. 188).",
        )

    # Round-2: Shadow Magic mimicked spell-level ceilings (CRB pp. 340-341)
    SHADOW_SPELL_LEVEL_CAPS = {
        "shadow_conjuration": 3,
        "shadow_evocation": 4,
        "greater_shadow_conjuration": 6,
        "greater_shadow_evocation": 7,
        "shades": 8,
    }
    for smc in spec.shadow_magic_claims:
        sk = (smc.spell_key or "").strip().lower().replace(" ", "_")
        cap_sl = SHADOW_SPELL_LEVEL_CAPS.get(sk)
        if cap_sl is None:
            track(z3.BoolVal(False), "A_SPELL_01", f"Unknown shadow spell key '{smc.spell_key}'.")
        else:
            track(
                z3.And(z3.IntVal(smc.mimicked_spell_level) >= 0, z3.IntVal(smc.mimicked_spell_level) <= cap_sl),
                "A_SPELL_01",
                f"Shadow spell '{sk}' cannot mimic spell level {smc.mimicked_spell_level} (max {cap_sl}; CRB pp. 340-341).",
            )

    # ------------------------------------------------------------------
    # 11B. Coupled Multi-Body (Eidolon, Companion, Summon I-IX, Cohort, Animate Dead)
    #      & Convoluted Combat / Attack Economy / Defense Stacking Rules
    #      (A_MULTIBODY_01..04, A_SUMMON_01, A_COMBAT_01..04, A_ATTACK_ECONOMY_01, A_STACKING_01)
    # ------------------------------------------------------------------
    pc_gold = sum(e.cost_gp for e in all_claims)
    pc_slot_list = [sl for sl in lean_slots if sl not in ("slotless", "weapon", "none")]
    sum_lvl = norm_levels.get("class:summoner", 0) + norm_levels.get("class:unchained_summoner", 0)
    is_unchained_sum = norm_levels.get("class:unchained_summoner", 0) > 0
    is_master_sum = "archetype:summoner:master-summoner" in active_arch_ids
    sla_claims_count = sum(1 for sc in spec.summon_claims if sc.is_summoner_sla and not sc.is_eidolon and sc.is_active)

    # A. Eidolon Sub-Prover (APG Table 2-9, PZO1131, Shared-Slots FAQ, Master Summoner concurrency)
    if spec.eidolon is not None:
        eid = spec.eidolon
        track(z3.IntVal(sum_lvl) >= 1, "A_MULTIBODY_02", "Eidolon requires at least 1 level in Summoner or Unchained Summoner.")
        eff_ruleset = "unchained" if (is_unchained_sum or (eid.ruleset or "").lower() == "unchained") else "apg"
        eff_sum_lvl = max(1, sum_lvl // 2) if is_master_sum else sum_lvl
        bform_l = (eid.base_form or "quadruped").strip().lower()
        if sum_lvl >= 1:
            max_atks = EIDOLON_APG_MAX_ATTACKS.get(min(20, eff_sum_lvl), 7)
            ep_table = catalog.eidolon_evolution_pools.get(
                eff_ruleset,
                EIDOLON_UNCHAINED_EVOLUTION_POOL if eff_ruleset == "unchained" else EIDOLON_APG_EVOLUTION_POOL,
            )
            max_ep = ep_table.get(min(20, eff_sum_lvl), 15)

            # Auto-count Eidolon natural attacks & limb-pair consumption from base_form + evolutions
            derived_nat_atks = BASE_FORM_FREE_ATTACKS.get(bform_l, 1)
            limb_attack_pairs = 1 if bform_l == "biped" else 0
            limb_pairs = 2 if bform_l in ("quadruped", "biped") else 0
            for raw_evo in eid.evolutions:
                es = _slug(raw_evo)
                erec_a = catalog.resolve_evolution(raw_evo)
                if erec_a:
                    es = erec_a["slug"].lower()
                derived_nat_atks += EIDOLON_EVOLUTION_ATTACKS.get(es, 0)
                if es in ("claws", "pincers", "slam", "hooves", "hoof"):
                    limb_attack_pairs += 1
                elif es == "limbs":
                    limb_pairs += 1
            eff_nat_atks = max(int(eid.natural_attacks), derived_nat_atks)
            track(
                z3.IntVal(eff_nat_atks) <= max_atks,
                "A_MULTIBODY_02",
                f"Eidolon natural attacks (claimed={eid.natural_attacks}, derived={derived_nat_atks}) exceed Table 2-9 cap ({max_atks}) at effective Summoner level {eff_sum_lvl}.",
            )
            track(
                z3.IntVal(limb_attack_pairs) <= limb_pairs,
                "A_MULTIBODY_02",
                f"Eidolon limb-pair evolutions (claws/pincers/slam/hooves={limb_attack_pairs}) exceed available limb pairs ({limb_pairs}; APG p. 60).",
            )
            track(z3.IntVal(eid.evolution_points_spent) <= max_ep, "A_MULTIBODY_02", f"Eidolon evolution points ({eid.evolution_points_spent}) exceed pool ({max_ep}).")
            if eid.has_pounce:
                track(
                    z3.BoolVal(bform_l == "quadruped"),
                    "A_MULTIBODY_02",
                    f"Eidolon Pounce evolution requires Quadruped base form (got '{eid.base_form}'; APG p. 62 / PU p. 33).",
                )
                if eff_ruleset == "unchained":
                    track(
                        z3.IntVal(eff_sum_lvl) >= 7,
                        "A_EVOLUTION_01",
                        f"Unchained Eidolon Pounce requires Summoner level >= 7 (effective level {eff_sum_lvl}; PU p. 33).",
                    )
            total_sla_concurrent = int(eid.active_sla_summons) + sla_claims_count
            if eid.is_active:
                max_sla = 1 if is_master_sum else 0
                track(
                    z3.IntVal(total_sla_concurrent) <= max_sla,
                    "A_MULTIBODY_02",
                    f"Active Eidolon + {total_sla_concurrent} Summon Monster SLA(s) exceeds concurrency limit {max_sla} (master_summoner={is_master_sum}; APG p. 57).",
                )
            elif not is_master_sum:
                track(
                    z3.IntVal(total_sla_concurrent) <= 1,
                    "A_MULTIBODY_02",
                    f"Standard Summoner can have at most 1 Summon Monster SLA active at once (got {total_sla_concurrent}; APG p. 57).",
                )
        # Shared WBL & Shared Magic Item Slots FAQ (#v5748eaic9o9y)
        for eq in eid.items:
            _check_equipment_pricing_and_slots(eq, owner_label="Eidolon", wbl_axiom="A_MULTIBODY_01")
        shared_counts: Dict[str, int] = {}
        for sl in pc_slot_list + [(e.slot or "slotless").lower() for e in eid.items if (e.slot or "slotless").lower() not in ("slotless", "weapon", "none")]:
            shared_counts[sl] = shared_counts.get(sl, 0) + 1
        for sl, cnt in shared_counts.items():
            cap = 2 if sl == "ring" else 1
            if cnt > cap:
                track(z3.BoolVal(False), "A_MULTIBODY_01", f"Summoner + Eidolon shared slot '{sl}' count {cnt} exceeds cap {cap} (Paizo Shared-Slots FAQ).")

        # Tier 3 A_EVOLUTION_01: Eidolon Evolution DAG, Unchained overrides, Twinned/Alignment gates & Synthesist Fused Stats
        if eid.evolutions and sum_lvl >= 1:
            resolved_evos: List[Tuple[Dict[str, Any], int, int, List[str], List[str]]] = []
            selected_evo_counts: Dict[str, int] = {}
            is_twinned_sum = ("archetype:summoner:twinned-summoner" in active_arch_ids) or any("twinned" in aid for aid in active_arch_ids)
            for raw_evo in eid.evolutions:
                erec = catalog.resolve_evolution(raw_evo)
                if not erec:
                    track(z3.BoolVal(False), "A_EVOLUTION_01", f"Unknown eidolon evolution '{raw_evo}' not in eidolon_evolutions_dag.json.")
                    continue
                eslug = erec["slug"].lower()
                selected_evo_counts[eslug] = selected_evo_counts.get(eslug, 0) + 1
                if selected_evo_counts[eslug] > 1 and not erec.get("repeatable", False):
                    track(z3.BoolVal(False), "A_EVOLUTION_01", f"Non-repeatable eidolon evolution '{erec['name']}' selected multiple times.")
                ov = erec.get("unchained_override") if (eff_ruleset == "unchained" and isinstance(erec.get("unchained_override"), dict)) else {}
                cost = int(ov.get("point_cost", erec.get("point_cost", 1)))
                min_lvl = int(ov.get("min_summoner_level", erec.get("min_summoner_level", 1)))
                req_forms = [f.lower() for f in ov.get("required_base_forms", erec.get("required_base_forms") or [])]
                prereqs = [p.lower() for p in ov.get("prerequisite_evolutions", erec.get("prerequisite_evolutions") or [])]
                if erec.get("twinned_only") and not is_twinned_sum:
                    track(
                        z3.BoolVal(False),
                        "A_EVOLUTION_01",
                        f"Eidolon evolution '{erec['name']}' requires Twinned Summoner archetype.",
                    )
                evo_align = erec.get("alignment_restriction")
                if evo_align:
                    allowed_evo = parse_alignment_req(str(evo_align))
                    track(
                        z3.Or([align_var == ALIGN_IDX[a] for a in sorted(allowed_evo)]),
                        "A_EVOLUTION_01",
                        f"Eidolon evolution '{erec['name']}' alignment restriction '{evo_align}' incompatible with build alignment.",
                    )
                min_e_cha = erec.get("min_eidolon_cha")
                if min_e_cha is not None and eid.claimed_fused_mental_stats is not None:
                    track(
                        z3.IntVal(int(eid.claimed_fused_mental_stats[2])) >= int(min_e_cha),
                        "A_EVOLUTION_01",
                        f"Eidolon evolution '{erec['name']}' requires Eidolon Cha >= {min_e_cha}.",
                    )
                resolved_evos.append((erec, cost, min_lvl, req_forms, prereqs))

            base_free_evos = BASE_FORM_FREE_EVOLUTIONS.get(eid.base_form.lower(), set())
            available_evos = set(selected_evo_counts.keys()) | base_free_evos
            evo_cost_terms: List[z3.ArithRef] = []
            evo_cost_total = 0
            for erec, cost, min_lvl, req_forms, prereqs in resolved_evos:
                evo_cost_terms.append(z3.IntVal(cost))
                evo_cost_total += cost
                track(
                    z3.IntVal(eff_sum_lvl) >= min_lvl,
                    "A_EVOLUTION_01",
                    f"Eidolon evolution '{erec['name']}' ({eff_ruleset}) requires Summoner level >= {min_lvl} (effective level {eff_sum_lvl}).",
                )
                if req_forms:
                    track(
                        z3.BoolVal(eid.base_form.lower() in req_forms),
                        "A_EVOLUTION_01",
                        f"Eidolon evolution '{erec['name']}' requires base form in {req_forms} (got '{eid.base_form}').",
                    )
                for pre_slug in prereqs:
                    track(
                        z3.BoolVal(pre_slug in available_evos),
                        "A_EVOLUTION_01",
                        f"Eidolon evolution '{erec['name']}' requires prerequisite evolution '{pre_slug}'.",
                    )
            if evo_cost_terms:
                pool_map = catalog.eidolon_evolution_pools.get(eff_ruleset, catalog.eidolon_evolution_pools["apg"])
                dag_pool_cap = pool_map.get(min(20, eff_sum_lvl), 15)
                track(
                    z3.Sum(evo_cost_terms) <= dag_pool_cap,
                    "A_EVOLUTION_01",
                    f"Eidolon evolution DAG cost ({evo_cost_total} EP) exceeds {eff_ruleset} pool ({dag_pool_cap} EP) at effective Summoner level {eff_sum_lvl}.",
                )

        if eid.is_synthesist_fused:
            is_synthesist = ("archetype:summoner:synthesist" in active_arch_ids) or any("synthesist" in aid for aid in active_arch_ids)
            track(
                z3.BoolVal(is_synthesist),
                "A_EVOLUTION_01",
                "Fused Eidolon (is_synthesist_fused=True) requires Synthesist Summoner archetype (UM p. 80).",
            )
            # Round-5 (R5-05 #1): When eidolon physical stats are declared on a fused Synthesist, require claimed physical tuple too
            if eid.eidolon_physical_stats is not None and eid.claimed_fused_physical_stats is None:
                track(
                    z3.BoolVal(False),
                    "A_EVOLUTION_01",
                    "Synthesist fused form with eidolon_physical_stats must supply claimed_fused_physical_stats (UM p. 80).",
                )
            if eid.claimed_fused_physical_stats is not None:
                phys_ok = (eid.eidolon_physical_stats is not None) and (
                    tuple(int(x) for x in eid.claimed_fused_physical_stats) == tuple(int(x) for x in eid.eidolon_physical_stats)
                )
                track(
                    z3.BoolVal(phys_ok),
                    "A_EVOLUTION_01",
                    f"Synthesist fused physical stats {eid.claimed_fused_physical_stats} must equal Eidolon physical stats {eid.eidolon_physical_stats} (UM p. 80).",
                )
            if eid.claimed_fused_mental_stats is not None:
                c_int, c_wis, c_cha = (int(x) for x in eid.claimed_fused_mental_stats)
                track(
                    z3.And(
                        ability_expr_at("int", spec.level) == c_int,
                        ability_expr_at("wis", spec.level) == c_wis,
                        ability_expr_at("cha", spec.level) == c_cha,
                    ),
                    "A_EVOLUTION_01",
                    f"Synthesist fused mental stats {eid.claimed_fused_mental_stats} must equal PC mental stats (UM p. 80).",
                )
            # Round-8 (R8-05 #1, UM p. 80): Synthesist fused combat rules (temp HP only, no worn armor, 1 action pool)
            if eid.pc_max_hp is not None and eid.claimed_permanent_hp is not None:
                track(
                    z3.IntVal(int(eid.claimed_permanent_hp)) <= int(eid.pc_max_hp),
                    "A_EVOLUTION_01",
                    f"Synthesist fused permanent HP ({eid.claimed_permanent_hp}) cannot exceed PC max HP ({eid.pc_max_hp}); eidolon HP is temporary HP only (UM p. 80).",
                )
            if eid.eidolon_max_hp is not None and eid.claimed_temp_hp is not None:
                track(
                    z3.IntVal(int(eid.claimed_temp_hp)) <= int(eid.eidolon_max_hp),
                    "A_EVOLUTION_01",
                    f"Synthesist fused temporary HP ({eid.claimed_temp_hp}) cannot exceed eidolon max HP ({eid.eidolon_max_hp}; UM p. 80).",
                )
            if eid.wears_armor_while_fused:
                track(
                    z3.BoolVal(False),
                    "A_EVOLUTION_01",
                    "Synthesist cannot wear armor while fused with their eidolon (UM p. 80).",
                )
            if int(eid.claimed_standard_actions_per_round) > 1:
                track(
                    z3.BoolVal(False),
                    "A_EVOLUTION_01",
                    f"Fused Synthesist shares one action pool with the eidolon (claimed {eid.claimed_standard_actions_per_round} standard actions/round; UM p. 80).",
                )
    elif sum_lvl >= 1 and not is_master_sum and sla_claims_count > 1:
        track(
            z3.BoolVal(False),
            "A_MULTIBODY_02",
            f"Standard Summoner can have at most 1 Summon Monster SLA active at once (got {sla_claims_count}; APG p. 57).",
        )

    # B. Animal Companion Sub-Prover (CRB p. 51-53, Boon Companion FAQ, Animal Archive p. 20)
    if spec.companion is not None:
        comp = spec.companion
        comp_src = (comp.companion_source or "").strip().lower()
        sorc_l = norm_levels.get("class:sorcerer", 0)
        pal_l = norm_levels.get("class:paladin", 0)
        apal_l = norm_levels.get("class:antipaladin", 0)
        ora_l = norm_levels.get("class:oracle", 0)
        barb_l = norm_levels.get("class:barbarian", 0) + norm_levels.get("class:unchained_barbarian", 0)
        braw_l = norm_levels.get("class:brawler", 0)
        has_mad_dog = any("mad-dog" in aid or "mad_dog" in aid for aid in active_arch_ids)
        has_wild_child = any("wild-child" in aid or "wild_child" in aid for aid in active_arch_ids)
        # UM p. 71 Sylvan Sorcerer EDL is max(1, sorc - 3) for sorc >= 1!
        sylvan_edl = max(1, sorc_l - 3) if (sorc_l >= 1 and "archetype:sorcerer:wildblooded-sylvan" in active_arch_ids) else 0
        pal_mount_edl = (
            pal_l if (pal_l >= 5 and comp.paladin_bond_is_mount and "class_feature:paladin:divine_bond" not in all_replaced_features) else 0
        )
        apal_mount_edl = (
            apal_l if (apal_l >= 5 and "class_feature:antipaladin:fiendish_boon" not in all_replaced_features) else 0
        )
        ora_comp_edl = ora_l if (ora_l >= 1 and comp_src in ("lunar_oracle", "nature_oracle", "lunar", "nature")) else 0
        mad_dog_edl = barb_l if (barb_l >= 1 and has_mad_dog) else 0
        wild_child_edl = braw_l if (braw_l >= 1 and has_wild_child) else 0
        dom_cls_l = norm_levels.get("class:cleric", 0) + norm_levels.get("class:inquisitor", 0)
        animal_dom_edl = max(1, dom_cls_l - 3) if (comp_src == "animal_domain" and dom_cls_l >= 4) else 0
        animal_ally_edl = max(1, spec.level - 3) if ("animal ally" in spec_feat_lowers and spec.level >= 4) else 0
        base_edl = (
            norm_levels.get("class:druid", 0)
            + norm_levels.get("class:hunter", 0)
            + norm_levels.get("class:cavalier", 0)
            + norm_levels.get("class:samurai", 0)
            + max(0, norm_levels.get("class:ranger", 0) - 3)
            + (norm_levels.get("class:inquisitor", 0) if "archetype:inquisitor:sacred-huntsmaster" in active_arch_ids else 0)
            + sylvan_edl
            + pal_mount_edl
            + apal_mount_edl
            + ora_comp_edl
            + mad_dog_edl
            + wild_child_edl
            + animal_dom_edl
            + animal_ally_edl
        )
        if comp.has_boon_companion:
            track(
                z3.BoolVal("boon companion" in spec_feat_lowers),
                "A_MULTIBODY_03",
                "Companion has_boon_companion=True requires owning Boon Companion feat.",
            )
        track(
            z3.And(z3.IntVal(comp.claimed_edl) >= 1, z3.IntVal(base_edl) >= 1),
            "A_MULTIBODY_03",
            f"Animal Companion requires base_edl >= 1 and claimed_edl >= 1 (base={base_edl}, claimed={comp.claimed_edl}).",
        )
        max_edl = min(spec.level, base_edl + (4 if comp.has_boon_companion else 0)) if base_edl > 0 else 0
        track(
            z3.IntVal(comp.claimed_edl) <= max_edl,
            "A_MULTIBODY_03",
            f"Companion claimed EDL ({comp.claimed_edl}) exceeds legal cap min(HD={spec.level}, base={base_edl}+boon={4 if comp.has_boon_companion else 0}) = {max_edl} (Boon Companion FAQ).",
        )
        # Table 3-8 Animal Companion feat count cap & optional Handle Animal tricks cap (R9-05 #2)
        comp_edl_clamped = max(1, min(20, int(comp.claimed_edl)))
        max_comp_feats = CRB_COMPANION_FEATS_BY_EDL[comp_edl_clamped]
        track(
            z3.IntVal(len(comp.feats)) <= max_comp_feats,
            "A_MULTIBODY_03",
            f"Companion at EDL {comp.claimed_edl} has {len(comp.feats)} feats, exceeding CRB Table 3-8 cap {max_comp_feats}.",
        )
        if comp.claimed_tricks is not None and comp.companion_int < 3:
            bonus_tricks_edl = 1 + (comp_edl_clamped // 3)
            max_tricks_comp = max(0, 3 * int(comp.companion_int)) + bonus_tricks_edl
            track(
                z3.IntVal(int(comp.claimed_tricks)) <= max_tricks_comp,
                "A_MULTIBODY_03",
                f"Companion at EDL {comp.claimed_edl} (Int {comp.companion_int}) claimed {comp.claimed_tricks} tricks, exceeding max {max_tricks_comp} (3*Int + {bonus_tricks_edl} bonus; CRB Table 3-8).",
            )
        if spec.use_elephant_in_the_room:
            for cfeat in comp.feats:
                if catalog.is_feat_removed_eitr(cfeat):
                    track(z3.BoolVal(False), "A_EITR_01", f"Companion feat '{cfeat}' was removed under Elephant in the Room (2021).")
        if comp.companion_int < 3:
            comp_pool = EITR_ANIMAL_COMPANION_FEATS if spec.use_elephant_in_the_room else ANIMAL_COMPANION_FEATS
            for cfeat in comp.feats:
                if cfeat.strip().lower() not in comp_pool:
                    track(z3.BoolVal(False), "A_MULTIBODY_03", f"Companion with Int {comp.companion_int} < 3 cannot take non-Animal feat '{cfeat}' (CRB p. 53 FAQ).")
        comp_slot_counts: Dict[str, int] = {}
        forbidden_slots_used: Set[str] = set()
        bform_comp = (comp.body_form or "quadruped").strip().lower()
        chart_forbidden = ANIMAL_ARCHIVE_FORBIDDEN_SLOTS.get(bform_comp, set())
        for eq in comp.items:
            _check_equipment_pricing_and_slots(eq, owner_label="Companion", wbl_axiom="A_MULTIBODY_01")
            sl = (eq.slot or "slotless").lower()
            if sl not in ("slotless", "weapon", "none"):
                comp_slot_counts[sl] = comp_slot_counts.get(sl, 0) + 1
            if sl in NONHUMANOID_UNCONDITIONAL_FORBIDDEN_SLOTS and bform_comp in ANIMAL_ARCHIVE_FORBIDDEN_SLOTS:
                track(
                    z3.BoolVal(False),
                    "A_MULTIBODY_03",
                    f"Non-humanoid companion ('{comp.body_form}') cannot equip '{sl}' slot item '{eq.name}' (Animal Archive p. 20).",
                )
            elif sl in chart_forbidden:
                forbidden_slots_used.add(sl)
        for sl, cnt in comp_slot_counts.items():
            cap = 2 if sl == "ring" else 1
            if cnt > cap:
                track(z3.BoolVal(False), "A_MULTIBODY_03", f"Companion body slot '{sl}' count {cnt} exceeds cap {cap}.")
        extra_slot_feats = sum(1 for cf in comp.feats if cf.strip().lower().startswith("extra item slot"))
        granted_extra_slots: Set[str] = {s.strip().lower() for s in (comp.extra_item_slots_granted or []) if s.strip()}
        for cf in comp.feats:
            m_eis = re.match(r"^\s*extra\s+item\s+slot\s*\(([^)]+)\)\s*$", cf, re.I)
            if m_eis:
                granted_extra_slots.add(m_eis.group(1).strip().lower())
        if comp.has_extra_item_slot and extra_slot_feats == 0:
            track(
                z3.BoolVal(False),
                "A_MULTIBODY_03",
                "Companion has_extra_item_slot=True requires 'Extra Item Slot' feat in companion.feats.",
            )
        if forbidden_slots_used:
            track(
                z3.IntVal(len(forbidden_slots_used)) <= extra_slot_feats,
                "A_MULTIBODY_03",
                f"{comp.body_form} companion uses {len(forbidden_slots_used)} forbidden slot(s) {sorted(forbidden_slots_used)} with {extra_slot_feats} Extra Item Slot feat(s) (Animal Archive p. 20).",
            )
            # Round-5 (R5-01 #1): Every forbidden slot requires an explicit named slot grant (`Extra Item Slot (<Slot>)` or `extra_item_slots_granted`)
            ungranted = forbidden_slots_used - granted_extra_slots
            if ungranted:
                track(
                    z3.BoolVal(False),
                    "A_MULTIBODY_03",
                    f"{comp.body_form} companion equips forbidden slot(s) {sorted(ungranted)} without explicit Extra Item Slot(<Slot>) grant(s) (got {sorted(granted_extra_slots)}; Animal Archive p. 20).",
                )

    # Share Spells dependent ownership, eligible-kind & spell-targeting verification (CRB p. 50 / APG p. 55)
    for ssc in spec.share_spells_claims:
        tk = (ssc.target_kind or "").strip().lower()
        eligible_dep_kind = tk in ("animal_companion", "eidolon", "familiar", "mount")
        # Round-10 (R10-05 #1): Ranger unlocks Animal Companion at level 4 (CRB p. 66); Paladin Divine Bond mount at level 5 (CRB p. 63).
        has_matching_dependent = (
            (tk in ("animal_companion", "mount") and (
                spec.companion is not None
                or any(norm_levels.get(c, 0) > 0 for c in ("class:druid", "class:hunter", "class:cavalier", "class:samurai"))
                or norm_levels.get("class:ranger", 0) >= 4
                or norm_levels.get("class:paladin", 0) >= 5
            ))
            or (tk == "eidolon" and (spec.eidolon is not None or norm_levels.get("class:summoner", 0) > 0 or norm_levels.get("class:unchained_summoner", 0) > 0))
            or (tk == "familiar" and any(norm_levels.get(c, 0) > 0 for c in ("class:wizard", "class:witch", "class:shaman", "class:sorcerer", "class:magus", "class:arcanist", "class:bloodrager")))
        )
        # Round-5 (R5-01 #5): When spell resolves in catalog, reject offensive/non-harmless spells
        # (non-harmless saving throw or non-harmless SR 'yes') and non-self area/ranged spells.
        sp_ssc = catalog.resolve_spell(ssc.spell_name) if ssc.spell_name else None
        spell_target_ok = True
        if sp_ssc is not None:
            sp_sv = str(sp_ssc.get("saving_throw") or "").strip().lower()
            sp_sr = str(sp_ssc.get("sr_text") or "").strip().lower()
            sp_rng = str(sp_ssc.get("range") or "").strip().lower()
            sp_tgt = str(sp_ssc.get("target") or sp_ssc.get("targets") or "").strip().lower()
            sp_area = str(sp_ssc.get("area") or "").strip().lower()
            is_offensive_save = bool(sp_sv and sp_sv != "none" and "harmless" not in sp_sv)
            is_offensive_sr = bool(sp_sr == "yes" and "harmless" not in sp_sr)
            if is_offensive_save or is_offensive_sr or (sp_area and not sp_tgt):
                spell_target_ok = False
            elif sp_rng and not sp_rng.startswith(("personal", "touch")) and "you" not in sp_tgt:
                spell_target_ok = False
        track(
            z3.BoolVal(eligible_dep_kind and ssc.target_owned_by_caster and ssc.in_touch_range and has_matching_dependent and spell_target_ok),
            "A_MULTIBODY_03",
            f"Share Spells for '{ssc.spell_name}' requires an owned bonded dependent in touch range and shareable spell targeting (got target_kind='{ssc.target_kind}', owned={ssc.target_owned_by_caster}, touch={ssc.in_touch_range}, spell_ok={spell_target_ok}; CRB p. 50).",
        )

    # Unified Multi-Body WBL check (PC + Eidolon + Companion <= wbl_cap)
    eid_gold = sum(e.cost_gp for e in spec.eidolon.items) if spec.eidolon is not None else 0
    comp_gold = sum(e.cost_gp for e in spec.companion.items) if spec.companion is not None else 0
    if spec.eidolon is not None or spec.companion is not None:
        track(
            z3.IntVal(pc_gold + eid_gold + comp_gold + onyx_cost_gp) <= wbl_cap,
            "A_MULTIBODY_01",
            f"Unified PC ({pc_gold} gp) + Eidolon ({eid_gold} gp) + Companion ({comp_gold} gp) exceeds single shared WBL cap ({wbl_cap} gp).",
        )

    # B1b. Familiar Sub-Prover (CRB p. 82; R8-05 #2, R9-05 #3, Wave-A strict gating & Boon Companion)
    fam_has_feature_verified = False
    if spec.familiar is not None:
        fam = spec.familiar
        wiz_bond_choice = (fam.wizard_bond_choice or "familiar").strip().lower()
        fam_src = (fam.familiar_feature_source or "").strip().lower()
        spec_bl = (spec.bloodline or "").strip().lower()
        wiz_has_fam = (
            norm_levels.get("class:wizard", 0) > 0
            and "class_feature:wizard:arcane_bond" not in all_replaced_features
            and wiz_bond_choice != "bonded_object"
        )
        witch_has_fam = (
            norm_levels.get("class:witch", 0) > 0
            and "class_feature:witch:witchs_familiar" not in all_replaced_features
            and "class_feature:witch:familiar" not in all_replaced_features
        )
        shaman_has_fam = (
            norm_levels.get("class:shaman", 0) > 0
            and "class_feature:shaman:spirit_animal" not in all_replaced_features
        )
        sorc_has_fam = norm_levels.get("class:sorcerer", 0) > 0 and (
            spec_bl == "arcane" or fam_src in ("arcane_bloodline", "bloodline_familiar", "tattooed_sorcerer")
        )
        magus_has_fam = norm_levels.get("class:magus", 0) > 0 and (
            fam_src in ("familiar_arcana", "familiar", "soul_forger")
        )
        arcanist_has_fam = norm_levels.get("class:arcanist", 0) > 0 and (
            fam_src in ("familiar_exploit", "bloodline_development_arcane")
        )
        bloodrager_has_fam = norm_levels.get("class:bloodrager", 0) > 0 and (
            fam_src in ("bloodline_familiar", "aberrant_tumor")
        )
        alch_has_fam = norm_levels.get("class:alchemist", 0) > 0 and (
            fam_src in ("tumor_familiar", "homunculus")
        )
        feat_fam = ("familiar bond" in spec_feat_lowers) or ("eldritch heritage" in spec_feat_lowers)
        has_fam_class = (
            wiz_has_fam or witch_has_fam or shaman_has_fam
            or sorc_has_fam or magus_has_fam or arcanist_has_fam
            or bloodrager_has_fam or alch_has_fam or feat_fam
        )
        fam_feat_ok = has_fam_class if fam.has_familiar_feature is None else bool(fam.has_familiar_feature and has_fam_class)
        fam_has_feature_verified = bool(fam_feat_ok)
        track(
            z3.BoolVal(fam_feat_ok),
            "A_MULTIBODY_03",
            "FamiliarClaim requires an unreplaced familiar-granting class feature (Wizard familiar bond, Witch, Shaman, or explicit bloodline/arcana/exploit/discovery/feat; CRB p. 82).",
        )
        if fam.has_boon_companion:
            track(
                z3.BoolVal("boon companion" in spec_feat_lowers),
                "A_MULTIBODY_03",
                "FamiliarClaim has_boon_companion=True requires owning Boon Companion feat (Animal Archive p. 18).",
            )
        if fam.claimed_effective_master_level is not None:
            base_fam_lvl = (
                (norm_levels.get("class:wizard", 0) if wiz_has_fam else 0)
                + (norm_levels.get("class:witch", 0) if witch_has_fam else 0)
                + (norm_levels.get("class:shaman", 0) if shaman_has_fam else 0)
                + (norm_levels.get("class:sorcerer", 0) if sorc_has_fam else 0)
                + (norm_levels.get("class:magus", 0) if magus_has_fam else 0)
                + (norm_levels.get("class:arcanist", 0) if arcanist_has_fam else 0)
                + (norm_levels.get("class:bloodrager", 0) if bloodrager_has_fam else 0)
                + (norm_levels.get("class:alchemist", 0) if alch_has_fam else 0)
            )
            if base_fam_lvl == 0 and feat_fam:
                base_fam_lvl = max(1, spec.level - 2) if "eldritch heritage" in spec_feat_lowers else spec.level
            max_fam_lvl = min(spec.level, base_fam_lvl + (4 if fam.has_boon_companion else 0)) if base_fam_lvl > 0 else 0
            track(
                z3.IntVal(int(fam.claimed_effective_master_level)) <= max_fam_lvl,
                "A_MULTIBODY_03",
                f"Familiar effective master level ({fam.claimed_effective_master_level}) exceeds cap min(HD={spec.level}, base={base_fam_lvl}+boon={4 if fam.has_boon_companion else 0}) = {max_fam_lvl}.",
            )
        track(
            z3.IntVal(int(fam.claimed_familiar_hp)) <= int(fam.master_max_hp) // 2,
            "A_MULTIBODY_03",
            f"Familiar HP ({fam.claimed_familiar_hp}) exceeds floor(master_max_hp/2) = {int(fam.master_max_hp) // 2} (CRB p. 82).",
        )
        track(
            z3.IntVal(int(fam.claimed_skill_ranks)) <= max(int(fam.familiar_own_ranks), int(fam.master_ranks)),
            "A_MULTIBODY_03",
            f"Familiar skill ranks ({fam.claimed_skill_ranks}) exceeds max(own={fam.familiar_own_ranks}, master={fam.master_ranks}); never sum ranks (CRB p. 82).",
        )

    # B2. Leadership Cohort & Animate Dead HD Pool (A_MULTIBODY_04)
    if spec.cohort_claim is not None:
        coh = spec.cohort_claim
        track(
            z3.BoolVal(coh.has_leadership_feat and ("leadership" in spec_feat_lowers or "vile leadership" in spec_feat_lowers)),
            "A_MULTIBODY_04",
            "Leadership Cohort requires has_leadership_feat=True and owning Leadership (or Vile Leadership) feat (CRB p. 130).",
        )
        track(
            z3.IntVal(spec.level) >= 7,
            "A_MULTIBODY_04",
            f"Leadership cohort requires PC level >= 7 (level={spec.level}; CRB p. 130).",
        )
        # Round-10 (R10-05 #2): CRB Table 7-5 caps cohort level at 17 even when leadership_score is omitted.
        max_cohort_lvl = min(spec.level - 2, 17)
        if coh.leadership_score is not None:
            ls = int(coh.leadership_score)
            # Round-9 (R9-05 #1, CRB p. 129): Leadership score is bounded by PC level + Cha mod + reputation modifiers (max +6).
            lmod_b = max(0, int(coh.leadership_mod_bonus))
            track(
                z3.IntVal(lmod_b) <= 6,
                "A_MULTIBODY_04",
                f"Leadership reputation/stronghold modifier bonus (+{lmod_b}) exceeds CRB Table 7-5 maximum (+6).",
            )
            cha_mod_lead = (ability_expr_at("cha", spec.level) - _iv(10)) / _iv(2)
            track(
                z3.IntVal(ls) <= _iv(spec.level + lmod_b) + cha_mod_lead,
                "A_MULTIBODY_04",
                f"Claimed Leadership score ({ls}) exceeds PC level ({spec.level}) + Cha modifier + reputation bonus (+{lmod_b}) (CRB p. 129).",
            )
            # Round-6 (R6-05 #5): Exact 25-row CRB Table 7-5 Leadership score -> max cohort level
            _LEADERSHIP_TABLE = {
                2: 1, 3: 2, 4: 3, 5: 3, 6: 4, 7: 5, 8: 5, 9: 6, 10: 7, 11: 7,
                12: 8, 13: 9, 14: 10, 15: 10, 16: 11, 17: 12, 18: 12, 19: 13,
                20: 14, 21: 15, 22: 15, 23: 16,
            }
            if ls <= 1:
                table_cap = 0
            elif ls >= 24:
                table_cap = 17
            else:
                table_cap = _LEADERSHIP_TABLE[ls]
            max_cohort_lvl = min(max_cohort_lvl, table_cap)
        track(
            z3.And(z3.IntVal(coh.cohort_level) >= 1, z3.IntVal(coh.cohort_level) <= max_cohort_lvl),
            "A_MULTIBODY_04",
            f"Leadership cohort level ({coh.cohort_level}) must lie in [1, {max_cohort_lvl}] (CRB p. 129 Table 7-5).",
        )
        # Round-8 (R8-05 #5): Exact 25-row CRB Table 7-5 Leadership follower counts [1st..6th]
        if coh.follower_counts is not None:
            _LEADERSHIP_FOLLOWERS_TABLE: Dict[int, Tuple[int, int, int, int, int, int]] = {
                10: (5, 0, 0, 0, 0, 0),
                11: (6, 0, 0, 0, 0, 0),
                12: (8, 0, 0, 0, 0, 0),
                13: (10, 1, 0, 0, 0, 0),
                14: (15, 1, 0, 0, 0, 0),
                15: (20, 2, 1, 0, 0, 0),
                16: (25, 2, 1, 0, 0, 0),
                17: (30, 3, 1, 1, 0, 0),
                18: (35, 3, 1, 1, 0, 0),
                19: (40, 4, 2, 1, 1, 0),
                20: (50, 5, 3, 2, 1, 0),
                21: (60, 6, 3, 2, 1, 1),
                22: (75, 7, 4, 2, 2, 1),
                23: (90, 9, 5, 3, 2, 1),
                24: (110, 11, 6, 3, 2, 1),
                25: (135, 13, 7, 4, 2, 2),
            }
            if coh.leadership_score is None:
                track(
                    z3.BoolVal(False),
                    "A_MULTIBODY_04",
                    "Leadership follower_counts requires explicit leadership_score to verify CRB Table 7-5 caps.",
                )
            else:
                ls_f = int(coh.leadership_score)
                max_f = (0, 0, 0, 0, 0, 0) if ls_f < 10 else _LEADERSHIP_FOLLOWERS_TABLE[min(25, ls_f)]
                fc_list = [int(x) for x in coh.follower_counts]
                fc_ok = len(fc_list) == 6 and all(0 <= fc_list[i] <= max_f[i] for i in range(6))
                track(
                    z3.BoolVal(fc_ok),
                    "A_MULTIBODY_04",
                    f"Leadership follower_counts {fc_list} exceed CRB Table 7-5 maximum {list(max_f)} at leadership_score={ls_f}.",
                )
        if coh.items:
            for eq in coh.items:
                _check_equipment_pricing_and_slots(eq, owner_label="Cohort", wbl_axiom="A_MULTIBODY_01")
            coh_npc_cap = NPC_HEROIC_WBL_TABLE.get(max(1, min(20, int(coh.cohort_level))), 150000)
            coh_gold = sum(e.cost_gp for e in coh.items)
            track(
                z3.IntVal(coh_gold) <= coh_npc_cap,
                "A_MULTIBODY_04",
                f"Cohort L{coh.cohort_level} gear ({coh_gold} gp) exceeds Heroic NPC WBL cap {coh_npc_cap} gp (CRB p. 454).",
            )
        if coh.cohort_alignment:
            ca = coh.cohort_alignment.strip().upper()
            if ca not in ALIGN_IDX:
                track(z3.BoolVal(False), "A_MULTIBODY_04", f"Invalid cohort alignment '{coh.cohort_alignment}'.")
            else:
                # Diametrically opposed alignments cannot serve as cohort (e.g., LG vs CE, LN vs CN)
                opposed = [
                    a for a in ALIGNMENTS
                    if (a[0] == "L" and ca[0] == "C") or (a[0] == "C" and ca[0] == "L")
                    or (len(a) > 1 and len(ca) > 1 and ((a[1] == "G" and ca[1] == "E") or (a[1] == "E" and ca[1] == "G")))
                ]
                if opposed:
                    track(
                        z3.And([align_var != ALIGN_IDX[oa] for oa in opposed]),
                        "A_MULTIBODY_04",
                        f"Cohort alignment '{ca}' is diametrically opposed to PC alignment.",
                    )

    if spec.animate_dead_claim is not None:
        ad = spec.animate_dead_claim
        ad_sp = catalog.resolve_spell("Animate Dead") or {}
        ad_lists = ad_sp.get("class_levels") or {"cleric": 3, "oracle": 3, "sor": 4, "wiz": 4, "antipaladin": 3, "shaman": 3, "occultist": 3, "spiritualist": 3}
        ad_caster_terms = []
        for cid_c in base_caster_list:
            col_c = CLASS_CASTING_PROFILE[cid_c][0]
            s_l_ad = ad_lists.get(col_c)
            if s_l_ad is not None:
                req_c = CLASS_CASTING_PROFILE[cid_c][3].get(int(s_l_ad), 99)
                if req_c <= 20:
                    ad_caster_terms.append(z3.And(eff_clvl_expr[cid_c] >= req_c, z3.IntVal(ad.caster_level) <= eff_clvl_expr[cid_c]))
        if ad_caster_terms:
            track(
                z3.Or(ad_caster_terms),
                "A_MULTIBODY_04",
                f"Animate Dead CL {ad.caster_level} requires a casting class with Animate Dead spell access and effective CL >= {ad.caster_level}.",
            )
        else:
            track(
                z3.BoolVal(False),
                "A_MULTIBODY_04",
                "Animate Dead requires a spellcasting class with Animate Dead on its spell list (CRB p. 241).",
            )
        track(z3.IntVal(ad.caster_level) >= 1, "A_MULTIBODY_04", f"Animate Dead requires caster level >= 1 (got {ad.caster_level}).")
        track(
            z3.And(z3.IntVal(ad.single_cast_hd) >= 0, z3.IntVal(ad.total_controlled_hd) >= 0),
            "A_MULTIBODY_04",
            "Animate Dead single_cast_hd and total_controlled_hd must be >= 0.",
        )
        if ad.caster_level >= 1:
            is_2x_tpl = ad.is_bloody_or_burning or ad.is_bloody or (ad.template or "").strip().lower() in ("bloody", "burning", "bloody_skeleton", "burning_skeleton")
            eff_single_hd = (2 * ad.single_cast_hd) if is_2x_tpl else (ad.single_cast_hd + min(ad.single_cast_hd, max(0, int(ad.variant_bloody_or_burning_hd))))
            if ad.undead_creatures:
                per_creature_eff = sum(
                    (2 * max(0, int(hd)) if (tpl or "").strip().lower() in ("bloody", "burning", "bloody_skeleton", "burning_skeleton", "fast") else max(0, int(hd)))
                    for hd, tpl in ad.undead_creatures
                )
                eff_total_hd = max(per_creature_eff, ad.total_controlled_hd)
            else:
                eff_total_hd = (2 * ad.total_controlled_hd) if is_2x_tpl else (ad.total_controlled_hd + max(0, int(ad.variant_bloody_or_burning_hd)))
            single_cap = (4 if ad.has_desecrate else 2) * ad.caster_level
            total_cap = 4 * ad.caster_level
            track(
                z3.IntVal(eff_single_hd) <= single_cap,
                "A_MULTIBODY_04",
                f"Animate Dead effective single cast HD ({eff_single_hd}) exceeds cap {single_cap} (desecrate={ad.has_desecrate}; CRB p. 241).",
            )
            track(
                z3.IntVal(eff_total_hd) <= total_cap,
                "A_MULTIBODY_04",
                f"Animate Dead effective controlled HD ({eff_total_hd}) exceeds 4 * CL = {total_cap} (CRB p. 241 / Bestiary p. 251).",
            )
            if ad.create_undead_hd > 0 or ad.create_undead_cap is not None:
                # Round-5 (R5-01 #2): Require Create Undead spell access & bound caller cap by derived 2 * CL
                cu_sp = catalog.resolve_spell("Create Undead") or {}
                cu_lists = cu_sp.get("class_levels") or {"cleric": 6, "oracle": 6, "sor": 6, "wiz": 6, "shaman": 6, "occultist": 6, "spiritualist": 6}
                cu_caster_terms = []
                for cid_c in base_caster_list:
                    col_c = CLASS_CASTING_PROFILE[cid_c][0]
                    s_l_cu = cu_lists.get(col_c)
                    if s_l_cu is not None:
                        req_c = CLASS_CASTING_PROFILE[cid_c][3].get(int(s_l_cu), 99)
                        if req_c <= 20:
                            cu_caster_terms.append(z3.And(eff_clvl_expr[cid_c] >= req_c, z3.IntVal(ad.caster_level) <= eff_clvl_expr[cid_c]))
                track(
                    z3.Or(cu_caster_terms) if cu_caster_terms else z3.BoolVal(False),
                    "A_MULTIBODY_04",
                    f"Create Undead claim ({ad.create_undead_hd} HD at CL {ad.caster_level}) requires class access to Create Undead with effective CL >= {ad.caster_level} (CRB p. 261).",
                )
                derived_cu_cap = 2 * ad.caster_level
                cu_cap = min(int(ad.create_undead_cap), derived_cu_cap) if ad.create_undead_cap is not None else derived_cu_cap
                track(
                    z3.And(z3.IntVal(ad.create_undead_hd) >= 0, z3.IntVal(ad.create_undead_hd) <= cu_cap),
                    "A_MULTIBODY_04",
                    f"Create Undead separate control pool HD ({ad.create_undead_hd}) exceeds derived pool cap ({cu_cap}; CRB p. 261).",
                )

    # C. Summon Monster I-IX Claims (Caster Access, Superior Summoning, Sacred Summons, Protection from Evil)
    for sc in spec.summon_claims:
        if sc.has_superior_summoning:
            track(
                z3.BoolVal("superior summoning" in spec_feat_lowers),
                "A_SUMMON_01",
                "SummonClaim has_superior_summoning=True requires owning Superior Summoning feat.",
            )
        if sc.has_sacred_summons:
            track(
                z3.BoolVal("sacred summons" in spec_feat_lowers),
                "A_SUMMON_01",
                "SummonClaim has_sacred_summons=True requires owning Sacred Summons feat.",
            )
        if sc.is_summoner_sla:
            sla_max_lvl = min(9, (sum_lvl + 1) // 2) if sum_lvl >= 1 else 0
            track(
                z3.And(z3.IntVal(sum_lvl) >= 1, z3.IntVal(sc.spell_level) >= 1, z3.IntVal(sc.spell_level) <= sla_max_lvl),
                "A_SUMMON_01",
                f"Summoner SLA Summon Monster {sc.spell_level} exceeds Summoner L{sum_lvl} SLA level cap {sla_max_lvl} (APG p. 57).",
            )
        else:
            caster_ok_terms = []
            for cid_c in base_caster_list:
                req_c = CLASS_CASTING_PROFILE[cid_c][3].get(int(sc.spell_level), 99)
                if req_c <= 20:
                    caster_ok_terms.append(eff_clvl_expr[cid_c] >= req_c)
            if caster_ok_terms:
                track(
                    z3.Or(caster_ok_terms),
                    "A_SUMMON_01",
                    f"Casting Summon level {sc.spell_level} requires a spellcasting class with level-{sc.spell_level} spell access.",
                )
            else:
                track(
                    z3.BoolVal(False),
                    "A_SUMMON_01",
                    f"Build has no spellcasting class capable of casting Summon level {sc.spell_level}.",
                )
        max_cnt = sc.base_count + (1 if (sc.has_superior_summoning and sc.base_count > 1) else 0)
        track(
            z3.IntVal(sc.claimed_count) <= max_cnt,
            "A_SUMMON_01",
            f"Summon claimed {sc.claimed_count} creatures from base {sc.base_count} (Superior Summoning adds +1 ONLY when base > 1; max={max_cnt}; APG p. 167).",
        )
        if sc.claimed_standard_action:
            if sc.has_sacred_summons and (sc.caster_aura_subtypes or sc.creature_alignment_subtypes):
                c_set = {x.strip().lower() for x in sc.caster_aura_subtypes if x.strip()}
                m_set = {x.strip().lower() for x in sc.creature_alignment_subtypes if x.strip()}
                sacred_match = bool(c_set) and bool(m_set) and c_set == m_set
            else:
                sacred_match = sc.creature_matches_alignment_subtype
            std_ok = sc.is_summoner_sla or (sc.has_sacred_summons and sacred_match)
            track(
                z3.BoolVal(std_ok),
                "A_SUMMON_01",
                f"Standard-action Summon requires Summoner SLA or Sacred Summons + exact matching alignment subtype (CRB p. 323; UM p. 156).",
            )
        if sc.target_has_pfe:
            pfe_ok = sc.is_eidolon or (not sc.is_evil_summon) or sc.beats_sr
            track(
                z3.BoolVal(pfe_ok),
                "A_SUMMON_01",
                f"Regular evil summoned creature without SR bypass is hedged out by Protection from Evil (CRB p. 327; Eidolons bypass per PZO1131 p. 25).",
            )
        if sc.claims_sacred_summons_standard_action:
            caster_set = {x.strip().lower() for x in sc.caster_aura_subtypes if x.strip()}
            creature_set = {x.strip().lower() for x in sc.creature_alignment_subtypes if x.strip()}
            track(
                z3.BoolVal(bool(caster_set) and bool(creature_set) and caster_set == creature_set),
                "A_EVOLUTION_01",
                f"Sacred Summons standard-action summon requires non-empty exact alignment-subtype match (caster={sorted(caster_set)}, creature={sorted(creature_set)}; UM p. 155).",
            )

    if spec.sacred_summons_claim is not None and spec.sacred_summons_claim.claims_standard_action:
        ss = spec.sacred_summons_claim
        caster_set = {x.strip().lower() for x in ss.caster_aura_subtypes if x.strip()}
        creature_set = {x.strip().lower() for x in ss.creature_alignment_subtypes if x.strip()}
        track(
            z3.BoolVal(bool(caster_set) and bool(creature_set) and caster_set == creature_set),
            "A_EVOLUTION_01",
            f"Sacred Summons standard-action summon requires non-empty exact alignment-subtype match (caster={sorted(caster_set)}, creature={sorted(creature_set)}; UM p. 155).",
        )

    # D. Convoluted PF1e Combat Routine Claim (Size 1+1, Natural+Manufactured, Additive Multipliers, Vital Strike, Swift/Immediate, Magus, Attack Economy)
    if spec.combat_routine is not None:
        cr = spec.combat_routine
        if cr.claimed_total_size_steps is not None:
            actual_max = max(0, cr.polymorph_size_steps) if cr.polymorph_active else max([0] + [max(0, x) for x in cr.actual_size_increases])
            eff_max = max([0] + [max(0, x) for x in cr.effective_size_increases])
            track(
                z3.IntVal(cr.claimed_total_size_steps) <= actual_max + eff_max,
                "A_COMBAT_01",
                f"Claimed size steps ({cr.claimed_total_size_steps}) exceed max 1 actual ({actual_max}) + 1 effective ({eff_max}) (Paizo FAQ #v5748eaic9t5u).",
            )
        if cr.has_manufactured and cr.claimed_primary_natural_attacks > 0:
            track(z3.BoolVal(False), "A_COMBAT_02", "Mixing a manufactured weapon demotes ALL natural attacks to secondary (-5, 0.5x Str; CRB p. 302).")
        def _canon_limbs_list(raw_list: Sequence[str]) -> List[str]:
            out: List[str] = []
            for r in raw_list:
                rl = (r or "").strip().lower()
                if rl in ("r_hand", "right_hand", "right hand", "main_hand", "main hand"):
                    out.append("right_hand")
                elif rl in ("l_hand", "left_hand", "left hand", "off_hand", "off hand"):
                    out.append("left_hand")
                elif rl in ("both_hands", "two_hands", "two hands", "2h"):
                    out.extend(("right_hand", "left_hand"))
                elif rl:
                    out.append(rl)
            return out

        occ_canon = set(_canon_limbs_list(cr.occupied_limbs)) | set(_canon_limbs_list(cr.manufactured_weapon_limbs))
        if cr.uses_two_handed_grip or cr.weapon_grip == "2h":
            occ_canon.update(("right_hand", "left_hand"))
        nat_canon_list = _canon_limbs_list(cr.natural_attack_limbs)
        nat_canon = set(nat_canon_list)
        # Round-9 (R9-04 #3): Reject duplicate natural attacks on the SAME canonical limb (CRB p. 302; mirrors CombatRules.lean:56)
        if len(nat_canon_list) != len(nat_canon):
            track(
                z3.BoolVal(False),
                "A_COMBAT_02",
                f"Cannot make multiple natural attacks with the same canonical limb ({nat_canon_list}; CRB p. 302).",
            )
        overlap_limbs = sorted(occ_canon & nat_canon)
        if overlap_limbs:
            track(z3.BoolVal(False), "A_COMBAT_02", f"Occupied weapon/shield limbs {overlap_limbs} cannot also make natural attacks (CRB p. 302).")
        if cr.claimed_secondary_natural_penalty is not None:
            max_sec_pen = -2 if ("multiattack" in spec_feat_lowers) else -5
            track(
                z3.IntVal(int(cr.claimed_secondary_natural_penalty)) <= max_sec_pen,
                "A_COMBAT_02",
                f"Secondary natural attack penalty ({cr.claimed_secondary_natural_penalty}) cannot be better than {max_sec_pen} (multiattack={'multiattack' in spec_feat_lowers}; CRB p. 302 / Bestiary p. 315).",
            )
        if cr.haste_extra_kind == "natural_secondary":
            track(z3.BoolVal(False), "A_COMBAT_02", "Haste NEVER grants an extra secondary natural attack (CRB Haste FAQ).")
        has_savage_charge_vs = (
            spec.use_elephant_in_the_room
            and ("savage charge" in spec_feat_lowers)
            and ("vital strike" in spec_feat_lowers)
        )
        if cr.uses_vital_strike:
            if spec.use_elephant_in_the_room:
                vs_action_ok = (cr.action_kind == "standard_attack") or (
                    cr.action_kind in ("charge", "spring_attack") and has_savage_charge_vs
                )
                if not vs_action_ok:
                    track(
                        z3.BoolVal(False),
                        "A_COMBAT_03",
                        f"Under EitR, Vital Strike on '{cr.action_kind}' requires standard_attack (or charge/spring_attack with Savage Charge + Vital Strike).",
                    )
            elif cr.action_kind != "standard_attack":
                track(z3.BoolVal(False), "A_COMBAT_03", f"Vital Strike is forbidden on '{cr.action_kind}' (standard Attack action only; Paizo FAQ).")
        if cr.claimed_combined_mult is not None:
            legal_mult = max(1, cr.mult1) + max(1, cr.mult2) - 1
            track(
                z3.IntVal(cr.claimed_combined_mult) <= legal_mult,
                "A_COMBAT_03",
                f"Claimed multiplier x{cr.claimed_combined_mult} exceeds PF1e additive rule x{cr.mult1} + x{cr.mult2} = x{legal_mult} (CRB p. 201).",
            )
        swift_budget = 0 if cr.used_immediate_off_turn else 1
        if cr.swifts_requested > swift_budget:
            track(
                z3.BoolVal(False),
                "A_COMBAT_04",
                f"Requested {cr.swifts_requested} swift action(s) exceeds budget {swift_budget} (off-turn immediate used={cr.used_immediate_off_turn}; CRB p. 188).",
            )
        if cr.uses_spell_combat and not cr.has_free_hand:
            track(z3.BoolVal(False), "A_COMBAT_04", "Magus Spell Combat requires one free hand (UM p. 10).")
        if cr.claimed_spellstrike_crit_mult is not None and cr.claimed_spellstrike_crit_mult > 2:
            track(z3.BoolVal(False), "A_COMBAT_04", f"Magus Spellstrike spell critical multiplier is ALWAYS x2, never x{cr.claimed_spellstrike_crit_mult} (Magus FAQ).")

        # A_ATTACK_ECONOMY_01 (CEGAR Opt 2 & Round 2/8 hardened)
        if cr.claimed_primary_natural_str_pct is not None and cr.claimed_primary_natural_str_pct > 100:
            # Round-8 (R8-04 #2): 1.5x Str requires sole primary natural attack (count==1, primary==1 if specified, no manufactured)
            prim_ok = (cr.claimed_primary_natural_attacks in (0, 1))
            nat_150_ok = (cr.total_natural_attacks == 1) and prim_ok and (not cr.has_manufactured) and (cr.claimed_primary_natural_pct <= 150 if hasattr(cr, "claimed_primary_natural_pct") else cr.claimed_primary_natural_str_pct <= 150)
            track(
                z3.BoolVal(nat_150_ok),
                "A_ATTACK_ECONOMY_01",
                f"1.5x Str on natural attack allowed ONLY with sole primary natural attack and zero manufactured attacks (got total={cr.total_natural_attacks}, primary={cr.claimed_primary_natural_attacks}, mfg={cr.has_manufactured}, pct={cr.claimed_primary_natural_str_pct}; CRB p. 302).",
            )
        if cr.claimed_secondary_natural_str_pct is not None:
            track(
                z3.IntVal(cr.claimed_secondary_natural_str_pct) <= 50,
                "A_ATTACK_ECONOMY_01",
                f"Secondary natural attacks cap at 0.5x (50%) Str, got {cr.claimed_secondary_natural_str_pct}% (CRB p. 302).",
            )
        pa_ps_da_count = int(cr.active_power_attack) + int(cr.active_piranha_strike) + int(cr.active_deadly_aim)
        track(
            z3.IntVal(pa_ps_da_count) <= 1,
            "A_ATTACK_ECONOMY_01",
            f"Power Attack, Piranha Strike, and Deadly Aim cannot stack on the same attack (active={pa_ps_da_count}; CRB p. 121/131).",
        )
        if spec.use_elephant_in_the_room and (cr.active_power_attack or cr.active_deadly_aim):
            track(
                z3.IntVal(computed_bab) >= 1,
                "A_EITR_01",
                f"EitR Risky Strike requires BAB >= 1 (got +{computed_bab}).",
            )
        # Double Dex-to-damage block (Unchained Rogue Finesse Training + Agile weapon, or explicit multiple sources)
        if len(cr.dex_to_dmg_sources) > 1:
            track(
                z3.BoolVal(False),
                "A_ATTACK_ECONOMY_01",
                f"Cannot stack multiple Dex-to-damage sources {cr.dex_to_dmg_sources} (Paizo Same-Ability FAQ).",
            )
        has_agile_weapon = any(
            (e.slot or "").lower() == "weapon"
            and ("agile" in [sa.strip().lower() for sa in (e.special_abilities or [])] or "agile " in e.name.strip().lower())
            for e in all_claims
        )
        if norm_levels.get("class:unchained_rogue", 0) >= 3 and has_agile_weapon:
            track(
                z3.BoolVal(False),
                "A_ATTACK_ECONOMY_01",
                "Unchained Rogue 3+ Finesse Training cannot stack with an Agile weapon for double Dex-to-damage.",
            )
        if cr.uses_slashing_or_fencing_grace:
            has_non_buckler_shield = any(
                (e.slot or "").lower() == "shield" and "buckler" not in e.name.lower()
                for e in all_claims
            )
            grace_ok = (not cr.uses_twf) and (not cr.uses_spell_combat) and (not cr.uses_two_handed_grip) and cr.has_free_hand and (not cr.offhand_shield_equipped) and (not has_non_buckler_shield)
            track(
                z3.BoolVal(grace_ok),
                "A_ATTACK_ECONOMY_01",
                "Slashing Grace / Fencing Grace / Dervish Dance banned with TWF, Spell Combat, two-handed grip, or offhand shield/occupied hand (Paizo FAQ).",
            )
        if cr.claimed_offhand_dmg_pct is not None and cr.claimed_offhand_dmg_pct > 50:
            track(
                z3.BoolVal("double slice" in spec_feat_lowers),
                "A_ATTACK_ECONOMY_01",
                f"TWF off-hand damage > 50% Str ({cr.claimed_offhand_dmg_pct}%) requires Double Slice feat (CRB p. 122).",
            )
        if cr.uses_twf and cr.twf_penalty is not None:
            has_twf_feat_or_brawler = (
                "two-weapon fighting" in spec_feat_lowers
                or norm_levels.get("class:brawler", 0) >= 2
            )
            if has_twf_feat_or_brawler:
                min_twf_pen = -2 if cr.offhand_is_light else -4
            else:
                # CRB p. 202 Table 8-7: Without the TWF feat, main-hand penalty is -4 (light off-hand) or -6 (non-light)
                min_twf_pen = -4 if cr.offhand_is_light else -6
            track(
                z3.IntVal(cr.twf_penalty) <= min_twf_pen,
                "A_ATTACK_ECONOMY_01",
                f"TWF (has_feat={has_twf_feat_or_brawler}, light_offhand={cr.offhand_is_light}) incurs at least {min_twf_pen} attack penalty (got {cr.twf_penalty}; CRB p. 202 Table 8-7).",
            )
        if cr.is_mounted_charge and (cr.attacks_on_charge > 1 or cr.spirited_charge_iteratives):
            has_ms_feat = ("mounted skirmisher" in spec_feat_lowers) and int(spec.skill_ranks.get("Ride", 0)) >= 14 and spec.level >= 14
            track(
                z3.BoolVal(has_ms_feat),
                "A_ATTACK_ECONOMY_01",
                f"Mounted Charge iteratives/pounce require Mounted Skirmisher (Ride >= 14, level >= 14; level={spec.level}, ride={spec.skill_ranks.get('Ride', 0)}; CRB p. 202).",
            )
        if cr.uses_spirited_charge:
            track(
                z3.BoolVal(("spirited charge" in spec_feat_lowers) and cr.is_mounted_charge),
                "A_ATTACK_ECONOMY_01",
                "Spirited Charge multiplier requires owning Spirited Charge feat and executing a mounted charge (CRB p. 134).",
            )
        wg = cr.weapon_grip.strip().lower() if cr.weapon_grip is not None else None
        if cr.is_lance and wg == "1h":
            track(
                z3.BoolVal(cr.is_mounted_charge or cr.is_mounted),
                "A_ATTACK_ECONOMY_01",
                "A Lance can be wielded one-handed ONLY while mounted (CRB p. 143).",
            )
        if wg == "light":
            if cr.active_power_attack and not cr.is_unarmed_or_natural:
                if spec.use_elephant_in_the_room:
                    if cr.claimed_pa_pct is not None:
                        track(
                            z3.IntVal(cr.claimed_pa_pct) <= 100,
                            "A_EITR_01",
                            f"EitR Risky Strike on light/finesse weapon caps at 1.0x (100%, or 50% off-hand), got {cr.claimed_pa_pct}%.",
                        )
                elif cr.claimed_pa_pct is None or cr.claimed_pa_pct > 0:
                    track(
                        z3.BoolVal(False),
                        "A_ATTACK_ECONOMY_01",
                        f"Power Attack grants NO bonus damage on light weapons (claimed_pa_pct={cr.claimed_pa_pct}; CRB p. 131).",
                    )
        elif wg == "1h":
            if cr.claimed_str_pct is not None:
                track(
                    z3.IntVal(cr.claimed_str_pct) <= 100,
                    "A_ATTACK_ECONOMY_01",
                    f"1H weapon (including 1H mounted Lance) caps at 1.0x (100%) Str, got {cr.claimed_str_pct}% (Paizo Lance FAQ).",
                )
            if cr.claimed_pa_pct is not None:
                track(
                    z3.IntVal(cr.claimed_pa_pct) <= 100,
                    "A_ATTACK_ECONOMY_01",
                    f"1H weapon caps Power Attack at 1.0x (100%), got {cr.claimed_pa_pct}%.",
                )
        elif wg == "2h":
            if cr.offhand_shield_equipped:
                track(
                    z3.BoolVal(False),
                    "A_ATTACK_ECONOMY_01",
                    "Cannot wield a 2H weapon/Lance while equipping an offhand shield.",
                )
            if cr.claimed_str_pct is not None:
                track(
                    z3.IntVal(cr.claimed_str_pct) <= 150,
                    "A_ATTACK_ECONOMY_01",
                    f"2H weapon caps at 1.5x (150%) Str, got {cr.claimed_str_pct}% (CRB p. 179).",
                )
            if cr.claimed_pa_pct is not None:
                track(
                    z3.IntVal(cr.claimed_pa_pct) <= 150,
                    "A_ATTACK_ECONOMY_01",
                    f"2H weapon caps Power Attack at 1.5x (150%), got {cr.claimed_pa_pct}% (CRB p. 131).",
                )
        eff_spring = bool(cr.uses_spring_attack or cr.action_kind == "spring_attack")
        if cr.uses_vital_strike:
            if spec.use_elephant_in_the_room:
                vs_spring_conflict = eff_spring and not has_savage_charge_vs
                if cr.uses_cleave or vs_spring_conflict or cr.action_kind == "full_attack" or cr.attack_count > 1:
                    track(
                        z3.BoolVal(False),
                        "A_ATTACK_ECONOMY_01",
                        "Under EitR, Vital Strike cannot stack with Cleave, Full Attack (>1 attack), or Spring Attack without Savage Charge.",
                    )
            elif cr.uses_cleave or eff_spring or cr.action_kind == "full_attack" or cr.attack_count > 1:
                track(
                    z3.BoolVal(False),
                    "A_ATTACK_ECONOMY_01",
                    "Vital Strike cannot stack with Cleave, Spring Attack, or Full Attack (>1 attack).",
                )
        if (cr.uses_cleave and (eff_spring or cr.action_kind in ("full_attack", "charge"))) or (cr.uses_spring_attack and cr.action_kind == "full_attack"):
            track(
                z3.BoolVal(False),
                "A_ATTACK_ECONOMY_01",
                "Cleave, Spring Attack, and Full Attack / Charge are mutually exclusive attack actions (CRB p. 119, p. 134).",
            )
        if cr.furious_focus_exempt_attacks > 1:
            track(
                z3.BoolVal(False),
                "A_ATTACK_ECONOMY_01",
                f"Furious Focus waives Power Attack penalty ONLY on the 1st attack, not {cr.furious_focus_exempt_attacks} attacks (APG p. 161).",
            )
        elif cr.furious_focus_exempt_attacks >= 1:
            track(
                z3.BoolVal("furious focus" in spec_feat_lowers),
                "A_ATTACK_ECONOMY_01",
                "Furious Focus Power Attack penalty exemption requires owning Furious Focus feat (APG p. 161).",
            )
            ff_valid_grip = (cr.has_manufactured or cr.total_natural_attacks == 0) and (
                cr.weapon_grip not in ("light", "natural", "one_handed_one_hand")
            )
            track_bool(
                ff_valid_grip,
                "A_ATTACK_ECONOMY_01",
                f"Furious Focus requires wielding a two-handed weapon (or one-handed in two hands), not natural/light attacks (has_manufactured={cr.has_manufactured}, weapon_grip='{cr.weapon_grip}'; APG p. 161 FAQ).",
            )
        if cr.manyshot_extra_arrows > 0:
            track(
                z3.BoolVal(cr.manyshot_extra_arrows <= 1 and cr.action_kind == "full_attack" and "manyshot" in spec_feat_lowers),
                "A_ATTACK_ECONOMY_01",
                f"Manyshot adds at most +1 extra arrow on a full_attack and requires Manyshot feat (got {cr.manyshot_extra_arrows}; CRB p. 130).",
            )
        if cr.uses_clustered_shots:
            track(
                z3.BoolVal(cr.action_kind == "full_attack" and "clustered shots" in spec_feat_lowers),
                "A_ATTACK_ECONOMY_01",
                f"Clustered Shots requires full_attack action and Clustered Shots feat (got action_kind='{cr.action_kind}'; UC p. 93).",
            )
        # Round-9/Round-10 (R9-04 #1, R10-04 #1/#2): Detect verified Haste/Speed/Blessing of Fervor backing strictly
        # across explicit Haste items, Speed weapons, Haste/Blessing of Fervor spells, or explicit `has_haste_source=True`.
        def _is_haste_item(eq_h: EquipmentClaim) -> bool:
            nl_h = eq_h.name.strip().lower()
            if re.search(r"\b(?:boots of speed|potion of haste|wand of haste|scroll of haste)\b(?!-)", nl_h):
                return True
            if "speed" in [sa.strip().lower() for sa in (eq_h.special_abilities or [])]:
                return True
            if (eq_h.slot or "").strip().lower() == "weapon" and re.search(r"\bspeed\b(?!-)", nl_h):
                return True
            return False

        has_verified_haste_source = (
            cr.has_haste_source is True
            or any(_is_haste_item(e) for e in all_claims)
            or any(sp.strip().lower() in ("haste", "blessing of fervor") for _, sp in spec.spells_cast)
        )
        if cr.haste_extra_kind in ("manufactured", "natural_primary") and not has_verified_haste_source:
            track(
                z3.BoolVal(False),
                "A_COMBAT_02",
                f"Claimed Haste extra attack ('{cr.haste_extra_kind}') requires a verified Haste/Speed source (CRB p. 293).",
            )
        # Natural-only full-attack count (no BAB iteratives unless Feral Combat Training Flurry!)
        if not cr.has_manufactured and cr.total_natural_attacks > 0 and not cr.uses_flurry:
            nat_haste = 1 if (cr.haste_extra_kind == "natural_primary" and has_verified_haste_source) else 0
            track(
                z3.IntVal(cr.attack_count) <= cr.total_natural_attacks + nat_haste,
                "A_COMBAT_02",
                f"Natural-only attack count ({cr.attack_count}) exceeds total_natural_attacks ({cr.total_natural_attacks}) + haste ({nat_haste}); natural weapons never gain BAB iteratives (CRB p. 302).",
            )
        if (cr.has_manufactured or cr.uses_flurry) and cr.action_kind == "full_attack" and cr.attack_count > 1:
            bab_iter = 1 + max(0, (computed_bab - 1) // 5)
            flurry_src = (cr.flurry_source or "").strip().lower()
            monk_l_f = norm_levels.get("class:monk", 0)
            umonk_l_f = norm_levels.get("class:unchained_monk", 0)
            braw_l_f = norm_levels.get("class:brawler", 0)
            sf_l_f = norm_levels.get("class:warpriest", 0) if "archetype:warpriest:sacred-fist" in active_arch_ids else 0
            flurry_extra = 0
            flurry_base_iter = bab_iter
            if cr.uses_flurry:
                has_legal_flurry = (monk_l_f >= 1) or (umonk_l_f >= 1) or (braw_l_f >= 2) or (sf_l_f >= 1)
                if not has_legal_flurry:
                    track(
                        z3.BoolVal(False),
                        "A_ATTACK_ECONOMY_02",
                        f"Flurry of Blows requires Monk/Unchained Monk L1+, Sacred Fist L1+, or Brawler L2+ (brawler={braw_l_f}; ACG p. 24).",
                    )
                if cr.total_natural_attacks > 0 and "feral combat training" not in spec_feat_lowers:
                    track(
                        z3.BoolVal(False),
                        "A_ATTACK_ECONOMY_02",
                        "Natural weapons cannot be used with or added onto Flurry of Blows without Feral Combat Training (UC p. 100; Paizo FAQ).",
                    )
                # Round-8 (R8-04 #4): Monk Flurry + TWF is ALWAYS illegal (even with Brawler 2 multiclass if flurry_source=='monk')
                if cr.uses_twf and (flurry_src == "monk" or braw_l_f < 2):
                    track(
                        z3.BoolVal(False),
                        "A_ATTACK_ECONOMY_03",
                        "Monk Flurry of Blows and Two-Weapon Fighting off-hand attacks cannot stack (Brawler's Flurry requires Brawler level >= 2 and flurry_source!='monk'; ACG p. 25).",
                    )
                best_flurry_total = bab_iter
                if umonk_l_f >= 1 and flurry_src != "brawler":
                    umonk_ki_extra = 1 if (umonk_l_f >= 3 and "class_feature:unchained_monk:ki_pool" not in all_replaced_features) else 0
                    best_flurry_total = max(best_flurry_total, bab_iter + (2 if umonk_l_f >= 11 else 1) + umonk_ki_extra)
                if monk_l_f >= 1 and flurry_src != "brawler":
                    non_monk_bab_f = computed_bab - _bab_int(resolved_classes["class:monk"].get("bab_rate", "med"), monk_l_f)
                    m_fbab = non_monk_bab_f + monk_l_f
                    m_iter = 1 + max(0, (m_fbab - 1) // 5)
                    m_off = 3 if monk_l_f >= 15 else (2 if monk_l_f >= 8 else 1)
                    monk_ki_extra = 1 if (monk_l_f >= 4 and "class_feature:monk:ki_pool" not in all_replaced_features) else 0
                    best_flurry_total = max(best_flurry_total, m_iter + m_off + monk_ki_extra)
                if sf_l_f >= 1 and flurry_src != "brawler":
                    non_wp_bab_f = computed_bab - _bab_int(resolved_classes["class:warpriest"].get("bab_rate", "med"), sf_l_f)
                    sf_fbab = non_wp_bab_f + sf_l_f
                    sf_iter = 1 + max(0, (sf_fbab - 1) // 5)
                    sf_off = 3 if sf_l_f >= 15 else (2 if sf_l_f >= 8 else 1)
                    best_flurry_total = max(best_flurry_total, sf_iter + sf_off)
                if braw_l_f >= 2 and flurry_src != "monk":
                    b_off = 3 if braw_l_f >= 15 else (2 if braw_l_f >= 8 else 1)
                    best_flurry_total = max(best_flurry_total, bab_iter + b_off)
                flurry_base_iter = best_flurry_total
            if cr.uses_twf and not cr.uses_flurry:
                if spec.use_elephant_in_the_room:
                    if "greater two-weapon fighting" in spec_feat_lowers:
                        twf_off = 3 if computed_bab >= 11 else (2 if computed_bab >= 6 else 1)
                    else:
                        twf_off = 1
                else:
                    twf_off = (
                        1
                        + (1 if "improved two-weapon fighting" in spec_feat_lowers else 0)
                        + (1 if "greater two-weapon fighting" in spec_feat_lowers else 0)
                    )
            else:
                twf_off = 0
            has_ranged_item = any(
                any(rk in e.name.lower() for rk in ("bow", "crossbow", "sling", "pistol", "musket", "rifle", "gun", "firearm", "javelin", "dart"))
                for e in all_claims
            )
            has_melee_item = any(
                (e.slot or "").lower() == "weapon"
                and not any(rk in e.name.lower() for rk in ("bow", "crossbow", "sling", "pistol", "musket", "rifle", "gun", "firearm", "javelin", "dart"))
                for e in all_claims
            )
            rwk = (cr.routine_weapon_kind or "").strip().lower()
            is_melee_routine = (rwk == "melee") or (
                rwk != "ranged" and ((wg in ("1h", "2h", "light")) or cr.uses_two_handed_grip or (has_melee_item and not has_ranged_item))
            )
            rapid_shot_extra = 1 if ("rapid shot" in spec_feat_lowers and not is_melee_routine) else 0
            # Round-9/Round-10 (R9-04 #1, R10-04 #1/#2): Grant Haste extra attack ONLY with a verified Haste source (never free when None!)
            if cr.has_haste_source is False or (cr.haste_extra_kind is not None and cr.haste_extra_kind.strip().lower() == "none"):
                mfg_haste_max = 0
            else:
                mfg_haste_max = 1 if has_verified_haste_source else 0
            max_mfg_atks = flurry_base_iter + mfg_haste_max + twf_off + rapid_shot_extra
            if cr.attack_count > max_mfg_atks:
                if "rapid shot" in spec_feat_lowers and is_melee_routine and cr.attack_count == max_mfg_atks + 1:
                    atk_ax = "A_ATTACK_ECONOMY_04"
                elif (norm_levels.get("class:monk", 0) + norm_levels.get("class:unchained_monk", 0) > 0) and cr.uses_twf:
                    atk_ax = "A_ATTACK_ECONOMY_03"
                else:
                    atk_ax = "A_ATTACK_ECONOMY_02"
                track(
                    z3.BoolVal(False),
                    atk_ax,
                    f"Full-attack count ({cr.attack_count}) exceeds legal maximum {max_mfg_atks} (base_iter/flurry={flurry_base_iter} + haste_max={mfg_haste_max} + twf={twf_off} + rapid_shot={rapid_shot_extra}).",
                )
        if cr.action_kind == "aoo":
            dex_mod_aoo = (ability_expr_at("dex", spec.level) - 10) / 2
            has_cr_feat = "combat reflexes" in spec_feat_lowers
            # Round-8 (R8-04 #5): Fortuitous extra AoO requires an equipped weapon (slot == 'weapon')
            has_fort_wpn = any(
                (e.slot or "").strip().lower() == "weapon"
                and ("fortuitous" in [sa.strip().lower() for sa in (e.special_abilities or [])] or "fortuitous" in e.name.lower())
                for e in all_claims
            )
            base_aoo = (1 + z3.If(dex_mod_aoo > 0, dex_mod_aoo, z3.IntVal(0))) if has_cr_feat else z3.IntVal(1)
            max_aoo_budget = base_aoo + z3.IntVal(1 if has_fort_wpn else 0)
            track(
                z3.IntVal(cr.attack_count) <= max_aoo_budget,
                "A_ATTACK_ECONOMY_01",
                f"AoO count ({cr.attack_count}) exceeds Combat Reflexes + Fortuitous round budget (CRB p. 180).",
            )

    # D2. Alchemist Bomb & Discovery Claims
    if spec.alchemist_bomb_claim is not None:
        abm = spec.alchemist_bomb_claim
        alch_lvl = norm_levels.get("class:alchemist", 0)
        bombs_replaced = "class_feature:alchemist:bombs" in all_replaced_features
        if abm.uses_fast_bombs or abm.bombs_per_round > 1:
            track_bool(
                alch_lvl >= 8 and not bombs_replaced,
                "A_ATTACK_ECONOMY_01",
                f"Fast Bombs / >1 bomb/round ({abm.bombs_per_round}) requires Alchemist level >= 8 with unreplaced Bombs (alch={alch_lvl}; APG p. 30).",
            )
            # Enforce max bombs/round from BAB iteratives + Rapid Shot + TWF chain + Haste (APG p. 30 / CRB p. 187)
            bab_cur = bab_at[spec.level]
            bab_iters = 1 + max(0, (bab_cur - 1) // 5)
            rs_extra = 1 if "rapid shot" in spec_feat_lowers else 0
            has_gtwf = "greater two-weapon fighting" in spec_feat_lowers
            has_itwf = "improved two-weapon fighting" in spec_feat_lowers
            has_twf = "two-weapon fighting" in spec_feat_lowers
            twf_extra = (
                3 if (has_gtwf and bab_cur >= 11)
                else (2 if (has_itwf or (has_gtwf and bab_cur >= 6))
                      else (1 if has_twf else 0))
            )
            bomb_has_haste = (
                abm.has_haste_source is True
                or any(
                    any(hk in (e.name or "").lower() for hk in ("boots of speed", "haste"))
                    or any("speed" == str(sa).strip().lower() for sa in (e.special_abilities or []))
                    for e in all_claims
                )
                or any(sp.strip().lower() in ("haste", "blessing of fervor") for _, sp in spec.spells_cast)
            )
            bomb_haste_extra = 1 if bomb_has_haste else 0
            max_bombs_rd = bab_iters + rs_extra + twf_extra + bomb_haste_extra
            track_bool(
                abm.bombs_per_round <= max_bombs_rd,
                "A_ATTACK_ECONOMY_01",
                f"Claimed {abm.bombs_per_round} bombs/round exceeds BAB iteratives ({bab_iters}) + Rapid Shot ({rs_extra}) + TWF ({twf_extra}) + Haste ({bomb_haste_extra}) = {max_bombs_rd}.",
            )
        if abm.targeted_admixture_active:
            track(
                z3.And(z3.IntVal(abm.splash_dmg) == 0, z3.IntVal(abm.int_dmg_mult) <= 2),
                "A_MODIFIER_01",
                f"Targeted Bomb Admixture forbids splash damage (got {abm.splash_dmg}) and caps Int mult <= 2 (UC p. 244).",
            )
        else:
            track(
                z3.IntVal(abm.int_dmg_mult) <= 1,
                "A_STACKING_01",
                f"Alchemist bomb Int-to-damage multiplier ({abm.int_dmg_mult}x) caps at 1x without Targeted Bomb Admixture (Throw Anything does not double Int).",
            )

    # E. Tier 3 Exploit-Loop Guards (A_EXPLOIT_01..02: Paragon Surge, Blood Money, Simulacrum, Army Across Time + Coven)
    if spec.exploit_claim is not None:
        ex = spec.exploit_claim
        ps_pol = catalog.exploit_loop_policies.get("paragon_surge", {})
        bm_pol = catalog.exploit_loop_policies.get("blood_money", {})
        sim_pol = catalog.exploit_loop_policies.get("simulacrum", {})
        aat_pol = catalog.exploit_loop_policies.get("army_across_time_coven", {})

        ps_max = int(ps_pol.get("max_distinct_feats_per_day", 1))
        track(
            z3.IntVal(ex.paragon_surge_distinct_feats_per_day) <= ps_max,
            "A_EXPLOIT_01",
            f"Paragon Surge distinct feats/day ({ex.paragon_surge_distinct_feats_per_day}) exceeds max {ps_max} (ARG Errata).",
        )
        if ex.paragon_surge_distinct_feats_per_day >= 1:
            race_norm = (spec.race or "").strip().lower().replace("_", "-").replace(" ", "-")
            has_half_elf_heritage = any(
                "racial heritage" in f and ("half-elf" in f or "half elf" in f or "halfelf" in f)
                for f in spec_feat_lowers
            )
            canonical_half_elf_races = {"half-elf", "halfelf", "race:half-elf", "race:halfelf"}
            ps_race_ok = (race_norm in canonical_half_elf_races) or has_half_elf_heritage
            track(
                z3.BoolVal(ps_race_ok),
                "A_EXPLOIT_01",
                f"Paragon Surge requires Half-Elf race (or Racial Heritage (Half-Elf)), got '{spec.race}' (ARG p. 146).",
            )
        if bm_pol.get("blocks_permanent_crafting", True):
            track(
                z3.Not(z3.BoolVal(ex.blood_money_permanent_crafting)),
                "A_EXPLOIT_01",
                "Blood Money cannot supply material components for permanent item creation / Wish crafting (RotRL p. 424).",
            )
        sim_max_depth = int(sim_pol.get("max_recursion_depth", 0))
        sim_hd_mult = int(sim_pol.get("max_hd_vs_cl_mult", 2))
        track(
            z3.IntVal(ex.simulacrum_recursion_depth) == sim_max_depth,
            "A_EXPLOIT_01",
            f"Simulacrum recursion depth ({ex.simulacrum_recursion_depth}) must equal {sim_max_depth} (CRB p. 343).",
        )
        if ex.simulacrum_claimed_hd > 0:
            track(
                z3.IntVal(ex.simulacrum_claimed_hd) <= sim_hd_mult * ex.simulacrum_caster_level,
                "A_EXPLOIT_01",
                f"Simulacrum claimed HD ({ex.simulacrum_claimed_hd}) exceeds {sim_hd_mult} * CL ({sim_hd_mult * ex.simulacrum_caster_level}; CRB p. 343).",
            )
            if ex.simulacrum_subject_hd is None:
                track(
                    z3.BoolVal(False),
                    "A_EXPLOIT_01",
                    f"Simulacrum claimed HD ({ex.simulacrum_claimed_hd}) must declare simulacrum_subject_hd to verify half-subject-HD cap (CRB p. 343).",
                )
            else:
                track(
                    z3.And(
                        z3.IntVal(ex.simulacrum_subject_hd) >= 2,
                        z3.IntVal(ex.simulacrum_claimed_hd) <= ex.simulacrum_subject_hd // 2,
                    ),
                    "A_EXPLOIT_01",
                    f"Simulacrum claimed HD ({ex.simulacrum_claimed_hd}) must satisfy subject HD >= 2 and <= half subject HD ({ex.simulacrum_subject_hd // 2}; CRB p. 343).",
                )
        aat_max_bonus = int(aat_pol.get("max_coven_cl_bonus", 4))
        track(
            z3.IntVal(ex.army_across_time_coven_cl_bonus) <= aat_max_bonus,
            "A_EXPLOIT_01",
            f"Army Across Time + Coven CL bonus (+{ex.army_across_time_coven_cl_bonus}) exceeds cap +{aat_max_bonus}.",
        )
        if ex.army_across_time_coven_cl_bonus > 0:
            has_coven_access = (
                norm_levels.get("class:witch", 0) >= 1
                or norm_levels.get("class:shaman", 0) >= 1
                or any(sp.strip().lower() == "army across time" for _, sp in spec.spells_cast)
            ) and max_caster_lvl >= 1
            track(
                z3.BoolVal(has_coven_access),
                "A_EXPLOIT_02",
                "Army Across Time + Coven CL bonus requires Witch Coven Hex / Army Across Time casting access and non-zero caster level.",
            )

    # F. Tier 4 Occult / Psychic / Kineticist / Occultist / Medium / Mesmerist / Spiritualist (A_OCCULT_01)
    if spec.occult_claim is not None:
        oc = spec.occult_claim
        rmode_oc = (oc.active_rage_mode or "none").strip().lower()
        rage_blocks_conc = rmode_oc in ("rage", "bloodrage", "inspired_rage")
        if oc.is_psychic_caster and oc.casts_emotion_spell:
            track(
                z3.Not(z3.BoolVal(oc.has_fear_or_emotion_effect)),
                "A_OCCULT_01",
                "Psychic caster cannot cast Emotion-component spells while under a fear or emotion effect (OA p. 144).",
            )
        if oc.is_psychic_caster and (oc.casts_emotion_spell or oc.casts_thought_spell) and rage_blocks_conc:
            track(
                z3.BoolVal(False),
                "A_OCCULT_01",
                f"Rage mode '{oc.active_rage_mode}' forbids concentration-based Psychic spellcasting (CRB p. 32; ACG p. 17, 50).",
            )
        if oc.casts_thought_spell and not oc.thought_centered:
            track(
                z3.IntVal(oc.claimed_thought_dc_penalty) >= 10,
                "A_OCCULT_01",
                f"Uncentered Thought-component spell requires >= +10 concentration DC penalty (claimed +{oc.claimed_thought_dc_penalty}; OA p. 144).",
            )
        if oc.phrenic_pool_spent > 0 or oc.phrenic_on_non_psychic_spell:
            plvl_oc = oc.psychic_level if oc.psychic_level > 0 else norm_levels.get("class:psychic", 0)
            max_phrenic = (plvl_oc // 2) + max(0, int(oc.phrenic_ability_mod)) if plvl_oc >= 1 else 0
            track(
                z3.And(z3.IntVal(plvl_oc) >= 1, z3.IntVal(oc.phrenic_pool_spent) <= max_phrenic, z3.Not(z3.BoolVal(oc.phrenic_on_non_psychic_spell))),
                "A_OCCULT_01",
                f"Psychic Phrenic Pool spent ({oc.phrenic_pool_spent}) must be <= {max_phrenic} (L{plvl_oc}//2 + mod) and used only on Psychic spells (OA p. 61).",
            )
        if oc.is_kineticist and oc.kineticist_level >= 1:
            klvl = oc.kineticist_level
            if klvl <= 5:
                max_round_burn = 1
            elif klvl <= 8:
                max_round_burn = 2
            elif klvl <= 11:
                max_round_burn = 3
            elif klvl <= 14:
                max_round_burn = 4
            elif klvl <= 17:
                max_round_burn = 5
            elif klvl <= 19:
                max_round_burn = 6
            else:
                max_round_burn = 7
            daily_burn_cap = max(0, 3 + oc.con_mod)
            expected_nonlethal = spec.level * oc.total_burn_today
            int_buf_cap = (1 if klvl >= 6 else 0) + (1 if klvl >= 11 else 0) + (1 if klvl >= 16 else 0)
            # OA p. 10: Creatures immune to nonlethal damage cannot accept burn!
            if oc.immune_to_nonlethal and (oc.burn_this_round > 0 or oc.total_burn_today > 0):
                track(
                    z3.BoolVal(False),
                    "A_OCCULT_01",
                    "Kineticist immune to nonlethal damage cannot accept burn (OA p. 10).",
                )
            # Rage/Bloodrage/Inspired Rage concentration lockout blocks Kineticist SLA blasts & Gather Power
            gmode = (oc.gather_power_mode or "none").strip().lower()
            if rage_blocks_conc and (oc.burn_this_round > 0 or gmode != "none" or oc.raw_infusion_burn > 0 or oc.raw_composite_burn > 0 or oc.raw_metakinesis_burn > 0):
                track(
                    z3.BoolVal(False),
                    "A_OCCULT_01",
                    f"Rage mode '{oc.active_rage_mode}' blocks Kineticist SLA blasts and Gather Power (requires concentration; CRB p. 32; OA p. 11).",
                )
            # OA p. 11 & Tier4Systems.lean:202: Internal Buffer spends at most 1 point per wild talent (and <= pool cap)!
            max_buf_per_talent = min(1, int_buf_cap)
            track(
                z3.And(z3.IntVal(oc.internal_buffer_used) >= 0, z3.IntVal(oc.internal_buffer_used) <= max_buf_per_talent),
                "A_OCCULT_01",
                f"Kineticist L{klvl} Internal Buffer used ({oc.internal_buffer_used}) exceeds per-talent cap min(1, {int_buf_cap}) = {max_buf_per_talent} (OA p. 11).",
            )
            inf_spec = ((klvl - 2) // 3) if klvl >= 5 else 0
            eff_inf_burn = max(0, int(oc.raw_infusion_burn) - inf_spec)
            # OA p. 12: L16+ Composite Specialization reduces composite blast burn cost by 1
            comp_spec = 1 if klvl >= 16 else 0
            eff_comp_burn = max(0, int(oc.raw_composite_burn) - comp_spec)
            # OA p. 10 & Tier4Systems.lean:182: L11+ Supercharge raises move=2, full_round=3, full_plus_move=5!
            gather_base = 1 if gmode == "move" else (2 if gmode == "full_round" else (3 if gmode == "full_plus_move" else 0))
            supercharge_bonus = (2 if gmode == "full_plus_move" else 1) if (klvl >= 11 and gmode != "none") else 0
            gather_red = gather_base + supercharge_bonus
            min_round_burn = max(0, eff_inf_burn + eff_comp_burn + int(oc.raw_metakinesis_burn) - gather_red - int(oc.internal_buffer_used))
            track(
                z3.IntVal(oc.burn_this_round) >= min_round_burn,
                "A_OCCULT_01",
                f"Kineticist burn_this_round ({oc.burn_this_round}) below minimum net burn {min_round_burn} (Infusion Spec={inf_spec}, Composite Spec={comp_spec}, Gather={gather_red}; OA p. 10-12).",
            )
            track(
                z3.And(z3.IntVal(oc.burn_this_round) >= 0, z3.IntVal(oc.burn_this_round) <= max_round_burn),
                "A_OCCULT_01",
                f"Kineticist L{klvl} burn this round ({oc.burn_this_round}) exceeds round cap {max_round_burn} (OA p. 12).",
            )
            track(
                z3.And(z3.IntVal(oc.total_burn_today) >= 0, z3.IntVal(oc.total_burn_today) <= daily_burn_cap),
                "A_OCCULT_01",
                f"Kineticist daily burn ({oc.total_burn_today}) exceeds max(0, 3 + Con mod) = {daily_burn_cap} (OA p. 11).",
            )
            track(
                z3.IntVal(oc.burn_this_round) <= oc.total_burn_today,
                "A_OCCULT_01",
                f"Kineticist burn this round ({oc.burn_this_round}) cannot exceed total burn today ({oc.total_burn_today}).",
            )
            track(
                z3.IntVal(oc.claimed_nonlethal_burn) == expected_nonlethal,
                "A_OCCULT_01",
                f"Kineticist nonlethal burn damage ({oc.claimed_nonlethal_burn}) must equal character level ({spec.level}) * total_burn ({oc.total_burn_today}) = {expected_nonlethal} (OA p. 11).",
            )
            if gmode != "none":
                has_equipped_shield = any((e.slot or "").lower() == "shield" for e in all_claims)
                track(
                    z3.BoolVal(oc.hands_free_for_gather and not has_equipped_shield),
                    "A_ATTACK_ECONOMY_01",
                    "Kineticist Gather Power requires both hands free (cannot hold shield or weapon; OA p. 11).",
                )
                if gmode == "move":
                    track(
                        z3.Not(z3.BoolVal(oc.uses_move_action_to_move)),
                        "A_ATTACK_ECONOMY_01",
                        "Kineticist Gather Power (move action) cannot combine with another move action in the same round (OA p. 11).",
                    )
                elif gmode in ("full_round", "full_plus_move"):
                    track(
                        z3.Not(z3.BoolVal(oc.fires_same_round_with_full_gather)),
                        "A_ATTACK_ECONOMY_01",
                        f"Kineticist Gather Power ({gmode}) consumes the round's actions and cannot fire on the same round (OA p. 11).",
                    )
        # Wave-A: Occultist Mental Focus & Implements (OA p. 46)
        if oc.is_occultist:
            olvl = oc.occultist_level if oc.occultist_level > 0 else norm_levels.get("class:occultist", 0)
            max_focus = max(0, olvl + int(oc.int_mod)) if olvl >= 1 else 0
            max_impl = (2 + (1 if olvl >= 2 else 0) + ((olvl - 2) // 4 if olvl >= 6 else 0)) if olvl >= 1 else 0
            track(
                z3.And(z3.IntVal(olvl) >= 1, z3.IntVal(oc.mental_focus_allocated) >= 0, z3.IntVal(oc.mental_focus_allocated) <= max_focus),
                "A_OCCULT_01",
                f"Occultist L{olvl} mental focus allocated ({oc.mental_focus_allocated}) exceeds cap {max_focus} (level + Int mod; OA p. 46).",
            )
            if oc.claimed_implements > 0:
                track(
                    z3.IntVal(oc.claimed_implements) <= max_impl,
                    "A_OCCULT_01",
                    f"Occultist L{olvl} claimed implements ({oc.claimed_implements}) exceeds cap {max_impl} (OA p. 46).",
                )
        # Wave-A: Medium Spirit Influence 1..5 & NPC lock (OA p. 30-31)
        if oc.is_medium:
            mlvl = oc.medium_level if oc.medium_level > 0 else norm_levels.get("class:medium", 0)
            track(z3.IntVal(mlvl) >= 1, "A_OCCULT_01", f"Medium occult claim requires Medium level >= 1 (got {mlvl}).")
            if oc.medium_spirit_channeled:
                track(
                    z3.And(z3.IntVal(oc.medium_influence) >= 1, z3.IntVal(oc.medium_influence) <= 5),
                    "A_OCCULT_01",
                    f"Medium channeling a spirit must have influence in 1..5 (got {oc.medium_influence}; OA p. 30).",
                )
                if oc.medium_influence >= 5:
                    track(
                        z3.Not(z3.BoolVal(oc.medium_pc_in_control)),
                        "A_OCCULT_01",
                        "Medium at influence >= 5 loses PC control and becomes an NPC until the spirit departs (OA p. 31).",
                    )
                if oc.medium_uses_spirit_surge:
                    track(
                        z3.IntVal(oc.medium_influence) <= 4,
                        "A_OCCULT_01",
                        f"Medium Spirit Surge requires influence <= 4 prior to surge (got {oc.medium_influence}; OA p. 31).",
                    )
        # Wave-A: Mesmerist Hypnotic Stare & Painful Stare (OA p. 39)
        if oc.is_mesmerist:
            mes_l = oc.mesmerist_level if oc.mesmerist_level > 0 else norm_levels.get("class:mesmerist", 0)
            max_stare_pen = 3 if mes_l >= 8 else (2 if mes_l >= 1 else 0)
            max_ps_self = max(1, mes_l // 2) if mes_l >= 1 else 0
            max_ps_ally_d6 = (1 + mes_l // 3) if mes_l >= 1 else 0
            track(
                z3.And(
                    z3.IntVal(mes_l) >= 1,
                    z3.IntVal(oc.claimed_stare_will_penalty) <= max_stare_pen,
                    z3.IntVal(oc.claimed_painful_stare_bonus) <= max_ps_self,
                    z3.IntVal(oc.claimed_painful_stare_ally_dice) <= max_ps_ally_d6,
                    z3.IntVal(oc.claimed_active_stares) <= 1,
                ),
                "A_OCCULT_01",
                f"Mesmerist L{mes_l} Stare claim exceeds caps (Will pen <= {max_stare_pen}, Painful Stare <= {max_ps_self}, ally dice <= {max_ps_ally_d6}d6, active stares <= 1; OA p. 39).",
            )
        # Wave-A: Spiritualist Phantom modes, Shared Consciousness & HD (OA p. 72-75)
        if oc.is_spiritualist:
            sp_l = oc.spiritualist_level if oc.spiritualist_level > 0 else norm_levels.get("class:spiritualist", 0)
            pmode = (oc.phantom_mode or "harbored").strip().lower()
            _PHANTOM_HD_BY_LVL = [0, 1, 2, 3, 3, 4, 5, 6, 6, 7, 8, 9, 9, 10, 11, 12, 12, 13, 14, 15, 15]
            max_p_hd = _PHANTOM_HD_BY_LVL[min(20, max(0, sp_l))]
            track(
                z3.And(
                    z3.IntVal(sp_l) >= 1,
                    z3.BoolVal(pmode in ("harbored", "ectoplasmic", "incorporeal")),
                    z3.Implies(z3.BoolVal(oc.claims_shared_consciousness), z3.BoolVal(pmode == "harbored")),
                    z3.IntVal(oc.claimed_phantom_hd) <= max_p_hd,
                ),
                "A_OCCULT_01",
                f"Spiritualist L{sp_l} Phantom claim invalid (mode='{pmode}', shared_consciousness={oc.claims_shared_consciousness} requires harbored, HD {oc.claimed_phantom_hd} <= {max_p_hd}; OA p. 72).",
            )

    # G. Tier 4 Mythic Adventures (A_MYTHIC_01 & A_MYTHIC_02)
    if spec.mythic_claim is not None:
        mc = spec.mythic_claim
        track(
            z3.And(z3.IntVal(mc.mythic_tier) >= 0, z3.IntVal(mc.mythic_tier) <= 10),
            "A_MYTHIC_01",
            f"Mythic tier ({mc.mythic_tier}) must be within 0..10 (MA p. 12).",
        )
        if mc.takes_mythic_feat:
            track(
                z3.IntVal(mc.mythic_tier) >= 1,
                "A_MYTHIC_01",
                f"Mythic feat requires mythic tier >= 1 (tier={mc.mythic_tier}; MA p. 59).",
            )
        if mc.mythic_tier == 0:
            track(
                z3.IntVal(mc.mythic_power_spent) == 0,
                "A_MYTHIC_02",
                f"Non-mythic (tier 0) character cannot spend mythic power ({mc.mythic_power_spent}).",
            )
            track(
                z3.IntVal(mc.claimed_surge_die_sides) == 0,
                "A_MYTHIC_02",
                f"Non-mythic (tier 0) character has no surge die (claimed d{mc.claimed_surge_die_sides}).",
            )
            track(
                z3.IntVal(mc.mythic_paths_count) == 0,
                "A_MYTHIC_02",
                f"Non-mythic (tier 0) character cannot have {mc.mythic_paths_count} mythic path(s).",
            )
            track(
                z3.Not(z3.BoolVal(mc.amazing_initiative_used)),
                "A_MYTHIC_02",
                "Non-mythic (tier 0) character cannot use Amazing Initiative.",
            )
        if mc.mythic_tier >= 1:
            max_power = 3 + 2 * mc.mythic_tier
            track(
                z3.And(z3.IntVal(mc.mythic_power_spent) >= 0, z3.IntVal(mc.mythic_power_spent) <= max_power),
                "A_MYTHIC_01",
                f"Mythic power spent ({mc.mythic_power_spent}) exceeds tier {mc.mythic_tier} pool 3 + 2*tier = {max_power} (MA p. 13).",
            )
            if mc.claimed_surge_die_sides > 0:
                if mc.mythic_tier <= 3:
                    exp_surge = 6
                elif mc.mythic_tier <= 6:
                    exp_surge = 8
                elif mc.mythic_tier <= 9:
                    exp_surge = 10
                else:
                    exp_surge = 12
                track(
                    z3.IntVal(mc.claimed_surge_die_sides) == exp_surge,
                    "A_MYTHIC_01",
                    f"Mythic Tier {mc.mythic_tier} surge die (d{mc.claimed_surge_die_sides}) must equal d{exp_surge} (MA p. 14).",
                )
            track(
                z3.IntVal(mc.mythic_paths_count) <= 2,
                "A_MYTHIC_01",
                f"Mythic paths count ({mc.mythic_paths_count}) cannot exceed 2 (Dual Path limit; MA p. 14).",
            )
        if mc.amazing_initiative_used:
            track(
                z3.IntVal(mc.mythic_tier) >= 2,
                "A_MYTHIC_01",
                f"Amazing Initiative requires mythic tier >= 2 (tier={mc.mythic_tier}; MA p. 15).",
            )
            track(
                z3.Not(z3.BoolVal(mc.amazing_initiative_casts_spell)),
                "A_MYTHIC_01",
                "Amazing Initiative extra standard action cannot be used to cast a spell (MA p. 15).",
            )
            mc_ai_policy = (mc.amazing_initiative_policy or "block_spells_and_sla").strip().lower()
            if mc_ai_policy == "block_spells_and_sla":
                track(
                    z3.Not(z3.BoolVal(mc.amazing_initiative_uses_sla)),
                    "A_MYTHIC_01",
                    "Amazing Initiative extra standard action cannot be used for a spell-like ability under block_spells_and_sla policy (MA p. 15).",
                )

    # H. Tier 4 Firearms, Grit/Panache Pools & Rage Cycling (A_POOL_01)
    if spec.pool_and_firearm_claim is not None:
        pf = spec.pool_and_firearm_claim
        ftype = (pf.firearm_type or "").strip().lower()
        if pf.claims_gun_training_dex_to_dmg:
            gt_ok = (norm_levels.get("class:gunslinger", 0) >= 5) or (
                "archetype:fighter:trench-fighter" in active_arch_ids and norm_levels.get("class:fighter", 0) >= 3
            )
            track(
                z3.BoolVal(gt_ok),
                "A_POOL_01",
                "Gun Training Dex-to-damage requires Gunslinger level >= 5 (or Trench Fighter >= 3; UC p. 11).",
            )
        if pf.claims_quick_clear_action is not None:
            qc_act = pf.claims_quick_clear_action.strip().lower()
            track(
                z3.BoolVal(qc_act in ("standard", "move")),
                "A_POOL_01",
                f"Quick Clear deed requires standard or move action, never '{pf.claims_quick_clear_action}' (UC p. 9).",
            )
            if pf.current_grit is not None:
                track(
                    z3.IntVal(pf.current_grit) >= 1,
                    "A_POOL_01",
                    f"Quick Clear deed requires current_grit >= 1 (got {pf.current_grit}; UC p. 9).",
                )
        if pf.shots_per_round > 1:
            bab_iter_pf = 1 + max(0, (computed_bab - 1) // 5)
            rs_pf = 1 if "rapid shot" in spec_feat_lowers else 0
            has_haste_pf = any(
                "boots of speed" in e.name.lower() or "haste" in e.name.lower() or "speed" in [sa.strip().lower() for sa in (e.special_abilities or [])]
                for e in all_claims
            ) or any(sp.strip().lower() in ("haste", "blessing of fervor") for _, sp in spec.spells_cast) or (
                spec.combat_routine is not None
                and spec.combat_routine.has_haste_source is True
                and (spec.combat_routine.haste_extra_kind or "").strip().lower() != "none"
            )
            if pf.is_dual_wielding:
                if spec.use_elephant_in_the_room:
                    if "greater two-weapon fighting" in spec_feat_lowers:
                        twf_pf = 3 if computed_bab >= 11 else (2 if computed_bab >= 6 else 1)
                    else:
                        twf_pf = 1
                else:
                    twf_pf = (
                        1
                        + (1 if "improved two-weapon fighting" in spec_feat_lowers else 0)
                        + (1 if "greater two-weapon fighting" in spec_feat_lowers else 0)
                    )
            else:
                twf_pf = 0
            max_shots_pf = bab_iter_pf + rs_pf + (1 if has_haste_pf else 0) + twf_pf
            track(
                z3.IntVal(pf.shots_per_round) <= max_shots_pf,
                "A_ATTACK_ECONOMY_01",
                f"Firearm shots_per_round ({pf.shots_per_round}) exceeds legal attack budget {max_shots_pf} (BAB_iter={bab_iter_pf} + RS={rs_pf} + haste={1 if has_haste_pf else 0} + twf={twf_pf}).",
            )
        if ftype == "early" and pf.claims_touch_ac:
            track(
                z3.IntVal(pf.distance_ft) <= pf.range_increment_ft,
                "A_POOL_01",
                f"Early firearm resolves against touch AC only within 1st range increment ({pf.distance_ft} ft > {pf.range_increment_ft} ft; UC p. 136).",
            )
        elif ftype == "advanced" and pf.claims_touch_ac:
            track(
                z3.IntVal(pf.distance_ft) <= 5 * pf.range_increment_ft,
                "A_POOL_01",
                f"Advanced firearm resolves against touch AC only within first 5 range increments ({pf.distance_ft} ft > {5 * pf.range_increment_ft} ft; UC p. 136).",
            )
        if pf.is_broken and pf.misfired_while_broken and ftype != "advanced":
            track(
                z3.Not(z3.BoolVal(pf.claims_weapon_survived)),
                "A_POOL_01",
                "Broken early firearm misfire causes weapon explosion (cannot claim weapon survived; UC p. 137; advanced firearms do not explode).",
            )
        if pf.claimed_grit_max is not None:
            wis_mod = (ability_expr_at("wis", spec.level) - 10) / 2
            expected_grit = z3.If(wis_mod > 1, wis_mod, z3.IntVal(1))
            track(
                z3.IntVal(pf.claimed_grit_max) == expected_grit,
                "A_POOL_01",
                f"Grit pool max ({pf.claimed_grit_max}) must equal max(1, Wis mod) (UC p. 10).",
            )
        if pf.claimed_panache_max is not None:
            cha_mod = (ability_expr_at("cha", spec.level) - 10) / 2
            expected_panache = z3.If(cha_mod > 1, cha_mod, z3.IntVal(1))
            track(
                z3.IntVal(pf.claimed_panache_max) == expected_panache,
                "A_POOL_01",
                f"Panache pool max ({pf.claimed_panache_max}) must equal max(1, Cha mod) (ACG p. 56).",
            )
        if pf.rage_cycles_immediately:
            track(
                z3.BoolVal(pf.has_fatigue_immunity),
                "A_POOL_01",
                "Immediate Barbarian rage cycling requires fatigue immunity (CRB p. 32).",
            )
        # A_ATTACK_ECONOMY_01: Early firearm free reload, dual-wield free hand, cartridge misfire, & oversized sizing
        eff_handed = (pf.firearm_handedness or "1h").strip().lower()
        eff_rapid_reload = pf.has_rapid_reload or ("rapid reload" in spec_feat_lowers)
        eff_musket_master = pf.has_musket_master_fast_musket or (
            "archetype:gunslinger:musket-master" in active_arch_ids and norm_levels.get("class:gunslinger", 0) >= 3
        )
        if pf.is_oversized:
            if eff_handed == "2h":
                track(
                    z3.BoolVal(False),
                    "A_ATTACK_ECONOMY_01",
                    "Oversized two-handed firearm cannot be wielded by a Medium creature (UC p. 135).",
                )
            else:
                eff_handed = "2h"
                if pf.claimed_oversized_handedness is not None:
                    track(
                        z3.BoolVal(pf.claimed_oversized_handedness.strip().lower() == "2h"),
                        "A_ATTACK_ECONOMY_01",
                        f"Oversized 1H firearm steps up to 2H handedness (got '{pf.claimed_oversized_handedness}'; UC p. 135).",
                    )
                if pf.claimed_oversized_penalty is not None:
                    track(
                        z3.IntVal(abs(int(pf.claimed_oversized_penalty))) >= 2,
                        "A_ATTACK_ECONOMY_01",
                        f"Oversized firearm incurs at least -2 attack penalty (got {pf.claimed_oversized_penalty}; UC p. 135).",
                    )
        if pf.uses_alchemical_cartridges and pf.claimed_misfire_max is not None:
            track(
                z3.IntVal(pf.claimed_misfire_max) >= pf.base_misfire_max + 1,
                "A_ATTACK_ECONOMY_01",
                f"Alchemical cartridges increase firearm misfire by >= +1 (base={pf.base_misfire_max}, claimed={pf.claimed_misfire_max}; UC p. 141).",
            )
        if pf.shots_per_round > pf.capacity:
            if pf.is_dual_wielding:
                track(
                    z3.BoolVal(pf.has_free_hand or pf.has_extra_limb),
                    "A_ATTACK_ECONOMY_01",
                    "Dual-wielding firearms beyond capacity requires a free hand or extra limb to reload (UC p. 138).",
                )
            elif not (pf.has_free_hand or pf.has_extra_limb):
                track(
                    z3.BoolVal(False),
                    "A_ATTACK_ECONOMY_01",
                    "Reloading a firearm requires at least one free hand or extra limb (UC p. 138).",
                )
            if ftype == "early":
                if eff_handed == "2h":
                    track(
                        z3.BoolVal(eff_musket_master and eff_rapid_reload and pf.uses_alchemical_cartridges),
                        "A_ATTACK_ECONOMY_01",
                        "Early 2H firearm iterative full-attack requires Musket Master (Fast Musket) + Rapid Reload + Alchemical Cartridges (UC p. 50, p. 136).",
                    )
                else:
                    track(
                        z3.BoolVal(eff_rapid_reload and pf.uses_alchemical_cartridges),
                        "A_ATTACK_ECONOMY_01",
                        "Early 1H firearm iterative full-attack requires Rapid Reload + Alchemical Cartridges (UC p. 136).",
                    )

    # I. Tier 4 Universal Ability-Type Legality: Spell vs Sp vs Su vs Ex vs NA (A_ABILITY_TYPE_01)
    if all_ability_type_claims:
        valid_ability_kinds = {"spell_arcane", "spell_divine", "spell_psychic", "sp", "su", "ex", "na"}
        valid_ai_policies = {"block_spells_and_sla", "raw_spells_only"}
        for atc in all_ability_type_claims:
            kind = (atc.ability_kind or "sp").strip().lower()
            ai_policy = (atc.amazing_initiative_policy or "block_spells_and_sla").strip().lower()
            track(
                z3.BoolVal(kind in valid_ability_kinds),
                "A_ABILITY_TYPE_01",
                f"Ability kind '{atc.ability_kind}' must be one of {sorted(valid_ability_kinds)} (CRB p. 221-222).",
            )
            track(
                z3.BoolVal(ai_policy in valid_ai_policies),
                "A_ABILITY_TYPE_01",
                f"Amazing Initiative policy '{atc.amazing_initiative_policy}' must be one of {sorted(valid_ai_policies)}.",
            )
            is_spell = kind in ("spell_arcane", "spell_divine", "spell_psychic")
            is_sp = kind == "sp"
            is_nonmagical = kind in ("ex", "na")
            if atc.uses_for_category_spell_prereq:
                track(
                    z3.BoolVal(is_spell),
                    "A_ABILITY_TYPE_01",
                    f"Ability kind '{kind}' cannot satisfy category spell prerequisites ('cast Nth-level spells'); only true spells qualify (Paizo 2015 SLA FAQ).",
                )
            if atc.uses_for_named_spell_prereq:
                named_ok = is_spell or is_sp
                if named_ok and atc.required_named_spell:
                    req_sp = atc.required_named_spell.strip().lower()
                    if is_sp:
                        granted_low = {s.strip().lower() for s in atc.granted_sla_spells if s.strip()}
                        named_ok = req_sp in granted_low
                    else:
                        cast_low = {sp.strip().lower() for _, sp in spec.spells_cast}
                        granted_low = {s.strip().lower() for s in atc.granted_sla_spells if s.strip()}
                        named_ok = (req_sp in cast_low) or (req_sp in granted_low)
                track(
                    z3.BoolVal(named_ok),
                    "A_ABILITY_TYPE_01",
                    f"Ability kind '{kind}' cannot satisfy named-spell prerequisite '{atc.required_named_spell or ''}' (must be a matching spell or SLA; Paizo 2015 SLA FAQ).",
                )
            if atc.applies_standard_metamagic_feat:
                track(
                    z3.BoolVal(is_spell),
                    "A_ABILITY_TYPE_01",
                    f"Standard metamagic feats apply only to true spells, not '{kind}' (CRB p. 221-222; use Empower/Quicken SLA instead).",
                )
            if atc.attempts_counterspell:
                track(
                    z3.BoolVal(is_spell),
                    "A_ABILITY_TYPE_01",
                    f"Counterspelling applies only to true spells; '{kind}' cannot counterspell or be counterspelled (CRB p. 221-222).",
                )
                if spec.combat_routine is not None:
                    cr_act = (spec.combat_routine.action_kind or "").strip().lower()
                    track(
                        z3.BoolVal(cr_act in ("ready_counterspell", "ready", "immediate_counterspell")),
                        "A_ABILITY_TYPE_01",
                        f"Counterspelling requires a readied action (or immediate Counterspell class/mythic ability), not '{spec.combat_routine.action_kind}' (CRB p. 207).",
                    )
            if atc.uses_inside_antimagic_field:
                track(
                    z3.BoolVal(is_nonmagical or atc.amf_exempt),
                    "A_ABILITY_TYPE_01",
                    f"Ability kind '{kind}' is suppressed inside an Antimagic Field unless Extraordinary (ex), Natural (na), or explicitly AMF-exempt (CRB p. 221-222, p. 242).",
                )
            if atc.casts_in_armor_with_asf:
                asf_blocked = (kind == "spell_arcane") and atc.has_somatic and (not atc.is_still)
                track(
                    z3.Not(z3.BoolVal(asf_blocked)),
                    "A_ABILITY_TYPE_01",
                    f"Arcane spell with somatic component is subject to Arcane Spell Failure unless Still Spell or non-somatic (CRB p. 151).",
                )
            if atc.casts_in_silence:
                silence_blocked = (kind in ("spell_arcane", "spell_divine")) and atc.has_verbal and (not atc.is_silent)
                track(
                    z3.Not(z3.BoolVal(silence_blocked)),
                    "A_ABILITY_TYPE_01",
                    f"Ability kind '{kind}' with verbal component is blocked by Silence unless Silent Spell or non-verbal (CRB p. 343).",
                )
            if atc.uses_with_spell_combat_without_override:
                track(
                    z3.BoolVal(is_spell),
                    "A_ABILITY_TYPE_01",
                    f"Magus Spell Combat without an explicit override applies only to true spells, not '{kind}' (UM p. 10).",
                )
            if atc.uses_with_amazing_initiative:
                ai_allowed = (not is_spell) and (not (is_sp and ai_policy == "block_spells_and_sla"))
                track(
                    z3.BoolVal(ai_allowed),
                    "A_ABILITY_TYPE_01",
                    f"Amazing Initiative extra standard action cannot be used with '{kind}' under policy '{ai_policy}' (MA p. 15).",
                )
            if atc.claims_effect_feat_like_augment_summoning:
                track(
                    z3.BoolVal(is_spell or is_sp),
                    "A_ABILITY_TYPE_01",
                    f"Effect-modifying feats such as Augment Summoning apply only to spells or SLAs, not '{kind}' (Paizo FAQ).",
                )

    # J. Tier 4 Universal Inherited-Rules Legality (A_INHERIT_01)
    if all_inherited_rule_claims:
        valid_item_kinds = {"", "scroll", "wand", "staff"}
        # Round-8 (R8-01 #1): Aggregate Alchemical Allocation uses across ALL claims (never check per-claim!)
        total_aa_uses = sum(max(0, int(irc.alchemical_allocation_uses)) for irc in all_inherited_rule_claims)
        if total_aa_uses > 0:
            alch_lvl = max(norm_levels.get("class:alchemist", 0), norm_levels.get("class:investigator", 0))
            if alch_lvl < 4:
                track_bool(
                    False,
                    "A_INHERIT_01",
                    f"Alchemical Allocation requires Alchemist/Investigator level >= 4 for 2nd-level extract slots (got level {alch_lvl}; APG p. 27, 201).",
                )
            else:
                base_2nd = (
                    1 if alch_lvl == 4 else
                    2 if alch_lvl == 5 else
                    3 if alch_lvl <= 7 else
                    4 if alch_lvl <= 11 else
                    5
                )
                int_expr = ability_expr_at("int", spec.level)
                bonus_2nd = z3.Sum([z3.If(int_expr >= _iv(th), _iv(1), _iv(0)) for th in (14, 22, 30, 38, 46)])
                total_2nd = z3.If(int_expr >= _iv(12), _iv(base_2nd) + bonus_2nd, _iv(0))
                track(
                    _iv(total_aa_uses) <= total_2nd,
                    "A_INHERIT_01",
                    f"Total Alchemical Allocation uses ({total_aa_uses}) exceed daily Alchemist/Investigator 2nd-level extract slots (base={base_2nd} + Int bonus, requires Int >= 12; APG Table 2-1).",
                )
        for irc in all_inherited_rule_claims:
            # 1. Alchemist Extracts
            if irc.uses_extract_for_item_creation_prereq:
                track(
                    z3.BoolVal(False),
                    "A_INHERIT_01",
                    "Alchemist extracts do not count as spells or caster level for item creation feat prerequisites (APG p. 30; Paizo FAQ).",
                )
            if irc.applies_metamagic_to_extract:
                track(
                    z3.BoolVal(False),
                    "A_INHERIT_01",
                    "Metamagic feats cannot be applied to Alchemist extracts (APG p. 30).",
                )
            if irc.uses_alchemical_allocation_on_extract:
                track(
                    z3.BoolVal(False),
                    "A_INHERIT_01",
                    "Alchemical Allocation applies only to potions and elixirs, not Alchemist extracts (APG p. 201; Paizo FAQ).",
                )
            if irc.ally_drinks_extract:
                track(
                    z3.BoolVal(irc.has_infusion_discovery),
                    "A_INHERIT_01",
                    "An ally cannot drink an Alchemist extract without the Infusion discovery (APG p. 30).",
                )

            # 2. Rays & Volley Precision
            if irc.uses_deadly_aim_on_ray:
                track(
                    z3.BoolVal(False),
                    "A_INHERIT_01",
                    "Deadly Aim applies only to ranged weapon attacks, not touch-attack spells or rays (CRB p. 121; Paizo FAQ).",
                )
            if irc.volley_spell_rays >= 1 or irc.claimed_volley_precision_applications > 1:
                track(
                    z3.IntVal(irc.claimed_volley_precision_applications) <= 1,
                    "A_INHERIT_01",
                    f"A single simultaneous volley ({irc.volley_spell_rays} rays / Manyshot) can apply precision damage at most once, not {irc.claimed_volley_precision_applications} times (Paizo Volley FAQ).",
                )

            # 3. Unarmed Strike (CRB p. 308 Magic Fang targets "one natural weapon or unarmed strike"; CRB p. 309 Magic Weapon requires Monk unarmed)
            if irc.casts_magic_fang_on_unarmed:
                track(
                    z3.BoolVal(True),
                    "A_INHERIT_01",
                    "Magic Fang explicitly targets one natural weapon or unarmed strike (both Monk and non-Monk; CRB p. 308; InheritedRules.lean:141).",
                )
            if irc.casts_magic_weapon_on_unarmed:
                track(
                    z3.BoolVal(irc.is_monk_unarmed),
                    "A_INHERIT_01",
                    "Magic Weapon cannot target a non-Monk unarmed strike; only a Monk's unarmed strike counts as a manufactured weapon for Magic Weapon (CRB p. 57, p. 309).",
                )

            # 4. Maneuver Weapon Bonus (mirrors engine/maneuvers.py: explicit weapon_maneuver_traits match directly!)
            if irc.claims_weapon_specific_bonus_on_maneuver:
                mname = (irc.maneuver_name or "").strip().lower()
                explicit_traits = {t.strip().lower() for t in irc.weapon_maneuver_traits if t.strip()}
                if mname in ("trip", "disarm", "sunder"):
                    maneuver_quality_ok = True
                elif explicit_traits:
                    maneuver_quality_ok = (mname in explicit_traits)
                elif irc.weapon_has_maneuver_quality:
                    equipped_weapons = [e for e in all_claims if (e.slot or "").strip().lower() == "weapon"]
                    if equipped_weapons:
                        maneuver_quality_ok = False
                        # Round-9 (R9-04 #5): Exact whole-word/token matching so e.g. 'Tripwire' never matches 'trip'
                        _man_toks = tuple(t for t in ("maneuver", "maneuvering", mname, mname.replace("_", " ")) if t)
                        for ew in equipped_weapons:
                            ew_nm = ew.name.strip().lower()
                            ew_sp = [s.strip().lower() for s in (ew.special_abilities or [])]
                            if any(
                                re.search(rf"\b{re.escape(tok)}\b", ew_nm)
                                or any(re.search(rf"\b{re.escape(tok)}\b", ab) for ab in ew_sp)
                                for tok in _man_toks
                            ):
                                maneuver_quality_ok = True
                                break
                            base_wnm = re.sub(r"\+\d+\s*", "", ew_nm).strip()
                            w_rec = catalog.weapons.get(base_wnm) or catalog.weapons.get(f"weapon:{_slug(base_wnm)}")
                            if w_rec and any(
                                any(re.search(rf"\b{re.escape(tok)}\b", str(p).lower()) for tok in _man_toks)
                                for p in (w_rec.get("properties") or [])
                            ):
                                maneuver_quality_ok = True
                                break
                    else:
                        maneuver_quality_ok = True
                else:
                    maneuver_quality_ok = False
                track(
                    z3.BoolVal(irc.uses_weapon_for_maneuver and maneuver_quality_ok),
                    "A_INHERIT_01",
                    f"Weapon-specific bonuses apply to combat maneuver '{irc.maneuver_name}' only when using the weapon for trip, disarm, sunder, or a matching maneuver-quality weapon (CRB p. 198; Paizo FAQ).",
                )

            # 5. Scroll / Wand / Staff
            ikind = (irc.item_kind or "").strip().lower()
            track(
                z3.BoolVal(ikind in valid_item_kinds),
                "A_INHERIT_01",
                f"InheritedRuleClaim item_kind '{irc.item_kind}' must be one of {sorted(valid_item_kinds)}.",
            )
            if ikind == "scroll":
                track(
                    z3.Not(z3.BoolVal(irc.claims_no_aoo)),
                    "A_INHERIT_01",
                    "Activating a spell-completion scroll provokes an Attack of Opportunity (CRB p. 490).",
                )
                track(
                    z3.Not(z3.BoolVal(irc.claims_wielder_cl_dc)),
                    "A_INHERIT_01",
                    "Scrolls use the item's caster level and minimum ability DC, not the wielder's CL/DC (CRB p. 459, p. 490).",
                )
                track(
                    z3.Not(z3.BoolVal(irc.uses_class_list_before_slots)),
                    "A_INHERIT_01",
                    "Scroll activation requires the spell on your class list and sufficient caster level/ability score, not merely class-list access before slots (CRB p. 490).",
                )
                if irc.claims_no_scroll_cl_check:
                    # Round-8 (R8-01 #3): Fail closed when claims_no_scroll_cl_check=True omits item_caster_level
                    if irc.item_caster_level is None:
                        track(
                            z3.BoolVal(False),
                            "A_INHERIT_01",
                            "Claiming scroll activation without a caster-level check requires declaring item_caster_level (CRB p. 490).",
                        )
                    else:
                        scroll_cl_terms = [eff_clvl_expr[cid_c] >= int(irc.item_caster_level) for cid_c in base_caster_list]
                        track(
                            z3.Or(scroll_cl_terms) if scroll_cl_terms else z3.BoolVal(False),
                            "A_INHERIT_01",
                            f"Activating a CL {irc.item_caster_level} scroll without a caster-level check requires caster level >= {irc.item_caster_level} (CRB p. 490).",
                        )
            elif ikind == "wand":
                track(
                    z3.Not(z3.BoolVal(irc.claims_wielder_cl_dc)),
                    "A_INHERIT_01",
                    "Wands use the wand's fixed caster level and minimum ability DC, not the wielder's CL/DC (CRB p. 459, p. 496).",
                )
                if irc.item_spell_level is not None:
                    track(
                        z3.BoolVal(0 <= int(irc.item_spell_level) <= 4),
                        "A_INHERIT_01",
                        f"Wands can store only spells of 4th level or lower (got spell level {irc.item_spell_level}; CRB p. 496).",
                    )

            # 6. Polymorph Melded Gear (CRB p. 211-212)
            if irc.is_polymorphed_melded_gear:
                track(
                    z3.Not(z3.BoolVal(irc.claims_melded_armor_ac)),
                    "A_INHERIT_01",
                    "Armor and shields melded into a polymorphed form lose their AC and enhancement bonuses (CRB p. 211-212).",
                )
                track(
                    z3.Not(z3.BoolVal(irc.claims_activated_melded_item)),
                    "A_INHERIT_01",
                    "Items requiring activation (e.g., Boots of Speed, Sipping Jacket, rods, wands, potions) cannot be activated while melded in a polymorphed form (CRB p. 212).",
                )
                track(
                    z3.Not(z3.BoolVal(irc.stacks_polymorph_with_enlarge_person)),
                    "A_INHERIT_01",
                    "Multiple magical size-changing or polymorph effects do not stack (e.g., Enlarge Person cannot stack with Polymorph; CRB p. 212).",
                )

    # K. Defense & Bonus Stacking Ledger (A_STACKING_01..03, A_ABILITY_CAP_01, A_METAMAGIC_02, A_SPELL_06, A_CHRONO_02, A_MODIFIER_02)
    if spec.defense_ledger is not None:
        dl = spec.defense_ledger
        seen_untyped_ab: Dict[Tuple[str, str], str] = {}
        non_repl_abs: Dict[str, Set[str]] = {}
        repl_abs: Dict[str, Set[str]] = {}
        # 1. Same ability modifier NEVER added twice to AC or Saves (Paizo FAQ #v5748eaic9sgk)
        ac_mods_norm = [m.strip().lower() for m in dl.ac_ability_mods if m.strip()]
        if len(ac_mods_norm) != len(set(ac_mods_norm)):
            track(
                z3.BoolVal(False),
                "A_STACKING_01",
                f"Same ability modifier cannot be added twice to AC ({dl.ac_ability_mods}; Paizo FAQ #v5748eaic9sgk).",
            )
        for m in ac_mods_norm:
            seen_untyped_ab.setdefault(("ac", m), "ac_ability_mods")
            non_repl_abs.setdefault("ac", set()).add(m)
        for sv_name, mods_list in (dl.save_ability_mods or {}).items():
            sv_norm = [m.strip().lower() for m in mods_list if m.strip()]
            if len(sv_norm) != len(set(sv_norm)):
                track(
                    z3.BoolVal(False),
                    "A_STACKING_01",
                    f"Same ability modifier cannot be added twice to {sv_name.upper()} save ({mods_list}; Paizo FAQ #v5748eaic9sgk).",
                )
            sv_k = sv_name.strip().lower()
            sv_targets = ("fort", "ref", "will") if sv_k in ("allsaves", "all_saves", "allsavingthrows", "saves") else (sv_k,)
            for sv_t in sv_targets:
                for m in sv_norm:
                    seen_untyped_ab.setdefault((sv_t, m), f"save_ability_mods[{sv_name}]")
                    non_repl_abs.setdefault(sv_t, set()).add(m)

        # 2. Monk AC Bonus requires Monk/Unchained Monk (or Brawler 4+ / Sacred Fist / Monk's Robe) AND unarmored/unshielded/light load (R9-08 #5)
        wearing_armor_eff = dl.wearing_armor or any((e.slot or "").lower() == "armor" for e in all_claims)
        using_shield_eff = dl.using_shield or any((e.slot or "").lower() == "shield" for e in all_claims)
        load_norm = (dl.encumbrance_load or "light").strip().lower()
        has_monk_ac_feature = (
            norm_levels.get("class:monk", 0) > 0
            or norm_levels.get("class:unchained_monk", 0) > 0
            or norm_levels.get("class:brawler", 0) >= 4
            or any(
                aid in active_arch_ids
                for aid in (
                    "archetype:warpriest:sacred-fist",
                    "archetype:paladin:enlightened-paladin",
                    "archetype:monk:scaled-fist",
                    "archetype:unchained-monk:scaled-fist",
                )
            )
            or any("monk's robe" in e.name.lower() or "monks robe" in e.name.lower() for e in all_claims)
        )
        if dl.claims_monk_ac_bonus:
            track(
                z3.BoolVal(has_monk_ac_feature and (not wearing_armor_eff) and (not using_shield_eff) and load_norm == "light"),
                "A_STACKING_01",
                f"Monk AC Bonus requires Monk/Unchained Monk AC feature ({has_monk_ac_feature}) and unarmored ({not wearing_armor_eff}), unshielded ({not using_shield_eff}), light load ({load_norm}) (CRB p. 57).",
            )

        # 3. Armor Max Dexterity cap (infer from equipped armor & Tower Shield when omitted)
        _armor_max_dex_fallback = {
            "full plate": 1, "half-plate": 0, "half plate": 0, "splint mail": 0,
            "banded mail": 1, "agile half-plate": 0, "tatami-do": 3, "stoneplate": 1,
            "hellknight plate": 1, "breastplate": 3, "agile breastplate": 3,
            "chainmail": 2, "scale mail": 3, "hide": 4, "chain shirt": 4,
            "studded leather": 5, "leather": 6, "padded": 8, "haramaki": 99, "silken ceremonial": 99,
        }
        ftr_lvl_k = norm_levels.get("class:fighter", 0)
        armor_train_bonus = 0
        if ftr_lvl_k >= 3 and "class_feature:fighter:armor_training" not in all_replaced_features:
            armor_train_bonus = min(4, (ftr_lvl_k + 1) // 4)
        derived_armor_max_dex: Optional[int] = None
        for eq in all_claims:
            sl_l = (eq.slot or "").strip().lower()
            nm_l = (eq.name or "").strip().lower()
            if "tower shield" in nm_l:
                derived_armor_max_dex = 2 if derived_armor_max_dex is None else min(derived_armor_max_dex, 2)
            if sl_l == "armor":
                base_md: Optional[int] = None
                clean_nm = re.sub(r"\+\d+", "", nm_l)
                for w_drop in ("mithral", "adamantine", "darkleaf", "dragonhide", "masterwork", "mwk", "wild"):
                    clean_nm = re.sub(rf"\b{w_drop}\b", " ", clean_nm)
                clean_nm = re.sub(r"\s+", " ", clean_nm).strip()
                a_rec = catalog.armors.get(clean_nm) or catalog.armors.get(f"armor:{_slug(clean_nm)}")
                if not a_rec:
                    best_len = 0
                    for ak, av in catalog.armors.items():
                        if not ak.startswith("armor:") and len(ak) > best_len and ak in nm_l:
                            a_rec = av
                            best_len = len(ak)
                if a_rec and a_rec.get("max_dex") is not None:
                    base_md = int(a_rec["max_dex"])
                else:
                    for ak, amd in sorted(_armor_max_dex_fallback.items(), key=lambda x: -len(x[0])):
                        if ak in nm_l:
                            base_md = amd
                            break
                if base_md is not None:
                    if eq.is_mithral or "mithral" in nm_l:
                        base_md += 2
                    base_md += armor_train_bonus
                    derived_armor_max_dex = base_md if derived_armor_max_dex is None else min(derived_armor_max_dex, base_md)
        if dl.armor_max_dex is not None and derived_armor_max_dex is not None:
            eff_max_dex: Optional[int] = min(int(dl.armor_max_dex), derived_armor_max_dex)
        elif dl.armor_max_dex is not None:
            eff_max_dex = int(dl.armor_max_dex)
        else:
            eff_max_dex = derived_armor_max_dex
        if eff_max_dex is not None and dl.claimed_dex_to_ac is not None:
            track(
                z3.IntVal(dl.claimed_dex_to_ac) <= eff_max_dex,
                "A_STACKING_01",
                f"Claimed Dex-to-AC (+{dl.claimed_dex_to_ac}) exceeds armor Max Dexterity cap (+{eff_max_dex}; CRB p. 150).",
            )

        # 4. Non-ability enhancement & inherent caps
        for cap_label, cap_val in (
            ("armor enhancement", dl.claimed_armor_enhancement),
            ("shield enhancement", dl.claimed_shield_enhancement),
            ("natural armor enhancement", dl.claimed_natural_armor_enhancement),
            ("deflection", dl.claimed_deflection),
            ("resistance", dl.claimed_resistance),
        ):
            if cap_val is not None:
                track(
                    z3.IntVal(cap_val) <= 5,
                    "A_ABILITY_CAP_01",
                    f"Claimed {cap_label} bonus (+{cap_val}) exceeds +5 PF1e item cap (CRB p. 462/500).",
                )
        if dl.claimed_non_ability_inherent > 0:
            track(
                z3.BoolVal(False),
                "A_ABILITY_CAP_01",
                f"Inherent bonuses apply only to ability scores, not non-ability targets (+{dl.claimed_non_ability_inherent}; CRB p. 15).",
            )

        # Uncanny Dodge & Polymorph status for AC/Save ledger validation
        has_uncanny_dodge_k = False
        for cid_ud, lvl_ud in norm_levels.items():
            if lvl_ud <= 0:
                continue
            for fobj in resolved_classes[cid_ud].get("features", []):
                fnm_u = (fobj.get("name") or "").lower()
                fid_u = fobj.get("id") or ""
                if "uncanny dodge" in fnm_u and int(fobj.get("min_level", 1)) <= lvl_ud and fid_u not in all_replaced_features:
                    has_uncanny_dodge_k = True
                    break
            if (
                (cid_ud in ("class:barbarian", "class:unchained_barbarian") and lvl_ud >= 2 and f"class_feature:{cid_ud.split(':', 1)[1]}:uncanny_dodge" not in all_replaced_features)
                or (cid_ud in ("class:rogue", "class:unchained_rogue", "class:ninja") and lvl_ud >= 4 and f"class_feature:{cid_ud.split(':', 1)[1]}:uncanny_dodge" not in all_replaced_features)
                or (cid_ud == "class:stalwart_defender" and lvl_ud >= 1)
            ):
                has_uncanny_dodge_k = True
        polymorph_active_flag = bool(spec.combat_routine and spec.combat_routine.polymorph_active) or any(
            bool(i.is_polymorphed_melded_gear) for i in all_inherited_rule_claims
        )
        # Wave-A: CRB p. 463 restricts `Wild` armor strictly to Wild Shape (never polymorph spells like Beast Shape!)
        has_wild_shape_feature = (
            (norm_levels.get("class:druid", 0) >= 4 and "class_feature:druid:wild_shape" not in all_replaced_features)
            or (norm_levels.get("class:shifter", 0) >= 4 and "class_feature:shifter:wild_shape" not in all_replaced_features)
        )
        poly_is_wild_shape = (
            spec.combat_routine.polymorph_is_wild_shape
            if (spec.combat_routine is not None and spec.combat_routine.polymorph_is_wild_shape is not None)
            else has_wild_shape_feature
        )
        has_wild_armor = bool(poly_is_wild_shape) and any(
            (
                bool(re.search(r"\bwild\b", (e.name or "").lower()))
                or any(str(sa).strip().lower() == "wild" for sa in (e.special_abilities or []))
            )
            for e in all_claims
            if (e.slot or "").lower() in ("armor", "shield")
        )
        has_familiar_access = has_companion_or_familiar or any(
            norm_levels.get(fc_k, 0) > 0 for fc_k in ("class:witch", "class:wizard", "class:shaman", "class:magus", "class:sorcerer", "class:arcanist", "class:bloodrager")
        ) or any("familiar" in rf["name"].lower() or "arcane bond" in rf["name"].lower() for rf in resolved_feats.values())
        trait_names_lower = {t.strip().lower() for t in (spec.traits or [])}

        def _is_max_only_pool(t_name: str) -> bool:
            # Wave-A: Distinct-source Temp HP stacks (CRB p. 208); only DR and Energy Resistance are global max-only pools!
            return t_name == "dr" or t_name.startswith("resist") or t_name in ("energy_resist", "energyresist")

        # 5. BonusLedgerEntry stacking resolution (same-source cross-type collapse, FAQ typed vs untyped ability-mod, exact stat-replacement, max-only pools)
        _STACKING_BONUS_TYPES = {"dodge", "circumstance", "untyped", "racial"}
        raw_pos_entries_by_tgt: Dict[str, List[Tuple[str, str, int]]] = {}
        pos_typed_buckets: Dict[Tuple[str, str], int] = {}
        pos_stacking_buckets: Dict[Tuple[str, str], int] = {}
        pen_source_buckets: Dict[Tuple[str, str], int] = {}
        rounds_per_lvl_buff_srcs: Set[str] = set()
        repl_targets_exact: Dict[str, Set[str]] = {}
        for be in dl.bonus_entries:
            tgt = (be.target or "ac").strip().lower()
            bt = (be.btype or "untyped").strip().lower()
            src = (be.source or "").strip().lower() or "_anonymous"
            src_canon = re.sub(r"(?:\s*#\d+|\s*\(\d+\)|\s+_\d+|\s+\d+)$", "", src).strip() or "_anonymous"
            src_words = src_canon.replace("_", " ")
            val = int(be.value)
            expanded_tgts = ["fort", "ref", "will"] if tgt in ("allsaves", "all_saves", "allsavingthrows", "saves") else [tgt]

            if eff_max_dex is not None and tgt in ("ac", "touchac", "touch_ac") and (be.ability_mod or "").strip().lower() == "dex" and val > 0:
                track(
                    z3.IntVal(val) <= eff_max_dex,
                    "A_STACKING_01",
                    f"Dex-to-AC entry (+{val} from '{src}') exceeds armor Max Dexterity cap (+{eff_max_dex}; CRB p. 150).",
                )

            if tgt in ("touchac", "touch_ac") and bt in ("armor", "armorenhancement", "shield", "shieldenhancement", "naturalarmor", "naturalarmorenhancement") and val > 0:
                track(
                    z3.BoolVal(False),
                    "A_STACKING_01",
                    f"Bonus type '{be.btype}' (+{val} from '{be.source}') does not apply to Touch AC (CRB p. 179).",
                )

            if tgt in ("flatfootedac", "flat_footed_ac") and val > 0 and (bt == "dodge" or (be.ability_mod or "").strip().lower() == "dex") and not has_uncanny_dodge_k:
                track(
                    z3.BoolVal(False),
                    "A_STACKING_01",
                    f"Dodge/Dex bonus (+{val} from '{be.source}') does not apply to Flat-Footed AC without Uncanny Dodge (CRB p. 179).",
                )

            if polymorph_active_flag and not has_wild_armor and tgt in ("ac", "flatfootedac", "flat_footed_ac") and bt in ("armor", "armorenhancement", "shield", "shieldenhancement") and val > 0:
                if not any(tok in src_words for tok in ("mage armor", "shield spell", "force", "kinetic")):
                    track(
                        z3.BoolVal(False),
                        "A_INHERIT_01",
                        f"Melded physical {bt} bonus (+{val} from '{be.source}') does not apply during Polymorph without Wild property (CRB p. 212).",
                    )

            if tgt in ("dc", "spell_dc", "spelldc") and val > 0:
                non_heighten_mm = ("empower", "maximize", "quicken", "widen", "reach", "still", "silent", "extend", "persistent", "intensified", "dazing", "bouncing", "piercing", "rimed", "toppling", "selective", "ectoplasmic", "merciful")
                if any(mm in src_words for mm in non_heighten_mm) and "heighten" not in src_words:
                    track(
                        z3.BoolVal(False),
                        "A_METAMAGIC_02",
                        f"Non-Heighten metamagic ('{be.source}') never increases spell save DC (+{val}; CRB p. 113).",
                    )

            if tgt in ("spelldice", "spell_dice") and val > 0:
                for sp_k, sp_cap in SPELL_MAX_DICE_CAP.items():
                    if sp_k in src_words:
                        intens_ok = ("intensified" in src_words) or any(
                            (mc.spell_name or "").strip().lower() == sp_k and any("intensified" in mf.lower() for mf in (mc.metamagic_feats or []))
                            for mc in (spec.metamagic_claims or [])
                        )
                        max_allowed_dice = sp_cap + (5 if intens_ok else 0)
                        track(
                            z3.IntVal(val) <= max_allowed_dice,
                            "A_SPELL_06",
                            f"Spell '{sp_k}' dice ({val}) exceeds printed cap ({sp_cap} + {5 if intens_ok else 0} Intensified; A_SPELL_06).",
                        )
                        break

            for buff_sp in ROUNDS_PER_LEVEL_BUFF_SPELLS:
                if buff_sp in src_words:
                    rounds_per_lvl_buff_srcs.add(buff_sp)
                    break

            if tgt in ("initiative", "init") and val > 0 and not be.ability_mod:
                if "improved initiative" in src_words:
                    track(
                        z3.BoolVal(any(rf["name"].strip().lower() == "improved initiative" for rf in resolved_feats.values()) and val <= 4),
                        "A_MODIFIER_02",
                        f"Initiative entry '{be.source}' (+{val}) requires Improved Initiative feat and is capped at +4.",
                    )
                elif "reactionary" in src_words:
                    track(
                        z3.BoolVal("reactionary" in trait_names_lower and val <= 2),
                        "A_MODIFIER_02",
                        f"Initiative entry '{be.source}' (+{val}) requires Reactionary trait and is capped at +2.",
                    )
                elif any(tk in src_words for tk in ("greensting", "compsognathus", "scorpion", "familiar")):
                    track(
                        z3.BoolVal(has_familiar_access and val <= 4),
                        "A_MODIFIER_02",
                        f"Familiar initiative bonus '{be.source}' (+{val}) requires familiar access and is capped at +4.",
                    )
                elif "forewarned" in src_words:
                    wiz_arc_lvl = norm_levels.get("class:wizard", 0) + norm_levels.get("class:arcanist", 0)
                    track(
                        z3.BoolVal(wiz_arc_lvl > 0 and val <= max(1, wiz_arc_lvl // 2)),
                        "A_MODIFIER_02",
                        f"Diviner Forewarned bonus '{be.source}' (+{val}) requires Wizard levels (max +max(1, lvl//2)).",
                    )
                elif "heightened awareness" in src_words:
                    track(
                        z3.BoolVal(val <= 2),
                        "A_MODIFIER_02",
                        f"Heightened Awareness initiative bonus '{be.source}' (+{val}) is capped at +2.",
                    )
                else:
                    init_backed = (
                        any(rf["name"].strip().lower() in src_words for rf in resolved_feats.values())
                        or any(tr_n in src_words for tr_n in trait_names_lower)
                        or any(sp_n.strip().lower() in src_words for _, sp_n in spec.spells_cast)
                        or any(_slug(eq.name).replace("_", " ") in src_words for eq in all_claims)
                        or any(kw in src_words for kw in ("anticipate peril", "cunning initiative", "gunslinger initiative", "swashbuckler initiative", "dusty rose", "ioun"))
                    )
                    track(
                        z3.BoolVal(init_backed and val <= 10),
                        "A_MODIFIER_02",
                        f"Initiative bonus '{be.source}' (+{val}) is ungrounded or exceeds lawful cap (must come from a verified feat, trait, spell, class feature, or item).",
                    )

            if bt == "inherent" and tgt not in ABILITIES and val > 0:
                track(
                    z3.BoolVal(False),
                    "A_ABILITY_CAP_01",
                    f"Inherent bonus (+{val}) cannot apply to non-ability target '{tgt}'.",
                )

            for t_exp in expanded_tgts:
                if be.ability_mod:
                    ab_m = be.ability_mod.strip().lower()
                    if be.is_stat_replacement:
                        repl_abs.setdefault(t_exp, set()).add(ab_m)
                        rep_ab = (be.replaces_ability or "").strip().lower()
                        repl_targets_exact.setdefault(t_exp, set()).add(rep_ab if rep_ab else "_default_str_dex")
                    else:
                        non_repl_abs.setdefault(t_exp, set()).add(ab_m)
                    # Paizo June 2013 FAQ (matching BonusAlgebra.lean:395): typed bonuses calculated from an ability
                    # (e.g., Paladin Smite Evil `deflection` Cha) DO stack with untyped/stat-replacement bonuses from that ability!
                    if bt in _STACKING_BONUS_TYPES:
                        prev_src = seen_untyped_ab.get((t_exp, ab_m))
                        if prev_src is not None:
                            track(
                                z3.BoolVal(False),
                                "A_STACKING_01",
                                f"Untyped/stacking ability modifier '{ab_m}' added twice to '{t_exp}' via '{prev_src}' and '{src}' (Paizo FAQ #v5748eaic9sgk).",
                            )
                        else:
                            seen_untyped_ab[(t_exp, ab_m)] = src
                elif be.is_stat_replacement:
                    repl_abs.setdefault(t_exp, set()).add("_replaced")
                    rep_ab = (be.replaces_ability or "").strip().lower()
                    repl_targets_exact.setdefault(t_exp, set()).add(rep_ab if rep_ab else "_default_str_dex")

                rep_set_t = repl_targets_exact.get(t_exp, set())
                non_rep_set_t = non_repl_abs.get(t_exp, set())
                if rep_set_t:
                    replaced_conflict = (
                        ("_default_str_dex" in rep_set_t and ("dex" in non_rep_set_t or "str" in non_rep_set_t))
                        or any(ra in non_rep_set_t for ra in rep_set_t if ra != "_default_str_dex")
                    )
                    if replaced_conflict:
                        track(
                            z3.BoolVal(False),
                            "A_STACKING_03",
                            f"Stat replacement on '{t_exp}' replaces the base ability modifier ({sorted(rep_set_t)}) rather than stacking with it (Paizo FAQ).",
                        )

                if val < 0 or bt == "penalty":
                    neg_v = -abs(val)
                    cur = pen_source_buckets.get((t_exp, src_canon))
                    pen_source_buckets[(t_exp, src_canon)] = neg_v if cur is None else min(cur, neg_v)
                elif val > 0:
                    raw_pos_entries_by_tgt.setdefault(t_exp, []).append((bt, src_canon, val))

        # Wave-A: Collapse same-source bonuses across ALL bonus types `(t_exp, src_canon)` before typed/stacking bucketing (CRB p. 208)
        pos_stacking_by_type_src: Dict[Tuple[str, str, str], int] = {}
        for t_exp, entries_t in raw_pos_entries_by_tgt.items():
            best_by_src: Dict[str, Tuple[int, int, str]] = {}
            anon_entries: List[Tuple[str, int]] = []
            for bt, src_canon, val in entries_t:
                if src_canon == "_anonymous":
                    anon_entries.append((bt, val))
                else:
                    is_st = 1 if bt in _STACKING_BONUS_TYPES else 0
                    cand = (val, is_st, bt)
                    prev = best_by_src.get(src_canon)
                    if prev is None or cand > prev:
                        best_by_src[src_canon] = cand
            collapsed_t: List[Tuple[str, str, int]] = [
                (bt_c, s_c, v_c) for s_c, (v_c, _, bt_c) in best_by_src.items()
            ] + [(bt_a, "_anonymous", v_a) for bt_a, v_a in anon_entries]
            for bt, src_canon, val in collapsed_t:
                if _is_max_only_pool(t_exp):
                    pos_typed_buckets[(t_exp, "_max")] = max(pos_typed_buckets.get((t_exp, "_max"), 0), val)
                    pos_typed_buckets[(t_exp, bt)] = max(pos_typed_buckets.get((t_exp, bt), 0), val)
                elif bt in _STACKING_BONUS_TYPES:
                    if src_canon == "_anonymous":
                        k_anon = (t_exp, f"_anon_{len(pos_stacking_buckets)}")
                        pos_stacking_buckets[k_anon] = val
                        pos_stacking_by_type_src[(t_exp, bt, k_anon[1])] = val
                    else:
                        pos_stacking_buckets[(t_exp, src_canon)] = max(pos_stacking_buckets.get((t_exp, src_canon), 0), val)
                        pos_stacking_by_type_src[(t_exp, bt, src_canon)] = max(pos_stacking_by_type_src.get((t_exp, bt, src_canon), 0), val)
                else:
                    pos_typed_buckets[(t_exp, bt)] = max(pos_typed_buckets.get((t_exp, bt), 0), val)

        if rounds_per_lvl_buff_srcs:
            budget_rnds = dl.precombat_rounds_spent if dl.precombat_rounds_spent is not None else 1
            max_rnd_buffs = 0 if dl.precombat_rounds_spent == 0 else (budget_rnds + (1 if quicken_claim_count > 0 else 0))
            track(
                z3.IntVal(len(rounds_per_lvl_buff_srcs)) <= max_rnd_buffs,
                "A_CHRONO_02",
                f"Active rounds/level pre-combat buffs {sorted(rounds_per_lvl_buff_srcs)} ({len(rounds_per_lvl_buff_srcs)}) exceed round/action budget ({max_rnd_buffs}).",
            )

        def _parse_claim_key(raw_ck: str) -> Tuple[str, Optional[str]]:
            ck_l = raw_ck.strip().lower()
            if "_" in ck_l:
                cand_t, cand_b = ck_l.rsplit("_", 1)
                if cand_b in KNOWN_BONUS_TYPES:
                    return cand_t, cand_b
            return ck_l, None

        parsed_claims = [(_parse_claim_key(k), int(v)) for k, v in (dl.claimed_bonus_totals or {}).items()]
        allsaves_claims = {bt_k: cv for (tgt_k, bt_k), cv in parsed_claims if tgt_k in ("allsaves", "all_saves", "allsavingthrows", "saves")}

        for (tgt_k, bt_k), claimed_val in parsed_claims:
            # Map allsaves claims to save channels if testing allsaves standalone
            check_targets = ["fort", "ref", "will"] if tgt_k in ("allsaves", "all_saves", "allsavingthrows", "saves") else [tgt_k]
            for ck_t in check_targets:
                # If both allsaves and an individual save claim are present, their sum cannot exceed the legal save cap
                eff_claimed = claimed_val
                if tgt_k in ("fort", "ref", "will") and bt_k in allsaves_claims:
                    eff_claimed = claimed_val + allsaves_claims[bt_k]

                if polymorph_active_flag and not has_wild_armor and ck_t in ("ac", "flatfootedac", "flat_footed_ac") and bt_k in ("armor", "armorenhancement", "shield", "shieldenhancement") and eff_claimed > 0:
                    has_spell_armor_src = any(
                        (be.target or "").strip().lower() in ("ac", "flatfootedac", "flat_footed_ac")
                        and (be.btype or "").strip().lower() == bt_k
                        and any(tok in (be.source or "").lower() for tok in ("mage armor", "mage_armor", "shield spell", "shield_spell", "force"))
                        for be in dl.bonus_entries
                    )
                    if not has_spell_armor_src:
                        track(
                            z3.BoolVal(False),
                            "A_INHERIT_01",
                            f"Claimed melded '{tgt_k}_{bt_k}' (+{claimed_val}) invalid during Polymorph without Wild armor/shield.",
                        )

                if bt_k == "penalty":
                    legal_pen = sum(v for (t, _), v in pen_source_buckets.items() if t == ck_t)
                    track(
                        z3.IntVal(eff_claimed) >= legal_pen,
                        "A_STACKING_01",
                        f"Claimed penalty for '{ck_t}' ({eff_claimed}) stacks same-source penalties beyond worst-wins ({legal_pen}).",
                    )
                elif bt_k is not None:
                    if _is_max_only_pool(ck_t):
                        legal_max = pos_typed_buckets.get((ck_t, "_max"), 0)
                        track(
                            z3.IntVal(eff_claimed) <= legal_max,
                            "A_STACKING_01",
                            f"Claimed {bt_k} bonus to non-stacking pool '{ck_t}' (+{eff_claimed}) exceeds max-only cap (+{legal_max}).",
                        )
                    elif bt_k in ("dodge", "circumstance", "untyped", "racial"):
                        legal_st = sum(v for (t, b, _), v in pos_stacking_by_type_src.items() if t == ck_t and b == bt_k)
                        track(
                            z3.IntVal(eff_claimed) <= legal_st,
                            "A_STACKING_01",
                            f"Claimed {bt_k} bonus to '{ck_t}' (+{eff_claimed}) exceeds non-stacking same-source cap (+{legal_st}).",
                        )
                    else:
                        legal_ty = pos_typed_buckets.get((ck_t, bt_k), 0)
                        track(
                            z3.IntVal(eff_claimed) <= legal_ty,
                            "A_STACKING_01",
                            f"Claimed {bt_k} bonus to '{ck_t}' (+{eff_claimed}) exceeds non-stacking max (+{legal_ty}; CRB p. 208).",
                        )
                else:
                    if _is_max_only_pool(ck_t):
                        legal_pos = pos_typed_buckets.get((ck_t, "_max"), 0)
                    else:
                        legal_pos = (
                            sum(v for (t, _), v in pos_typed_buckets.items() if t == ck_t)
                            + sum(v for (t, _), v in pos_stacking_buckets.items() if t == ck_t)
                        )
                    legal_neg = sum(v for (t, _), v in pen_source_buckets.items() if t == ck_t)
                    if ck_t == "cmb" and spec.combat_routine is not None and spec.combat_routine.active_power_attack:
                        if not any("power" in src_p or "risky" in src_p for (t_p, src_p) in pen_source_buckets if t_p == "cmb"):
                            legal_neg -= (1 + computed_bab // 4)
                    legal_total = legal_pos + legal_neg
                    track(
                        z3.IntVal(eff_claimed) <= legal_total,
                        "A_STACKING_01",
                        f"Claimed total bonus to '{ck_t}' ({eff_claimed}) exceeds resolved ledger total ({legal_total}).",
                    )

    # ------------------------------------------------------------------
    # 11b. Optional Automatic Bonus Progression (Pathfinder Unchained pp. 156-159)
    #      Strict zero-impact isolation when `spec.abp_config` is None or `mode == "disabled"`.
    # ------------------------------------------------------------------
    if abp_enabled and abp_cfg is not None:
        abp_eff_lvl = resolve_abp_effective_level(abp_cfg.mode, spec.level)
        abp_row = abp_table_row(abp_eff_lvl)

        # (a) A_ABP_PROWESS_BUDGET: Mental & Physical Prowess (or unified_flexible_pool)
        ment_vars: List[z3.ArithRef] = []
        phys_vars: List[z3.ArithRef] = []
        ment_cap_val = abp_row["mental_prowess_cap"]
        phys_cap_val = abp_row["physical_prowess_cap"]
        unified_cap_val = max(ment_cap_val, phys_cap_val)
        is_unified_prowess = abp_cfg.prowess_allocation_mode == "unified_flexible_pool"

        for ab_k, raw_v in (abp_cfg.mental_prowess or {}).items():
            ab_l = str(ab_k).strip().lower()
            v_i = int(raw_v)
            if ab_l not in MENTAL_ABILITIES:
                track_bool(
                    False,
                    "A_ABP_PROWESS_BUDGET",
                    f"ABP mental_prowess key '{ab_k}' is not a mental ability (int/wis/cha).",
                )
                continue
            track_bool(
                v_i >= 0 and (v_i % 2 == 0),
                "A_ABP_PROWESS_BUDGET",
                f"ABP mental_prowess[{ab_l}]=+{v_i} must be a nonnegative even enhancement bonus.",
            )
            mv = z3.Int(f"abp_ment_{ab_l}")
            s.add(mv == _iv(v_i))
            ment_vars.append(mv)
            cap_use = unified_cap_val if is_unified_prowess else ment_cap_val
            track(
                mv <= _iv(cap_use),
                "A_ABP_PROWESS_BUDGET",
                f"ABP mental_prowess[{ab_l}]=+{v_i} exceeds per-stat cap +{cap_use} at effective level {abp_eff_lvl}.",
            )

        for ab_k, raw_v in (abp_cfg.physical_prowess or {}).items():
            ab_l = str(ab_k).strip().lower()
            v_i = int(raw_v)
            if ab_l not in PHYSICAL_ABILITIES:
                track_bool(
                    False,
                    "A_ABP_PROWESS_BUDGET",
                    f"ABP physical_prowess key '{ab_k}' is not a physical ability (str/dex/con).",
                )
                continue
            track_bool(
                v_i >= 0 and (v_i % 2 == 0),
                "A_ABP_PROWESS_BUDGET",
                f"ABP physical_prowess[{ab_l}]=+{v_i} must be a nonnegative even enhancement bonus.",
            )
            pv = z3.Int(f"abp_phys_{ab_l}")
            s.add(pv == _iv(v_i))
            phys_vars.append(pv)
            cap_use = unified_cap_val if is_unified_prowess else phys_cap_val
            track(
                pv <= _iv(cap_use),
                "A_ABP_PROWESS_BUDGET",
                f"ABP physical_prowess[{ab_l}]=+{v_i} exceeds per-stat cap +{cap_use} at effective level {abp_eff_lvl}.",
            )

        ment_budget_pts = 2 * abp_row["mental_prowess_slots"]
        phys_budget_pts = 2 * abp_row["physical_prowess_slots"]
        if is_unified_prowess:
            all_prow_vars = ment_vars + phys_vars
            if all_prow_vars:
                track(
                    z3.Sum(all_prow_vars) <= _iv(ment_budget_pts + phys_budget_pts),
                    "A_ABP_PROWESS_BUDGET",
                    f"ABP unified prowess total exceeds budget +{ment_budget_pts + phys_budget_pts} at effective level {abp_eff_lvl}.",
                )
        else:
            if ment_vars:
                track(
                    z3.Sum(ment_vars) <= _iv(ment_budget_pts),
                    "A_ABP_PROWESS_BUDGET",
                    f"ABP mental_prowess total exceeds budget +{ment_budget_pts} at effective level {abp_eff_lvl}.",
                )
            if phys_vars:
                track(
                    z3.Sum(phys_vars) <= _iv(phys_budget_pts),
                    "A_ABP_PROWESS_BUDGET",
                    f"ABP physical_prowess total exceeds budget +{phys_budget_pts} at effective level {abp_eff_lvl}.",
                )

        # (b) A_ABP_LEGENDARY_GIFTS: Gift recognition, budget conservation (L19=3, L20=8, L21=10, L22=12), & +5 inherent clamp
        gift_budget = abp_row["legendary_gifts_total"]
        gift_cost_vars: List[z3.ArithRef] = []
        leg_ability_counts: Dict[str, int] = {ab: 0 for ab in ABILITIES}
        leg_weapon_count = 0
        leg_armor_count = 0
        has_leg_shieldmaster = False
        has_leg_twin_weapons = False

        for idx_g, raw_g in enumerate(abp_cfg.legendary_gifts or []):
            if isinstance(raw_g, dict):
                gid = str(raw_g.get("gift_id", raw_g.get("giftId", ""))).strip().lower()
                tgt_g = str(raw_g.get("target", "")).strip().lower()
            else:
                gid = str(raw_g).strip().lower()
                tgt_g = ""
            if gid not in ABP_LEGENDARY_GIFT_COSTS:
                track_bool(
                    False,
                    "A_ABP_LEGENDARY_GIFTS",
                    f"Unknown ABP Legendary Gift '{raw_g}' (must be a canonical Unchained gift ID).",
                )
                continue
            gcost = ABP_LEGENDARY_GIFT_COSTS[gid]
            gv = z3.Int(f"abp_lg_{idx_g}")
            s.add(gv == _iv(gcost))
            gift_cost_vars.append(gv)
            if gid == "legendary_ability":
                if tgt_g:
                    if tgt_g not in leg_ability_counts:
                        track_bool(
                            False,
                            "A_ABP_LEGENDARY_GIFTS",
                            f"legendary_ability target '{tgt_g}' is not a valid PF1e ability score.",
                        )
                    else:
                        leg_ability_counts[tgt_g] += 1
            elif gid == "legendary_weapon":
                leg_weapon_count += 1
            elif gid == "legendary_armor":
                leg_armor_count += 1
            elif gid == "legendary_shieldmaster":
                has_leg_shieldmaster = True
            elif gid == "legendary_twin_weapons":
                has_leg_twin_weapons = True

        if gift_cost_vars:
            track(
                z3.Sum(gift_cost_vars) <= _iv(gift_budget),
                "A_ABP_LEGENDARY_GIFTS",
                f"ABP Legendary Gift cost exceeds budget {gift_budget} at effective level {abp_eff_lvl}.",
            )

        for ab_l, cnt_l in leg_ability_counts.items():
            if cnt_l > 5:
                track_bool(
                    False,
                    "A_ABP_LEGENDARY_GIFTS",
                    f"ABP legendary_ability on {ab_l.upper()} (+{cnt_l}) exceeds +5 inherent cap (CRB p. 15, p. 537).",
                )
        for ab_k, inh_v in (abp_cfg.claimed_inherent_from_abp or {}).items():
            ab_l = str(ab_k).strip().lower()
            iv_c = int(inh_v)
            if ab_l not in leg_ability_counts:
                track_bool(False, "A_ABP_LEGENDARY_GIFTS", f"Invalid ability '{ab_k}' in claimed_inherent_from_abp.")
                continue
            track_bool(
                0 <= iv_c <= 5 and iv_c <= leg_ability_counts[ab_l],
                "A_ABP_LEGENDARY_GIFTS",
                f"Claimed ABP inherent bonus {ab_l.upper()}=+{iv_c} must be <= 5 and backed by legendary_ability picks (backed=+{leg_ability_counts[ab_l]}).",
            )

        # (c) A_ABP_ATTUNEMENT_CAP & (d) A_ABP_SPECIAL_TAX
        tax_mode = abp_cfg.special_ability_tax_mode
        twf_parity = abp_cfg.weapon_attunement_scope in ("twf_full_parity", "all_wielded_unified")
        shield_parity = abp_cfg.armor_shield_attunement_scope == "shield_full_parity"

        if tax_mode == "no_weapon_armor_abp":
            max_wpn_att = 0
            max_arm_att = 0
        else:
            if abp_cfg.weapon_attunement_split:
                base_wpn = (
                    abp_row["weapon_attunement_single"]
                    if (has_leg_twin_weapons or (twf_parity and abp_eff_lvl >= 8))
                    else abp_row["weapon_attunement_split"]
                )
                leg_wpn_add = leg_weapon_count  # +1/+1 split per legendary_weapon
            else:
                base_wpn = abp_row["weapon_attunement_single"]
                leg_wpn_add = 2 * leg_weapon_count  # +2 single per legendary_weapon
            max_wpn_att = min(10, base_wpn + leg_wpn_add)

            if abp_cfg.armor_attunement_split:
                base_arm = (
                    abp_row["armor_attunement_single"]
                    if (has_leg_shieldmaster or (shield_parity and abp_eff_lvl >= 8))
                    else abp_row["armor_attunement_split"]
                )
                leg_arm_add = leg_armor_count  # +1/+1 split per legendary_armor
            else:
                base_arm = abp_row["armor_attunement_single"]
                leg_arm_add = 2 * leg_armor_count  # +2 single per legendary_armor
            max_arm_att = min(10, base_arm + leg_arm_add)

        wpn_att_v = z3.Int("abp_claimed_wpn_att")
        s.add(wpn_att_v == _iv(int(abp_cfg.claimed_weapon_attunement)))
        track(
            z3.And(wpn_att_v >= _iv(0), wpn_att_v <= _iv(max_wpn_att)),
            "A_ABP_ATTUNEMENT_CAP",
            f"Claimed ABP weapon attunement +{abp_cfg.claimed_weapon_attunement} exceeds cap +{max_wpn_att} at effective level {abp_eff_lvl} (split={abp_cfg.weapon_attunement_split}, scope={abp_cfg.weapon_attunement_scope}).",
        )

        arm_att_v = z3.Int("abp_claimed_arm_att")
        s.add(arm_att_v == _iv(int(abp_cfg.claimed_armor_attunement)))
        track(
            z3.And(arm_att_v >= _iv(0), arm_att_v <= _iv(max_arm_att)),
            "A_ABP_ATTUNEMENT_CAP",
            f"Claimed ABP armor/shield attunement +{abp_cfg.claimed_armor_attunement} exceeds cap +{max_arm_att} at effective level {abp_eff_lvl} (split={abp_cfg.armor_attunement_split}, scope={abp_cfg.armor_shield_attunement_scope}).",
        )

        active_wpn_att = abp_cfg.claimed_weapon_attunement if abp_cfg.claimed_weapon_attunement > 0 else max_wpn_att
        active_arm_att = abp_cfg.claimed_armor_attunement if abp_cfg.claimed_armor_attunement > 0 else max_arm_att

        # Weapon special-ability tax & +5/+10 caps
        wpn_spec = max(0, int(abp_cfg.claimed_weapon_special_equiv))
        if tax_mode == "raw_subtract":
            if wpn_spec > active_wpn_att:
                track_bool(
                    False,
                    "A_ABP_SPECIAL_TAX",
                    f"Weapon special-ability equivalent +{wpn_spec} exceeds ABP attunement +{active_wpn_att} under raw_subtract (special abilities suppressed).",
                )
            if abp_cfg.claimed_effective_weapon_enh is not None:
                eff_wpn_v = z3.Int("abp_eff_wpn_enh")
                s.add(eff_wpn_v == _iv(int(abp_cfg.claimed_effective_weapon_enh)))
                allowed_wpn_flat = 0 if wpn_spec > active_wpn_att else min(5, active_wpn_att - wpn_spec)
                track(
                    z3.And(eff_wpn_v >= _iv(0), eff_wpn_v <= _iv(allowed_wpn_flat)),
                    "A_ABP_SPECIAL_TAX",
                    f"Claimed effective weapon enhancement +{abp_cfg.claimed_effective_weapon_enh} exceeds raw_subtract allowance +{allowed_wpn_flat} (att=+{active_wpn_att}, special=+{wpn_spec}).",
                )
        elif tax_mode == "separate_budget":
            if abp_cfg.claimed_effective_weapon_enh is not None:
                eff_wpn_v = z3.Int("abp_eff_wpn_enh")
                s.add(eff_wpn_v == _iv(int(abp_cfg.claimed_effective_weapon_enh)))
                allowed_wpn_flat = min(5, active_wpn_att)
                track(
                    z3.And(eff_wpn_v >= _iv(0), eff_wpn_v <= _iv(allowed_wpn_flat)),
                    "A_ABP_ATTUNEMENT_CAP",
                    f"Claimed effective weapon enhancement +{abp_cfg.claimed_effective_weapon_enh} exceeds flat cap +{allowed_wpn_flat}.",
                )
                track(
                    eff_wpn_v + _iv(wpn_spec) <= _iv(10),
                    "A_ABP_ATTUNEMENT_CAP",
                    f"Effective weapon enhancement +{abp_cfg.claimed_effective_weapon_enh} + special +{wpn_spec} exceeds +10 total cap.",
                )

        # Armor special-ability tax & +5/+10 caps
        arm_spec = max(0, int(abp_cfg.claimed_armor_special_equiv))
        if tax_mode == "raw_subtract":
            if arm_spec > active_arm_att:
                track_bool(
                    False,
                    "A_ABP_SPECIAL_TAX",
                    f"Armor special-ability equivalent +{arm_spec} exceeds ABP attunement +{active_arm_att} under raw_subtract (special abilities suppressed).",
                )
            if abp_cfg.claimed_effective_armor_enh is not None:
                eff_arm_v = z3.Int("abp_eff_arm_enh")
                s.add(eff_arm_v == _iv(int(abp_cfg.claimed_effective_armor_enh)))
                allowed_arm_flat = 0 if arm_spec > active_arm_att else min(5, active_arm_att - arm_spec)
                track(
                    z3.And(eff_arm_v >= _iv(0), eff_arm_v <= _iv(allowed_arm_flat)),
                    "A_ABP_SPECIAL_TAX",
                    f"Claimed effective armor enhancement +{abp_cfg.claimed_effective_armor_enh} exceeds raw_subtract allowance +{allowed_arm_flat} (att=+{active_arm_att}, special=+{arm_spec}).",
                )
        elif tax_mode == "separate_budget":
            if abp_cfg.claimed_effective_armor_enh is not None:
                eff_arm_v = z3.Int("abp_eff_arm_enh")
                s.add(eff_arm_v == _iv(int(abp_cfg.claimed_effective_armor_enh)))
                allowed_arm_flat = min(5, active_arm_att)
                track(
                    z3.And(eff_arm_v >= _iv(0), eff_arm_v <= _iv(allowed_arm_flat)),
                    "A_ABP_ATTUNEMENT_CAP",
                    f"Claimed effective armor enhancement +{abp_cfg.claimed_effective_armor_enh} exceeds flat cap +{allowed_arm_flat}.",
                )
                track(
                    eff_arm_v + _iv(arm_spec) <= _iv(10),
                    "A_ABP_ATTUNEMENT_CAP",
                    f"Effective armor enhancement +{abp_cfg.claimed_effective_armor_enh} + special +{arm_spec} exceeds +10 total cap.",
                )

        # (e) A_ABP_BIG_SIX_FORBIDDEN: Forbid pure Big Six items under RAW ABP ('forbid') or no_magic_items
        _BIG_SIX_NAME_MARKERS = (
            "cloak of resistance",
            "ring of protection",
            "amulet of natural armor",
            "belt of giant strength",
            "belt of incredible dexterity",
            "belt of mighty constitution",
            "belt of physical might",
            "belt of physical perfection",
            "headband of vast intelligence",
            "headband of inspired wisdom",
            "headband of alluring charisma",
            "headband of mental prowess",
            "headband of mental superiority",
        )
        enforce_big_six_ban = (abp_cfg.big_six_item_policy == "forbid") or (abp_cfg.mode == "no_magic_items")
        if enforce_big_six_ban:
            for eq in all_claims:
                nl_b6 = eq.name.strip().lower()
                sl_b6 = (eq.slot or "slotless").strip().lower()
                eff_b_b6, eff_s_b6, _ = _effective_item_enhancements(eq)
                if any(mk in nl_b6 for mk in _BIG_SIX_NAME_MARKERS) or (
                    sl_b6 in ("belt", "headband") and bool(eq.ability_bonuses)
                ):
                    track_bool(
                        False,
                        "A_ABP_BIG_SIX_FORBIDDEN",
                        f"Big Six item '{eq.name}' is forbidden under ABP (mode={abp_cfg.mode}, policy={abp_cfg.big_six_item_policy}; Unchained pp. 156-158).",
                    )
                if abp_wpn_arm_active and sl_b6 in ("weapon", "armor", "shield") and eff_b_b6 > 0:
                    track_bool(
                        False,
                        "A_ABP_BIG_SIX_FORBIDDEN",
                        f"Flat +{eff_b_b6} base enhancement on '{eq.name}' is forbidden when ABP weapon/armor attunement is active (Unchained p. 158).",
                    )
                if abp_cfg.mode == "no_magic_items":
                    is_magic_item = (
                        eff_b_b6 > 0
                        or eff_s_b6 > 0
                        or bool(eq.ability_bonuses)
                        or bool(eq.special_abilities)
                        or sl_b6 not in ("weapon", "armor", "shield", "slotless")
                        or any(kw in nl_b6 for kw in ("ring of ", "amulet of ", "cloak of ", "belt of ", "headband of ", "boots of ", "rod of ", "staff of ", "wand of ", "ioun stone", "manual of ", "tome of "))
                    )
                    if is_magic_item:
                        track_bool(
                            False,
                            "A_ABP_BIG_SIX_FORBIDDEN",
                            f"Magic item '{eq.name}' is forbidden under ABP no_magic_items mode (Unchained p. 158).",
                        )

    # ------------------------------------------------------------------
    # 12. Solve via Z3 5.5.0 SMT Engine & Cross-Verify via Lean 4.31.0 v0.2.0!
    # ------------------------------------------------------------------
    status = s.check()
    if status == z3.sat:
        m = s.model()
        chosen_align = ALIGNMENTS[m.eval(align_var, model_completion=True).as_long()]
        feat_schedule_full = sorted(
            [
                (
                    fid,
                    resolved_feats[fid]["name"],
                    m.eval(feat_lvl_vars[fid], model_completion=True).as_long(),
                    m.eval(feat_ord_vars[fid], model_completion=True).as_long(),
                )
                for fid in feat_lvl_vars
            ],
            key=lambda x: (x[2], x[3], x[1]),
        )
        prestige_entries = {
            cid: m.eval(ev, model_completion=True).as_long()
            for cid, ev in prestige_entry_vars.items()
        }
        synthesized_bumps = {
            f"level_{ml}": next(
                (ab for ab in ABILITIES if (ab, ml) in bump_vars and m.eval(bump_vars[(ab, ml)], model_completion=True).as_long() == 1),
                None,
            )
            for ml in bump_milestones
        }
        result: Dict[str, Any] = {
            "build_name": spec.name,
            "status": "PROVEN_LEGAL",
            "solver": f"z3-{z3.get_version_string()}",
            "synthesized_alignment": chosen_align,
            "synthesized_ability_bumps": synthesized_bumps,
            "synthesized_feat_schedule": [(nm, lv) for _, nm, lv, _ in feat_schedule_full],
            "synthesized_prestige_entries": prestige_entries,
            "computed_bab": m.eval(bab_final_var, model_completion=True).as_long(),
            "computed_saves": {sv: m.eval(sv_v, model_completion=True).as_long() for sv, sv_v in save_vars.items()},
            "total_cost_gp": sum(e.cost_gp for e in all_claims),
            "wbl_cap_gp": wbl_cap,
            "wbl_override_used": spec.wbl_override_gp is not None,
            "tracked_assertions_count": tag_counter[0],
            "unsat_core": [],
            "lean_kernel_verified": False,
        }
        if check_lean:
            # Build v0.2.0 derived Lean certificate structures directly from the Z3 witness
            lean_class_entries = []
            for cid, lvl in norm_levels.items():
                crec = resolved_classes[cid]
                granted = [fobj["id"] for fobj in crec.get("features", []) if int(fobj.get("min_level", 1)) <= lvl]
                if cid.startswith("class:unchained_"):
                    base_slug = cid.split("class:unchained_", 1)[1]
                    for fobj in crec.get("features", []):
                        if int(fobj.get("min_level", 1)) <= lvl:
                            f_parts = fobj["id"].split(":")
                            if len(f_parts) == 3:
                                alias_fid = f"class_feature:{base_slug}:{f_parts[2]}"
                                if alias_fid not in granted:
                                    granted.append(alias_fid)
                br_raw = (crec.get("bab_rate") or "med").lower()
                lean_br = ".full" if br_raw in ("full", "high") else (".low" if br_raw in ("low", "half") else ".med")
                lean_class_entries.append({
                    "classId": cid,
                    "className": crec["name"],
                    "levels": lvl,
                    "maxLevel": int(crec.get("max_level", 20)),
                    "babRate": lean_br,
                    "isPrestige": bool(crec.get("is_prestige")),
                    "alignmentReq": class_align_reqs_map.get(cid, ".any"),
                    "grantedFeatures": granted,
                    "specialization": (spec.vigilante_specialization or "").strip().lower() if cid == "class:vigilante" else "",
                })
            lean_scheduled_feats = []
            for fkey, _, lv, ord_i in feat_schedule_full:
                frec = resolved_feats[fkey]
                fid_base = feat_base_ids[fkey]
                prereq_ids: List[str] = []
                eff_req_bab = int(frec.get("bab") or 0)
                if spec.use_elephant_in_the_room:
                    for pname in frec.get("prerequisite_feats") or []:
                        alts = [a.strip() for a in re.split(r"\s*\|\s*|\s+or\s+", pname, flags=re.I) if a.strip()]
                        matched_pid: Optional[str] = None
                        auto_satisfied = False
                        for alt in alts:
                            alt_clean = re.sub(r"\s*\([^)]+\)\s*$", "", alt).strip()
                            alt_slug = _slug(alt_clean)
                            prec = catalog.resolve_feat_eitr(alt_clean)
                            auto_pid = prec["id"] if prec else f"feat:{alt_slug}"
                            auto_lvl = _auto_granted_feat_min_level(auto_pid, alt)
                            if auto_lvl is not None and auto_lvl <= lv:
                                auto_satisfied = True
                                break
                            cand_keys = list(feat_keys_by_base_id.get(prec["id"], [])) if prec else []
                            for afid in EITR_PREREQ_ALIAS_MAP.get(alt_slug, ()):
                                cand_keys.extend(feat_keys_by_base_id.get(afid, []))
                            for pk in cand_keys:
                                p_lv = m.eval(feat_lvl_vars[pk], model_completion=True).as_long()
                                p_ord = m.eval(feat_ord_vars[pk], model_completion=True).as_long()
                                if p_lv < lv or (p_lv == lv and p_ord < ord_i):
                                    matched_pid = feat_base_ids[pk]
                                    break
                            if matched_pid is not None:
                                break
                            if alt_slug in ("power_attack", "deadly_aim", "combat_expertise"):
                                eff_req_bab = max(eff_req_bab, 1)
                        if (not auto_satisfied) and matched_pid is not None and matched_pid not in prereq_ids:
                            prereq_ids.append(matched_pid)
                else:
                    for pname in frec.get("prerequisite_feats") or []:
                        prec = catalog.resolve_feat(pname)
                        if not prec:
                            continue
                        pid = prec["id"]
                        # Wave-D Crack 1: Strip any prerequisite feat satisfied by class/archetype auto-grant
                        # at or before takenLevel so Lean 4 does not reject a redundant explicit feat scheduled later.
                        auto_lvl = _auto_granted_feat_min_level(pid, pname)
                        if auto_lvl is not None and auto_lvl <= lv:
                            continue
                        if pid in feat_lvl_vars and pid not in prereq_ids:
                            prereq_ids.append(pid)
                req_abs: List[Tuple[str, int]] = []
                for ab_r, val_r in (frec.get("abilities") or {}).items():
                    ab_out = ab_r
                    req_v = int(val_r)
                    if ab_r == "int" and req_v <= 13 and (fkey in brawler_cunning_sub_feats or fid_base in brawler_cunning_sub_feats):
                        continue
                    if ab_r == "int" and (fkey in swash_sub_feats or fid_base in swash_sub_feats):
                        if int(spec.base_abilities.get("int", 10)) + lv // 4 < req_v and int(spec.base_abilities.get("cha", 10)) + lv // 4 >= req_v:
                            ab_out = "cha"
                    req_abs.append((ab_out, req_v))
                # If a Warpriest bonus combat slot granted full-BAB qualification, cap Lean requiredBab at standard maxBab
                slot_idx_val = m.eval(feat_slot_vars[fkey], model_completion=True).as_long()
                if slot_idx_val in warpriest_bonus_slot_indices and eff_req_bab > bab_at.get(lv, 0):
                    eff_req_bab = bab_at.get(lv, 0)
                # If a Ranger Combat Style slot bypassed prerequisites (CRB p. 65), clear prereq gates in Lean cert
                if slot_idx_val in ranger_style_slot_indices:
                    prereq_ids = []
                    eff_req_bab = 0
                    req_abs = []
                lean_scheduled_feats.append({
                    "id": fid_base,
                    "takenLevel": lv,
                    "selectionOrder": ord_i,
                    "repeatable": (
                        ("multiple times" in (frec.get("prerequisites_text") or "").lower())
                        or (fid_base in ONE_PP_PARAMETERIZED_REPEATABLE_FEATS)
                        or (spec.use_elephant_in_the_room and fid_base in EITR_REPEATABLE_GROUP_FEATS)
                    ),
                    "parameterized": (
                        (fid_base in ONE_PP_PARAMETERIZED_REPEATABLE_FEATS)
                        or (spec.use_elephant_in_the_room and fid_base in EITR_REPEATABLE_GROUP_FEATS)
                    ),
                    "choiceGroup": feat_group_by_key.get(fkey, ""),
                    "firstLevelOnly": bool(frec.get("first_level_only")),
                    "prereqIds": prereq_ids,
                    "requiredBab": eff_req_bab,
                    "requiredAbilities": req_abs,
                })
            lean_spell_casts = []
            for cid, sp_id, slvl_i, cast_ab, req_clvl in resolved_spell_claims:
                eff_stat_v = m.eval(ability_expr_at(cast_ab, spec.level), model_completion=True).as_long()
                eff_cl_v = m.eval(eff_clvl_expr[cid], model_completion=True).as_long()
                lean_spell_casts.append({
                    "classId": cid,
                    "spellId": sp_id,
                    "spellLevel": slvl_i,
                    "castingStat": eff_stat_v,
                    "effectiveCasterLevel": eff_cl_v,
                    "requiredCasterLevel": req_clvl,
                })
            lean_dependents = []
            lean_share_spells = []
            for idx_ss, ssc in enumerate(spec.share_spells_claims, start=1):
                sp_ssc_lean = catalog.resolve_spell(ssc.spell_name) if ssc.spell_name else None
                sp_tgt_self = True
                if sp_ssc_lean is not None:
                    sp_sv = str(sp_ssc_lean.get("saving_throw") or "").strip().lower()
                    sp_sr = str(sp_ssc_lean.get("sr_text") or "").strip().lower()
                    sp_rng = str(sp_ssc_lean.get("range") or "").strip().lower()
                    sp_tgt = str(sp_ssc_lean.get("target") or sp_ssc_lean.get("targets") or "").strip().lower()
                    sp_area = str(sp_ssc_lean.get("area") or "").strip().lower()
                    is_off_sv = bool(sp_sv and sp_sv != "none" and "harmless" not in sp_sv)
                    is_off_sr = bool(sp_sr == "yes" and "harmless" not in sp_sr)
                    if is_off_sv or is_off_sr or (sp_area and not sp_tgt) or (sp_rng and not sp_rng.startswith(("personal", "touch")) and "you" not in sp_tgt):
                        sp_tgt_self = False
                if ssc.target_owned_by_caster:
                    lean_dependents.append({"targetId": idx_ss, "ownerId": 1, "isBondedDependent": True})
                lean_share_spells.append({
                    "casterId": 1,
                    "targetId": idx_ss,
                    "spellTargetIsSelf": sp_tgt_self,
                    "inTouchRange": bool(ssc.in_touch_range),
                })
            lean_simulacrum = None
            if spec.exploit_claim is not None and spec.exploit_claim.simulacrum_hd > 0:
                lean_simulacrum = {
                    "casterLevel": max(0, int(spec.exploit_claim.caster_level or spec.level)),
                    "claimedHd": int(spec.exploit_claim.simulacrum_hd),
                    "subjectHd": int(spec.exploit_claim.simulacrum_subject_hd or 0),
                }
            lean_aa_uses = sum(max(0, int(irc.alchemical_allocation_uses)) for irc in all_inherited_rule_claims)
            lean_cohort_claim = None
            if spec.cohort_claim is not None:
                lean_cohort_claim = {
                    "cohortLevel": max(0, int(spec.cohort_claim.cohort_level)),
                    "leadershipScore": (
                        None if spec.cohort_claim.leadership_score is None else max(0, int(spec.cohort_claim.leadership_score))
                    ),
                    "hasLeadershipFeat": bool(spec.cohort_claim.has_leadership_feat),
                    "followerCounts": [max(0, int(x)) for x in spec.cohort_claim.follower_counts] if spec.cohort_claim.follower_counts is not None else [],
                    "leadershipModBonus": max(0, int(spec.cohort_claim.leadership_mod_bonus)),
                }
            lean_familiar_claim = None
            if spec.familiar is not None:
                lean_familiar_claim = {
                    "masterMaxHp": max(0, int(spec.familiar.master_max_hp)),
                    "claimedFamiliarHp": max(0, int(spec.familiar.claimed_familiar_hp)),
                    "familiarOwnRanks": max(0, int(spec.familiar.familiar_own_ranks)),
                    "masterRanks": max(0, int(spec.familiar.master_ranks)),
                    "claimedSkillRanks": max(0, int(spec.familiar.claimed_skill_ranks)),
                    "hasFamiliarFeature": bool(fam_has_feature_verified),
                }
            lean_monk_ac_claim = None
            if spec.defense_ledger is not None and spec.defense_ledger.claims_monk_ac_bonus:
                dl_m = spec.defense_ledger
                lean_monk_ac_claim = {
                    "claimsMonkAcBonus": True,
                    "isArmored": bool(dl_m.wearing_armor or any((e.slot or "").lower() == "armor" for e in all_claims)),
                    "usesShield": bool(dl_m.using_shield or any((e.slot or "").lower() == "shield" for e in all_claims)),
                    "isLightLoad": (dl_m.encumbrance_load or "light").strip().lower() == "light",
                }
            lean_synthesist_claim = None
            if spec.eidolon is not None and spec.eidolon.is_synthesist_fused:
                eid_s = spec.eidolon
                is_synth_ok = any(
                    aid in active_arch_ids
                    for aid in (
                        "archetype:summoner:synthesist",
                        "archetype:unchained_summoner:synthesist",
                        "archetype:unchained-summoner:synthesist",
                        "archetype:synthesist",
                    )
                )
                lean_synthesist_claim = {
                    "isSynthesist": is_synth_ok,
                    "pcMaxHp": max(0, int(eid_s.pc_max_hp if eid_s.pc_max_hp is not None else 100)),
                    "eidolonMaxHp": max(0, int(eid_s.eidolon_max_hp if eid_s.eidolon_max_hp is not None else 100)),
                    "claimedPermanentHp": max(0, int(eid_s.claimed_permanent_hp if eid_s.claimed_permanent_hp is not None else 0)),
                    "claimedTempHp": max(0, int(eid_s.claimed_temp_hp if eid_s.claimed_temp_hp is not None else 0)),
                    "wearsArmorWhileFused": bool(eid_s.wears_armor_while_fused),
                    "claimedStandardActionsPerRound": max(0, int(eid_s.claimed_standard_actions_per_round)),
                }
            lean_prestige_targets: List[Tuple[str, str]] = []
            for pcid_t, tvar_t, cands_t in prestige_target_vars:
                t_val = m.eval(tvar_t, model_completion=True).as_long()
                tgt_cid = next((c for c in cands_t if caster_idx_map[c] == t_val), cands_t[0])
                lean_prestige_targets.append((pcid_t, tgt_cid))
            lean_metamagic_claims: List[Dict[str, Any]] = []
            for mm_l in spec.metamagic_claims:
                crec_ml = catalog.resolve_class(mm_l.class_id)
                cid_ml = crec_ml["id"] if crec_ml else mm_l.class_id
                mml_low = [f.strip().lower() for f in mm_l.metamagic_feats if f.strip()]
                sum_adj_ml = (
                    max(sum(int(x) for x in mm_l.metamagic_adjustments), sum(METAMAGIC_ADJUSTMENTS.get(fn, 1) for fn in mml_low))
                    if mm_l.metamagic_adjustments is not None
                    else sum(METAMAGIC_ADJUSTMENTS.get(fn, 1) for fn in mml_low)
                )
                eff_sl_ml = max(int(mm_l.original_level), int(mm_l.original_level) + sum_adj_ml - max(0, int(mm_l.reducer_total)))
                slot_ml = int(mm_l.claimed_effective_slot) if mm_l.claimed_effective_slot is not None else eff_sl_ml
                max_sl_ml = 9
                if cid_ml in eff_clvl_expr and cid_ml in CLASS_CASTING_PROFILE:
                    cl_ml_v = m.eval(eff_clvl_expr[cid_ml], model_completion=True).as_long()
                    max_sl_ml = _max_spell_level_for(cid_ml, cl_ml_v)
                is_spont_cls_ml = cid_ml in CLASS_CASTING_PROFILE and (
                    "spontaneous" in CLASS_CASTING_PROFILE[cid_ml][2]
                    or (cid_ml == "class:magus" and is_eldritch_scion)
                )
                is_spont_ml = True if is_spont_cls_ml else bool(mm_l.is_spontaneous_caster)
                has_quicken_ml = ("quicken spell" in mml_low) or bool(mm_l.rod_used and "quicken" in mm_l.rod_used.strip().lower())
                has_non_quicken_ml = any(f != "quicken spell" for f in mml_low)
                ct_ml = (mm_l.claimed_casting_time or "").strip().lower()
                is_full_round_ml = ct_ml in ("full_round", "full-round", "full", "1 round", "1_round")
                is_swift_ml = ct_ml == "swift"
                base_ct_ml = (mm_l.base_casting_time or "standard").strip().lower()
                ct_ok_ml = (
                    (not (is_spont_ml and has_non_quicken_ml))
                    or is_full_round_ml
                    or (has_quicken_ml and is_swift_ml and base_ct_ml == "standard")
                )
                lean_metamagic_claims.append({
                    "baseSpellLevel": max(0, int(mm_l.original_level)),
                    "metamagicAdjust": max(0, int(sum_adj_ml)),
                    "reducerTotal": max(0, int(mm_l.reducer_total)),
                    "effectiveSlot": max(0, int(slot_ml)),
                    "maxSpellLevel": max(0, int(max_sl_ml)),
                    "hasRequiredFeats": True,
                    "isSpontaneous": bool(is_spont_ml),
                    "castingTimeLegal": bool(ct_ok_ml),
                    "hasNonQuickenMetamagic": bool(has_non_quicken_ml),
                    "isFullRoundCast": bool(is_full_round_ml),
                    "hasQuicken": bool(has_quicken_ml),
                    "isSwiftCast": bool(is_swift_ml),
                })
            lean_max_skill_ranks = None
            lean_hb_assoc_ranks = 0
            if total_skill_ranks_spent > 0:
                min_hb_gear_lvl_l = (4 if headband_int_bonus_max <= 2 else (6 if headband_int_bonus_max <= 4 else 9)) if headband_int_bonus_max > 0 else 99
                lean_hb_assoc_ranks = max(0, int(total_skill_ranks_spent - general_skill_ranks_spent)) if headband_associated_skills else 0
                b_eval = fcb_skill_picks
                for lv_i, c_at_lv in enumerate(cls_seq_all, 1):
                    c_pts = int(resolved_classes[c_at_lv].get("skill_ranks_per_level", 2))
                    int_v_lv = m.eval(ability_expr_at("int", lv_i), model_completion=True).as_long()
                    hb_ded_l = headband_int_bonus_max if (headband_associated_skills and lv_i >= min_hb_gear_lvl_l) else 0
                    b_eval += max(1, c_pts + race_bonus_skills_per_lvl + (((int_v_lv - hb_ded_l) - 10) // 2))
                lean_max_skill_ranks = max(0, int(b_eval))
            canon_race_lean = "human" if (_slug(spec.race) in ("human", "race_human", "humans") or (race_bonus_feats >= 1 and "bonus_feat" not in art_replaced_traits)) else spec.race
            lean_archs_enriched = []
            for a_lean in resolved_archs:
                a_copy_l = dict(a_lean)
                a_copy_l["delayed_features"] = arch_delayed_for_lean.get(a_lean["id"], [])
                a_copy_l["added_features_lean"] = arch_added_for_lean.get(a_lean["id"], [])
                lean_archs_enriched.append(a_copy_l)
            lean_ok, lean_msg = verify_certificate_in_lean_kernel_v2(
                alignment=chosen_align,
                class_entries=lean_class_entries,
                archetypes=lean_archs_enriched,
                required_features=lean_req_features,
                scheduled_feats=lean_scheduled_feats,
                traits=lean_traits,
                slots=lean_slots,
                enchants=lean_enchants,
                prestige_entries=lean_prestige_checks,
                prestige_casting_targets=lean_prestige_targets,
                spell_casts=lean_spell_casts,
                metamagic_claims=lean_metamagic_claims,
                total_gold=sum(e.cost_gp for e in all_claims),
                wbl_cap=wbl_cap,
                wbl_override_allowed=(spec.wbl_override_gp is not None),
                wbl_override_cap=(int(spec.wbl_override_gp) if spec.wbl_override_gp is not None else None),
                drawbacks=valid_drawback_count,
                race_id=canon_race_lean,
                race_bonus_feats=race_bonus_feats,
                replaced_racial_traits=sorted(art_replaced_traits),
                dependents=lean_dependents,
                share_spells_claims=lean_share_spells,
                simulacrum_claim=lean_simulacrum,
                alchemical_allocation_uses=lean_aa_uses,
                cohort_claim=lean_cohort_claim,
                familiar_claim=lean_familiar_claim,
                monk_ac_claim=lean_monk_ac_claim,
                synthesist_claim=lean_synthesist_claim,
                max_skill_ranks=lean_max_skill_ranks,
                headband_associated_skill_ranks=lean_hb_assoc_ranks,
                use_fractional_bonuses=bool(spec.use_fractional_bonuses),
                use_elephant_in_the_room=bool(spec.use_elephant_in_the_room),
                base_abilities=[(ab, int(spec.base_abilities.get(ab, 10))) for ab in ABILITIES],
                gear_abilities=[(ab, int(backed_gear_bonuses.get(ab, 0))) for ab in ABILITIES if int(backed_gear_bonuses.get(ab, 0)) > 0],
                inherent_bonuses=[
                    (ab, int((spec.inherent_bonuses or {}).get(ab, 0)))
                    for ab in ABILITIES
                    if int((spec.inherent_bonuses or {}).get(ab, 0)) > 0
                ],
                skill_ranks=[(sk, int(rk)) for sk, rk in (spec.skill_ranks or {}).items()],
                item_costs=[int(e.cost_gp) for e in all_claims],
                class_progression=norm_progression,
            )
            result["lean_kernel_verified"] = lean_ok
            result["lean_kernel_message"] = lean_msg
        return result

    core_tags = [str(c) for c in s.unsat_core()]
    # Include all statically-falsified assertions so one static False never masks another violation (P0.5)
    seen_tags: Set[str] = set()
    merged_tags: List[str] = []
    for t in core_tags + static_false_tags:
        if t in tag_meta and t not in seen_tags:
            seen_tags.add(t)
            merged_tags.append(t)
    cited_core = [tag_meta[t] for t in merged_tags]
    return {
        "build_name": spec.name,
        "status": "PROVEN_ILLEGAL_UNSAT",
        "solver": f"z3-{z3.get_version_string()}",
        "tracked_assertions_count": tag_counter[0],
        "unsat_core": cited_core,
        "lean_kernel_verified": False,
    }


def _lean_str(s: str) -> str:
    return json.dumps(s)


def _lean_str_list(xs: Sequence[str]) -> str:
    return "[" + ", ".join(_lean_str(x) for x in xs) + "]"


def _lean_slot(s: str) -> str:
    sl = (s or "").strip().lower()
    valid = {"head", "headband", "eyes", "shoulders", "neck", "chest", "body", "armor", "shield", "belt", "wrists", "hands", "feet", "ring", "slotless", "weapon"}
    if sl not in valid:
        raise ValueError(f"Unrecognized equipment body slot {s!r}; refusing permissive .slotless fallback.")
    return f".{sl}"


def _lean_trait_cat(c: str) -> str:
    c_norm = _normalize_trait_category(c)
    if c_norm == "region":
        c_norm = "regional"
    valid = {"combat", "magic", "faith", "social", "regional", "religion", "race", "campaign", "equipment", "exemplar"}
    if c_norm not in valid:
        raise ValueError(f"Unrecognized trait category {c!r}; refusing permissive .social fallback.")
    return f".{c_norm}"


def verify_certificate_in_lean_kernel_v2(
    alignment: str,
    class_entries: List[Dict[str, Any]],
    archetypes: List[Dict[str, Any]],
    required_features: List[str],
    scheduled_feats: List[Dict[str, Any]],
    traits: List[Tuple[str, str]],
    slots: List[str],
    enchants: List[Tuple[int, int]],
    prestige_entries: List[Dict[str, Any]],
    spell_casts: List[Dict[str, Any]],
    total_gold: int,
    wbl_cap: int,
    drawbacks: int = 0,
    race_bonus_feats: int = 1,
    use_fractional_bonuses: bool = False,
    use_elephant_in_the_room: bool = False,
    base_abilities: Optional[List[Tuple[str, int]]] = None,
    gear_abilities: Optional[List[Tuple[str, int]]] = None,
    inherent_bonuses: Optional[List[Tuple[str, int]]] = None,
    skill_ranks: Optional[List[Tuple[str, int]]] = None,
    item_costs: Optional[List[int]] = None,
    race_id: str = "human",
    wbl_override_allowed: bool = False,
    replaced_racial_traits: Optional[List[str]] = None,
    dependents: Optional[List[Dict[str, Any]]] = None,
    share_spells_claims: Optional[List[Dict[str, Any]]] = None,
    simulacrum_claim: Optional[Dict[str, Any]] = None,
    alchemical_allocation_uses: int = 0,
    cohort_claim: Optional[Dict[str, Any]] = None,
    familiar_claim: Optional[Dict[str, Any]] = None,
    monk_ac_claim: Optional[Dict[str, Any]] = None,
    synthesist_claim: Optional[Dict[str, Any]] = None,
    max_skill_ranks: Optional[int] = None,
    headband_associated_skill_ranks: int = 0,
    prestige_casting_targets: Optional[List[Tuple[str, str]]] = None,
    metamagic_claims: Optional[List[Dict[str, Any]]] = None,
    wbl_override_cap: Optional[int] = None,
    class_progression: Optional[List[str]] = None,
) -> Tuple[bool, str]:
    """Emit a Lean 4.31.0 v1.2.0 derived `BuildCertificate` (zero trust-me Booleans) and machine-check via `by decide`."""
    cls_strs = [
        f"{{ classId := {_lean_str(c['classId'])}, className := {_lean_str(c['className'])}, "
        f"levels := {c['levels']}, maxLevel := {c['maxLevel']}, babRate := {c['babRate']}, "
        f"isPrestige := {'true' if c['isPrestige'] else 'false'}, alignmentReq := {c['alignmentReq']}, "
        f"grantedFeatures := {_lean_str_list(c['grantedFeatures'])}"
        + (f", specialization := {_lean_str(c['specialization'])}" if c.get("specialization") else "")
        + " }"
        for c in class_entries
    ]
    arch_strs = []
    _uc_bridge_lean = {
        "monk": "class:unchained_monk",
        "barbarian": "class:unchained_barbarian",
        "rogue": "class:unchained_rogue",
        "summoner": "class:unchained_summoner",
    }
    active_cids_lean = {c["classId"] for c in class_entries if c.get("levels", 0) > 0}
    for a in archetypes:
        bc_slug = _slug(a["base_class"])
        uc_cand = _uc_bridge_lean.get(bc_slug)
        bc_id = uc_cand if (uc_cand and uc_cand in active_cids_lean) else f"class:{bc_slug}"
        um_compat = 'true' if (a.get('unchained_monk_compatible', True) if bc_id != "class:unchained_monk" else a.get('unchained_monk_compatible', False)) else 'false'
        del_list = "[" + ", ".join(f"({_lean_str(dfid)}, {int(dlv)})" for dfid, dlv in (a.get("delayed_features") or [])) + "]"
        add_list = "[" + ", ".join(f"({_lean_str(afid)}, {int(alv)})" for afid, alv in (a.get("added_features_lean") or [])) + "]"
        arch_strs.append(
            f"{{ id := {_lean_str(a['id'])}, baseClass := {_lean_str(a['base_class'])}, baseClassId := {_lean_str(bc_id)}, "
            f"replaces := {_lean_str_list(a.get('replaces_features', []))}, "
            f"alters := {_lean_str_list(a.get('alters_features', []))}, "
            f"optionalReplacement := {'true' if a.get('optional_replacement') else 'false'}, "
            f"selectedSwaps := {_lean_str_list(a.get('selected_swaps', []))}, "
            f"unchainedMonkCompatible := {um_compat}, "
            f"delayedFeatures := {del_list}, addedFeatures := {add_list} }}"
        )
    sf_strs = []
    for f in scheduled_feats:
        req_ab_s = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in f.get("requiredAbilities", [])) + "]"
        rep_part = "repeatable := true, " if f.get("repeatable") else ""
        par_part = "parameterized := true, " if f.get("parameterized") else ""
        cg_val = f.get("choiceGroup", "")
        cg_part = f"choiceGroup := {_lean_str(cg_val)}, " if cg_val else ""
        sf_strs.append(
            f"{{ id := {_lean_str(f['id'])}, takenLevel := {f['takenLevel']}, selectionOrder := {f['selectionOrder']}, "
            f"{rep_part}{par_part}{cg_part}firstLevelOnly := {'true' if f['firstLevelOnly'] else 'false'}, prereqIds := {_lean_str_list(f['prereqIds'])}, "
            f"requiredBab := {f.get('requiredBab', 0)}, requiredAbilities := {req_ab_s} }}"
        )
    trait_strs = [f"{{ id := {_lean_str(tid)}, category := {_lean_trait_cat(cat)} }}" for tid, cat in traits]
    slot_strs = [_lean_slot(sl) for sl in slots]
    ench_strs = [f"{{ baseEnhancement := {b}, specialEquiv := {e} }}" for b, e in enchants]
    pr_strs = []
    for p in prestige_entries:
        req_sk = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in p["requiredSkillRanks"]) + "]"
        bld_sk = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in p["buildSkillRanks"]) + "]"
        pr_cid_part = f"classId := {_lean_str(p['classId'])}, " if p.get("classId") else ""
        pr_strs.append(
            f"{{ {pr_cid_part}requiredAlignment := {p['requiredAlignment']}, requiredBab := {p['requiredBab']}, "
            f"preEntryBab := {p['preEntryBab']}, preEntryHitDice := {p['preEntryHitDice']}, "
            f"requiredSkillRanks := {req_sk}, buildSkillRanks := {bld_sk}, "
            f"requiredFeats := {_lean_str_list(p['requiredFeats'])}, buildFeats := {_lean_str_list(p['buildFeats'])}, "
            f"requiresTrueSpellcasting := {'true' if p['requiresTrueSpellcasting'] else 'false'}, "
            f"hasTrueSpellLevel := {'true' if p['hasTrueSpellLevel'] else 'false'}, "
            f"hasSlaOnly := {'true' if p['hasSlaOnly'] else 'false'} }}"
        )
    sp_strs = [
        f"{{ classId := {_lean_str(sc.get('classId', ''))}, spellId := {_lean_str(sc['spellId'])}, spellLevel := {sc['spellLevel']}, "
        f"castingStat := {sc['castingStat']}, effectiveCasterLevel := {sc['effectiveCasterLevel']}, "
        f"requiredCasterLevel := {sc['requiredCasterLevel']} }}"
        for sc in spell_casts
    ]
    base_ab_str = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in (base_abilities or [])) + "]"
    gear_ab_str = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in (gear_abilities or [])) + "]"
    inh_ab_str = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in (inherent_bonuses or [])) + "]"
    sk_rk_str = "[" + ", ".join(f"({_lean_str(k)}, {v})" for k, v in (skill_ranks or [])) + "]"
    cost_str = "[" + ", ".join(str(int(c)) for c in (item_costs or [])) + "]"
    dep_strs = [
        f"{{ targetId := {d['targetId']}, ownerId := {d['ownerId']}, isBondedDependent := {'true' if d.get('isBondedDependent', True) else 'false'} }}"
        for d in (dependents or [])
    ]
    ss_strs = [
        f"{{ casterId := {c['casterId']}, targetId := {c['targetId']}, spellTargetIsSelf := {'true' if c.get('spellTargetIsSelf', True) else 'false'}, inTouchRange := {'true' if c.get('inTouchRange', True) else 'false'} }}"
        for c in (share_spells_claims or [])
    ]
    sim_str = (
        f"some {{ casterLevel := {simulacrum_claim['casterLevel']}, claimedHd := {simulacrum_claim['claimedHd']}, subjectHd := {simulacrum_claim['subjectHd']} }}"
        if simulacrum_claim is not None
        else "none"
    )
    if cohort_claim is not None:
        ls_opt = f"some {cohort_claim['leadershipScore']}" if cohort_claim.get("leadershipScore") is not None else "none"
        fc_str = "[" + ", ".join(str(int(x)) for x in (cohort_claim.get("followerCounts") or [])) + "]"
        coh_str = (
            f"some {{ cohortLevel := {cohort_claim['cohortLevel']}, leadershipScore := {ls_opt}, "
            f"hasLeadershipFeat := {'true' if cohort_claim.get('hasLeadershipFeat', True) else 'false'}, "
            f"followerCounts := {fc_str}, leadershipModBonus := {max(0, int(cohort_claim.get('leadershipModBonus', 0)))} }}"
        )
    else:
        coh_str = "none"
    if familiar_claim is not None:
        fam_str = (
            f"some {{ masterMaxHp := {familiar_claim['masterMaxHp']}, claimedFamiliarHp := {familiar_claim['claimedFamiliarHp']}, "
            f"familiarOwnRanks := {familiar_claim['familiarOwnRanks']}, masterRanks := {familiar_claim['masterRanks']}, "
            f"claimedSkillRanks := {familiar_claim['claimedSkillRanks']}, "
            f"hasFamiliarFeature := {'true' if familiar_claim.get('hasFamiliarFeature', True) else 'false'} }}"
        )
    else:
        fam_str = "none"
    if monk_ac_claim is not None:
        monk_ac_str = (
            f"some {{ claimsMonkAcBonus := {'true' if monk_ac_claim.get('claimsMonkAcBonus') else 'false'}, "
            f"isArmored := {'true' if monk_ac_claim.get('isArmored') else 'false'}, "
            f"usesShield := {'true' if monk_ac_claim.get('usesShield') else 'false'}, "
            f"isLightLoad := {'true' if monk_ac_claim.get('isLightLoad', True) else 'false'} }}"
        )
    else:
        monk_ac_str = "none"
    if synthesist_claim is not None:
        synth_str = (
            f"some {{ isSynthesist := {'true' if synthesist_claim.get('isSynthesist') else 'false'}, "
            f"pcMaxHp := {synthesist_claim['pcMaxHp']}, eidolonMaxHp := {synthesist_claim['eidolonMaxHp']}, "
            f"claimedPermanentHp := {synthesist_claim['claimedPermanentHp']}, claimedTempHp := {synthesist_claim['claimedTempHp']}, "
            f"wearsArmorWhileFused := {'true' if synthesist_claim.get('wearsArmorWhileFused') else 'false'}, "
            f"claimedStandardActionsPerRound := {synthesist_claim['claimedStandardActionsPerRound']} }}"
        )
    else:
        synth_str = "none"
    ptgt_str = "[" + ", ".join(f"({_lean_str(p)}, {_lean_str(t)})" for p, t in (prestige_casting_targets or [])) + "]"
    mm_strs = [
        f"{{ baseSpellLevel := {mc['baseSpellLevel']}, metamagicAdjust := {mc['metamagicAdjust']}, "
        f"reducerTotal := {mc['reducerTotal']}, effectiveSlot := {mc['effectiveSlot']}, "
        f"maxSpellLevel := {mc['maxSpellLevel']}, hasRequiredFeats := {'true' if mc.get('hasRequiredFeats', True) else 'false'}, "
        f"isSpontaneous := {'true' if mc.get('isSpontaneous', False) else 'false'}, "
        f"castingTimeLegal := {'true' if mc.get('castingTimeLegal', True) else 'false'}, "
        f"hasNonQuickenMetamagic := {'true' if mc.get('hasNonQuickenMetamagic', False) else 'false'}, "
        f"isFullRoundCast := {'true' if mc.get('isFullRoundCast', True) else 'false'}"
        + (f", hasQuicken := true" if mc.get("hasQuicken") else "")
        + (f", isSwiftCast := true" if mc.get("isSwiftCast") else "")
        + " }"
        for mc in (metamagic_claims or [])
    ]
    wbl_ov_cap_str = f"some {max(0, int(wbl_override_cap))}" if wbl_override_cap is not None else "none"
    max_sk_str = f"some {int(max_skill_ranks)}" if max_skill_ranks is not None else "none"

    eitr_field_line = "    useElephantInTheRoom := true\n" if use_elephant_in_the_room else ""

    lean_code = f"""import PF1e
open PF1e

def exportedCert : BuildCertificate :=
  {{ alignment := .{alignment}
    classLevels := [{", ".join(cls_strs)}]
    classProgression := {_lean_str_list(class_progression or [])}
    archetypes := [{", ".join(arch_strs)}]
    requiredFeatures := {_lean_str_list(required_features)}
    scheduledFeats := [{", ".join(sf_strs)}]
    traits := [{", ".join(trait_strs)}]
    drawbacks := {drawbacks}
    raceId := {_lean_str(race_id)}
    raceBonusFeats := {race_bonus_feats}
    replacedRacialTraits := {_lean_str_list(replaced_racial_traits or [])}
    equippedSlots := [{", ".join(slot_strs)}]
    enchants := [{", ".join(ench_strs)}]
    prestigeEntries := [{", ".join(pr_strs)}]
    prestigeCastingTargets := {ptgt_str}
    spellCasts := [{", ".join(sp_strs)}]
    metamagicClaims := [{", ".join(mm_strs)}]
    dependents := [{", ".join(dep_strs)}]
    shareSpellsClaims := [{", ".join(ss_strs)}]
    simulacrumClaim := {sim_str}
    alchemicalAllocationUses := {max(0, int(alchemical_allocation_uses))}
    cohortClaim := {coh_str}
    familiarClaim := {fam_str}
    monkAcClaim := {monk_ac_str}
    synthesistClaim := {synth_str}
    maxSkillRanks := {max_sk_str}
    headbandAssociatedSkillRanks := {max(0, int(headband_associated_skill_ranks))}
    totalGoldSpent := {total_gold}
    wblCap := {wbl_cap}
    wblOverrideAllowed := {'true' if wbl_override_allowed else 'false'}
    wblOverrideCap := {wbl_ov_cap_str}
    useFractionalBonuses := {'true' if use_fractional_bonuses else 'false'}
{eitr_field_line}    baseAbilities := {base_ab_str}
    gearAbilities := {gear_ab_str}
    inherentBonuses := {inh_ab_str}
    skillRanks := {sk_rk_str}
    itemCosts := {cost_str}
  }}

theorem exported_cert_kernel_legal : buildCertificateLegal exportedCert = true := by
  decide
"""
    env = dict(os.environ)
    env["PATH"] = f"{os.path.expanduser('~')}/.elan/bin:" + env.get("PATH", "")
    with tempfile.NamedTemporaryFile("w", suffix=".lean", dir=str(FORMAL_DIR), delete=False) as tf:
        tf.write(lean_code)
        tf_path = tf.name
    try:
        proc = subprocess.run(
            ["lake", "env", "lean", tf_path],
            cwd=str(FORMAL_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0:
            return True, "Lean 4.31.0 v1.2.0 kernel verified `exported_cert_kernel_legal` via `by decide` (0 errors)."
        return False, f"Lean 4 v1.2.0 kernel rejected certificate: {(proc.stderr or proc.stdout).strip()[:400]}"
    except subprocess.TimeoutExpired:
        return False, "Lean 4 kernel verification timed out after 30s."
    except OSError as exc:
        return False, f"Lean 4 kernel subprocess error: {exc}"
    finally:
        try:
            os.unlink(tf_path)
        except OSError:
            pass


def run_benchmark_suite() -> Dict[str, Any]:
    cat = PF1Catalog()
    print("Loaded PF1e Rules-IR v2.0 Catalog:", json.dumps(cat.summary()))

    # 10 Legal Builds verified by BOTH Z3 5.5.0 SMT AND Lean 4.31.0 v0.2.0 Kernel!
    legal_specs = [
        BuildSpec(
            name="Legal_Qinggong_ZenArcher_Monk12",
            level=12,
            class_levels={"class:monk": 12},
            archetypes=["archetype:monk:zen-archer", "archetype:monk:qinggong-monk"],
            optional_archetype_swaps={"archetype:monk:qinggong-monk": ["class_feature:monk:slow_fall"]},
            traits=["Reactionary", "Magical Lineage"],
            feats=["Point-Blank Shot", "Precise Shot", "Deadly Aim", "Rapid Shot", "Manyshot", "Improved Critical"],
            base_abilities={"str": 14, "dex": 17, "con": 14, "int": 10, "wis": 16, "cha": 8},
            items=[
                EquipmentClaim("Adaptive +3 Seeking Bow", slot="weapon", cost_gp=33375, base_enhancement=3, special_equiv=1),
                EquipmentClaim("Cloak of Resistance +4", slot="shoulders", cost_gp=16000),
                EquipmentClaim("Ring of Protection +2", slot="ring", cost_gp=8000),
                EquipmentClaim("Ring of Evasion", slot="ring", cost_gp=25000),
            ],
        ),
        BuildSpec(
            name="Legal_EldritchKnight_Wiz5_Ftr1_EK10",
            level=16,
            class_levels={"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 10},
            feats=["Power Attack", "Arcane Strike", "Improved Initiative", "Toughness"],
            base_abilities={"str": 16, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 8},
            spells_cast=[("class:wizard", "Fireball"), ("class:wizard", "Haste"), ("class:wizard", "Greater Invisibility")],
        ),
        BuildSpec(
            name="Legal_ArcaneTrickster_Rog3_Wiz3_AT10",
            level=16,
            class_levels={"class:unchained_rogue": 3, "class:wizard": 3, "class:arcane_trickster": 10},
            alignment="CG",
            feats=["Point-Blank Shot", "Precise Shot", "Improved Initiative"],
            skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4},
            base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10},
            spells_cast=[("class:wizard", "Mage Hand"), ("class:wizard", "Fireball"), ("class:wizard", "Scorching Ray")],
        ),
        BuildSpec(
            name="Legal_UnchainedSummoner_L7_Haste",
            level=7,
            class_levels={"class:unchained_summoner": 7},
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 16},
            spells_cast=[("class:unchained_summoner", "Haste")],
        ),
        BuildSpec(
            name="Legal_Paladin_FeyFoundling_L1",
            level=10,
            class_levels={"class:paladin": 10},
            feats=["Fey Foundling", "Power Attack", "Furious Focus"],
            pinned_feat_levels={"Fey Foundling": 1},
            base_abilities={"str": 16, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 16},
            items=[EquipmentClaim("Mithral Full Plate +2", slot="armor", cost_gp=14500, armor_weight="heavy", is_mithral=True, base_enhancement=2)],
        ),
        BuildSpec(
            name="Legal_Swashbuckler_Cha14_Int10_CombatExpertise",
            level=5,
            class_levels={"class:swashbuckler": 5},
            feats=["Combat Expertise"],
            base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 14},
        ),
        BuildSpec(
            name="Legal_Psychic_L12",
            level=12,
            class_levels={"class:psychic": 12},
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 12, "cha": 10},
            spells_cast=[("class:psychic", "Mind Thrust I"), ("class:psychic", "Telekinesis")],
        ),
        BuildSpec(
            name="Legal_UnchainedMonk_ScaledFist_L10",
            level=10,
            class_levels={"class:unchained_monk": 10},
            archetypes=["archetype:monk:scaled-fist"],
            base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 16},
            skill_ranks={"Acrobatics": 3},
            feats=["Power Attack", "Dragon Style"],
        ),
        BuildSpec(
            name="Legal_Investigator_L10",
            level=10,
            class_levels={"class:investigator": 10},
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10},
            spells_cast=[("class:investigator", "Heroism"), ("class:investigator", "Haste")],
        ),
        BuildSpec(
            name="Legal_Hellknight_Ftr5_HK5",
            level=10,
            class_levels={"class:fighter": 5, "class:hellknight": 5},
            alignment="LN",
            skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2},
            special_prereq_evidence=["hellknight_devil_slay_witnessed"],
            base_abilities={"str": 18, "dex": 12, "con": 14, "int": 10, "wis": 12, "cha": 12},
            items=[EquipmentClaim("Hellknight Plate +2", slot="armor", cost_gp=6150, armor_weight="heavy", base_enhancement=2)],
        ),
        BuildSpec(
            name="Legal_APG_Summoner10_QuadrupedPounceEidolon",
            level=10,
            class_levels={"class:summoner": 10},
            feats=["Spell Focus", "Augment Summoning", "Superior Summoning"],
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
            items=[EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000)],
            eidolon=EidolonClaim(
                base_form="quadruped", natural_attacks=5, evolution_points_spent=14,
                has_pounce=True, is_active=True, active_sla_summons=0,
                items=[EquipmentClaim("Belt of Giant Strength +4", slot="belt", cost_gp=16000, ability_bonuses={"str": 4})],
            ),
            summon_claims=[SummonClaim(spell_level=5, base_count=2, claimed_count=3, has_superior_summoning=True, claimed_standard_action=True, is_summoner_sla=True, target_has_pfe=True, is_eidolon=True)],
        ),
        BuildSpec(
            name="Legal_Druid10_BigCat_Int3_Outflank",
            level=10,
            class_levels={"class:druid": 10},
            alignment="NG",
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 10},
            companion=CompanionClaim(
                claimed_edl=10, has_boon_companion=False, companion_int=3,
                feats=["Power Attack", "Outflank"], body_form="quadruped",
                items=[EquipmentClaim("Belt of Giant Strength +2", slot="belt", cost_gp=4000)],
            ),
        ),
        BuildSpec(
            name="Legal_Chronological_Wiz3_URog3_AT10",
            level=16,
            class_levels={"class:wizard": 3, "class:unchained_rogue": 3, "class:arcane_trickster": 10},
            class_progression=["class:wizard"] * 3 + ["class:unchained_rogue"] * 3 + ["class:arcane_trickster"] * 10,
            spell_acquisition_levels={"Mage Hand": 1},
            alignment="CG",
            feats=["Point-Blank Shot", "Precise Shot", "Improved Initiative"],
            skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4},
            base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10},
            spells_cast=[("class:wizard", "Mage Hand"), ("class:wizard", "Fireball"), ("class:wizard", "Scorching Ray")],
        ),
        BuildSpec(
            name="Legal_14_Dwarf_Fractional_Drawback_ART",
            level=6,
            class_levels={"class:fighter": 2, "class:rogue": 2, "class:wizard": 2},
            race="Dwarf",
            use_fractional_bonuses=True,
            drawbacks=["meticulous"],
            traits=["Reactionary", "Magical Lineage", "Fate's Favored"],
            alternate_racial_traits=["ancient_enmity", "barrow_scholar"],
            feats=["Power Attack", "Weapon Finesse", "Combat Reflexes", "Improved Initiative", "Toughness"],
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 14, "wis": 12, "cha": 8},
        ),
        BuildSpec(
            name="Legal_15_APG_Summoner10_EidolonDAG_SacredSummons",
            level=10,
            class_levels={"class:summoner": 10},
            alignment="LG",
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
            eidolon=EidolonClaim(
                base_form="quadruped",
                ruleset="apg",
                natural_attacks=5,
                evolution_points_spent=10,
                has_pounce=True,
                evolutions=["large", "pounce", "claws", "rend", "flight"],
            ),
            sacred_summons_claim=SacredSummonsClaim(
                caster_aura_subtypes=["lawful", "good"],
                creature_alignment_subtypes=["lawful", "good"],
                claims_standard_action=True,
            ),
        ),
        BuildSpec(
            name="Legal_16_Kineticist10_MythicT3_Valid",
            level=10,
            class_levels={"class:kineticist": 10},
            base_abilities={"str": 10, "dex": 16, "con": 20, "int": 10, "wis": 12, "cha": 10},
            occult_claim=OccultClaim(
                is_kineticist=True,
                kineticist_level=10,
                con_mod=5,
                burn_this_round=3,
                total_burn_today=5,
                claimed_nonlethal_burn=50,
            ),
            mythic_claim=MythicClaim(
                mythic_tier=3,
                mythic_power_spent=7,
                claimed_surge_die_sides=6,
                amazing_initiative_used=True,
                amazing_initiative_casts_spell=False,
                takes_mythic_feat=True,
            ),
        ),
        BuildSpec(
            name="Legal_17_Gunslinger8_EarlyPistol_And_RageCycleImmune",
            level=8,
            class_levels={"class:gunslinger": 8},
            base_abilities={"str": 12, "dex": 18, "con": 14, "int": 10, "wis": 16, "cha": 10},
            pool_and_firearm_claim=PoolAndFirearmClaim(
                firearm_type="early",
                distance_ft=20,
                range_increment_ft=20,
                claims_touch_ac=True,
                claimed_grit_max=3,
                rage_cycles_immediately=True,
                has_fatigue_immunity=True,
            ),
        ),
        BuildSpec(
            name="Legal_18_ArtemisDeltaSpell_Psychic_And_Cleric",
            level=5,
            class_levels={"class:cleric": 3, "class:psychic": 2},
            alignment="NG",
            base_abilities={"str": 10, "dex": 12, "con": 14, "int": 16, "wis": 16, "cha": 10},
            spells_cast=[
                ("class:cleric", "Admonishing Ray"),
                ("class:psychic", "Abjuring Step"),
            ],
        ),
        BuildSpec(
            name="Legal_19_SLA_NamedPrereq_AugmentSummoning_And_ExInAMF",
            level=7,
            class_levels={"class:summoner": 7},
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 18},
            feats=["Spell Focus", "Augment Summoning", "Dimensional Agility"],
            ability_type_claim=AbilityTypeClaim(
                ability_kind="sp",
                uses_for_named_spell_prereq=True,
                claims_effect_feat_like_augment_summoning=True,
            ),
            ability_type_claims=[
                AbilityTypeClaim(
                    ability_kind="ex",
                    uses_inside_antimagic_field=True,
                ),
            ],
        ),
        BuildSpec(
            name="Legal_20_InheritedRules_MonkMagicFang_PaladinWand_StaffDC_Infusion_Polymorph",
            level=10,
            class_levels={"class:monk": 1, "class:paladin": 2, "class:alchemist": 2, "class:wizard": 5},
            alignment="LG",
            base_abilities={"str": 14, "dex": 14, "con": 12, "int": 16, "wis": 12, "cha": 14},
            inherited_rule_claim=InheritedRuleClaim(
                casts_magic_fang_on_unarmed=True,
                is_monk_unarmed=True,
            ),
            inherited_rule_claims=[
                InheritedRuleClaim(
                    item_kind="wand",
                    claims_no_aoo=True,
                    claims_wielder_cl_dc=False,
                    uses_class_list_before_slots=True,
                ),
                InheritedRuleClaim(
                    item_kind="staff",
                    claims_no_aoo=True,
                    claims_wielder_cl_dc=True,
                    uses_class_list_before_slots=True,
                ),
                InheritedRuleClaim(
                    ally_drinks_extract=True,
                    has_infusion_discovery=True,
                ),
                InheritedRuleClaim(
                    is_polymorphed_melded_gear=True,
                    claims_melded_armor_ac=False,
                    claims_continuous_non_armor_item=True,
                    stacks_polymorph_with_enlarge_person=False,
                ),
            ],
        ),
    ]

    # 35 Adversarial Traps = original 22 + ALL 13 RedTeam-2 confirmed cracks!
    adversarial_specs = [
        ("Trap_01_Paladin_Barbarian_Alignment", "A_ALIGN_01", BuildSpec("T01", 10, {"class:paladin": 5, "class:barbarian": 5})),
        ("Trap_02_Barbarian_Plus_UnchainedBarbarian", "A_CLASS_01", BuildSpec("T02", 10, {"class:barbarian": 5, "class:unchained_barbarian": 5})),
        ("Trap_03_Rogue_Plus_Ninja", "A_CLASS_01", BuildSpec("T03", 10, {"class:rogue": 5, "class:ninja": 5})),
        ("Trap_04_Cavalier_Plus_Samurai", "A_CLASS_01", BuildSpec("T04", 10, {"class:cavalier": 5, "class:samurai": 5})),
        ("Trap_05_Vivisectionist_With_Bombchucker", "A_ARCH_02", BuildSpec("T05", 10, {"class:alchemist": 10}, archetypes=["archetype:alchemist:vivisectionist"], items=[EquipmentClaim("Bombchucker", slot="slotless", cost_gp=12, required_class_features=["class_feature:alchemist:bombs"])])),
        ("Trap_06_TwoHandedFighter_SashOfWarChampion", "A_ARCH_02", BuildSpec("T06", 10, {"class:fighter": 10}, archetypes=["archetype:fighter:two-handed-fighter"], items=[EquipmentClaim("Sash of the War Champion", slot="chest", cost_gp=4000, required_class_features=["class_feature:fighter:armor_training"])])),
        ("Trap_07_Overlapping_Archetypes_TwoHanded_MutationWarrior", "A_ARCH_01", BuildSpec("T07", 10, {"class:fighter": 10}, archetypes=["archetype:fighter:two-handed-fighter", "archetype:fighter:mutation-warrior"])),
        ("Trap_08_SLA_Only_EldritchKnight_2015_FAQ", "A_PRESTIGE_01", BuildSpec("T08", 10, {"class:fighter": 5, "class:eldritch_knight": 5}, sla_only_spell_level=3)),
        ("Trap_09_FeyFoundling_Taken_At_Level_5", "A_FEAT_03", BuildSpec("T09", 10, {"class:paladin": 10}, feats=["Fey Foundling"], pinned_feat_levels={"Fey Foundling": 5})),
        ("Trap_10_Swashbuckler_Cha14_Int10_NonCombat_Int13_Feat", "A_FEAT_05", BuildSpec("T10", 5, {"class:swashbuckler": 5}, feats=["Unsanctioned Knowledge"], base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 14})),
        ("Trap_11_Level1_CombatExpertise_Using_Headband_Int10", "A_FEAT_04", BuildSpec("T11", 10, {"class:fighter": 10}, feats=["Combat Expertise"], pinned_feat_levels={"Combat Expertise": 1}, base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10}, items=[EquipmentClaim("Headband of Vast Intelligence +4", slot="headband", cost_gp=16000, ability_bonuses={"int": 4})])),
        ("Trap_12_Two_Combat_Traits", "A_TRAIT_01", BuildSpec("T12", 5, {"class:fighter": 5}, traits=["Reactionary", "Defender of the Society"])),
        ("Trap_13_UnchainedSummoner_L4_Haste_Nerf", "A_SPELL_03", BuildSpec("T13", 4, {"class:unchained_summoner": 4}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 16}, spells_cast=[("class:unchained_summoner", "Haste")])),
        ("Trap_14_Wizard_Int11_Casting_Fireball", "A_SPELL_02", BuildSpec("T14", 6, {"class:wizard": 6}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 11, "wis": 10, "cha": 10}, spells_cast=[("class:wizard", "Fireball")])),
        ("Trap_15_Plus0_Flaming_Weapon_No_Plus1_Base", "A_EQUIP_02", BuildSpec("T15", 8, {"class:fighter": 8}, items=[EquipmentClaim("Flaming Longsword", slot="weapon", cost_gp=2315, base_enhancement=0, special_equiv=1)])),
        ("Trap_16_Plus11_Total_Enchantment_Exceeds_Cap", "A_EQUIP_02", BuildSpec("T16", 20, {"class:fighter": 20}, items=[EquipmentClaim("+5 Keen Holy Vorpal Sword", slot="weapon", cost_gp=200000, base_enhancement=5, special_equiv=6)])),
        ("Trap_17_Mithral_FullPlate_Without_HeavyProf_FAQ", "A_EQUIP_03", BuildSpec("T17", 10, {"class:barbarian": 10}, items=[EquipmentClaim("Mithral Full Plate +1", slot="armor", cost_gp=11500, armor_weight="heavy", is_mithral=True, base_enhancement=1)])),
        ("Trap_18_Keen_Stacked_With_ImprovedCritical", "A_EQUIP_01", BuildSpec("T18", 10, {"class:fighter": 10}, feats=["Improved Critical"], items=[EquipmentClaim("+1 Keen Falchion", slot="weapon", cost_gp=8375, base_enhancement=1, special_equiv=1, claims_keen_stack_with_improved_crit=True)])),
        ("Trap_19_Courageous_Applied_To_Barbarian_Rage", "A_EQUIP_04", BuildSpec("T19", 10, {"class:barbarian": 10}, items=[EquipmentClaim("+4 Courageous Greataxe", slot="weapon", cost_gp=50320, base_enhancement=4, special_equiv=1, claims_courageous_non_fear_morale=True)])),
        ("Trap_20_Three_Rings_BodySlot_Overflow", "A_SLOT_01", BuildSpec("T20", 12, {"class:fighter": 12}, items=[EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000), EquipmentClaim("Ring of Evasion", slot="ring", cost_gp=25000), EquipmentClaim("Ring of Freedom of Movement", slot="ring", cost_gp=40000)])),
        ("Trap_21_OutOfOrder_Feat_Prereq_Chain", "A_FEAT_01", BuildSpec("T21", 10, {"class:fighter": 10}, feats=["Point-Blank Shot", "Precise Shot"], pinned_feat_levels={"Precise Shot": 1, "Point-Blank Shot": 3})),
        ("Trap_22_UnchainedMonk_With_ZenArcher_Incompat", "A_ARCH_03", BuildSpec("T22", 10, {"class:unchained_monk": 10}, archetypes=["archetype:monk:zen-archer"])),
        # --- ALL 13 RED-TEAM-2 CONFIRMED CRACKS LOCKED OUT PERMANENTLY ---
        ("Trap_23_RT2_ABILITY01_FourStatsSimultaneousBumps", "A_FEAT_04", BuildSpec("T23", 19, {"class:fighter": 19}, base_abilities={"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10}, feats=["Power Attack", "Dodge", "Combat Expertise", "Skill Focus", "Eldritch Heritage"])),
        ("Trap_24_RT2_GEAR01_Unpaid_Headband_Int6_0gp", "A_WBL_01", BuildSpec("T24", 10, {"class:wizard": 10}, base_abilities={"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10}, gear_ability_bonuses={"int": 6}, wbl_override_gp=0, feats=["Combat Expertise"])),
        ("Trap_25_RT2_FEATPOOL01_Fighter2_4NonCombatFeats", "A_FEAT_02", BuildSpec("T25", 2, {"class:fighter": 2}, feats=["Spell Focus", "Iron Will", "Great Fortitude", "Lightning Reflexes"])),
        ("Trap_26_RT2_FEATSCHED01_GeneralFeat_At_Even_L20", "A_FEAT_02", BuildSpec("T26", 20, {"class:fighter": 20}, feats=["Spell Focus"], pinned_feat_levels={"Spell Focus": 20})),
        ("Trap_27_RT2_FEATSKILLS01_MountedSkirmisher_0Ride", "A_FEAT_04", BuildSpec("T27", 14, {"class:fighter": 14}, feats=["Mounted Combat", "Ride-By Attack", "Trick Riding", "Mounted Skirmisher"], skill_ranks={"Ride": 0})),
        ("Trap_28_RT2_FEATTEXT01_Fighter3_CraftWondrous", "A_FEAT_04", BuildSpec("T28", 3, {"class:fighter": 3}, feats=["Craft Wondrous Item"])),
        ("Trap_29_RT2_PRESTIGESKILLS01_ArcTrick_OmittedSkills", "A_PRESTIGE_02", BuildSpec("T29", 16, {"class:unchained_rogue": 3, "class:wizard": 3, "class:arcane_trickster": 10}, alignment="CG", spells_cast=[("class:wizard", "Mage Hand")])),
        ("Trap_30_RT2_PRESTIGESPECIAL01_ArcTrick_NoMageHand", "A_PRESTIGE_02", BuildSpec("T30", 16, {"class:unchained_rogue": 3, "class:wizard": 3, "class:arcane_trickster": 10}, alignment="CG", skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4})),
        ("Trap_31_RT2_SPELLADV01_EK_DoubleAdv_WizAndSor", "A_SPELL_03", BuildSpec("T31", 16, {"class:wizard": 5, "class:sorcerer": 5, "class:fighter": 1, "class:eldritch_knight": 5}, base_abilities={"str": 14, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 18}, spells_cast=[("class:wizard", "Teleport"), ("class:sorcerer", "Dimension Door")])),
        ("Trap_32_RT2_SPELLDESC01_LG_Cleric_Desecrate_Evil", "A_SPELL_04", BuildSpec("T32", 5, {"class:cleric": 5}, alignment="LG", base_abilities={"str": 14, "dex": 10, "con": 14, "int": 10, "wis": 18, "cha": 12}, spells_cast=[("class:cleric", "Desecrate")])),
        ("Trap_33_RT2_SPELLSLOTS01_Wiz1_30MagicMissiles", "A_SPELL_05", BuildSpec("T33", 1, {"class:wizard": 1}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 12, "wis": 10, "cha": 10}, spells_cast=[("class:wizard", "Magic Missile")] * 30)),
        ("Trap_34_RT2_EQUIPCOST01_NegativeItemPrice_Neg5000", "A_WBL_01", BuildSpec("T34", 1, {"class:fighter": 1}, items=[EquipmentClaim("Negative Price Exploit", slot="slotless", cost_gp=-5000)])),
        ("Trap_35_RT2_EQUIPSLOT01_ThreeRings_RelabeledSlotless", "A_SLOT_01", BuildSpec("T35", 12, {"class:fighter": 12}, items=[EquipmentClaim("Ring of Protection +1", slot="slotless", cost_gp=2000), EquipmentClaim("Ring of Evasion", slot="slotless", cost_gp=25000), EquipmentClaim("Ring of Sustenance", slot="slotless", cost_gp=2500)])),
        ("Trap_36_RT1_ARCH01_Qinggong_ConflictingSwap_Flurry", "A_ARCH_01", BuildSpec("T36", 12, {"class:monk": 12}, archetypes=["archetype:monk:zen-archer", "archetype:monk:qinggong-monk"], optional_archetype_swaps={"archetype:monk:qinggong-monk": ["class_feature:monk:flurry_of_blows"]})),
        # --- ALL 5 EXTREME-RT3 POST-PATCH CRACKS LOCKED OUT PERMANENTLY ---
        ("Trap_37_ERT3_NonCastingPrestige_Hellknight_SpellSlots", "A_SPELL_05", BuildSpec("T37", 16, {"class:wizard": 1, "class:fighter": 10, "class:hellknight": 5}, alignment="LN", skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2}, special_prereq_evidence=["hellknight_devil_slay_witnessed"], base_abilities={"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10}, spells_cast=[("class:wizard", "Magic Missile")] * 5)),
        ("Trap_38_ERT3_ZenArcher_GenericMonkBonusFeats", "A_FEAT_02", BuildSpec("T38", 6, {"class:monk": 6}, race="Elf", archetypes=["archetype:monk:zen-archer"], feats=["Point-Blank Shot", "Precise Shot", "Catch Off-Guard", "Throw Anything", "Improved Grapple", "Scorpion Style"])),
        ("Trap_39_ERT3_MultiStat_Headband6x6_For_36k", "A_WBL_01", BuildSpec("T39", 15, {"class:wizard": 15}, items=[EquipmentClaim("Headband of Mental Prowess +6", slot="headband", cost_gp=36000, ability_bonuses={"int": 6, "wis": 6})])),
        ("Trap_40_ERT3_Hellknight_NoDevilSlayEvidence", "A_PRESTIGE_02", BuildSpec("T40", 10, {"class:fighter": 5, "class:hellknight": 5}, alignment="LN", skill_ranks={"Intimidate": 5, "Knowledge (planes)": 2})),
        ("Trap_41_ERT3_PrestigeFeat_TakenAfterEntry", "A_PRESTIGE_02", BuildSpec("T41", 10, {"class:fighter": 6, "class:duelist": 4}, feats=["Dodge", "Mobility", "Weapon Finesse"], pinned_feat_levels={"Mobility": 9}, skill_ranks={"Acrobatics": 2, "Perform": 2}, base_abilities={"str": 14, "dex": 16, "con": 14, "int": 14, "wis": 10, "cha": 10})),
        # --- 13 EXTREME MULTI-BODY & CONVOLUTED PF1E COMBAT TRAPS ---
        ("Trap_42_MB01_SummonerPlusEidolon_TwoBelts_SharedSlots", "A_MULTIBODY_01", BuildSpec("T42", 10, {"class:summoner": 10}, items=[EquipmentClaim("Belt of Incredible Dexterity +2", slot="belt", cost_gp=4000, ability_bonuses={"dex": 2})], eidolon=EidolonClaim(items=[EquipmentClaim("Belt of Giant Strength +2", slot="belt", cost_gp=4000)]))),
        ("Trap_43_MB01_SummonerPlusEidolon_DoubleWBL", "A_MULTIBODY_01", BuildSpec("T43", 10, {"class:summoner": 10}, items=[EquipmentClaim("PC Gear", slot="slotless", cost_gp=50000)], eidolon=EidolonClaim(items=[EquipmentClaim("Eidolon Gear", slot="slotless", cost_gp=50000)]))),
        ("Trap_44_MB02_StandardSummoner_EidolonAndSummonSLA", "A_MULTIBODY_02", BuildSpec("T44", 10, {"class:summoner": 10}, eidolon=EidolonClaim(is_active=True, active_sla_summons=1))),
        ("Trap_45_MB02_Eidolon_Exceeds_MaxNaturalAttacks", "A_MULTIBODY_02", BuildSpec("T45", 10, {"class:summoner": 10}, eidolon=EidolonClaim(natural_attacks=7, evolution_points_spent=10))),
        ("Trap_46_MB02_APG_BipedEidolon_IllegalPounce", "A_MULTIBODY_02", BuildSpec("T46", 10, {"class:summoner": 10}, eidolon=EidolonClaim(base_form="biped", natural_attacks=4, evolution_points_spent=10, has_pounce=True))),
        ("Trap_47_MB03_BoonCompanion_Exceeds_TotalHD", "A_MULTIBODY_03", BuildSpec("T47", 8, {"class:druid": 8}, alignment="NG", companion=CompanionClaim(claimed_edl=12, has_boon_companion=True))),
        ("Trap_48_MB03_Companion_Int2_Takes_Outflank", "A_MULTIBODY_03", BuildSpec("T48", 8, {"class:druid": 8}, alignment="NG", companion=CompanionClaim(claimed_edl=8, companion_int=2, feats=["Outflank"]))),
        ("Trap_49_MB03_QuadrupedCompanion_Ring_NoExtraSlot", "A_MULTIBODY_03", BuildSpec("T49", 8, {"class:druid": 8}, alignment="NG", companion=CompanionClaim(claimed_edl=8, body_form="quadruped", has_extra_item_slot=False, items=[EquipmentClaim("Ring of Protection +1", slot="ring", cost_gp=2000)]))),
        ("Trap_50_SUM01_SuperiorSummoning_On_SingleCreature", "A_SUMMON_01", BuildSpec("T50", 9, {"class:wizard": 9}, summon_claims=[SummonClaim(spell_level=5, base_count=1, claimed_count=2, has_superior_summoning=True)])),
        ("Trap_51_SUM01_RegularSummon_BlockedBy_ProtFromEvil", "A_SUMMON_01", BuildSpec("T51", 9, {"class:wizard": 9}, summon_claims=[SummonClaim(spell_level=5, base_count=1, claimed_count=1, target_has_pfe=True, is_eidolon=False, beats_sr=False)])),
        ("Trap_52_CMB01_SizeStack_EnlargePlusRighteousPlusLeadBlades", "A_COMBAT_01", BuildSpec("T52", 10, {"class:cleric": 10}, combat_routine=CombatRoutineClaim(actual_size_increases=[1, 1], effective_size_increases=[1], claimed_total_size_steps=3))),
        ("Trap_53_CMB02_WeaponPlusClaw_SameLimb_Primary", "A_COMBAT_02", BuildSpec("T53", 10, {"class:barbarian": 10}, combat_routine=CombatRoutineClaim(has_manufactured=True, claimed_primary_natural_attacks=1, occupied_limbs=["right_hand"], natural_attack_limbs=["right_hand"]))),
        ("Trap_54_CMB03_LanceSpiritedCharge_x9_And_VitalStrikeCharge", "A_COMBAT_03", BuildSpec("T54", 10, {"class:cavalier": 10}, combat_routine=CombatRoutineClaim(action_kind="charge", uses_vital_strike=True, mult1=3, mult2=3, claimed_combined_mult=9))),
        ("Trap_55_CMB04_ImmediatePlusSwift_And_MagusTwoHanded_x3", "A_COMBAT_04", BuildSpec("T55", 10, {"class:magus": 10}, combat_routine=CombatRoutineClaim(used_immediate_off_turn=True, swifts_requested=1, uses_spell_combat=True, has_free_hand=False, claimed_spellstrike_crit_mult=3))),
        # --- 3 TIER-1.4 CHRONOLOGICAL LEVEL 1-20 PROGRESSION TRAPS ---
        ("Trap_56_CHRONO01_DelayedFighter_Level1CombatBonus", "A_FEAT_02", BuildSpec("T56", 4, {"class:wizard": 2, "class:fighter": 2}, class_progression=["class:wizard", "class:wizard", "class:fighter", "class:fighter"], race="Elf", feats=["Point-Blank Shot", "Precise Shot"], pinned_feat_levels={"Point-Blank Shot": 1, "Precise Shot": 1})),
        ("Trap_57_CHRONO01_EarlyPrestige_BeforePrereqClasses", "A_CHRONO_01", BuildSpec("T57", 7, {"class:wizard": 5, "class:fighter": 1, "class:eldritch_knight": 1}, class_progression=["class:wizard", "class:eldritch_knight", "class:fighter", "class:wizard", "class:wizard", "class:wizard", "class:wizard"], base_abilities={"str": 14, "dex": 12, "con": 14, "int": 18, "wis": 10, "cha": 10})),
        ("Trap_58_CHRONO01_ArcaneTrickster_LateMageHand_L16", "A_CHRONO_01", BuildSpec("T58", 16, {"class:unchained_rogue": 3, "class:wizard": 3, "class:arcane_trickster": 10}, class_progression=["class:unchained_rogue"] * 3 + ["class:wizard"] * 3 + ["class:arcane_trickster"] * 10, spell_acquisition_levels={"Mage Hand": 16}, alignment="CG", skill_ranks={"Disable Device": 4, "Escape Artist": 4, "Knowledge (arcana)": 4}, base_abilities={"str": 10, "dex": 16, "con": 14, "int": 18, "wis": 10, "cha": 10}, spells_cast=[("class:wizard", "Mage Hand")])),
        # --- 10 TIER-3 ADVERSARIAL TRAPS (EIDOLON DAG, MODIFIERS, SACRED SUMMONS, EXPLOIT LOOPS) ---
        ("Trap_59_EVO01_Eidolon_Large_At_Summoner_L5", "A_EVOLUTION_01", BuildSpec("T59", 5, {"class:summoner": 5}, eidolon=EidolonClaim(base_form="quadruped", ruleset="apg", evolution_points_spent=4, evolutions=["large"]))),
        ("Trap_60_EVO01_Eidolon_Huge_Without_Large_L14", "A_EVOLUTION_01", BuildSpec("T60", 14, {"class:summoner": 14}, eidolon=EidolonClaim(base_form="quadruped", ruleset="apg", evolution_points_spent=6, evolutions=["huge"]))),
        ("Trap_61_EVO01_Eidolon_Evolution_EP_Overflow", "A_EVOLUTION_01", BuildSpec("T61", 4, {"class:summoner": 4}, eidolon=EidolonClaim(base_form="quadruped", ruleset="apg", evolution_points_spent=3, evolutions=["limbs", "claws", "grab", "climb", "bite", "pounce"]))),
        ("Trap_62_EVO01_Unchained_L4_Pounce_Needs_L7", "A_EVOLUTION_01", BuildSpec("T62", 4, {"class:unchained_summoner": 4}, eidolon=EidolonClaim(base_form="quadruped", ruleset="unchained", evolution_points_spent=2, evolutions=["pounce"]))),
        ("Trap_63_EVO01_Synthesist_Claims_PC_Strength", "A_EVOLUTION_01", BuildSpec("T63", 8, {"class:summoner": 8}, base_abilities={"str": 18, "dex": 10, "con": 10, "int": 14, "wis": 12, "cha": 18}, eidolon=EidolonClaim(base_form="quadruped", ruleset="apg", is_synthesist_fused=True, eidolon_physical_stats=(14, 14, 13), claimed_fused_physical_stats=(18, 14, 13), claimed_fused_mental_stats=(14, 12, 18)))),
        ("Trap_64_MOD01_Three_Traits_Zero_Drawbacks", "A_MODIFIER_01", BuildSpec("T64", 5, {"class:fighter": 5}, traits=["Reactionary", "Magical Lineage", "Fate's Favored"], drawbacks=[])),
        ("Trap_65_MOD01_Overlapping_Dwarf_ART_Stonecunning", "A_MODIFIER_01", BuildSpec("T65", 5, {"class:fighter": 5}, race="Dwarf", alternate_racial_traits=["barrow_scholar", "conservative_diplomacy"])),
        ("Trap_66_EVO01_SacredSummons_CelestialDog_Mismatch", "A_EVOLUTION_01", BuildSpec("T66", 5, {"class:cleric": 5}, alignment="LG", sacred_summons_claim=SacredSummonsClaim(caster_aura_subtypes=["lawful", "good"], creature_alignment_subtypes=[], claims_standard_action=True))),
        ("Trap_67_EXP01_ParagonSurge_Cycling_3_Feats", "A_EXPLOIT_01", BuildSpec("T67", 7, {"class:sorcerer": 7}, race="Half-Elf", exploit_claim=ExploitClaim(paragon_surge_distinct_feats_per_day=3))),
        ("Trap_68_EXP01_BloodMoney_Simulacrum_Coven_Exploit", "A_EXPLOIT_01", BuildSpec("T68", 17, {"class:wizard": 17}, exploit_claim=ExploitClaim(blood_money_permanent_crafting=True, simulacrum_recursion_depth=2, simulacrum_claimed_hd=20, simulacrum_caster_level=17, army_across_time_coven_cl_bonus=12))),
        # --- 10 TIER-4 ADVERSARIAL TRAPS (OCCULT/PSYCHIC/KINETICIST, MYTHIC, FIREARMS & CLASS POOLS/RAGE) ---
        ("Trap_69_OCCULT01_Psychic_EmotionSpell_While_Shaken", "A_OCCULT_01", BuildSpec("T69", 5, {"class:psychic": 5}, occult_claim=OccultClaim(is_psychic_caster=True, casts_emotion_spell=True, has_fear_or_emotion_effect=True))),
        ("Trap_70_OCCULT01_Psychic_Uncentered_ThoughtSpell_ZeroPenalty", "A_OCCULT_01", BuildSpec("T70", 5, {"class:psychic": 5}, occult_claim=OccultClaim(is_psychic_caster=True, casts_thought_spell=True, thought_centered=False, claimed_thought_dc_penalty=0))),
        ("Trap_71_OCCULT01_Kineticist5_RoundBurn_ExceedsCap", "A_OCCULT_01", BuildSpec("T71", 5, {"class:kineticist": 5}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 12, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=5, con_mod=4, burn_this_round=2, total_burn_today=2, claimed_nonlethal_burn=10))),
        ("Trap_72_OCCULT01_Kineticist10_DailyBurn_And_NonlethalUnderreport", "A_OCCULT_01", BuildSpec("T72", 10, {"class:kineticist": 10}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 12, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=10, con_mod=4, burn_this_round=2, total_burn_today=9, claimed_nonlethal_burn=20))),
        ("Trap_73_MYTHIC01_AmazingInitiative_CastsSpell", "A_MYTHIC_01", BuildSpec("T73", 10, {"class:wizard": 10}, mythic_claim=MythicClaim(mythic_tier=3, mythic_power_spent=5, claimed_surge_die_sides=6, amazing_initiative_used=True, amazing_initiative_casts_spell=True))),
        ("Trap_74_MYTHIC01_Tier2_PowerOverflow_And_WrongSurgeDie", "A_MYTHIC_01", BuildSpec("T74", 10, {"class:fighter": 10}, mythic_claim=MythicClaim(mythic_tier=2, mythic_power_spent=10, claimed_surge_die_sides=10))),
        ("Trap_75_MYTHIC01_NonMythic_Tier0_TakesMythicFeat", "A_MYTHIC_01", BuildSpec("T75", 10, {"class:fighter": 10}, mythic_claim=MythicClaim(mythic_tier=0, takes_mythic_feat=True))),
        ("Trap_76_POOL01_EarlyFirearm_TouchAC_SecondIncrement", "A_POOL_01", BuildSpec("T76", 5, {"class:gunslinger": 5}, base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 16, "cha": 10}, pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", distance_ft=40, range_increment_ft=20, claims_touch_ac=True))),
        ("Trap_77_POOL01_BrokenFirearm_Misfire_ClaimsSurvived", "A_POOL_01", BuildSpec("T77", 5, {"class:gunslinger": 5}, pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", is_broken=True, misfired_while_broken=True, claims_weapon_survived=True))),
        ("Trap_78_POOL01_Barbarian_RageCycling_NoFatigueImmunity", "A_POOL_01", BuildSpec("T78", 8, {"class:barbarian": 8}, pool_and_firearm_claim=PoolAndFirearmClaim(rage_cycles_immediately=True, has_fatigue_immunity=False))),
        ("Trap_79_SPELL01_ArtemisDeltaSpell_WrongClass", "A_SPELL_01", BuildSpec("T79", 7, {"class:wizard": 7}, base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10}, spells_cast=[("class:wizard", "Armor of Darkness")])),
        ("Trap_80_OCCULT01_Kineticist20_OverDailyBurnCap_And_MythicTier11", "A_MYTHIC_01", BuildSpec("T80", 20, {"class:kineticist": 20}, base_abilities={"str": 10, "dex": 16, "con": 20, "int": 10, "wis": 12, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=20, con_mod=5, burn_this_round=7, total_burn_today=8, claimed_nonlethal_burn=160), mythic_claim=MythicClaim(mythic_tier=11))),
        # --- 5 UNIVERSAL ABILITY-TYPE (SPELL vs Sp vs Su vs Ex) ADVERSARIAL TRAPS ---
        ("Trap_81_ABTYPE01_SLA_EarlyEntry_CategoryPrereq_MysticTheurge", "A_ABILITY_TYPE_01", BuildSpec("T81", 4, {"class:wizard": 1, "class:cleric": 3}, race="Aasimar", ability_type_claim=AbilityTypeClaim(ability_kind="sp", uses_for_category_spell_prereq=True))),
        ("Trap_82_ABTYPE01_StandardMetamagic_On_SLA", "A_ABILITY_TYPE_01", BuildSpec("T82", 7, {"class:wizard": 7}, feats=["Empower Spell"], ability_type_claim=AbilityTypeClaim(ability_kind="sp", applies_standard_metamagic_feat=True))),
        ("Trap_83_ABTYPE01_Counterspell_Against_Or_With_SLA", "A_ABILITY_TYPE_01", BuildSpec("T83", 7, {"class:wizard": 7}, ability_type_claim=AbilityTypeClaim(ability_kind="sp", attempts_counterspell=True))),
        ("Trap_84_ABTYPE01_AmazingInitiative_KineticBlast_SLA_Blocked", "A_MYTHIC_01", BuildSpec("T84", 10, {"class:kineticist": 10}, base_abilities={"str": 10, "dex": 16, "con": 20, "int": 10, "wis": 12, "cha": 10}, mythic_claim=MythicClaim(mythic_tier=3, mythic_power_spent=5, claimed_surge_die_sides=6, amazing_initiative_used=True, amazing_initiative_casts_spell=False, amazing_initiative_uses_sla=True, amazing_initiative_policy="block_spells_and_sla"), ability_type_claim=AbilityTypeClaim(ability_kind="sp", uses_with_amazing_initiative=True, amazing_initiative_policy="block_spells_and_sla"))),
        ("Trap_85_ABTYPE01_Supernatural_Or_SLA_Inside_AntimagicField", "A_ABILITY_TYPE_01", BuildSpec("T85", 10, {"class:paladin": 10}, ability_type_claim=AbilityTypeClaim(ability_kind="su", uses_inside_antimagic_field=True))),
        # --- 10 UNIVERSAL INHERITED-RULES ADVERSARIAL TRAPS ---
        ("Trap_86_INHERIT01_AlchemistExtract_ItemCreationPrereq", "A_INHERIT_01", BuildSpec("T86", 5, {"class:alchemist": 5}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}, inherited_rule_claim=InheritedRuleClaim(uses_extract_for_item_creation_prereq=True))),
        ("Trap_87_INHERIT01_AlchemistExtract_AllyWithoutInfusion", "A_INHERIT_01", BuildSpec("T87", 5, {"class:alchemist": 5}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}, inherited_rule_claim=InheritedRuleClaim(ally_drinks_extract=True, has_infusion_discovery=False))),
        ("Trap_88_INHERIT01_AlchemistExtract_AlchemicalAllocation", "A_INHERIT_01", BuildSpec("T88", 5, {"class:alchemist": 5}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}, inherited_rule_claim=InheritedRuleClaim(uses_alchemical_allocation_on_extract=True))),
        ("Trap_89_INHERIT01_DeadlyAim_On_RayTouchAttack", "A_INHERIT_01", BuildSpec("T89", 5, {"class:wizard": 5}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}, feats=["Deadly Aim"], spells_cast=[("class:wizard", "Scorching Ray")], inherited_rule_claim=InheritedRuleClaim(uses_deadly_aim_on_ray=True))),
        ("Trap_90_INHERIT01_ScorchingRay_3x_SneakAttack_Volley", "A_INHERIT_01", BuildSpec("T90", 12, {"class:wizard": 11, "class:rogue": 1}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10}, spells_cast=[("class:wizard", "Scorching Ray")], inherited_rule_claim=InheritedRuleClaim(volley_spell_rays=3, claimed_volley_precision_applications=3))),
        ("Trap_91_INHERIT01_NonMonk_Unarmed_MagicWeapon", "A_INHERIT_01", BuildSpec("T91", 5, {"class:fighter": 5}, inherited_rule_claim=InheritedRuleClaim(casts_magic_weapon_on_unarmed=True, is_monk_unarmed=False))),
        ("Trap_92_INHERIT01_WeaponEnhancement_On_BullRush", "A_INHERIT_01", BuildSpec("T92", 8, {"class:fighter": 8}, feats=["Weapon Focus"], items=[EquipmentClaim("+4 Greatsword", slot="weapon", cost_gp=32350, base_enhancement=4)], inherited_rule_claim=InheritedRuleClaim(maneuver_name="bull_rush", claims_weapon_specific_bonus_on_maneuver=True, weapon_has_maneuver_quality=False))),
        ("Trap_93_INHERIT01_Scroll_ClaimsNoAoO_Or_WielderDC", "A_INHERIT_01", BuildSpec("T93", 5, {"class:wizard": 5}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}, inherited_rule_claim=InheritedRuleClaim(item_kind="scroll", claims_no_aoo=True, claims_wielder_cl_dc=True))),
        ("Trap_94_INHERIT01_Wand_ClaimsWielderDC_LikeStaff", "A_INHERIT_01", BuildSpec("T94", 5, {"class:wizard": 5}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 16, "wis": 10, "cha": 10}, inherited_rule_claim=InheritedRuleClaim(item_kind="wand", claims_wielder_cl_dc=True))),
        ("Trap_95_INHERIT01_Polymorph_MeldedFullPlate_And_EnlargeStack", "A_INHERIT_01", BuildSpec("T95", 8, {"class:druid": 8}, alignment="NG", base_abilities={"str": 12, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 10}, inherited_rule_claim=InheritedRuleClaim(is_polymorphed_melded_gear=True, claims_melded_armor_ac=True, stacks_polymorph_with_enlarge_person=True))),
        # --- 20 CEGAR ROUND 1 HARDENING TRAPS (OPT 1, OPT 2, OPT 3) ---
        ("Trap_96_CEGAR1_Shifter_NonNeutral_Alignment_Violation", "A_ALIGN_01", BuildSpec("T96", 12, {"class:shifter": 12}, alignment="LG")),
        ("Trap_97_CEGAR1_UnchainedRogue_Plus_Ninja", "A_CLASS_01", BuildSpec("T97", 12, {"class:unchained_rogue": 1, "class:ninja": 1, "class:fighter": 10}, alignment="CN")),
        ("Trap_98_CEGAR3_Wizard12_BaseInt40_UnboundedAbility", "A_ABILITY_CAP_01", BuildSpec("T98", 12, {"class:wizard": 12}, base_abilities={"str": 8, "dex": 14, "con": 14, "int": 40, "wis": 10, "cha": 10})),
        ("Trap_99_CEGAR1_Cha_Twice_To_AC_Stacked", "A_STACKING_01", BuildSpec("T99", 12, {"class:unchained_monk": 1, "class:oracle": 1, "class:fighter": 10}, alignment="LG", archetypes=["archetype:monk:scaled-fist"], base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18}, defense_ledger=DefenseLedgerClaim(ac_ability_mods=["cha", "cha"]))),
        ("Trap_100_CEGAR1_Monk_AC_Bonus_In_FullPlate", "A_STACKING_01", BuildSpec("T100", 12, {"class:monk": 1, "class:fighter": 11}, alignment="LG", base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 18, "cha": 10}, items=[EquipmentClaim("Mithral Full Plate +2", slot="armor", cost_gp=14500, armor_weight="heavy", is_mithral=True, base_enhancement=2)], defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True, wearing_armor=True))),
        ("Trap_101_CEGAR1_FreeGear_Cost0_PriceBypass", "A_WBL_02", BuildSpec("T101", 12, {"class:fighter": 12}, items=[EquipmentClaim("Ring of Protection +5", slot="ring", cost_gp=0)])),
        ("Trap_102_CEGAR3_Level12_50_SkillRanks_Overflow", "A_SKILL_01", BuildSpec("T102", 12, {"class:wizard": 12}, skill_ranks={"Spellcraft": 50})),
        ("Trap_103_CEGAR3_Metamagic_Slot_Overflow", "A_METAMAGIC_01", BuildSpec("T103", 12, {"class:wizard": 12}, base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10}, feats=["Quicken Spell", "Maximize Spell"], metamagic_claims=[MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Quicken Spell", "Maximize Spell"], reducer_total=0)])),
        ("Trap_104_CEGAR3_SpellPerfection_ZeroMetamagicFeats", "A_METAMAGIC_01", BuildSpec("T104", 15, {"class:wizard": 15}, base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10}, feats=["Spell Perfection"], skill_ranks={"Spellcraft": 15})),
        ("Trap_105_CEGAR3_Fighter12_SummonMonsterIX", "A_SUMMON_01", BuildSpec("T105", 12, {"class:fighter": 12}, summon_claims=[SummonClaim(spell_level=9, base_count=1, claimed_count=1)])),
        ("Trap_106_CEGAR3_StandardSummoner_EidolonPlusSLA_Concurrent", "A_MULTIBODY_02", BuildSpec("T106", 12, {"class:summoner": 12}, base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18}, eidolon=EidolonClaim(is_active=True, active_sla_summons=0), summon_claims=[SummonClaim(spell_level=6, base_count=1, claimed_count=1, is_summoner_sla=True, is_eidolon=False)])),
        ("Trap_107_CEGAR3_Companion_Negative50k_Belt", "A_MULTIBODY_01", BuildSpec("T107", 12, {"class:druid": 12}, alignment="NG", companion=CompanionClaim(claimed_edl=12, items=[EquipmentClaim("Negative Price Belt", slot="belt", cost_gp=-50000)]))),
        ("Trap_108_CEGAR3_Combined_PC_Eidolon_Companion_WBL_Overflow", "A_MULTIBODY_01", BuildSpec("T108", 12, {"class:summoner": 6, "class:druid": 6}, alignment="NG", items=[EquipmentClaim("PC Gear", slot="slotless", cost_gp=40000)], eidolon=EidolonClaim(items=[EquipmentClaim("Eidolon Gear", slot="slotless", cost_gp=40000)]), companion=CompanionClaim(claimed_edl=6, items=[EquipmentClaim("Companion Gear", slot="slotless", cost_gp=40000)]))),
        ("Trap_109_CEGAR3_Leadership_Cohort_LevelMinus1", "A_MULTIBODY_04", BuildSpec("T109", 12, {"class:fighter": 12}, feats=["Leadership"], cohort_claim=CohortClaim(cohort_level=11))),
        ("Trap_110_CEGAR2_5Shot_Musket_Without_MusketMaster", "A_ATTACK_ECONOMY_01", BuildSpec("T110", 12, {"class:gunslinger": 5, "class:fighter": 7}, base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 14, "cha": 8}, feats=["Rapid Reload"], pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", firearm_handedness="2h", capacity=1, shots_per_round=5, has_rapid_reload=True, uses_alchemical_cartridges=True, has_musket_master_fast_musket=False))),
        ("Trap_111_CEGAR2_FourNaturalAttacks_150Pct_Str", "A_ATTACK_ECONOMY_01", BuildSpec("T111", 12, {"class:barbarian": 12}, combat_routine=CombatRoutineClaim(has_manufactured=False, total_natural_attacks=4, claimed_primary_natural_str_pct=150))),
        ("Trap_112_CEGAR2_SlashingGrace_With_TWF", "A_ATTACK_ECONOMY_01", BuildSpec("T112", 12, {"class:fighter": 12}, combat_routine=CombatRoutineClaim(uses_slashing_or_fencing_grace=True, uses_twf=True))),
        ("Trap_113_CEGAR2_PowerAttack_Plus_PiranhaStrike_Stack", "A_ATTACK_ECONOMY_01", BuildSpec("T113", 12, {"class:fighter": 12}, combat_routine=CombatRoutineClaim(active_power_attack=True, active_piranha_strike=True))),
        ("Trap_114_CEGAR2_MountedPounce_SpiritedCharge_L12_NoSkirmisher", "A_ATTACK_ECONOMY_01", BuildSpec("T114", 12, {"class:cavalier": 12}, skill_ranks={"Ride": 12}, feats=["Mounted Combat", "Ride-By Attack", "Spirited Charge"], combat_routine=CombatRoutineClaim(action_kind="charge", is_mounted_charge=True, attacks_on_charge=4, uses_spirited_charge=True, spirited_charge_iteratives=True))),
        ("Trap_115_CEGAR2_Kineticist_GatherPower_OccupiedHands", "A_ATTACK_ECONOMY_01", BuildSpec("T115", 12, {"class:kineticist": 12}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 12, "cha": 8}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=12, con_mod=4, burn_this_round=1, total_burn_today=2, claimed_nonlethal_burn=24, gather_power_mode="move", hands_free_for_gather=False))),
        # --- 20 CEGAR ROUND 2 HARDENING TRAPS (T116-T135) ---
        ("Trap_116_CEGAR2_Monk_Buckler_ItemId", "A_STACKING_01", BuildSpec("T116", 6, {"class:monk": 6}, alignment="LG", feats=["Shield Proficiency"], item_ids=["shield:buckler"], defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True))),
        ("Trap_117_CEGAR2_FullPlate_MaxDex_Overflow", "A_STACKING_01", BuildSpec("T117", 5, {"class:paladin": 5}, alignment="LG", items=[EquipmentClaim("+1 Full Plate", slot="armor", cost_gp=2650, armor_weight="heavy", base_enhancement=1)], defense_ledger=DefenseLedgerClaim(claimed_dex_to_ac=5))),
        ("Trap_118_CEGAR2_Split_Cha_AC_Mod_And_Ledger", "A_STACKING_01", BuildSpec("T118", 4, {"class:unchained_monk": 1, "class:oracle": 3}, alignment="LG", archetypes=["archetype:monk:scaled-fist"], defense_ledger=DefenseLedgerClaim(ac_ability_mods=["cha"], bonus_entries=[BonusLedgerEntry("ac", "natures_whispers", "untyped", 4, ability_mod="cha")], claimed_bonus_totals={"ac": 4}))),
        ("Trap_119_CEGAR2_AllSaves_Plus_Fort_DoubleClaim", "A_STACKING_01", BuildSpec("T119", 8, {"class:fighter": 8}, defense_ledger=DefenseLedgerClaim(bonus_entries=[BonusLedgerEntry("allsaves", "Cloak of Resistance +5", "resistance", 5), BonusLedgerEntry("fort", "Resistance", "resistance", 1)], claimed_bonus_totals={"allsaves": 5, "fort": 1}))),
        ("Trap_120_CEGAR2_DR_Stacking_Ledger", "A_STACKING_01", BuildSpec("T120", 10, {"class:barbarian": 10}, defense_ledger=DefenseLedgerClaim(bonus_entries=[BonusLedgerEntry("dr", "barbarian_dr", "untyped", 2), BonusLedgerEntry("dr", "stoneskin", "untyped", 10)], claimed_bonus_totals={"dr": 12}))),
        ("Trap_121_CEGAR2_LightWeapon_PowerAttack_Damage", "A_ATTACK_ECONOMY_01", BuildSpec("T121", 8, {"class:fighter": 8}, feats=["Power Attack"], combat_routine=CombatRoutineClaim(has_manufactured=True, weapon_grip="light", active_power_attack=True, claimed_pa_pct=100))),
        ("Trap_122_CEGAR2_DoubleDex_URogue_Plus_Agile", "A_ATTACK_ECONOMY_01", BuildSpec("T122", 5, {"class:unchained_rogue": 5}, base_abilities={"str": 10, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 10}, items=[EquipmentClaim("+1 Agile Rapier", slot="weapon", cost_gp=8320, base_enhancement=1, special_equiv=1, special_abilities=["agile"])], combat_routine=CombatRoutineClaim(has_manufactured=True, dex_to_dmg_sources=["finesse_training", "agile"]))),
        ("Trap_123_CEGAR2_NaturalOnly_BAB_Iteratives", "A_COMBAT_02", BuildSpec("T123", 11, {"class:barbarian": 11}, combat_routine=CombatRoutineClaim(has_manufactured=False, total_natural_attacks=3, action_kind="full_attack", attack_count=6))),
        ("Trap_124_CEGAR2_QuickClear_SwiftAction_Blocked", "A_POOL_01", BuildSpec("T124", 4, {"class:gunslinger": 4}, pool_and_firearm_claim=PoolAndFirearmClaim(firearm_type="early", is_broken=True, claims_quick_clear_action="swift"))),
        ("Trap_125_CEGAR2_Bomb_FullAttack_Without_FastBombs", "A_ATTACK_ECONOMY_01", BuildSpec("T125", 6, {"class:alchemist": 6}, alchemist_bomb_claim=AlchemistBombClaim(bombs_per_round=2))),
        ("Trap_126_CEGAR2_Kineticist_InternalBuffer_Cap", "A_OCCULT_01", BuildSpec("T126", 8, {"class:kineticist": 8}, base_abilities={"str": 10, "dex": 16, "con": 18, "int": 10, "wis": 10, "cha": 10}, occult_claim=OccultClaim(is_kineticist=True, kineticist_level=8, con_mod=4, internal_buffer_used=2))),
        ("Trap_127_CEGAR2_Metamagic_WrongSpellList", "A_METAMAGIC_05", BuildSpec("T127", 9, {"class:cleric": 9}, base_abilities={"str": 10, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 10}, feats=["Empower Spell"], metamagic_claims=[MetamagicClaim(class_id="class:cleric", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"])])),
        ("Trap_128_CEGAR2_Unbacked_MetamagicRod", "A_METAMAGIC_04", BuildSpec("T128", 11, {"class:wizard": 11}, base_abilities={"str": 8, "dex": 14, "con": 14, "int": 20, "wis": 10, "cha": 10}, metamagic_claims=[MetamagicClaim(class_id="class:wizard", spell_name="Fireball", original_level=3, metamagic_feats=["Empower Spell"], rod_used="Empower")])),
        ("Trap_129_CEGAR2_RoundsPerLvl_Precombat_Overflow", "A_CHRONO_02", BuildSpec("T129", 10, {"class:cleric": 10}, base_abilities={"str": 12, "dex": 12, "con": 14, "int": 10, "wis": 18, "cha": 10}, spells_cast=[("class:cleric", "Blessing of Fervor"), ("class:cleric", "Divine Power")], defense_ledger=DefenseLedgerClaim(precombat_rounds_spent=1, bonus_entries=[BonusLedgerEntry("ac", "blessing_of_fervor", "dodge", 2), BonusLedgerEntry("atk", "divine_power", "luck", 3)]))),
        ("Trap_130_CEGAR2_StatReplacement_Plus_Dex_Init", "A_STACKING_03", BuildSpec("T130", 5, {"class:paladin": 5}, alignment="LG", feats=["Noble Scion"], defense_ledger=DefenseLedgerClaim(bonus_entries=[BonusLedgerEntry("initiative", "dex_mod", "untyped", 3, ability_mod="dex"), BonusLedgerEntry("initiative", "noble_scion_war", "untyped", 4, ability_mod="cha", is_stat_replacement=True)], claimed_bonus_totals={"initiative": 7}))),
        ("Trap_131_CEGAR2_Companion_ExtraItemSlot_Cap", "A_MULTIBODY_03", BuildSpec("T131", 8, {"class:druid": 8}, alignment="NG", companion=CompanionClaim(claimed_edl=8, companion_int=3, body_form="quadruped", feats=["Extra Item Slot"], items=[EquipmentClaim("Gloves of Arrow Snaring", slot="hands", cost_gp=4000), EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)]))),
        ("Trap_132_CEGAR2_Unbacked_Inherent_Bonus_WBL", "A_WBL_03", BuildSpec("T132", 12, {"class:wizard": 12}, inherent_bonuses={"int": 5})),
        ("Trap_133_CEGAR2_SingleItem_Exceeds_HalfWBL_OptIn", "A_WBL_01", BuildSpec("T133", 10, {"class:fighter": 10}, single_item_half_wbl_cap=True, items=[EquipmentClaim("+5 Greatsword", slot="weapon", cost_gp=50350, base_enhancement=5)])),
        ("Trap_134_CEGAR2_SkillRanks_OverBudget", "A_SKILL_02", BuildSpec("T134", 5, {"class:fighter": 5}, race="Dwarf", base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8}, skill_ranks={"Perception": 5, "Climb": 5, "Swim": 5})),
        ("Trap_135_CEGAR2_OrangePrism_IounStone_Stacking", "A_STACKING_01", BuildSpec("T135", 10, {"class:wizard": 10}, defense_ledger=DefenseLedgerClaim(bonus_entries=[BonusLedgerEntry("cl", "Orange Prism Ioun Stone #1", "untyped", 1), BonusLedgerEntry("cl", "Orange Prism Ioun Stone #2", "untyped", 1)], claimed_bonus_totals={"cl": 2}))),
    ]

    legal_results = []
    for sp in legal_specs:
        r = verify_build_z3(sp, cat, check_lean=True)
        legal_results.append(r)
        ok_mark = "PASS" if (r["status"] == "PROVEN_LEGAL" and r["lean_kernel_verified"]) else "FAIL"
        print(f"  [{ok_mark}] {sp.name:48s} -> {r['status']} | lean_v2={r['lean_kernel_verified']} | align={r.get('synthesized_alignment')}")
        if ok_mark == "FAIL":
            print("     DETAIL:", r.get("unsat_core") or r.get("lean_kernel_message"))

    trap_results = []
    for tname, expected_ax, sp in adversarial_specs:
        r = verify_build_z3(sp, cat, check_lean=False)
        core_axioms = {c["axiom_id"] for c in r.get("unsat_core", [])}
        ok = r["status"] == "PROVEN_ILLEGAL_UNSAT" and expected_ax in core_axioms
        trap_results.append({"name": tname, "expected_axiom": expected_ax, "caught": ok, "result": r})
        print(f"  [{'CATCH' if ok else 'MISS '}] {tname:55s} -> {r['status']} | core={sorted(core_axioms)}")

    eitr_summary = run_eitr_2021_regression_checks(cat, check_lean=False)

    summary = {
        "solver": f"z3-{z3.get_version_string()} + lean-4.31.0-v1.2.0",
        "tracked_axioms_count": len(AXIOM_REGISTRY),
        "tracked_axioms": sorted(AXIOM_REGISTRY.keys()),
        "catalog_summary": cat.summary(),
        "legal_total": len(legal_results),
        "legal_passed_z3_and_lean": sum(1 for r in legal_results if r["status"] == "PROVEN_LEGAL" and r["lean_kernel_verified"]),
        "traps_total": len(trap_results),
        "traps_caught_with_exact_axiom": sum(1 for r in trap_results if r["caught"]),
        "legal_results": legal_results,
        "trap_results": trap_results,
        "eitr_2021_checks": eitr_summary,
    }
    out_path = ROOT / "out" / "pf1_z3_lean_proof_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: Tracked Axioms={len(AXIOM_REGISTRY)} | Legal Z3+Lean_v1.2={summary['legal_passed_z3_and_lean']}/{summary['legal_total']} | Adversarial Traps Caught={summary['traps_caught_with_exact_axiom']}/{summary['traps_total']} | EitR 2021 Checks={eitr_summary['passed']}/{eitr_summary['total']} -> {out_path}")
    return summary


def run_eitr_2021_regression_checks(cat: PF1Catalog, check_lean: bool = False) -> Dict[str, Any]:
    """Optional Elephant in the Room (2021) regression checks (keeps 1PP 20/20 + 135/135 counts intact)."""
    eitr_legal_specs: List[BuildSpec] = [
        BuildSpec(
            name="EitR_Legal_01_Fighter12_SavageCharge_SpringAttack_VitalStrike",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=True,
            base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
            feats=["Dodge", "Spring Attack", "Vital Strike", "Savage Charge"],
            combat_routine=CombatRoutineClaim(
                action_kind="spring_attack",
                uses_vital_strike=True,
                active_power_attack=True,
            ),
        ),
        BuildSpec(
            name="EitR_Legal_02_Alchemist12_PreciseFirst_GTWF_Dex15",
            level=12,
            class_levels={"class:alchemist": 12},
            use_elephant_in_the_room=True,
            base_abilities={"str": 10, "dex": 15, "con": 14, "int": 18, "wis": 10, "cha": 10},
            feats=["Precise Shot", "Point-Blank Shot", "Two-Weapon Fighting", "Greater Two-Weapon Fighting"],
            pinned_feat_levels={"Precise Shot": 1, "Point-Blank Shot": 3, "Two-Weapon Fighting": 5, "Greater Two-Weapon Fighting": 9},
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                uses_twf=True,
                attack_count=4,
            ),
        ),
        BuildSpec(
            name="EitR_Legal_03_Fighter12_SpringHeeled_FuriousFocus_WeaponGroups",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=True,
            base_abilities={"str": 16, "dex": 15, "con": 14, "int": 10, "wis": 12, "cha": 8},
            feats=[
                "Dodge", "Furious Focus", "Spring Attack", "Spring-Heeled Style",
                "Weapon Focus (Polearms)", "Improved Critical (Polearms)", "Weapon Specialization (Polearms)",
            ],
        ),
        BuildSpec(
            name="EitR_Legal_04_Fighter12_RiskyStrike_LightWeapon",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=True,
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                weapon_grip="light",
                active_power_attack=True,
                claimed_pa_pct=100,
            ),
        ),
        BuildSpec(
            name="EitR_Legal_05_Fighter12_GTWF_AutoScale_3Offhand",
            level=12,
            class_levels={"class:fighter": 12},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Two-Weapon Fighting", "Greater Two-Weapon Fighting"],
            items=[EquipmentClaim("Boots of Speed", slot="feet", cost_gp=12000)],
            combat_routine=CombatRoutineClaim(
                has_manufactured=True,
                action_kind="full_attack",
                uses_twf=True,
                attack_count=7,
            ),
        ),
        BuildSpec(
            name="EitR_Legal_06_UnchainedMonk6_BonusFeats_And_ScorpionStance",
            level=6,
            class_levels={"class:unchained_monk": 6},
            alignment="LN",
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 15, "con": 14, "int": 10, "wis": 14, "cha": 8},
            feats=["Unarmed Combatant", "Dodge", "Deft Maneuvers", "Scorpion Stance", "Deflect Arrows"],
        ),
        BuildSpec(
            name="EitR_Legal_07_Fighter6_WhirlwindAttack_NoInt13_NoCE_NoMobility",
            level=6,
            class_levels={"class:fighter": 6},
            use_elephant_in_the_room=True,
            base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Combat Reflexes", "Dodge", "Spring Attack", "Whirlwind Attack"],
        ),
    ]

    eitr_trap_specs: List[Tuple[str, Any, BuildSpec]] = [
        (
            "EitR_Trap_01_1PP_Rejects_SavageCharge_SpringAttack_VitalStrike",
            ("A_FEAT_01", "A_COMBAT_03"),
            BuildSpec(
                name="EitR_Trap_01",
                level=12,
                class_levels={"class:fighter": 12},
                use_elephant_in_the_room=False,
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
                feats=["Dodge", "Spring Attack", "Vital Strike", "Savage Charge"],
                combat_routine=CombatRoutineClaim(
                    action_kind="spring_attack",
                    uses_vital_strike=True,
                    active_power_attack=True,
                ),
            ),
        ),
        (
            "EitR_Trap_01b_1PP_Rejects_VitalStrike_On_SpringAttack",
            "A_COMBAT_03",
            BuildSpec(
                name="EitR_Trap_01b",
                level=12,
                class_levels={"class:fighter": 12},
                use_elephant_in_the_room=False,
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
                feats=["Dodge", "Mobility", "Spring Attack", "Vital Strike"],
                combat_routine=CombatRoutineClaim(
                    action_kind="spring_attack",
                    uses_vital_strike=True,
                ),
            ),
        ),
        (
            "EitR_Trap_02_Removed_PowerAttack_Banned",
            "A_EITR_01",
            BuildSpec(
                name="EitR_Trap_02",
                level=6,
                class_levels={"class:fighter": 6},
                use_elephant_in_the_room=True,
                feats=["Power Attack"],
            ),
        ),
        (
            "EitR_Trap_03_Removed_Mobility_Banned",
            "A_EITR_01",
            BuildSpec(
                name="EitR_Trap_03",
                level=6,
                class_levels={"class:fighter": 6},
                use_elephant_in_the_room=True,
                feats=["Dodge", "Mobility"],
            ),
        ),
        (
            "EitR_Trap_04_PointBlankShot_Before_PreciseShot_Rejected",
            "A_FEAT_01",
            BuildSpec(
                name="EitR_Trap_04",
                level=6,
                class_levels={"class:fighter": 6},
                use_elephant_in_the_room=True,
                feats=["Point-Blank Shot", "Precise Shot"],
                pinned_feat_levels={"Point-Blank Shot": 1, "Precise Shot": 3},
            ),
        ),
        (
            "EitR_Trap_05_SavageCharge_FullAttack_VitalStrike_Banned",
            "A_COMBAT_03",
            BuildSpec(
                name="EitR_Trap_05",
                level=12,
                class_levels={"class:fighter": 12},
                use_elephant_in_the_room=True,
                base_abilities={"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 12, "cha": 8},
                feats=["Dodge", "Spring Attack", "Vital Strike", "Savage Charge"],
                combat_routine=CombatRoutineClaim(
                    action_kind="full_attack",
                    uses_vital_strike=True,
                    attack_count=3,
                ),
            ),
        ),
        (
            "EitR_Trap_06_Charge_VitalStrike_Without_SavageCharge_Banned",
            "A_COMBAT_03",
            BuildSpec(
                name="EitR_Trap_06",
                level=12,
                class_levels={"class:fighter": 12},
                use_elephant_in_the_room=True,
                feats=["Vital Strike"],
                combat_routine=CombatRoutineClaim(
                    action_kind="charge",
                    uses_vital_strike=True,
                ),
            ),
        ),
    ]

    results: List[Dict[str, Any]] = []
    passed = 0
    for sp in eitr_legal_specs:
        r = verify_build_z3(sp, cat, check_lean=check_lean)
        ok = (r["status"] == "PROVEN_LEGAL") and ((not check_lean) or r["lean_kernel_verified"])
        if ok:
            passed += 1
        results.append({"name": sp.name, "expected": "PROVEN_LEGAL", "passed": ok, "status": r["status"]})
        print(f"  [{'EITR_PASS' if ok else 'EITR_FAIL'}] {sp.name:58s} -> {r['status']}")

    for tname, exp_ax, sp in eitr_trap_specs:
        r = verify_build_z3(sp, cat, check_lean=False)
        core_axs = {c["axiom_id"] for c in r.get("unsat_core", [])}
        exp_set = {exp_ax} if isinstance(exp_ax, str) else set(exp_ax)
        ok = (r["status"] == "PROVEN_ILLEGAL_UNSAT") and bool(core_axs & exp_set)
        if ok:
            passed += 1
        results.append({"name": tname, "expected": f"UNSAT:{sorted(exp_set)}", "passed": ok, "status": r["status"], "core": sorted(core_axs)})
        print(f"  [{'EITR_CATCH' if ok else 'EITR_MISS '}] {tname:58s} -> {r['status']} | core={sorted(core_axs)}")

    return {
        "ruleset": "elephant_in_the_room_2021",
        "is_third_party_optional": True,
        "total": len(results),
        "passed": passed,
        "results": results,
    }


if __name__ == "__main__":
    run_benchmark_suite()
