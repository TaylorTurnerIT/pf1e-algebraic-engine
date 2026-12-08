# FoundryVTT Pathfinder 1e Rules Engine and Automation Audit

- **Target:** `data/pf1_repos/pf1-core` (`pf1` v11.11, commit `de546416ccef8b91978051f648c7de336276af49`)
- **Audit Scope:** Modifier and stacking engine, combat action and damage pipeline, conditions/buffs/time runtime, canvas and tactical automation, character legality and polymorph rules
- **Findings:** 42 total (`12 CRITICAL`, `15 HIGH`, `11 MEDIUM`, `4 LOW`)
- **Machine-Readable Catalog:** [rules_engine_audit.json](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/out/foundry_pf1_audit/rules_engine_audit.json)
- **Provenance:** `original_book_verified: false` (all RAW comparisons rely on system source code and PRD/SRD rule knowledge, not direct page verification against physical Paizo printings)

---

## Executive Verdict

FoundryVTT PF1e v11.11 is a modernized character-sheet calculator with UI dialog helpers, not a closed-loop rules engine. Recent refactors moved actors and items onto Foundry DataModels under `module/models/`, added custom detection modes, and built an `ApplyDamage` dialog with material-penetration tables. However, the core rules runtime still relies on imperative in-place mutations, three diverging stacking implementations, display-only `ContextNote` text strings, and arbitrary unsandboxed JavaScript `ScriptCall` macros.

Five structural flaws separate FoundryVTT PF1e from FoundryVTT PF2e:

1. **Broken Stacking Algebra and Ordering:** `Change#applyChange()` mutates actor fields in place during a static sort loop (`apply-changes.mjs`). Typed penalties are order-dependent, same-source and double-ability-mod bonuses stack infinitely, `reach` changes are wiped out in `_preparePostChanges()`, and AC penalties never reach CMD because `getTargets()` runs before `evaluate()`.
2. **UI-Coupled Open-Loop Combat:** Attack rolls never compare against target AC, Touch AC, Flat-Footed AC, or CMD. All DR, ER, Immunity, Vulnerability, and Hardness logic lives inside the `ApplyDamage` UI dialog (`apply-damage.mjs`) instead of `ActorPF#applyDamage()`, and Vulnerability (+50% energy damage) is silently dropped before HP updates.
3. **No Declarative Predicate or Rule Element Engine:** Conditional bonuses collapse into plain HTML `ContextNote` entries (`context-note.mjs`) or unsandboxed `ScriptCall` macros (`script-call.mjs`). PF2e solves this cleanly with JSON Rule Elements, `RollOption` flags, and boolean `Predicate` expressions.
4. **Incomplete Conditions and Fragile Time Expiration:** Of 34 non-movement conditions in `conditions.mjs`, 9 are pure cosmetic icons, 25 are partial or buggy, and 0 are fully RAW-complete. Buff expiration runs only on the currently viewed scene, defaults to the target's `turnEnd` instead of the caster's turn, and has no Concentration duration.
5. **Zero Legality or Polymorph Enforcement:** Feat prerequisites, class alignment gates, archetypes, magic-item body slots, WBL, spell ability minimums, and polymorph gear-melding have no runtime enforcement.

---

## 1. Modifier and Stacking Engine

### 1.1 Non-Commutative Stacking and Three Conflicting Resolvers (`RE-003`, `RE-004`, `RE-025`, `RE-039`)

