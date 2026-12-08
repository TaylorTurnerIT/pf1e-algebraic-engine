---
title: "PF1e-Next: Technical Architecture Specification"
version: "1.0.0-draft"
target_foundry_version: "14.370+"
base_system: "pf1-core v11.11 (GPL-3.0 + OGL v1.0a derivative; independent system id: pf1-next)"
distribution: "Independent self-hosted GitHub Releases manifest URL (outside official Foundry package directory)"
ux_inspiration: "Pathfinder: Wrath of the Righteous UI/UX + FoundryVTT PF2e Rule Elements (strict Paizo 1PP RAW)"
ir_source_version: "pf1e-rules-ir v3.4.0 (20,484 records)"
original_book_verified: false
---

# PF1e-Next: Technical Architecture Specification

> **Distribution, Licensing & UX Directive:** PF1e-Next is published **independently** via a self-hosted GitHub Releases `system.json` manifest URL, outside the official FoundryVTT package directory (respecting upstream's AI policy). As a derivative of `pf1-core` and `pf1-content`, all software code remains **GPL-3.0** with full upstream copyright and `CREDITS.md` notices preserved, and all game mechanics/compendiums follow **OGL v1.0a** with the complete Section 15 copyright chain preserved and Paizo Product Identity excluded. Using a distinct Foundry system ID (**`pf1-next`**) lets users install PF1e-Next **side-by-side** with official `pf1` without overwriting existing worlds, paired with a built-in one-click importer for `pf1` worlds, actors, `pf1-content`, and `pf1-statblock-library`. Its UX combines ***Pathfinder: Wrath of the Righteous* (WotR)** ergonomics (hoverable roll breakdowns, glowing stance/ability bar, guided prereq-filtered level-up, battlefield AoO/flank previews, duration-ring buff badges, and metamagic spellbook drawer) with **FoundryVTT PF2e** Rule Elements, while strictly preserving **Paizo 1PP RAW** (zero WotR rule changes; optional EitR 2021 toggle).

> **Provenance Notice:** `"original_book_verified": false`. All Pathfinder 1e rule encodings derive from `pf1-core` v11.11, `pf1-content` v11.4.0, `pf1-statblock-library` v0.8.0, and `dataset/pf1_ir_v1/` v3.4.0 (20,484 IR records; 215 Lean 4 `v1.3.0` theorems with 0 `sorry`; 67 Z3 tracked axioms; 20/20 legal builds, 135/135 trap builds, and 14/14 EitR checks verified). Optional third-party rules cover *The Elephant in the Room: Feat Taxes in Pathfinder* (2021, v2.2) behind an explicit world setting.

## Executive Summary

PF1e-Next upgrades FoundryVTT Pathfinder 1e (`pf1-core` v11.11) to PF2e-grade automation and combat ergonomics without breaking existing worlds, compendiums, or PF1e RAW fidelity.

Today, `pf1-core` already provides a strong Foundry v14 platform: `TypeDataModel` schemas cover all 5 Actor types, 15 Item types, 2 ActiveEffect types, and 5 ChatMessage types, and `ActorSheetPF`, `ItemSheetPF`, `ApplyDamage`, and `LevelUpForm` already run on `ApplicationV2`. However, five structural gaps block PF2e-grade play:

1. **Imperative, order-dependent modifier math:** `pf1.utils.changes.applyChanges()` mutates actor fields sequentially in priority order and calls `actor._refreshDerivedData()` after every single change. It lacks same-source deduplication, Paizo FAQ `#v5748eaic9sgk` double-ability-modifier guards, hierarchical target projection, and shadowed-bonus diagnostics.
2. **Prose-only compendium automation:** Across audited packs (`out/foundry_pattern_audit.json`), 92.5% of `pf1-content/pf-wondrous` (2,637/2,851), 98.5% of `pf1-content/pf-feats` (3,203/3,251), 63.6% of `pf1-core/feats` (248/390), and 54.9% of `pf1-core/class-abilities` (2,567/4,673) are prose-only. Only 185 core buffs exist for 3,028 core spells (6.1%).
3. **Duplicated Weapon and Attack records:** `WeaponModel` and `AttackModel` duplicate `enh`, `held`, `baseTypes`, `weaponGroups`, `properties`, and `mods`, forcing players to maintain two drifting items.
4. **Target-blind combat cards and modal friction:** `ActionUse#process()` rolls attacks and damage before target AC, concealment, `Mirror Image`, DR, Energy Resistance, Hardness, or Evasion checks, forcing manual chat math and modal prompts.
5. **No native archetype engine, prerequisite validator, or headless test suite:** `pf1-core` has 25 in-Foundry Quench test files and zero headless CI unit tests.

PF1e-Next resolves all five gaps through a **drop-in clean fork of `pf1-core` retaining system ID `"pf1"`**, an **algebraic Join-Semilattice `BonusLedger` + 14-type Rule Element engine**, a **deterministic 5-stage `prepareDerivedData` DAG**, an **automated Compendium Compiler backed by `dataset/pf1_ir_v1/` and Z3/Lean cross-checks**, and an **`ApplicationV2` PF2e-grade combat and GM UX**.

---

## 1. Build Strategy & Compatibility Architecture

### 1.1 Architectural Comparison Against `pf1-core` v11.11

We evaluated three implementation paths against `pf1-core`'s actual manifests (`public/system.json`), hooks (`module/hooks.d.ts`), `TypeDataModel` schemas (`module/models/`), and ecosystem manifests (`pf1-content/module.json`, `pf1-statblock-library/module.json`).

| Criterion | Option A: Clean-Room System (`id: "pf1-next"`) | Option B: Pure Companion Module on Upstream `pf1-core` | Option C: Drop-In Clean Fork of `pf1-core` (`id: "pf1"`, v12-next) |
| :--- | :--- | :--- | :--- |
| **Existing World Compatibility** | **Broken.** `world.json` hard-binds `"system": "pf1"`. Worlds require destructive export/import. | **100% preserved.** Loads on existing worlds. | **100% preserved.** Drop-in manifest swap with additive migration. |
| **Pack Ecosystem (`pf1-content`, `pf1-statblock-library`, `SBC`)** | **Broken.** `pf1-content` and `pf1-statblock-library` declare `relationships.systems[].id = "pf1"` and `packs[].system = "pf1"`. All `Compendium.pf1.*` UUIDs break. | **100% preserved.** Uses existing packs directly. | **100% preserved.** Keeps `id: "pf1"`, `globalThis.pf1`, and all 25 core pack IDs intact. |
| **First-Class `system.rules` Schema (`TypedSchemaField`)** | Full control. | **Blocked.** Cannot modify `BaseItemModel.defineSchema()`; must store untyped JSON in `flags.<mod>.rules`, losing DataModel validation, `pruneData()`, and index fields. | **Full control.** Adds validated `system.rules` `TypedSchemaField` directly to `BaseItemModel`. |
| **Replacing `applyChanges()` & 5-Stage `prepareDerivedData`** | Full control. | **Fragile.** `ActorPF#prepareDerivedData` runs `applyChanges()` *before* `pf1.actor.prepareDerivedData` fires. Replacing it requires libWrapper monkey-patching of `ActorPF`, `Change`, and `applyChanges`. | **Clean & native.** Replaces `applyChanges()` directly with deterministic 5-stage pipeline and `LegacyChangeAdapter`. |
| **Target-Aware `ActionUse` & `ActionMessageModel`** | Full control. | **Fragile.** `ActionMessageModel` schema cannot add native `outcomes`, `drBreakdown`, or `linkedEffects` fields; `ActionUse#process()` rolls attacks before target resolution. | **Clean & native.** Extends `ActionMessageModel` and `ActionUse` cleanly while firing all existing `pf1.action.*` hooks. |
| **Unified Strikes (Ending `WeaponModel` vs `AttackModel`)** | Full control. | **Partial.** Can render a new sheet, but core item creation and drop flows still split Weapon vs Attack. | **Full control.** Synthesizes `StrikeViewModel` natively while keeping legacy `AttackModel` readable. |
| **Engineering Cost & Time-to-Table** | **Very High (18–24+ months).** Rebuilds 20 DataModels, 25 packs, 6 languages, canvas layers, and Foundry v14 plumbing. | **Low initial (2–4 months), High long-term debt.** Every `pf1-core` minor update risks breaking monkey-patches. | **Optimal (6–8 months to full v12-next).** Reuses 100% of `pf1-core` v14/AppV2 foundation; isolates new code for low rebase cost. |

### 1.2 Recommendation: Drop-In Soft-Fork with Optional Phase-0 Companion Ramp

**Primary Architecture:** Build PF1e-Next as a **drop-in clean fork of `pf1-core` v11.11** (targeting Foundry VTT v14.370+, published under system ID `"pf1"` as version `12.0.0-next` via a dedicated manifest URL).

**Why this path wins:**
1. **Zero Ecosystem Fragmentation:** `pf1-content` v11.4.0 (29 packs), `pf1-statblock-library` v0.8.0 (23 Adventure Paths, Bestiaries 1–6, Occult/Mythic Bestiaries), `pf1-statblock-converter`, Babele translations, and existing campaigns work on day one without rewriting a single `Compendium.pf1.*` UUID.
2. **Isolated Module Seam for Low Upstream Merge Cost:** Place >85% of PF1e-Next code in five new directories so upstream Foundry v14/v15 platform fixes merge with minimal conflict:
   - `module/engine/` — Pure TypeScript (zero Foundry globals) algebraic core: `BonusLedger`, `PredicateEvaluator`, `RuleOverrideEngine`, `ResistanceDRResolver`, `PolymorphEngine`, `MetamagicResolver`, `PrerequisiteDAG`, `ShadowDisbeliefResolver`.
   - `module/rules/` — Foundry `DataModel` wrappers for all 14 Rule Elements and the 5-stage `ActorPreparationPipeline`.
   - `module/combat-next/` — Target-aware `ActionResolver`, `StrikeFactory`, `DamagePipeline`, `AuraManager`, `BuffClockManager`.
   - `module/ux-next/` — `ApplicationV2` sheet parts (Unified Strikes, Roll Options Dock, Guided Builder, Archetype Swapper, Legality Linter, Compact NPC Sheet, Party Monitor, Canvas Overlays).
   - `module/compat/` — `LegacyChangeAdapter`, dual-schema migration utilities, and backward-compatible hook shims (`pf1.action.*`, `pf1.roll.*`, `pf1.actor.*`, `pf1.change.*`).
3. **Narrow Upstream Touchpoints:** Touch existing `pf1-core` files only at six explicit integration seams:
   - `module/models/item/abstract/base-item-model.mjs` (add `rules` `ArrayField(TypedSchemaField)`).
   - `module/documents/actor.mjs` (route `prepareEmbeddedDocuments` and `prepareDerivedData` through `ActorPreparationPipeline`).
   - `module/components/action-use.mjs` and `module/models/chat/action-message.mjs` (wire target-aware resolution and structured outcome fields).
   - `module/chat/text-enrichers.mjs` and `module/chat/chat-actions.mjs` (register `@Check`, `@Effect`, `@Template` alongside existing `@Save`, `@Apply`, `@Damage`, `@Condition`).
   - `module/applications/actor/abstract/actor-sheet.mjs` and `module/applications/level-up.mjs` (mount new `ApplicationV2` `PARTS`).
   - `module/settings.mjs` (add `rulesetVariant: "paizo_1pp" | "eitr_2021"` and combat automation settings).
4. **Optional Phase-0 Companion Validation Ramp:** Teams seeking early table feedback before cutting over a campaign manifest can package the pure-TS `module/engine/` core, Situational Roll Options Dock, Target-Aware Chat Card enhancer, and Compiled Pack Overlay as a temporary companion module (`pf1e-next-preview`) on stock `pf1-core` v11.11 via `pf1.action.attack.configure`, `pf1.action.damage.configure`, and `pf1.actor.prepareDerivedData`, then graduate directly to the drop-in fork in Phase 1 without throwing away engine code.

### 1.3 Non-Destructive World Migration Strategy

- **Zero forced rewrites on load:** Unmigrated worlds run immediately. `LegacyChangeAdapter` lifts existing `item.system.changes`, `item.system.changeFlags`, and `item.system.dr`/`eres` into ephemeral in-memory Rule Elements during Stage 1 without mutating stored database records.
- **Opt-in reversible upgrade:** A GM-triggered **PF1e-Next Migration Workbench** backs up actor/item JSON, runs a dry-run diff showing exact stat deltas (including highlighting newly caught illegal stacking bugs such as `Barkskin` shadowing `Amulet of Natural Armor`), and upgrades world items to native `system.rules` while preserving `flags.pf1.legacyBackup` for one-click rollback.

---

## 2. The PF1e Rule Element (RE) & Algebraic `BonusLedger` Engine

### 2.1 Base Rule Element Schema (`BaseItemModel.system.rules`)

PF1e-Next attaches a validated `rules` array to `BaseItemModel.defineSchema()` using Foundry v14's `fields.ArrayField(new fields.TypedSchemaField(PF1_RULE_ELEMENT_MODELS))` (the same native pattern `WeaponModel.mods` already uses in `module/models/item/weapon-model.mjs`).

```ts
export type AbilityKey = "str" | "dex" | "con" | "int" | "wis" | "cha";
export type SaveKey = "fort" | "ref" | "will";
export type FormulaString = string; // Evaluated synchronously via RollPF.safeRollSync

/** Mirrors formal/PF1e/RuleOverride.lean and engine/overrides.py */
export enum SpecificityTier {
  CORE_GENERAL = 0,
  SUBSYSTEM_DEFAULT = 1,
  CLASS_FEATURE = 2,
  ARCHETYPE_OVERRIDE = 3,
  FEAT_OR_SPELL_EXCEPTION = 4,
  SPECIFIC_ITEM_OR_TRAIT = 5,
  EXPLICIT_PROHIBITION_OR_ERRATA = 6,
}

/** Complete 23-type enumeration mirroring formal/PF1e/BonusAlgebra.lean */
export type PF1BonusType =
  | "dodge" | "untyped" | "circumstance" | "racial"
  | "enhancement" | "armorEnhancement" | "shieldEnhancement" | "naturalArmorEnhancement"
  | "deflection" | "naturalArmor" | "armor" | "shield"
  | "resistance" | "morale" | "luck" | "sacred" | "profane"
  | "insight" | "competence" | "alchemical" | "size" | "trait" | "inherent";

export type RulesetScope = "always" | "paizo_1pp" | "eitr_2021";

export interface RuleCitation {
  book: string;
  page?: number;
  faqId?: string;
  originalBookVerified: false;
}

export interface BracketedValue<T = number | FormulaString> {
  field: string; // e.g. "actor:level", "class:fighter:level", "actor:bab"
  brackets: Array<{ start?: number; end?: number; value: T }>;
}

export interface PF1RuleElementBase {
  key: PF1RuleElementKey;
  id?: string;                          // Optional 8-char stable ID within item
  label?: string;                       // Display label; defaults to parent item.name
  sourceTag?: string;                   // Canonical same-source key; defaults to item.system.tag
  priority?: number;                    // Intra-stage tie-breaker only; never crosses pipeline stages
  specificityTier?: SpecificityTier;    // Defeasible override rank (0..6)
  predicate?: PredicateStatement[];     // Empty array => always active
  rulesetScope?: RulesetScope;          // Default: "always"
  ignored?: boolean;                    // Manual or runtime suppression toggle
  citation?: RuleCitation;
}
```

### 2.2 The 14 PF1e-Native Rule Element Schemas

Every Rule Element below is pure declarative JSON with deterministic evaluation semantics.

#### 1. `FlatModifier` — Typed/Untyped Bonus or Penalty into `BonusLedger`
```ts
export interface FlatModifierRule extends PF1RuleElementBase {
  key: "FlatModifier";
  selector: string | string[]; // e.g. "ac", "attack", "melee-attack", "melee-damage", "all-saves", "fort", "skill:per", "cmd", "cl", "spell-dc"
  value: number | FormulaString | BracketedValue<number | FormulaString>;
  bonusType: PF1BonusType;
  /** Enforces Paizo FAQ #v5748eaic9sgk: untyped bonuses derived from the same ability never stack on the same target */
  abilitySource?: AbilityKey | null;
  /** Distinguish typed ability bonuses (e.g. Smite Evil deflection = Cha) from untyped ability additions */
  abilityDerivation?: "none" | "untypedAbilityMod" | "typedFromAbility";
  critical?: boolean | null;   // For damage selectors: true = multiply on crit, false = never multiply, null = default (true for flat)
  damageType?: string | null;  // Optional damage type tag
  maxCap?: number | null;      // e.g. +5 auto-applied for inherent ability bonuses
  minFloor?: number | null;
  deferred?: boolean;          // Force Stage 5 evaluation if predicate inspects target/action
}
```
*JSON Example (`Smite Evil` Deflection AC & Attack + `Power Attack` Damage):*
```json
[
  {
    "key": "FlatModifier",
    "selector": "ac",
    "value": "max(0, @abilities.cha.mod)",
    "bonusType": "deflection",
    "abilitySource": "cha",
    "abilityDerivation": "typedFromAbility",
    "predicate": ["self:mode:smite-evil", "target:smited-by-self", "target:alignment:evil"]
  },
  {
    "key": "FlatModifier",
    "selector": "melee-damage",
    "value": "(1 + floor(@attributes.bab.total / 4)) * 3",
    "bonusType": "untyped",
    "predicate": ["self:mode:power-attack", "item:melee", "item:held:2h"]
  }
]
```

#### 2. `StatReplacement` — Ability Modifier Substitution
Eliminates illegal double-ability stacking (`Trap_118` Scaled Fist + Nature's Whispers; `Trap_130` Noble Scion + Dex on Initiative).
```ts
export interface StatReplacementRule extends PF1RuleElementBase {
  key: "StatReplacement";
  target:
    | "attack:melee" | "attack:ranged" | "damage:melee" | "damage:ranged"
    | "ac:dex" | "cmd:dex" | "init" | "cmb"
    | "save:fort" | "save:ref" | "save:will"
    | "hp:con" | `skill:${string}`;
  replacesAbility: AbilityKey;
  withAbility: AbilityKey;
  mode: "replace" | "replace-if-higher";
  respectsArmorMaxDex?: boolean; // True for Nature's Whispers (FAQ), false for touch-exempt effects
  denyWhenFlatFooted?: boolean;  // True for Dex-to-AC replacements unless Uncanny Dodge
}
```

#### 3. `RollOption` — Toggleable Combat Stances, Modes & Derived Predicate Flags
```ts
export interface RollOptionRule extends PF1RuleElementBase {
  key: "RollOption";
  domain: string;               // "all" | "attack" | "damage" | "ac" | "saving-throw" | "spell"
  option: string;               // e.g. "self:mode:power-attack"
  toggleable?: boolean;
  defaultValue?: boolean | string;
  placement?: "combat-dock" | "sheet-actions" | "roll-dialog" | "hidden";
  suboptions?: Array<{ value: string; label: string; predicate?: PredicateStatement[] }>;
  mutuallyExclusiveWith?: string[]; // e.g. ["self:mode:piranha-strike"]
  actionCost?: "passive" | "free" | "swift" | "move" | "standard";
  resourceCost?: { poolTag: string; amount: number; per: "round" | "use" | "minute" } | null;
}
```

#### 4. `ChoiceSet` — Item Acquisition / Level-Up Choice Resolution
```ts
export interface ChoiceSetRule extends PF1RuleElementBase {
  key: "ChoiceSet";
  flag: string;                 // Stored under item.flags.pf1.choices[flag]
  prompt: string;               // Localized prompt key
  choices:
    | Array<{ value: string; label: string; predicate?: PredicateStatement[] }>
    | { query: "weapons" | "weapon-groups" | "skills" | "spell-schools" | "creature-types" | "energy-types" | "compendium"; pack?: string; filter?: Record<string, unknown> };
  adjustName?: boolean;         // Appends choice to item display name: "Weapon Focus (Heavy Blades)"
  rollOptionPrefix?: string;    // Auto-emits `${prefix}:${selection}`
  eitrGroupUpgrade?: boolean;   // If EitR 2021 active, swaps "weapons" query to "weapon-groups"
}
```

#### 5. `GrantItem` — Declarative Item, Feature, Bonus Feat & Buff Granting
```ts
export interface GrantItemRule extends PF1RuleElementBase {
  key: "GrantItem";
  uuid: string;                 // Compendium UUID or dynamic template referencing {item|flags.pf1.choices.*}
  minLevel?: number;            // Class/character level gate
  maxLevel?: number;
  inMemoryOnly?: boolean;       // Synthetic ephemeral item (zero DB writes for temporary stances/polymorph attacks)
  allowDuplicate?: boolean;
  trackAsBonusFeat?: boolean;   // Marks feat as bonus slot for Legality Linter / Z3 feat-budget checks
  preselectChoices?: Record<string, string>;
  onDeleteActions?: {
    grantee: "cascade" | "detach" | "restrict";
    granter: "cascade" | "detach";
  };
}
```

#### 6. `ArchetypeReplace` — First-Class Class Feature Swap, Delay & Conflict Engine
Directly mirrors `dataset/pf1_ir_v1/archetypes.jsonl` (`replaces_features`, `alters_features`, `adds_features.min_level`) and Z3 axioms `A_ARCH_01`–`A_ARCH_03`.
```ts
export interface ArchetypeReplaceRule extends PF1RuleElementBase {
  key: "ArchetypeReplace";
  baseClassTag: string;         // e.g. "druid", "fighter", "monk"
  replaces: Array<{
    featureTag: string;         // Canonical feature tag, e.g. "class_feature:druid:woodland_stride"
    atLevels?: number[];        // Omit for full replacement; specify levels for partial (e.g. Fighter Bonus Feats)
  }>;
  alters: Array<{
    featureTag: string;
    delayToLevel?: number;      // e.g. Cave Druid delays Wild Shape from L4 to L6
    removeSubfeatures?: string[];
    patchRules?: PF1RuleElementSource[];
  }>;
  adds: Array<{
    uuid: string;
    featureTag: string;
    level: number;
  }>;
  overrides?: {
    hd?: number;
    babRate?: "low" | "med" | "high";
    skillsPerLevelDelta?: number;
    alignmentAllowed?: string[];
    castingAbility?: AbilityKey;
    classSkillsAdd?: string[];
    classSkillsRemove?: string[];
  };
}
```

#### 7. `DamageDice` — Scaling, Elemental, Precision & Effective-Size Dice
```ts
export interface DamageDiceRule extends PF1RuleElementBase {
  key: "DamageDice";
  selector: string | string[];  // "weapon-damage", "melee-damage", "ranged-damage", "bomb-damage", "spell-damage"
  diceNumber?: number | FormulaString | BracketedValue<number>;
  dieSize?: "d3" | "d4" | "d6" | "d8" | "d10" | "d12" | null;
  damageType: string;           // Registry damage type ID (e.g. "fire", "precision", "bleed", "weapon")
  category: "weapon-base" | "precision" | "elemental" | "energy" | "bleed" | "vital-strike";
  multiplyOnCrit?: boolean;     // Default: false for precision/elemental/energy/vital-strike
  /** Enforces Paizo Size-Increase FAQ: at most one actual + one effective size increase stack */
  sizeStepDelta?: { steps: number; kind: "actual" | "effective" } | null;
  overrideBaseDie?: string | null; // e.g. Monk Unarmed Strike / Warpriest Sacred Weapon
}
```

#### 8. `CriticalSpec` — Non-Stacking Crit Threat & Multiplier Algebra
Enforces CRB pp. 127, 469 (`Keen` + `Improved Critical` never stack; `CRB_KEEN_IMPCRIT_NEVER_STACK`).
```ts
export interface CriticalSpecRule extends PF1RuleElementBase {
  key: "CriticalSpec";
  selector: string | string[];  // "weapon-attack", "item:weapon-group:heavy-blades"
  threatExpansionSource?: "keen" | "improved-critical" | "spell-keen-edge" | "class-feature" | "flat";
  threatRangeMultiplier?: 2;    // Join-semilattice: max(multipliers) across all doubling sources (never 2×2=4)
  flatThreatExpand?: number;    // Additive post-doubling expansion (rare explicit RAW exceptions only)
  multiplierDelta?: number;     // e.g. +1 for Fighter Weapon Mastery or Mythic Improved Critical
  confirmBonus?: number | FormulaString;
  onCritApplyCondition?: { conditionId: string; duration: string; save?: { type: SaveKey; dc: FormulaString } };
}
```

#### 9. `ResistanceDR` — DR, Energy Resistance, Hardness, Immunity & Bypass Hierarchy
Enforces PF1e enhancement-bonus DR penetration (`+1` magic, `+3` cold iron/silver, `+4` adamantine, `+5` alignment), true Adamantine hardness bypass (`< 20`), and non-stacking DR (`Trap_120`: Barbarian DR vs `Stoneskin` takes `max`).
```ts
export interface ResistanceDRRule extends PF1RuleElementBase {
  key: "ResistanceDR";
  kind: "dr" | "energy-resistance" | "hardness" | "immunity" | "vulnerability";
  value?: number | FormulaString | BracketedValue<number>;
  energyTypes?: string[];       // For energy-resistance / immunity / vulnerability
  conditionOrTraitImmunities?: string[]; // e.g. "mind-affecting", "poison", "precision", "critical-hits"
  bypass?: {
    logic: "none" | "or" | "and"; // "none" => DR X/—; "and" => DR 10/good and silver
    traits: string[];             // "magic", "coldIron", "alchemicalSilver", "adamantine", "good", "evil", "lawful", "chaotic", "bludgeoning", "piercing", "slashing", "epic"
  };
  poolMax?: number | FormulaString | null; // Finite absorption pool (Stoneskin 10*CL cap 150; Protection from Energy 12*CL cap 120)
  stackingMode?: "highest-only" | "add-explicit"; // Default: "highest-only" per CRB p. 562
}
```

#### 10. `Aura` — Spatial Canvas Aura Engine
```ts
export interface AuraRule extends PF1RuleElementBase {
  key: "Aura";
  slug: string;
  radiusFt: number | FormulaString;
  shape?: "emanation" | "cone";
  affects: "self-and-allies" | "allies" | "enemies" | "all";
  requiresLineOfEffect?: boolean; // Default: true
  suppressesMagic?: boolean;      // True for Antimagic Field (SpecificityTier 6)
  effects: Array<{
    uuid?: string;
    inlineRules?: PF1RuleElementSource[];
    save?: { type: SaveKey; dc: FormulaString; immuneOnSuccessHours?: number };
    predicate?: PredicateStatement[]; // Evaluated against affected token
  }>;
  visual?: { color: string; opacity: number; showToPlayers: boolean };
}
```

#### 11. `PolymorphForm` — Polymorph Subschool, Melded Gear & Size-Spell Suppression
Enforces CRB pp. 211–213 and Paizo FAQ `#v5748eaic9t5u`.
```ts
export interface PolymorphFormRule extends PF1RuleElementBase {
  key: "PolymorphForm";
  subschoolTag: "alter-self" | "beast-shape" | "elemental-body" | "form-of-the-dragon" | "giant-form" | "plant-shape" | "undead-anatomy" | "vermin-shape" | "wild-shape";
  formName: string;
  targetSize: "fine" | "dim" | "tiny" | "sm" | "med" | "lg" | "huge" | "grg" | "col";
  abilityBonuses: Partial<Record<AbilityKey, { value: number; bonusType: "size" | "polymorph" }>>;
  naturalArmorBonus?: number;
  speeds?: Partial<Record<"land" | "fly" | "swim" | "climb" | "burrow", number>>;
  flyManeuverability?: "clumsy" | "poor" | "average" | "good" | "perfect";
  senses?: Record<string, number | boolean>;
  reachFt?: number;
  naturalAttacks?: Array<{
    name: string;
    dice: string;
    damageTypes: string[];
    primary: boolean;
    count: number;
    limbId: string;
    traits?: string[]; // "grab", "trip", "bleed", "poison"
  }>;
  specialQualities?: string[]; // "pounce", "rake", "trample", "rend", "web", "ferocity"
  meldGearPolicy: "meld-all-non-constant" | "resize-keep-worn" | "keep-all";
  respectsWildArmorEnchant?: boolean; // Default: true
  suppressNonPolymorphSizeSpells?: boolean; // Default: true (Enlarge/Reduce Person suppressed)
}
```

#### 12. `SpellEffectLink` — Declarative Spell/Ability-to-Buff/Debuff/Illusion Binding
```ts
export interface SpellEffectLinkRule extends PF1RuleElementBase {
  key: "SpellEffectLink";
  effectUuid?: string | null;
  inlineEffect?: {
    name: string;
    img?: string;
    subType: "spell" | "temp" | "debuff" | "aura" | "figment";
    conditions?: string[];
    rules: PF1RuleElementSource[];
  } | null;
  targetScope: "self" | "target" | "targets-in-template" | "allies-in-template" | "enemies-in-template" | "canvas-marker";
  applyOn: "cast" | "hit" | "failed-save" | "saved-partial" | "manual-badge";
  personalRangeGuard?: boolean; // True blocks applying Personal spells (Shield, Mirror Image) to allies
  duration: {
    formula: FormulaString;
    units: "round" | "minute" | "hour" | "day" | "concentration" | "permanent";
    concentrationPlusRounds?: number;
    dismissible?: boolean;
  };
  shadowMagic?: {
    spellKey: "shadow_conjuration" | "shadow_evocation" | "greater_shadow_conjuration" | "greater_shadow_evocation" | "shades";
    baseReality: number; // 0.20 | 0.60 | 0.80
    allowSolidShadows: boolean;
  } | null;
}
```

#### 13. `ActionTrigger` — Declarative Event-Driven Combat Reactions & On-Hit Hooks
Replaces brittle JS `scriptCalls` for combat triggers and enforces weapon/state preconditions (e.g., Swashbuckler Parry requires light or one-handed piercing melee weapon, blocking Longbow Parry).
```ts
export interface ActionTriggerRule extends PF1RuleElementBase {
  key: "ActionTrigger";
  event:
    | "on-attack-roll" | "on-hit" | "on-crit" | "on-miss"
    | "on-save-roll" | "on-save-fail" | "on-save-pass"
    | "on-damage-taken" | "on-turn-start" | "on-turn-end" | "on-round-end";
  actionCost: "none" | "free" | "immediate" | "swift";
  weaponPreconditions?: {
    meleeOnly?: boolean;
    handedness?: Array<"light" | "1h" | "2h" | "natural">;
    damageTypes?: string[];
  };
  resourceCost?: { poolTag: string; amount: number } | null;
  outcome:
    | { kind: "free-maneuver"; maneuver: "grab" | "trip" | "bull-rush" | "disarm" | "sunder" | "dirty-trick"; bonus?: FormulaString }
    | { kind: "apply-condition"; conditionId: string; duration: string; save?: { type: SaveKey; dc: FormulaString } }
    | { kind: "apply-damage"; formula: FormulaString; damageType: string }
    | { kind: "modify-save-damage"; onPassMultiplier: number; onFailMultiplier?: number } // Evasion (0), Improved Evasion (0 / 0.5), Stalwart
    | { kind: "prompt-reaction"; promptLabel: string; opposedRoll: "attack" | "cmb" | "save" | "skill"; onSuccess: string }
    | { kind: "maintain-concentration"; actionCostOverride?: "swift" | "move" | "standard" };
}
```

#### 14. `MetamagicModifier` — Slot-Level, Action-Economy & Spell-Effect Metamagic
Enforces `A_METAMAGIC_01`–`A_METAMAGIC_05` (`slot <= 9`, reducer floor `>= 0`, `Quicken Spell` swift-action override for spontaneous casters from `engine/overrides.py`).
```ts
export interface MetamagicModifierRule extends PF1RuleElementBase {
  key: "MetamagicModifier";
  metamagicId: string;          // "empower" | "maximize" | "quicken" | "extend" | "persist" | "dazing" | "rime" | "solid-shadows" | "fleeting" | "conceal" | "heighten" | "selective" | "reach"
  slotLevelAdjust: number;
  spontaneousCastingTime?: "full-round" | "swift" | "unchanged";
  effects: {
    damageDiceMultiplier?: number;   // Empower (1.5x rolled variable numeric)
    maximizeVariableDice?: boolean;  // Maximize
    durationMultiplier?: number;     // Extend (2x)
    saveRerollOnPass?: boolean;      // Persistent Spell
    realityBonus?: number;           // Solid Shadows (+0.20, cap 1.0)
    dismissAsSwift?: boolean;        // Fleeting Spell (also reduces duration by 50%)
    concealOpposedCheck?: { casterSkills: string[]; observerSkills: string[] }; // Conceal Spell
    addConditionOnFail?: { conditionId: string; durationFormula: FormulaString }; // Dazing / Rime
    dcDelta?: number;                // Heighten Spell
  };
}
```

### 2.3 The Predicate DSL (Replacing 90% of `contextNotes` and `scriptCalls`)

Every Rule Element evaluates a declarative `PredicateStatement[]` against a flat, immutable `RollContext`:
- `options: ReadonlySet<string>` — hierarchical colon-delimited tags.
- `values: ReadonlyMap<string, number | string>` — numeric/string attributes for comparisons.

```ts
export type PredicateStatement =
  | string
  | { and: PredicateStatement[] }
  | { or: PredicateStatement[] }
  | { not: PredicateStatement }
  | { nor: PredicateStatement[] }
  | { eq: [string, number | string] }
  | { gt: [string, number] }
  | { gte: [string, number] }
  | { lt: [string, number] }
  | { lte: [string, number] };
```

**Canonical Predicate Namespace Conventions:**
- `self:*` — actor state (`self:condition:raging`, `self:condition:shaken`, `self:mode:power-attack`, `self:mode:flurry`, `self:armor:none`, `self:encumbrance:light`, `self:ruleset:eitr-2021`, `self:class:fighter`, `self:feature:weapon-training:heavy-blades`).
- `target:*` — opponent state (`target:alignment:evil`, `target:type:undead`, `target:subtype:giant`, `target:condition:flat-footed`, `target:condition:denied-dex`, `target:smited-by-self`, `target:studied-by-self`, `target:distance-ft`).
- `attack:*` / `action:*` — roll context (`attack:flanking`, `attack:charge`, `attack:high-ground`, `attack:touch`, `attack:melee`, `attack:ranged`, `action:full-attack`, `action:aoo`, `action:defensive-casting`).
- `item:*` — weapon/spell metadata (`item:weapon-group:heavy-blades`, `item:base-type:longsword`, `item:held:2h`, `item:finesse`, `item:material:coldIron`, `spell:school:illusion`, `spell:descriptor:mind-affecting`, `spell:descriptor:fear`, `spell:subschool:figment`).

**Before vs. After Example (Replacing `contextNotes` + `scriptCalls`):**
- *Stock `pf1-core` (`Point-Blank Shot`, `Dwarven Hardy`, `Bane` weapon):* `contextNotes` prints plain text (`"+2 racial bonus on saving throws against poison, spells, and spell-like abilities"`) that players forget to add manually; `Bane` requires custom JS `scriptCalls` or duplicate attack entries.
- *PF1e-Next:*
```json
{
  "key": "FlatModifier",
  "selector": "all-saves",
  "value": 2,
  "bonusType": "racial",
  "predicate": [
    { "or": ["source:poison", "source:spell", "source:sla"] }
  ]
}
```
```json
[
  {
    "key": "FlatModifier",
    "selector": ["weapon-attack", "weapon-damage"],
    "value": 2,
    "bonusType": "enhancement",
    "predicate": ["self:mode:bane", "target:type:outsider", "target:subtype:evil"]
  },
  {
    "key": "DamageDice",
    "selector": "weapon-damage",
    "diceNumber": 2,
    "dieSize": "d6",
    "damageType": "untyped",
    "category": "elemental",
    "multiplyOnCrit": false,
    "predicate": ["self:mode:bane", "target:type:outsider", "target:subtype:evil"]
  }
]
```

### 2.4 Algebraic `BonusLedger` (Exact TypeScript Port of `BonusAlgebra.lean`)

`BonusLedger` replaces `pf1-core`'s greedy mutation loop in `Change#applyChange` (`module/models/components/change.mjs:519-550`) with the Join-Semilattice formally proven in `formal/PF1e/BonusAlgebra.lean` and mirrored in `pf1_sys/rules_compiler.py`.

**Core Algebraic Laws Enforced in `module/engine/bonus-ledger.ts`:**
1. **Order Independence (Commutativity & Associativity):** Reordering items on an actor never changes any derived stat.
2. **23-Type Separation:** `armor`, `armorEnhancement`, `shield`, `shieldEnhancement`, `naturalArmor`, and `naturalArmorEnhancement` occupy distinct non-stacking buckets. `Barkskin` (`naturalArmorEnhancement`) stacks with racial `naturalArmor` and shadows `Amulet of Natural Armor` (`naturalArmorEnhancement`).
3. **Stacking Types with Two Strict Deduplication Guards:** `dodge`, `untyped`, `circumstance`, and `racial` sum across distinct sources EXCEPT:
   - **Same-Source Guard (`CRB p. 208`, `Trap_135`):** Multiple entries sharing `sourceTag` merge via `max(+)` before bucketing (preventing duplicate `Orange Prism Ioun Stone` or dual-typed entries from the same feat/spell from double-counting).
   - **Double-Ability-Modifier Guard (`Paizo FAQ #v5748eaic9sgk`, `Trap_118`):** Positive stacking entries carrying `abilityDerivation === "untypedAbilityMod"` on the same target collapse into bucket `("untypedAbility", abilitySource)` and take `max(+)`. Typed bonuses equal to an ability (`abilityDerivation === "typedFromAbility"`, such as Paladin Smite Evil `deflection` AC) stay in their typed bucket and stack legally.
4. **Penalty Stacking with Same-Source Guard:** Negative modifiers (`value < 0`) across all bonus types sum across distinct `sourceTag`s, while identical `sourceTag`s take `min(-)` (matching the `BonusLedger` fix validated by `pf1_sys/lean_proof_redteam_audit.py`).
5. **Inherent +5 Clamp (`CRB p. 15, p. 537`):** Positive `inherent` bonuses targeting `str`..`cha` clamp to `5`.
6. **Hierarchical Target Projection (`Trap_119`):** Broad selectors project into leaf ledgers *before* `max` reduction (`all-saves` -> `fort`, `ref`, `will`; `ac` -> `ac-normal`, `ac-touch` [excluding armor/shield/natural], `ac-ff` [excluding dex/dodge]; `attack` -> `melee-attack`, `ranged-attack`). Thus `Cloak of Resistance +5` (`all-saves`) cleanly shadows `Resistance +1` (`fort`).
7. **Shadowed-Bonus Diagnostics:** Every reduced non-stacking, same-source, or same-ability entry emits a structured `ShadowedModifierDiagnostic` (`{ target, bonusType, lostValue, sourceLabel, shadowedByLabel, winningValue }`) used by the Sheet Tooltip and Legality Linter.

### 2.5 Deterministic 5-Stage `prepareDerivedData` Pipeline

To eliminate circular dependency loops and `pf1-core`'s `O(N × (M + K))` `_refreshDerivedData()` storm (`module/utils/apply-changes.mjs:103-119`), `ActorPreparationPipeline` runs as a strict 5-stage Directed Acyclic Graph (DAG):

```mermaid
flowchart LR
  S1["Stage 1: Structural Base\nClasses, ArchetypeReplace,\nChoiceSet, GrantItem, EitR,\nLegacyChangeAdapter"]
  S2["Stage 2: Form & Abilities\nPolymorphForm, Gear Meld,\nSize/Reach/Speed,\nAbility BonusLedger (Frozen)"]
  S3["Stage 3: Algebraic Ledger\nNon-Deferred FlatModifiers,\nStatReplacement, ResistanceDR,\nCriticalSpec, OverrideEngine"]
  S4["Stage 4: Derived Totals\nAC/Touch/FF, Saves, CMD,\nSkills, Spellcasting, Unified\nStrikes, Auras, RollContext"]
  S5["Stage 5: Roll-Time Predicates\nClone Stage-3 Ledger +\nTarget/Situation/Dock REs +\nActionTriggers"]

  S1 --> S2 --> S3 --> S4 --> S5
```

| Stage | Inputs Read | Outputs Frozen | Forbidden Mutations (Cycle Prevention) |
| :--- | :--- | :--- | :--- |
| **Stage 1: Structural Assembly** | Stored Actor & Item sources, active `rulesetVariant` (`paizo_1pp` / `eitr_2021`), persisted `ChoiceSet` flags | Active class feature set after `ArchetypeReplace` diffs, synthetic `GrantItem` items, HD, BAB, base saves, proficiencies, base abilities, active `RollOption` dock toggles, lifted legacy `Change` REs | Cannot evaluate formulas referencing derived ability mods, AC, or skills. |
| **Stage 2: Form, Size & Ability Mods** | Stage 1 structural state, active `PolymorphForm` REs, ability-targeting `FlatModifier` REs, ability damage/drain | Active polymorph form (single-polymorph law), melded-gear suppression set, suppressed non-polymorph size spells, final `size`/`footprint`/`reach`/`speeds`, final `abilities[ab].total` & `abilities[ab].mod` | Cannot read AC, saves, attack, or skills. Ability modifiers become **immutable** after Stage 2 exits. |
| **Stage 3: Algebraic Stacking Ledger** | Frozen Stage 1–2 data, all non-deferred `FlatModifier`, `StatReplacement`, `ResistanceDR`, `CriticalSpec`, and `RuleOverride` REs | Resolved per-target `BonusLedger` totals, `statReplacements`, `defenses` (DR/ER/Hardness/Immunities), `critSpecs`, `diagnostics.shadowed[]`, `diagnostics.ambiguities[]` | Cannot mutate Stage 1 class levels or Stage 2 ability scores. Runs in **O(N)** linear time (single pass, zero repeated `_refreshDerivedData()`). |
| **Stage 4: Derived Combat, Spell & Strike Totals** | Frozen Stage 1–3 outputs | `ac` (normal/touch/ff), `cmd` (normal/ff), `saves`, `init`, `cmb`, `skills`, `encumbrance`, `spellcasting` (CL/DC/slots), `strikes[]` (`StrikeViewModel`), `activeAuras[]`, frozen `actor.rollContext` | Read-only materialization. Fires `pf1.actor.prepareDerivedData` once at completion for third-party module compatibility. |
| **Stage 5: Roll-Time Predicate Evaluation** | Frozen Stage 4 `BonusLedger` snapshots + `TargetContext` (target token traits/alignment/conditions/distance) + Situational Dock overrides | Ephemeral cloned `BonusLedger` with situational/target REs properly stacked against passive bonuses, resolved attack/damage/save/SR/DR breakdown, fired `ActionTrigger` outcomes | Never mutates persisted Actor state except explicit post-resolution updates (HP, ammo, uses, conditions, DR pool spend). |

---

## 3. Automated Compendium Compiler (Bridging Rules-IR to Foundry Packs)

### 3.1 Empirical Baseline: The Automation Deficit

Our scan in `out/foundry_pattern_audit.json` quantifies the exact gap across 15,866 audited documents in `pf1-core` and `pf1-content`, alongside our existing structured corpus in `dataset/pf1_ir_v1/manifest.json` (v3.4.0, 20,484 records):

| Pack / Domain | Foundry Docs Audited | Current Structured `changes` | Current Prose-Only | Repo IR Corpus Available (`dataset/pf1_ir_v1/`) |
| :--- | ---: | ---: | ---: | :--- |
| `pf1-core/spells` | 3,028 | 0 | 0 (actions only; only 185 buffs) | 3,069 spells (2,905 25-class + 164 Artemis delta; 1,763 prose-verified) |
| `pf1-core/feats` + `pf1-content/pf-feats` | 3,641 | 86 | 3,451 (94.8%) | 2,929 feat DAG nodes + 181 prose-verified + 187 EitR 2021 overrides |
| `pf1-core/class-abilities` + `pf1-content/pf-class-abilities` | 5,440 | 252 | 3,324 (61.1%) | 54 holistic classes, 480 canonical class features, 287 interaction hooks, 40 archetypes |
| `pf1-core/magic-items` + `pf1-content/pf-wondrous` | 3,071 | 186 | 2,686 (87.5%) | 1,131 standalone + 218 dependent + 2,783 Artemis delta items |
| `pf1-core/buffs` + `pf1-content/pf-buffs` | 439 | 273 | 36 (8.2%) | 189 verified buffs + 36 conditions + 10 afflictions |
| Traits / Racial Traits / Bestiary | (in `pf1-content` & `SBL`) | minimal | >95% | 1,987 traits, 1,642 alt racial traits, 80 races, 80 evolutions, 3,658 Bestiary creatures |

### 3.2 Five-Stage Deterministic Compendium Compiler

Instead of hand-authoring 15,000 Foundry JSON files, PF1e-Next ships `tools/compile_pf1_next_packs.py` to mechanically compile `dataset/pf1_ir_v1/` + `pf1-core` YAML + `pf1-content` YAML into validated PF1e-Next Rule Elements:

1. **Stage 1 — Stable UUID Reconciliation:** Matches every IR record (`feat:*`, `spell:*`, `item:*`, `class:*`, `archetype:*`, `trait:*`) to its canonical `pf1-core` or `pf1-content` `_id` and `Compendium.<pkg>.<pack>.Item.<id>` UUID. Emits zero broken links and preserves 100% compatibility with existing world actors.
2. **Stage 2 — Rule-Shape Lowering:**
   - **Existing `changes` & `changeFlags`:** Mechanically transpiles all structured Foundry `changes` into typed `FlatModifier` REs with normalized `bonusType` (upgrading `enh` on `nac` to `naturalArmorEnhancement` where applicable).
   - **IR Bonuses & Predicates:** Compiles structured `bonuses[]`, `conditions[]`, `dr`, `energy_resist`, and `eitr_2021_overrides.json` into predicated `FlatModifier`, `DamageDice`, `ResistanceDR`, and `StatReplacement` REs.
   - **Prerequisite DAG & Archetype Lowering:** Runs the generalized rule-shape parsers from `pf1_sys/z3_legality_prover.py` (class-level `<class> level Nth` + disjunctive `or` + Unchained/Fighter equivalences; `<feature> class feature` with archetype propagation; `Nth-level [arcane|divine|psychic] spells` excluding Alchemist extracts; alignment clauses) to emit machine-readable `system.prerequisites` and `ArchetypeReplace` REs.
   - **Spell-to-Effect Synthesis:** Links every spell with `effect_kind` in `{"buff", "debuff", "condition_aoe", "defense_immunity", "dr_pool", "energy_pool", "polymorph"}` to either a canonical `Compendium.pf1.buffs.*` UUID or an `inlineEffect` inside `SpellEffectLink` (raising spell-effect automation from 6.1% to >75% automatically!).
   - **Inline Enricher Injection:** Rewrites save/damage/condition/template phrases in descriptions into clickable `@Check`, `@Damage`, `@Effect`, `@Template`, and `@Condition` enrichers while leaving prose readable.
3. **Stage 3 — Schema, Formula & UUID Validation Gate:** Validates every emitted document against the TypeScript JSON Schema for all 14 REs, parses every `@formula` against the allowed `rollData` symbol table, and checks that every referenced UUID resolves.
4. **Stage 4 — Z3 & `BonusLedger` Semantic Parity Verification:** Feeds compiled feat prerequisites, archetype swaps, and item/buff modifiers back into `pf1_sys/z3_legality_prover.py` and `BonusLedger` differential checks. Any semantic drift fails the build before packs compile to LevelDB.
5. **Stage 5 — Human Curation Overlay Merge:** Applies curated overrides from `packs/overrides/<pack>/<slug>.override.json` last so Tier B/C hand-tuned templates survive every compiler re-run. Every generated record carries `"original_book_verified": false` unless explicitly certified.

### 3.3 Three-Tier Automation Classification

| Tier | Share of Catalog | Content Covered | Automation Mechanism |
| :--- | :--- | :--- | :--- |
| **Tier A: Auto-Compilable** | **~60–70%** (~10,000–11,500 docs) | Static and conditional typed bonuses (feats, traits, racial traits, wondrous items, buffs); saves, skills, AC, attacks; DR / Energy Resistance / Immunity / Hardness; spell-to-buff/debuff `SpellEffectLink` records; all 2,929 feat prerequisite DAG nodes; archetype feature swaps; 187 EitR 2021 feat rules. | 100% mechanical compilation from `dataset/pf1_ir_v1/` + `pf1-core`/`pf1-content` YAML + Z3 rule-shape parsers. Zero manual per-item scripting. |
| **Tier B: Declarative RE Templates** | **~20–25%** (~3,500–4,000 docs) | ~45 reusable parametric templates covering toggleable combat stances/modes (`Power Attack`, `Deadly Aim`, `Piranha Strike`, `Risky Strike`, `Defensive Stance`, `Fighting Defensively`, `Combat Expertise`, `Rage`/`Bloodrage`, `Smite Evil/Good`, `Inquisitor Bane`/`Judgment`, `Slayer Studied Target`, `Rapid Shot`, `Manyshot`, `TWF`, `Flurry of Blows`, `Spell Combat`, `Cavalier Challenge`), scaling dice pools (`Sneak Attack`, `Alchemist Bombs`, `Channel Energy`, `Kinetic Blast` + burn, `Lay on Hands`), `PolymorphForm` catalog (`Beast Shape`, `Elemental Body`, `Form of the Dragon`, `Wild Shape`), spatial `Aura` library (`Bardic Performance`, `Paladin/Antipaladin Auras`, `Magic Circle`, `Antimagic Field`), and the `MetamagicModifier` suite. | Parameterized JSON template library instantiated by the compiler from IR tables + curated override patches. |
| **Tier C: GM-Assisted & Enricher UX** | **~10–15%** (~1,500–2,200 docs) | Open-ended creative, illusion, shadow, and adjudicative spells (`Silent Image`, `Minor Image`, `Major Image`, `Hallucinatory Terrain`, `Mirage Arcana`, `Programmed Image`, `Shadow Conjuration`, `Shadow Evocation`, `Shades`, `Wish`, `Miracle`, `Contingency`, `Suggestion`, `Geas/Quest`, `Polymorph Any Object`). | Structured GM-assisted canvas markers, interactive chat workflows, and specialized HUD widgets (detailed in Section 3.4). |

### 3.4 Tier-C Creative Spell UX: PF2e-Grade Support for Illusions, Shadow Magic & Adjudicative Spells

Creative spells never need brittle rules-engine hacks to feel magical at the table. PF1e-Next gives Tier-C spells purpose-built interactive tooling:

1. **Token-Placed Figment & Illusion Markers (`Silent Image`, `Major Image`, `Mirage Arcana`):**
   - Casting a figment spell places a lightweight translucent Canvas Marker (`Region` / synthetic Token overlay) storing `casterUuid`, `spellUuid`, `dc`, `subschool: "figment"`, `isFleeting`, and `concentrationActive`.
   - **GM-Only Disbelief Tracker:** Clicking the Figment marker opens a compact GM Popover listing nearby tokens with state chips (`Unseen` -> `Believes` -> `Interacted` -> `Disbelieved`). One click fires `@Check[will;dc=@dc;traits=illusion,disbelief]` for selected tokens. Once a token succeeds, Foundry renders the marker at 30% ghosted opacity *only for that token's owner* while keeping it solid for believers.
   - **Shadow Magic Reality Integration (`Shadow Conjuration` / `Shadow Evocation` / `Shades`):** Links directly to the exact disbelief math from `engine/shadow_magic.py` (20% / 60% / 80% base reality; `+20%` capped at `100%` when `Solid Shadows` `MetamagicModifier` is active). When a target passes its Will disbelief save on the chat card, the damage/effect pipeline automatically multiplies damage/HP by the effective reality fraction and resolves any independent secondary save (e.g., Reflex half).
2. **Swift-Concentration Timer Badge:** Active concentration spells mount a HUD pill on the caster's token and Combat Tracker (`Concentrating: Major Image [Move/Swift — Effortless Trickery]`). On turn start, a one-click `Maintain` button resets the expiry clock; taking damage automatically posts a pre-calculated Concentration `@Check[concentration;dc=10+damage+sl]` card!
3. **`Fleeting Spell` One-Click Dismiss:** When cast with the `Fleeting Spell` `MetamagicModifier` (`dismissAsSwift: true`, 50% duration), a crimson `[Dismiss (Swift)]` button appears directly on both the Figment marker HUD and the caster's active-effects bar, cleanly removing the marker and linked effects in one click.
4. **`Shadow Gambit` Snap Button:** If the caster owns the `Shadow Gambit` feat, every active Figment marker owned by that caster displays a lightning `[Shadow Gambit]` action button. Clicking it prompts energy type (`acid`/`cold`/`electricity`/`fire`), snaps the figment into an instant `1d6 × spellLevel` attack with Will disbelief check, and auto-deletes the expended figment.
5. **`Conceal Spell` Automatic Opposed Prompt:** Toggling the `Conceal Spell` (or `Cunning Caster`) pill on the casting dock automatically rolls the caster's `Bluff` + `Sleight of Hand` checks secretly and posts a GM-only opposed card containing one-click `[Roll Observer Perception / Sense Motive / Spellcraft]` buttons for all enemy tokens with line of sight.
6. **`Contingency` Trigger Watcher:** Casting `Contingency` links a companion spell UUID and stores a plain-text trigger condition as a pinned HUD badge (`Contingency: Dimension Door if grappled`), exposing a one-click `[Fire Contingent Spell]` trigger button that resolves the stored spell immediately without consuming another daily slot.

---

## 4. PF2e-Grade Sheet, Combat & Chat UX Architecture (`ApplicationV2`)

All new UI mounts inside Foundry v14 `ApplicationV2` using modular `PARTS` and fine-grained partial re-rendering (`this.render({ parts: ["strikes", "rollDock"] })`), eliminating full-sheet scroll jumps.

### 4.1 Unified Strikes & Actions Tab (Single Source of Truth)

- **Architecture:** During Stage 4, `StrikeFactory` synthesizes a `StrikeViewModel` for every equipped `WeaponModel`, every innate or `PolymorphForm` natural attack, Unarmed Strike, and standard Combat Maneuvers. Legacy `AttackModel` items remain supported in the same list with an optional one-click `Merge into Inventory Weapon` migrator.
- **Zero-Drift Live State:** Changing a weapon's enhancement bonus, material, broken status, size, grip (`1H`/`2H`/`Off-Hand`/`Thrown`), or loaded ammunition immediately recalculates the strike row—no secondary Attack item can ever fall out of sync.
- **One-Click Iterative Chips & Badges:** Each Strike row displays:
  - Grip selector (`1H` / `2H` / `OH`), Ammo counter pill (with quick-reload), and Proficiency warning icon if non-proficient.
  - **Clickable Iterative Chips:** `[Full Attack]` + individual chips (`[+18]`, `[+13]`, `[+8]`, `[+18 Haste]`, `[+18 Rapid]`) reflecting live Roll Options Dock state. Left-click executes immediately (zero modal!); Shift-click opens the modifier override dialog.
  - **Damage & Property Badges:** `1d8+14 S | 19–20/×2 | +1d6 Fire | Magic, Cold Iron` with clickable `[Damage]` and `[Crit]` buttons and hover tooltip showing full `BonusLedger` source breakdown (including grayed-out shadowed bonuses!).
  - **Quick Maneuvers Bar:** One-click `Trip`, `Disarm`, `Sunder`, `Grapple`, `Bull Rush`, `Overrun`, `Dirty Trick`, `Steal`, `Reposition` (plus `Hamstring` when `EitR 2021` is enabled), automatically substituting Dex-to-CMB for finesse weapons (`EitR`) or Agile Maneuvers.

### 4.2 Persistent Situational Roll Options Dock

- **Placement:** Sticky pill strip pinned above the Combat/Actions tab and mirrored in an optional compact Token Action HUD bar.
- **Data-Driven Rendering:** Automatically renders every active `RollOption` RE with `placement: "combat-dock"`, grouped cleanly into **Stances & Feats** (`Power Attack` / `Risky Strike`, `Deadly Aim`, `Piranha Strike`, `Fighting Defensively` / `Defensive Stance`, `Combat Expertise`, `Rapid Shot`, `Manyshot`, `TWF`), **Class Modes** (`Rage`, `Smite Evil`, `Bane [Dropdown]`, `Studied Target`, `Inspire Courage`, `Haste`), and **Tactical Situation** (`Flanking`, `Charge`, `High Ground`, `Point-Blank <30 ft`, `Cover`, `Concealment 20%/50%`).
- **Live Recalculation:** Clicking a pill flips `actor.flags.pf1.rollOptions[option]`, enforces `mutuallyExclusiveWith` constraints (e.g., `Rage` disables casting controls unless `Moment of Clarity` is active), re-runs Stages 3–4 in `<2 ms`, and updates every visible attack, damage, AC, CMD, and save number on screen instantaneously.

### 4.3 Target-Aware Interactive Chat Pipeline

`ActionMessageModel` adds structured `system.resolution` state so chat cards act as live combat state machines rather than static HTML logs.

```mermaid
sequenceDiagram
  actor Attacker
  participant Pipeline as ActionResolver (Stage 5)
  participant Chat as Interactive Chat Card
  participant Target as Target Actor(s)

  Attacker->>Pipeline: 1-Click Strike / Full Attack / Cast Spell
  alt Weapon / Touch Attack
    Pipeline->>Target: Read AC / Touch / FF / Concealment / Mirror Images
    Pipeline->>Pipeline: Roll Concealment & Mirror Image -> Roll Attack(s) -> Auto-Compare AC
    Pipeline->>Pipeline: If Threat -> Auto-Roll Crit Confirm (with critConfirm REs)
    Pipeline->>Chat: Post Attack Outcome Card (Hit/Crit/Miss/Image Popped + Roll Damage btn)
    Attacker->>Chat: Click [Damage] (or auto-roll if enabled)
    Chat->>Target: Evaluate DR (+1/+3/+4/+5 & materials), ER, Hardness, Precision, Evasion
    Chat->>Target: 1-Click [Apply HP] + 1-Click [Apply Condition / On-Hit Trigger]
  else Spell / AoE Ability
    Pipeline->>Pipeline: Deduct Slot -> Place Template -> Capture Filtered Targets
    Pipeline->>Target: Auto-Roll SR Check per target with SR > 0
    Pipeline->>Chat: Post Spell Card (SR pills + @Check Save btn + GM Batch Save btn)
    Target->>Chat: Roll Saves -> Compute Pass/Fail/Evasion/Disbelief per target
    Chat->>Target: 1-Click [Apply All Damage] + 1-Click [Apply SpellEffectLink Buff/Debuff]
  end
```

**Key UX Safeguards:**
- **GM Information Hiding:** Respects a world privacy setting (`showNpcDcAndAc: "gm-only" | "always"`). In `gm-only` mode, players see clean outcome pills (`Hit`, `Critical Hit!`, `Miss`, `SR Overcome`, `Save Failed`) while the GM sees exact numeric margins (`24 vs AC 22`, `SR 21 vs Roll 23`) and expandable `DR 10/cold iron (bypassed by +3 weapon)` tooltips.
- **Exact PF1e Damage Math on Card:** Every damage chip displays a live per-target breakdown drawer:
  - Physical subtotal minus effective DR (after checking enhancement bypass `+1/+3/+4/+5`, material traits, alignment traits, `and`/`or` logic, and decrementing `Stoneskin` HP pools).
  - Precision subtotal explicitly separated (never multiplied on crit; zeroed if target has precision immunity, fortification pass, or concealment; still subject to DR per PF1e RAW).
  - Energy subtotals per damage type minus Energy Resistance, `Protection from Energy` pools, Immunity (`×0`), or Vulnerability (`×1.5`).
  - Object/Construct Hardness minus true Adamantine bypass (`hardness < 20` ignored; `>= 20` full).
- **Backward-Compatible Enricher Suite:** Adds `@Check[will;dc=19;traits=mind-affecting]`, `@Effect[uuid;duration=1m/cl]`, `@Template[cone;distance=30]`, and upgrades `@Damage` and `@Condition` while keeping all 15 existing `pf1-core` enrichers (`@Apply`, `@Toggle`, `@Save`, `@Ability`, `@Skill`, `@Use`, `@Action`, `@Heal`, `@Browse`, `@Weight`, `@Distance`, `@Draw`, `@Source`) 100% functional.

### 4.4 Guided Character Builder, Archetype Swapper & Live Legality Linter

Rebuilds `LevelUpForm` (`module/applications/level-up.mjs`) into a persistent `ApplicationV2` **Character Workbench** accessible at Level 1 and every level-up:
1. **Archetype Swapper & Conflict Blocker:** Selecting a base class exposes all compatible archetypes. Checking an archetype renders a **Level 1–20 Feature Diff Table** (green = added, amber = altered/delayed, strikethrough = replaced). Any overlapping replacement/alteration (`A_ARCH_01`–`A_ARCH_03`) highlights the colliding feature in red and blocks applying the illegal stack.
2. **Prerequisite-Aware Feat & Talent Browser:** Evaluates compiled `feats_dag.jsonl` (2,929 nodes) + `eitr_2021_overrides.json` against the actor's live Stage 1–3 state, tagging every feat with `Qualified`, `Missing Prerequisite` (exact reason: e.g., `Requires Fighter level 8`, `Requires Wild Shape — delayed to L6 by Cave Druid`, `Requires BAB +6`), or `EitR Consolidated`.
3. **Live Non-Blocking Legality & Optimization Linter:** A collapsible shield badge on the actor sheet header surfaces real-time diagnostics without locking down homebrew tables:
   - **Shadowed Bonuses:** Directly surfaces `BonusLedger.diagnostics.shadowed` (e.g., `Barkskin (+3 natural armor enhancement) shadows Amulet of Natural Armor (+2)`).
   - **FAQ & Stacking Violations:** Alerts on illegal double-ability-mod claims (`Trap_118`), same-source stacks (`Trap_135`), or `AMBIGUOUS_GM_RULING` ties in `RuleOverrideEngine`.
   - **Broken Prerequisites & Preconditions:** Flags feats temporarily disabled by ability drain or unequipped stat items, illegal alignment shifts, arcane spell failure %, encumbrance penalties, and weapon-precondition mismatches (e.g., Parry unavailable with Longbow equipped).
4. **One-Toggle `Elephant in the Room 2021` World Setting:** Switching `game.settings.get("pf1", "rulesetVariant")` to `"eitr_2021"` globally flips predicate `self:ruleset:eitr-2021`, unlocking universal `Risky Strike` and `Defensive Stance` at BAB +1, `Hamstring`, finesse Dex-to-CMB, Dodge absorbing Mobility (`+5` vs movement AoOs), `ChoiceSet` upgrades to Fighter Weapon Groups across all 13 EitR weapon-group feats, and EitR feat-DAG replacements.

### 4.5 GM Combat Cockpit

1. **Compact PF2e-Style NPC Sheet (`NPCCompactSheetPF`):** Registered as an optional default NPC sheet on `Actor` (`type: "npc"`). Displays a single-screen scannable statblock: sticky defense bar (`HP / AC / Touch / FF / CMD / Fort / Ref / Will / DR / ER / SR / Immunities`), clickable Melee & Ranged Strikes with full-attack chips, clickable Spells & SLAs with remaining uses, Universal Monster Rules with hover descriptions, and active Conditions/Auras.
2. **Party Overview HUD (`PartyMonitorApp`):** Dockable GM window displaying all player actors' HP, AC/Touch/FF, Saves, Perception/Sense Motive/Knowledge modifiers (with one-click **Secret Group Roll** buttons), active buffs/conditions, vision radii, and daily resource pools.
3. **Automatic Round / Minute / Hour Buff Clock Manager (`BuffClockManager`):** Hooks Foundry v14 `CombatPF` turn advancement (`6 s/round`) and World Time jumps (`+1 min`, `+10 min`, `+1 hour`, `Rest 8h`). Automatically decrements round/minute/hour durations, ticks `Bleed`/`Fast Healing`/`Regeneration`/`Poison` on turn start, prompts concentration maintenance, auto-disables expired buffs, and posts a concise expiry summary in chat.
4. **Canvas Tactical Overlays (`module/ux-next/canvas/`):** Toggleable client/GM overlays rendered on Foundry's PIXI canvas:
   - **Auto-Flanking Geometry:** Traces center-to-center / opposite-border lines across enemy footprints between allied threatening tokens and auto-injects `attack:flanking` in Stage 5!
   - **Cover & Soft Cover Raycaster:** Runs PF1e CRB p. 195 corner-to-corner grid-line intersection checks against walls and intervening tokens to display `+4 Cover` / `+2 Soft Cover` badges.
   - **Reach & Dead-Zone Rings:** Draws exact melee reach rings (5 ft, 10 ft reach weapon with 5 ft inner dead-zone donut, Large/Huge footprints) on hover.
   - **Spatial Aura Rings:** Renders `Aura` Rule Element emanations and automatically applies/removes aura effects as tokens enter or leave radius.

---

## 5. Testing, Migration & Quality Engineering Strategy

Stock `pf1-core` v11.11 relies solely on 25 in-Foundry Quench test files (`module/test/unit-tests.mjs`), requiring a live Foundry instance to run any assertion. PF1e-Next introduces a **3-tier automated verification pyramid** backed by our repository's formal Z3/Lean oracle to prevent regressions across 15,000+ rules.

### 5.1 Three-Tier Test Pyramid

1. **Tier 1 — Pure TypeScript Headless Engine Suite (Vitest, <3 s on every PR):**
   - Tests `module/engine/` (`BonusLedger`, `PredicateEvaluator`, `RuleOverrideEngine`, `ResistanceDRResolver`, `PolymorphEngine`, `MetamagicResolver`, `PrerequisiteDAG`, `ShadowDisbeliefResolver`) with zero Foundry runtime dependencies.
   - **Formal Z3 / Lean 4 Golden Differential Oracle:** A build script exports `tests/golden/pf1e_oracle_vectors.json` directly from:
     - All **135/135 trap cases** and **20/20 legal build cases** in `pf1_sys/z3_legality_prover.py` (including `Trap_118` double Cha AC, `Trap_119` all-saves vs Fort, `Trap_120` DR non-stacking, `Trap_130` stat replacement + Dex, `Trap_135` same-source Ioun Stone).
     - All **14/14 EitR 2021** verification cases.
     - Witness test cases extracted from all **191 Lean 4 theorems** (`BonusAlgebra.lean`, `RuleOverride.lean`, `CombatRules.lean`, `ElephantInTheRoom.lean`).
     - Analytical & Monte Carlo fixtures from `engine/shadow_magic.py`.
   - Vitest asserts **100% bit-for-bit parity** between the TypeScript engine and the Python/Z3/Lean oracle on every commit.
   - **Property-Based Fuzzing (`fast-check`):** Proves permutation invariance of `BonusLedger` (any shuffle of 50 random modifiers yields identical totals), monotonicity of DR enhancement penetration (`+5 >= +4 >= +3 >= +1`), and idempotence of `RuleOverrideEngine`.

2. **Tier 2 — Headless Mocked-Foundry Pipeline Integration Tests (Vitest + Minimal Document Shim, <15 s):**
   - Runs full 5-stage `ActorPreparationPipeline` over fixture actors (Level 1–20 martial, full caster, polymorphed Wild Shape Cave Druid, Scaled Fist/Oracle multiclass, EitR Fighter, legacy unmigrated actor).
   - Verifies `LegacyChangeAdapter` equivalence, `ArchetypeReplace` feature swaps & overlap errors, `PolymorphForm` gear melding & `Wild` armor handling, `Aura` enter/exit symmetry, and `prepareDerivedData` performance budget (**<5 ms** for a fully buffed Level 15 character with 120 items and 40 active buffs).

3. **Tier 3 — Live Foundry v14 Quench & Playwright E2E Suite (Nightly & Release CI):**
   - Retains and runs all 25 existing `pf1-core` Quench test suites (`actor-basics`, `actor-attacks`, `attack-iteratives`, `action-use`, `spell-slots`, `migration`, `material`, `wound-thresholds`) to guarantee zero regressions against upstream `pf1-core`.
   - Adds headless Playwright browser E2E scenarios inside a containerized Foundry v14 instance: Unified Strike 1-click full attack, Situational Dock live stat updates, Target-Aware Attack/Crit/Mirror Image/DR resolution, AoE Spell Template + SR + Evasion batch save, Figment Disbelief Tracker, and Character Builder Archetype Swapper.

### 5.2 Compendium Compiler & Migration Quality Gates

- **CI Pack Gate:** Every compiler run validates 100% JSON Schema conformance across all 14 REs, zero dangling `Compendium.*` UUIDs, zero unknown `@rollData` paths, zero Z3 prerequisite regressions, and asserts Tier A+B automation coverage never regresses below phase baselines.
- **Reversible World Migration Gate:** Before modifying any world document, the migration tool snapshots serialized JSON into `flags.pf1.legacyBackup` (and prompts a Foundry world backup), executes a dry-run diff table comparing legacy vs. PF1e-Next derived totals (`HP`, `AC`, `Touch`, `FF`, `BAB`, `Fort`, `Ref`, `Will`, `Init`, `CMD`, top skills), and flags any deliberate RAW-bugfix delta clearly so GMs approve every change explicitly.

---

## 6. Phased Implementation Roadmap Summary

Full machine-readable milestone definitions, deliverables, risks, dependencies, and exit criteria live in [`out/foundry_pf1_audit/pf1e_next_roadmap.json`](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/out/foundry_pf1_audit/pf1e_next_roadmap.json).

| Phase | Timeline (Est.) | Focus | Highest-ROI Wins Delivered | Primary Exit Gate |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 0: Fork Foundation & Rule Element Core** | Weeks 1–6 (6 person-weeks) | Clean `pf1-core` v11.11 fork (`id: "pf1"`), TypeScript/Vitest CI, pure-TS `BonusLedger` + Predicate DSL + `RuleOverrideEngine`, 14 RE schemas, 5-stage DAG pipeline, `LegacyChangeAdapter`. | Eliminates circular dependency bugs, delivers >=5x faster actor prep, enforces 100% RAW stacking/FAQ math with zero world breakage. | 25/25 legacy Quench suites pass; 100% Z3/Lean golden vector parity (135 traps, 20 legal, 14 EitR); `<5 ms` Level-15 actor prep. |
| **Phase 1: Zero-Friction Combat & Target-Aware Chat** | Weeks 7–14 (8 person-weeks) | Unified Strikes Tab (merging Weapon + Attack), Persistent Situational Roll Options Dock, Target-Aware Attack/Crit/Mirror Image/DR/ER/Hardness Chat Pipeline, AoE Spell -> SR -> Save -> Apply flow, `@Check`/`@Effect`/`@Template` enrichers. | **#1 player-facing win:** Cuts full-attack resolution from 6+ clicks & manual DR math to 2 clicks (`<4 s`) with live sheet stat preview. | Playwright + Quench E2E green across melee full attack, Manyshot/Rapid Shot, crit confirm, Mirror Image, Stoneskin DR, Fireball+SR+Evasion. |
| **Phase 2: Automated Compendium Compiler, Polymorph/Auras & Creative Spells** | Weeks 15–22 (8 person-weeks) | `tools/compile_pf1_next_packs.py` lowering `dataset/pf1_ir_v1/` (20,484 records), Tier A auto-compiled packs + 45 Tier B templates, `PolymorphForm` gear-melding engine, spatial `Aura` engine, Tier C Figment/Shadow/Conceal Spell UX, `EitR 2021` toggle. | **#1 content automation leap:** Spell-to-effect coverage jumps from 6.1% to >=75%; feats/wondrous items jump from <5% to >=70%; Polymorph & Illusions work out of the box. | Zero schema/UUID/formula compiler errors; >=75% spell-effect & >=70% feat/item automation; 14/14 EitR checks green; Shadow Magic parity tests pass. |
| **Phase 3: Guided Builder, Archetype Swapper, Legality Linter & GM Cockpit** | Weeks 23–30 (8 person-weeks) | `ApplicationV2` Character Builder with `ArchetypeReplace` feature-diff swapper + overlap blocker, 2,929-feat Prerequisite DAG browser, live Legality & Shadowed-Bonus Linter, 1-screen `NPCCompactSheetPF`, `PartyMonitorApp`, `BuffClockManager`, Canvas Flanking/Cover/Reach overlays, Migration Wizard. | **#1 GM & character-creation win:** Build a legal Level-10 archetyped PC in <5 minutes; run 6-monster encounters from compact NPC sheets with automated buff expiry and flanking/cover geometry. | Beta release candidate (`pf1` `12.0.0-next`); zero P0/P1 regressions across all 3 test tiers; dry-run world migration validated on 5+ real campaign worlds. |