`pf1.config.bonusTypes` ([config.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/config.mjs#L1651-L1679)) defines 20 bonus types and omits a distinct `penalty` type. For any non-stacking type, `Change#applyChange()` ([change.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/change.mjs#L537-L550)) runs:

```js
const diff = current.value === null ? value : Math.max(0, value - (current.value ?? 0));
...
current.value = Math.max(current.value ?? 0, value);
```

This formula breaks PF1e RAW (CRB p. 208) in three ways:

- **Order-dependent typed penalties:** If `+2 morale` applies before `-2 morale`, `diff` is `0` and the `-2` penalty vanishes. If `-2 morale` applies first, `-2` applies, `current.value` clamps to `0`, and `+2 morale` also applies (net `0`).
- **Dropped second penalties:** Two penalties of a non-stacking type (for example `-2 size` and `-1 size`) clamp `current.value` to `0` after the first entry and drop the second entry completely.
- **Zero same-source or double-ability deduplication:** `stackingBonusTypes` (`untyped`, `untypedPerm`, `dodge`, `racial`, `circumstance`) adds every entry unconditionally ([change.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/change.mjs#L519-L536)). Duplicate spell buffs and illegal double-ability-modifier combos (Paizo June 2013 FAQ) stack without limit.
- **Multiple-armor AC exploit (`RE-025`):** `BaseCharacterModel#_prepareChanges()` ([base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L2057-L2106)) emits separate `base` and `enh` changes on `aac` and `sac`. Wearing Full Plate (`+9 base, +0 enh`) plus `+5 Padded Armor` (`+1 base, +5 enh`) grants `+14` Armor AC (`max(9,1) + max(0,5)`).
- **Three diverging implementations (`RE-039`):** `Change#applyChange()`, `getHighestChanges()` ([apply-changes.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/utils/apply-changes.mjs#L276-L299)), and `ActorPF#getSourceDetails()` ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L789-L954)) each re-implement stacking differently. Tooltips can disagree with applied stats.

**PF2e contrast:** PF2e resolves all modifiers inside a single commutative `StatisticModifier` class that tracks bonuses (`> 0`) and penalties (`< 0`) separately per typed bucket with slug provenance. UI breakdowns read the exact `enabled`/`ignored` flags from that single pass.

### 1.2 Pipeline Ordering, Clobbered Data, and Hardcoded Bugs (`RE-005`, `RE-006`, `RE-013`–`RE-016`, `RE-027`, `RE-028`)

`applyChanges()` ([apply-changes.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/utils/apply-changes.mjs#L54-L120)) lacks a dependency graph. It sorts by user `priority` first (explicitly noted at lines `65-67` as hijacking target order), then hardcoded `buffTargets.sort` numbers, and executes `continuousChanges` plus a full `actor._refreshDerivedData()` (which recomputes abilities, encumbrance, and all equipped items) after every single change. This fragile ordering causes multiple verified bugs:

- **Reach changes wiped out (`RE-005`):** `applyChanges()` adds `reach` bonuses to `system.traits.reach.total` ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L1341)). Immediately afterward, `_preparePostChanges()` calls `_prepareNaturalReach()` ([base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L2422)), which overwrites `reach.total = { ...reach.base }` ([base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L1269)). *Long Arm*, *Lunge*, and *Fluid Form* buffs are erased.
- **AC penalties never reach CMD (`RE-006`):** `apply-changes.mjs:106` calls `change.getTargets(actor)` *before* `change.evaluate(rollData)` runs at `change.mjs:482`. At line 106, `change.value` is still `0`, so `if (value < 0)` at [base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L3757) evaluates `false` and omits `cmd.total` and `cmd.flatFootedTotal`.
- **Reflex save copy-paste bug (`RE-014`):** [base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L1990-L1991) defines `refAbl` but checks `if (abl)` (the Initiative ability from line `1944`).
- **`loseDexToAC` misses CMD (`RE-015`):** [base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L2461-L2484) clamps Dex on AC and Touch AC, but adds unclamped `cmdDexAblMod` to `cmd.total`. `change.mjs:517` only strips Dodge bonuses from `acBuffTargets` (which excludes `"cmd"` in `config.mjs:3415`).
- **Stat replacement and post-change hardcoding (`RE-013`):** Items cannot declaratively change `ac.normal.ability`, `init.ability`, or `ref.ability` (needed for *Fencing Grace*, *Noble Scion*, *Sidestep Secret*). Manually replacing AC ability with Charisma unconditionally clamps it to armor `maxDex` ([base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L2467)), breaking *Nature's Whispers*.
- **Silent error suppression (`RE-027`):** `Change#evaluate()` ([change.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/change.mjs#L413)) passes `{ suppressError: parent && !parent.isOwner }`, where `parent` is undeclared and resolves to `window.parent`, suppressing formula errors for owners.
- **Live actor mutation during rolls (`RE-016`):** `Action#rollAttack()` ([action.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/action.mjs#L1910)) and `Action#rollDamage()` ([action.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/action.mjs#L2094)) call `c.applyChange(this.actor)`, mutating `actor.changeOverrides` mid-roll.
- **Dead Wound Threshold change (`RE-028`):** [base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L2148-L2157) emits a `MetaChange` for `-@attributes.woundThresholds.penalty` that always evaluates `-0` because `updateWoundThreshold()` runs later at line `2449`.

### 1.3 `ContextNote` and `ScriptCall` vs. PF2e Rule Elements (`RE-009`)

- **`ContextNote`** ([context-note.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/context-note.mjs#L11-L17)) holds only `text` (HTML) and `target` (string). It performs zero math and provides no predicate matching.
- **`Conditional`** ([conditional.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/conditional.mjs#L29-L38)) provides manual checkboxes scoped to a single Action, not actor-wide rules, and mis-targets attacks when extra attacks shift indices (`RE-030`, [action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L1224-L1228)).
- **`ScriptCall`** ([script-call.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/script-call.mjs#L110-L121), [script-call.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/script-call.mjs#L225-L240)) wraps raw strings in `new Macro({ type: "script", command: this.value })` and executes arbitrary unsandboxed JavaScript against live `actor`, `item`, `token`, and `shared` objects. This breaks security boundaries, schema migrations, static introspection, and declarative composability.

**PF2e contrast:** PF2e replaces both patterns with declarative JSON Rule Elements (`FlatModifier`, `DamageDice`, `RollOption`, `GrantItem`, `AdjustDegreeOfSuccess`, `Aura`) gated by boolean `Predicate` arrays over actor/target traits and roll options.

---

## 2. Combat Action, Targeting, and Damage Resolution

### 2.1 End-to-End Action Pipeline Trace (`RE-007`, `RE-017`, `RE-018`)

Tracing an attack or spell from click to chat card (`ActionUse#process()`, [action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L2518-L2724)):

1. `checkRequirements()` ([action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L331-L379)) verifies ownership, item quantity, self-charges, and `spell.preparation.max > 0`. It never checks incapacitating conditions, minimum casting ability score, or costly components.
2. `prepareRange()` ([action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L408-L448)) computes 2D minimum distance to disable Point-Blank Shot past 30 ft and pre-fill range increment count.
3. `promptUse()` opens `ActionDialog`, where Flanking, Charge, High Ground, and Power Attack are toggled manually.
4. `getTargets()` ([action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L2389-L2411)) collects template or user targets.
5. `generateChatAttacks()` ([action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L1133-L1162)) -> `ChatAttack#addAttack()` ([chat-attack.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/chat-attack.mjs#L183-L277)) rolls `1d20` and unconditionally rolls crit confirmation on any natural threat, plus normal and critical damage on every attack—even on natural 1s.
6. `getMessageData()` ([action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L2009-L2045)) rolls `1d100` for Arcane Spell Failure *after* damage is already rolled (never aborting on failure and displaying `actor.system.asf.base` instead of `profile.asf.total`), and renders target portraits with static AC/CMD values ([attack-roll-targets.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/chat/parts/attack-roll-targets.hbs#L1-L58)).

**What is missing or broken in this pipeline:**

- **Zero Hit/Miss or Crit Evaluation (`RE-007`):** No comparison against target AC, Touch AC, Flat-Footed AC, or CMD; no crit immunity or Fortification (`25%`/`50%`/`75%`) checks.
- **Broken Concentration and SR (`RE-017`):** [concentration.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/registry/actions/concentration.mjs#L46-L58) sets injury Concentration DC to `15 + @sl + @damage` (off by `+5` from CRB p. 206's `10 + damage + SL`), leaves `grappled`, `motion`, `weather`, and `spell` as empty `{}` stubs, and `Actions.onRollConcentration()` ([chat-actions.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/chat-actions.mjs#L285-L298)) hardcodes `action: "defensive"`. `onRollCasterLevel()` (`307-315`) never compares against target SR.
- **Enricher Loop Bugs (`RE-018`):** PF1e v11.11 adds `@Save`, `@Damage`, `@Heal`, `@Condition`, and `@Apply` enrichers ([text-enrichers.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/text-enrichers.mjs#L879-L1039)), but `onApply()` has `return Promise.all(promises);` *inside* the `for (const actor of actors)` loop (`line 1037`), applying multi-target buffs only to the first actor. `onCondition()` (`928-935`) drops duration rolls when `vars=target`. Chat cards have no structured save-outcome coupling to half/zero damage or automatic condition application.

### 2.2 Damage Application, DR, ER, Vulnerability, Hardness, and Missing Defenses (`RE-001`, `RE-002`, `RE-008`, `RE-010`, `RE-019`)

PF1e v11.11 implements an interactive `ApplyDamage` dialog ([apply-damage.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/apply-damage.mjs#L1-L1289)) that supports enhancement-based DR material penetration (`+1` magic, `+3` cold iron/silver, `+4` adamantine, `+5` alignment in [config.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/config.mjs#L1074-L1079)), basic DR, ER, DI, DV, and adamantine hardness bypass (`<= 20`). However, source inspection exposes six severe defects:

1. **Vulnerability +50% damage is silently discarded on Apply (`RE-001`):** `_refreshTarget()` (`apply-damage.mjs:1101-1102`) computes `+50%` amplification (and never resets `target.amplification.total = 0`, inflating on every form change), showing amplified damage in the dialog. `_onApply()` (`1194-1215`) then sends raw un-amplified `value` to `ActorPF#applyDamage()` ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L1895-L1920)), which computes `Math.floor(value * ratio) - reduction` and ignores `options.instances`.
2. **UI-Coupled Defense Bypass (`RE-002`):** Shift-clicking damage or enabling `skipApplyDamageDialogs` ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L2083-L2091)) calls `ActorPF#applyDamage()` directly, skipping every DR, ER, DI, DV, and Hardness rule.
3. **DR `AND` vs. `OR` Broken + Two Dead-Code Bypass Bugs (`RE-008`):** `resistance-fields.mjs:30-33` lacks an `and`/`or` operator, and `apply-damage.mjs:836` hardcodes `.some()` (`OR`), so a non-magical silver dagger bypasses `DR 15/good and silver`. Line `510` checks `r.types.some((t) => t.id === "magic")` on strings (`t.id` is `undefined`), breaking monster natural-attack DR/magic bypass. Line `525` looks up `action?.normalMaterial` instead of `addonId`, dropping addon materials (such as weapon blanches).
4. **Hardness and Manual Reduction Skip Untyped Damage (`RE-019`):** Lines `1129` and `1147` execute `if (instance.isUntyped) continue;`, causing untyped damage (including the dialog's default `bonus` field) to ignore both Hardness and manual GM reduction. Hardness also fails to halve energy/ranged damage against objects (CRB p. 173). Line `671` compares a `Trait` object to string `"dv"`, making the energy-only vulnerability filter dead code.
5. **Missing Defensive Systems (`RE-010`):** Zero automation for **Incorporeal** 50% halving or nonmagical immunity, **Evasion / Improved Evasion / Stalwart / Mettle**, **Concealment** (`20%`/`50%`), or **Mirror Image**. Precision immunity (`damage-types.mjs:190-194`) is manual-only and wipes an entire mixed damage instance if not split into separate damage parts.

**PF2e contrast:** PF2e executes IWR inside `ActorPF2e#applyDamage()` per typed damage term, models `AdjustDegreeOfSuccess` for Evasion/Juggernaut/Resolve, rolls Concealed/Hidden/Fortification flat checks natively, and handles Incorporeal exceptions cleanly.

---

## 3. Conditions, Buffs, Time, and Active Effects

### 3.1 Condition Registry Audit (`RE-012`)

Inspection of all 39 entries in [conditions.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/registry/conditions.mjs#L156-L878) (34 conditions + 5 movement statuses) shows **0 fully RAW-modeled conditions**, **25 partial/buggy numeric conditions**, and **9 pure cosmetic icons**:

| Classification | Count | Conditions and Key Defects |
| --- | --- | --- |
| **Pure Cosmetic (0 mechanics)** | 9 | `bleed`, `burning`, `confused`, `dazed`, `dead`, `disabled` (staggered status only), `invisible` (0 stealth, 0 +2 atk, 0 flat-footed, 0 concealment), `nauseated`, `staggered` |
| **Partial with Active Bugs** | 9 | `pinned` (`611-618` sets `dexMod = min(0, dex.mod)` globally, destroying Reflex saves and Escape Artist); `sleep` (`732` typo `["sleeping, asleep"]`); `sickened` (`704` omits `ndamage`); `blind`, `cowering`, `squeezing`, `stunned` (AC penalties miss CMD via `RE-006`); `flatFooted`, `helpless` (`loseDexToAC` misses CMD via `RE-015`) |
| **Partial Numeric (Missing Core RAW)** | 16 | `blind` (no -4 Str/Dex skills, 50% miss, half speed); `deaf` (no 20% verbal spell failure); `dazzled` (Perception text-only); `entangled` & `exhausted` (no half speed/run block); `fatigued` (no run block/escalation); `shaken`/`frightened`/`panicked` (identical `-2` stats, no fear escalation); `grappled` (no 0 speed, no AoO/2H/concentration blocks); `prone` (no -4 melee AC / +4 ranged AC); `incorporeal` (no 50% damage halving or Str `null`); `dying`, `paralyzed`, `petrified`, `stable`, `unconscious` |
| **Absent from Registry** | 2 | `fascinated` (completely absent); `energyDrain` (numeric actor field only, not a condition) |

### 3.2 Buff Duration, Combat Expiration, and Exploration Time (`RE-020`, `RE-033`, `RE-041`)

- **Scene-local expiration (`RE-020`):** [ae-expiration.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/time/ae-expiration.mjs#L20-L37) iterates only `canvas.tokens.placeables` on the currently viewed scene and skips tokens in combat (`line 28`). Advancing world time by 10 minutes or 1 hour fails to expire buffs on actors on other scenes, mounts, or unplaced sheets.
- **Wrong default expiry and broken initiative tracking (`RE-020`):** `BuffModel` defaults `duration.end` to `"turnEnd"` ([buff-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/buff-model.mjs#L227)) instead of caster's turn. `"initiative"` mode ([active-effect.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/active-effect.mjs#L77-L82), [combat.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/combat.mjs#L377-L390)) stores only a bare numeric `initiative` without caster Combatant ID (breaking on initiative ties, Delay, and Ready) and runs *after* `_processTurnStart` (`combat.mjs:198-200`).
- **No Concentration duration or non-buff AE expiry (`RE-020`):** `BuffModel#getDuration()` ([buff-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/buff-model.mjs#L304-L333)) supports only `turn`, `combat`, `round`, `minute`, and `hour`. `ActorPF#expireActiveEffects()` ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L1079-L1083)) never expires non-buff item Active Effects.
- **No native Exploration Clock (`RE-033`):** [calendar.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/time/calendar.mjs#L1-L179) registers the Golarion calendar but provides no GM time-advance widget or exploration mode tracker.
- **Schema typos (`RE-041`):** `buff-model.mjs:70` writes stripped `duration.start`, and line `237` matches `case "temporary":` instead of `"temp"`.

**PF2e contrast:** PF2e tracks full Condition items with numeric badges, persistent damage ticks, caster-origin expiry, sustain reminders, and a built-in World Clock + `EffectTracker` that expires effects across all world actors.

---

## 4. Canvas, Spatial, and Tactical Automation

### 4.1 Vision and Senses (`RE-023`)

PF1e v11.11 implements custom Foundry detection modes (`seeInvisibility`, `blindSense`, `blindSight`, `lifesense`, `feelTremor`, `thoughtsense`) in [detection-modes.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/canvas/detection-modes.mjs#L1-L273) and Low-Light Vision radius scaling in [low-light-vision.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/canvas/low-light-vision.mjs#L50-L119). Key gaps remain:

- **Unimplemented senses:** `TokenDocumentPF#_syncSenses()` ([token.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/token.mjs#L157-L251)) completely ignores `senses.sid` (`seeInDarkness`) and `senses.sc` (`scent`).
- **Blindsight / Blindness bugs:** Lines `185-194` assign `visionMode = "darkvision"` for Blindsight, and `_syncSenses()` never disables basic sight or `lightPerception` when the token has the `blind` condition.
- **LLV bleed:** `LLVMixin` mutates scene light radii globally on the client and uses `Math.max` when `lowLightVisionMode` is off (`low-light-vision.mjs:107-112`), bleeding Elf LLV onto Human tokens.
- **Movement typos (`RE-023`, `RE-034`):** `token.mjs:323` checks `movement.pending?.waypoins?.length` (typo), `token.mjs:353` checks `"sleeping"` instead of `"sleep"` and omits `grappled`/`pinned`, and `_inferMovementAction()` (`381-394`) picks Swim speed on dry land.

### 4.2 Templates, 3D Elevation, Reach, Flanking, Cover, and Auras (`RE-021`, `RE-022`, `RE-042`)

- **No 3D elevation or wall occlusion (`RE-021`):** `MeasuredTemplatePF#getTokensWithin()` ([measure.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/canvas/measure.mjs#L233-L346)) and `RegionDocumentPF#getTokensWithin()` ([region.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/region.mjs#L8-L31)) test purely 2D centers/squares without wall Line-of-Effect checks or token elevation checks. Ground-level bursts hit flying tokens 500 ft overhead and targets behind solid walls.
- **Attack Reach (`RE-021`, `RE-005`):** [attack-reach.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/canvas/attack-reach.mjs#L544-L565) ignores walls and elevation, notes a diagonal bug (`line 563`), and reads `traits.reach.total` after `_prepareNaturalReach()` erased all reach buffs.
- **Zero Flanking, Cover, or Spatial Auras (`RE-022`):** Flanking is a manual checkbox ([action-dialog.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/action-dialog.mjs#L427)). Cover, Soft Cover, and Firing into Melee have zero code. `traits.aura` is plain display text with zero canvas aura propagation.

**PF2e contrast:** PF2e ships wall-occluded templates, automated token Flanking detection, and declarative spatial `Aura` Rule Elements.

---

## 5. Character Legality, Prerequisites, WBL, Encumbrance, and Polymorph

| Rule Area | PF1e v11.11 Implementation Status | Source Evidence and Key Defect |
| --- | --- | --- |
| **Feat Prerequisites** | Not implemented | `FeatModel` ([feat-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/feat-model.mjs#L29-L59)) has no `prerequisites` field (`RE-011`). |
| **Class / Alignment / Archetypes** | Display-only / Missing | `ClassModel.alignment` ([class-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/class-model.mjs#L90)) is unparsed text; no archetype item type or feature-replacement engine exists (`RE-011`). |
| **Magic Item Body Slots** | Display-only + Bug | `EquipmentModel.slot` ([equipment-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/equipment-model.mjs#L34)) enforces zero slot caps (unlimited rings/cloaks/armors); line `233` checks `this.subtype` (typo for `subType`); multi-armor stacks `base + enh` (`RE-011`, `RE-025`). |
| **Skill Ranks & Int Headband** | Sheet warning only + RAW Bug | [base-character-sheet.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/actor/abstract/base-character-sheet.mjs#L856) uses `abilities.int.mod` (including *Fox's Cunning* and Headband enhancement bonuses) instead of permanent Int (`RE-024`). |
| **Spellcasting Legality** | Sheet warning only | `_getIssues()` ([spellcasting-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/spellcasting-model.mjs#L1011-L1072)) warns on `10 + SL` ability minimum, but `ActionUse#checkRequirements()` never blocks casting (`RE-026`). |
| **Armor Proficiency, ACP, ASF** | Partially implemented + Bugs | Non-proficient ACP applies to attacks/init ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L3317-L3320)), and ASF rolls `1d100`. Broken armor ACP ignores `_acp.skill` and doubles post-Armor-Training ACP (`RE-029`), and failed ASF never aborts spells (`RE-017`). |
| **Encumbrance & WBL** | Encumbrance partial; WBL missing | Light/Medium/Heavy ACP, maxDex, and speed reduction work ([base-character-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/actor/abstract/base-character-model.mjs#L1541-L1629)), but reduce all movement modes uniformly and omit heavy-load x3 run limits (`RE-034`, `RE-036`). WBL only rolls Level 1 starting gold (`class-model.mjs:89`). |
| **Polymorph / Melded Gear** | Not implemented | `polymorph` is only a spell subschool label ([config.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/config.mjs#L2740)); zero gear-melding or armor/weapon suppression (`RE-011`). |

---

## Summary Comparison: FoundryVTT PF1e vs. PF2e

| Subsystem | FoundryVTT PF1e (v11.11) | FoundryVTT PF2e |
| --- | --- | --- |
| **Stacking Engine** | In-place mutation, 3 diverging resolvers, order-dependent typed penalties, no same-source / double-ability check | Single commutative `StatisticModifier`, separate bonus/penalty buckets, slug provenance |
| **Derived Data Pipeline** | Static sort numbers, quadratic `_refreshDerivedData()`, post-change clobbering (`reach`, `cmd`) | Deterministic multi-phase Rule Element lifecycle over immutable `Statistic` objects |
| **Conditional Rules** | Display-only `ContextNote` HTML + unsandboxed JS `ScriptCall` macros | Declarative JSON Rule Elements gated by `RollOption` + boolean `Predicate` |
| **Combat & Damage** | Open-loop rolls, UI-trapped DR/ER/Hardness, Vulnerability dropped on Apply, OR-only DR | Closed-loop Check-vs-DC, domain-layer IWR per typed term, Fortification/Concealment flat checks |
| **Conditions & Time** | 9 cosmetic / 25 partial-buggy conditions, scene-local expiry, target `turnEnd` default, no Concentration | Full Condition items, persistent damage ticks, caster-origin expiry, built-in World Clock |
| **Canvas & Tactics** | Good detection modes (minus `seeInDarkness`/`scent`), 2D unoccluded templates, manual flanking, no cover/auras | Wall-occluded templates, auto-flanking, spatial `Aura` Rule Elements |
| **Legality & Polymorph** | Zero prerequisites, slot limits, archetypes, WBL, or polymorph gear-melding | Structured prerequisites, `ChoiceSet`/`GrantItem`, invested limits, `BattleForm` Rule Elements |
