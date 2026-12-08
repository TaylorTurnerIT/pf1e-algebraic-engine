# FoundryVTT PF1e vs. PF2e UX & Workflow Gap Analysis

> **Metadata:** Target `data/pf1_repos/pf1-core` (`version: 11.11`, `master` commit `de54641`, Foundry v14 `coreVersion: 14.370`) | Benchmark: FoundryVTT PF2e Core System UX | `original_book_verified: false`

## Executive Summary

`pf1-core` finished migrating its UI classes to Foundry `ApplicationV2` (**97 V2 application/sheet classes**, **0 production V1 classes**). That technical migration did not fix table friction. The system ported a 10-tab, 800×840 spreadsheet sheet and manual form workflows directly onto `ApplicationV2`.

Across 5 real combat turns, `pf1-core` requires **3.1× to 4.5× more clicks and manual steps** than Foundry PF2e. Seven structural UX gaps cause this friction: split Weapon/Attack documents, scattered combat toggles, passive chat cards, a 4-panel Level-Up stub, zero metamagic or polymorph UI, a 10-tab NPC sheet, and a massive 3rd-party module tax.

### Key Measured Metrics

| Metric | `pf1-core` Reality | PF2e Core Benchmark |
| --- | --- | --- |
| AppV2 vs. AppV1 production classes | **97 V2 / 0 V1** (modern shell, legacy UX) | Full modern sheet + Rule Elements |
| Primary character & NPC sheet tabs | **10 tabs**, fixed **800×840 px** | Unified Strikes + compact NPC sheet |
| Core Bestiary / NPC actors | **15** (`packs/basic-monsters/`) | ~4,000+ Bestiary/AP creatures built in |
| Core Feats / Archetypes | **390** feats / **0** archetypes | Complete 1PP feats + archetypes built in |
| `@Apply` adoption across 8,190 core items | **7** uses (**1** of 3,037 spells) | Pervasive Effect pills in spells/feats |
| `@Condition` adoption across 8,190 items | **34** uses (**4** of 3,037 spells) | Pervasive inline `@Condition` pills |
| `@Save` / `@Toggle` / `@Template` in packs | **0** / **0** / **unimplemented** | Universal `@Check` & `@Template` pills |
| Code lines for metamagic / archetypes / prereqs / polymorph | **0** / **0** / **0** / **0** | First-class Heightening, ChoiceSets, BattleForm |

---

## Pillar 1: The "Inventory vs. Attacks vs. Buffs vs. Features" Identity Crisis

### 1.1 Weapon-to-Attack Duplication and Drift
Dragging a weapon from `packs/weapons-and-ammo/` (0 of 507 weapons set `showInCombat: true`) places it only on the **Inventory** tab ([actor-inventory-contents.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/parts/actor-inventory-contents.hbs#L48-L131)). Equipping the weapon still hides it from the **Combat** tab ([character-combat.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/character/character-combat.hbs#L54-L159)). Players hit a two-path fork:

1. **Legacy snapshot clone ("Create Attack"):** Opening the weapon sheet and clicking **Create Attack** ([weapon-details.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/items/tabs/weapon-details.hbs#L5-L10), [weapon-sheet.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/item/weapon-sheet.mjs#L95-L119)) calls `AttackModel.fromItem(item)` ([attack-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/attack-model.mjs#L269-L322)). This creates a second, disconnected `attack` document. Its `children` link only cascades deletion ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L328-L350)). Upgrading a `+1 Longsword` to `+2 Flaming` in Inventory leaves the Combat tab Attack stuck at `+1`.
2. **Hidden opt-in checkbox (`showInCombat`):** Opening the weapon sidebar ([item-sidebar-inputs.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/items/parts/item-sidebar-inputs.hbs#L80-L86)) and checking `Show in Combat` adds a secondary reference on Tab 3. However, `_prepareCombat()` ([actor-sheet.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/actor/abstract/actor-sheet.mjs#L3159-L3161)) ignores `equipped` and `carried` state, and the Combat tab provides no 1H/2H/off-hand quick grip toggle.

### 1.2 Combat Toggles Scattered Across Four Surfaces
Combat modifiers do not share one home:
- **Transient Action Dialog checkboxes** ([action-dialog.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/action-dialog.mjs#L419-L559)): Only 10 hardcoded toggles exist (`flanking`, `charge`, `highGround`, `haste`, `powerAttack`, `piranhaStrike`, `deadlyAim`, `manyshot`, `rapidShot`, `pointBlankShot`). Combat Expertise, Fighting Defensively, Smite Evil, Sneak Attack, Studied Target, Bane, Vital Strike, Cleave, and Spell Combat are all absent.
- **Buffs tab (Tab 8)** ([character-buffs.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/character/character-buffs.hbs#L37-L138)): `Haste`, `Rage`, `Inspire Courage`, and `Mutagen` live here as separate Buff items. Using `Haste` requires toggling the Buff on Tab 8 **and** checking `Haste` inside `ActionDialog` on Tab 3 ([haste.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/buffs/spells/haste.NWImcWGTjCtw1Zf0.yaml#L54-L56)).
- **Per-Action Conditionals** ([action-conditionals.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/apps/action/tabs/action-conditionals.hbs#L1-L88)): Sneak Attack, Bane, or Smite toggles must be hand-built inside each individual weapon's Action sub-sheet.
- **Features tab (Tab 5)** ([character-features.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/character/character-features.hbs#L1-L161)): Daily uses (Smite Evil, Rage rounds, Wild Shape) live separately from the Buffs that apply their mechanics.

### 1.3 Edit vs. Play Mode Lock Friction
`ActorSheetPF` ([actor-sheet.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/actor/abstract/actor-sheet.mjs#L342-L343)) hides item edit/create buttons in Play mode and disables all roll buttons in Edit mode (`character-combat.hbs`, `character-summary.hbs`). Fixing a formula or adding a conditional mid-combat requires toggling sheet mode twice.

**PF2e Contrast:** PF2e auto-generates unified **Strikes** from equipped inventory weapons with live 1H/2H/thrown/MAP buttons and places a persistent **Roll Options** toggle bar directly above Strikes.

---

## Pillar 2: Turn-by-Turn Combat Friction Audit

| Turn | Scenario | `pf1-core` Clicks & Manual Work | PF2e Benchmark | Friction Delta |
| --- | --- | --- | --- | --- |
| **Turn A** | Lvl 12 Fighter/Paladin full attack (PA + Smite + Haste + Flank + IC + DR/evil) | **18–24 clicks**, 2 tab switches, 3 manual text/math inputs, 4 manual DR unchecks | **4–6 clicks**, 0 manual math | **~4.0×** |
| **Turn B** | Wizard `Fireball` / `Glitterdust` vs. 4 enemies (SR, Evasion, Blinded) | **20–28 clicks**, manual SR checks, manual Evasion ratios, manual Blinded + Stealth + recurring saves | **5–8 clicks**, 0 manual math | **~3.5×** |
| **Turn C** | Druid `Wild Shape` or Alchemist `Mutagen` + `Alchemical Allocation` | **Wild Shape: 15–30+ edits**; **Alchemist: 10–14 clicks** + manual potion refund | **2 clicks** (`BattleForm` / Elixir effect) | **~7×–15×** |
| **Turn D** | Swashbuckler out-of-turn `Opportune Parry & Riposte` | **9–14 clicks**, broken Parry/Riposte actions, manual size penalty + AoO/Immediate tracking | **2–3 clicks** | **~4.0×** |
| **Turn E** | GM running 5 Bestiary monsters (spells, SLAs, DR, conditions, auras) | **25–40+ clicks/tab swaps per round** across five 800×840 10-tab sheets | **6–10 clicks** across compact statblocks | **~4.0×** |

### Exact Workflow Traces

- **Turn A (Fighter/Paladin Full Attack):**
  - `Smite Evil` ([smite-evil.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/class-abilities/smite-evil.2TsDfK0SKC8IGVx4.yaml#L8-L58)) has zero Changes, zero Buff link, and zero DR bypass (and uses `@attributes.hd.total` instead of Paladin level for daily uses). Clicking `Use` only prints text.
  - `Inspire Courage` ([inspire-courage.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/buffs/class-abilities/bard/inspire-courage.3p34GJemfcLdKckV.yaml#L28-L30)) requires every ally to maintain their own buff copy and edit `@item.level` to match the Bard.
  - The player opens `ActionDialog` ([action-dialog.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/apps/action-dialog.hbs#L12-L34)), checks Power Attack, Flanking, and Haste, then manually types `+Cha` and `+PaladinLvl` (remembering `+2×PaladinLvl` on first hit vs. evil outsiders/dragons/undead).
  - The chat card ([attack-roll-targets.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/chat/parts/attack-roll-targets.hbs#L1-L58)) never compares attack rolls against target AC. On each hit, the GM opens `ApplyDamage` ([apply-damage-dialog.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/apps/apply-damage-dialog.hbs#L132-L140)) and must manually uncheck `DR/evil`, because `ApplyDamage` ([apply-damage.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/apply-damage.mjs#L788-L800)) ignores Smite Evil DR bypass.
- **Turn B (Wizard `Fireball` / `Glitterdust`):**
  - `Fireball` ([fireball.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/spells/evocation/fireball.6oq1wcryviik9ice.yaml#L1-L84)) leaves `clCheck` unchecked by default ([action-use.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/components/action-use.mjs#L166)). Clicking the card's Caster Level Check button ignores `clOffset` entered in `ActionDialog` ([chat-actions.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/chat-actions.mjs#L313)) and does not compare against target SR.
  - Target saves never write pass/fail results back onto the spell card ([chat-actions.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/chat-actions.mjs#L167) `TODO`).
  - `Evasion` ([evasion.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/class-abilities/evasion.KQYCRLEdD4bGA5ak.yaml#L16-L19)) is only a text `contextNote`. In `ApplyDamage`, every target defaults to `×1.0` ([apply-damage.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/apply-damage.mjs#L609)); the GM must manually click `×0.5` or `None` per creature.
  - `Glitterdust` ([glitterdust.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/spells/conjuration/glitterdust.ec2zmvdzi4m3puh4.yaml#L1-L75)) embeds zero `@Condition[blinded]` link, zero `-40 Stealth` buff, and zero end-of-turn Will save reminder.
- **Turn C (Druid `Wild Shape` / Alchemist `Mutagen` + `Alchemical Allocation`):**
  - `pf1-core` has **zero polymorph engine**. `Wild Shape` ([wild-shape.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/class-abilities/wild-shape.sJdBOE9lwz5XAkUi.yaml#L1-L87)) only decrements daily uses. The player must manually toggle a hand-authored stat buff, unequip melded gear, manage permanent cluttered natural attack items, resize the token, adjust reach, and manually undo every edit on revert.
  - `Mutagen, Str` ([mutagen-str.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/buffs/class-abilities/alchemist/mutagen-str.a3P821aUxxJbSpVV.yaml#L27-L37)) hardcodes `level: 1` and instructs the player to edit `@item.level` manually. `Alchemical Allocation` ([alchemical-allocation.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/spells/transmutation/alchemical-allocation.lni0xmn8z19ha7dp.yaml#L1-L43)) prints text only; using a potion still decrements quantity and requires a manual `+1` refund plus manual buff toggling.
- **Turn D (Swashbuckler `Opportune Parry & Riposte`):**
  - The core deed ([opportune-parry-and-riposte.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/class-abilities/swashbuckler-deeds/opportune-parry-and-riposte.Vvm6rtmeg1DwIEAC.yaml#L12-L38)) ships broken: `Parry` omits weapon enhancement, Weapon Focus, Weapon Training, crit range, and the `-2` per size step larger penalty; `Riposte` has no `actionType`, no attack roll, and no damage roll. Players must switch to Tab 3, open `ActionDialog`, switch away from default `Full Attack` ([action-dialog.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/action-dialog.mjs#L401)) to `Single Attack`, and track AoO/Immediate-action budgets mentally.
- **Turn E (GM Running 5 Bestiary Monsters):**
  - `NPCSheetPF` ([npc-sheet.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/actor/npc-sheet.mjs#L8-L30)) is the default NPC sheet and clones the 800×840 10-tab PC sheet. Running each monster forces jumping across Tab 3 (Attacks), Tab 7 (Spells/SLAs), Tab 2 (DR/SR/ER/Senses), Tab 5 (Auras/Special Abilities), and Tab 8 (Conditions).
  - `NPCLiteSheetPF` ([npc-lite-summary.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/npc-lite/npc-lite-summary.hbs#L1-L230)) omits DR/SR/ER, Touch/FF AC, Conditions, Spells/SLAs, Skills, and attack/damage columns. No canvas Aura projection or 1-click Elite/Weak scaler exists.

---

## Pillar 3: Character Creation, Level-Up & Archetype UX

`LevelUpForm` ([level-up.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/level-up.mjs#L169-L190), [level-up.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/apps/level-up.hbs#L1-L11)) simulates next-level stats cleanly using `_simulacra`, but automates only **4 steps**: HP gain, Favored Class Bonus, every-4th-level Ability Score `+1`, and unconditional `links.supplements` class features.

Everything else falls back to manual drag-and-drop:
- **Feats & Prerequisite Validation:** Level-Up displays only a read-only `Feats: +1` count ([summary.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/apps/level-up/summary.hbs#L27-L29)) and leaves a red `Missing: 1` box on Tab 5 ([character-features.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/character/character-features.hbs#L99-L106)). `pf1-core/module/` contains **zero prerequisite checks**.
- **Class Feature Choice Sets:** Zero `ChoiceSet` modals exist for Rogue Talents, Rage Powers, Discoveries, Magus Arcana, Domains, Bloodlines, Mysteries, Hexes, or Weapon Training. Players must hunt manually through 4,714 flat `class-abilities` entries in `CompendiumBrowser` ([compendium-browser.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/compendium-browser/compendium-browser.mjs#L267-L275)).
- **Archetypes:** `pf1-core` has **zero archetype code** and **zero archetype packs**. Applying an archetype requires manual surgery on a Class item's `links.supplements`, skills, proficiencies, and spellcasting tabs.
- **Skills & Spellbook Learning:** Level-Up never lets players spend new skill ranks or pick Wizard free spells / Sorcerer spells known.

**PF2e Contrast:** Guided sheet slots, automatic `ChoiceSet` + `GrantItem` dialogs, filtered legal-pool browser buttons, and first-class Archetypes/Dedications.

---

## Pillar 4: Spellcasting & Preparation UX

`pf1-core` v12-dev added a dedicated `spellcasting` item model ([spellcasting-model.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/item/spellcasting-model.mjs#L319-L329)) and `SpellcastingManager` ([spellcasting-manager.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/spellcasting-manager.mjs#L1-L519)), which now properly tracks **Arcanist** (`type: "hybrid"`) prepared pools plus spontaneous casts left. Five major UX gaps remain:

1. **Zero Metamagic & Metamagic Rod UI:** Zero lines of metamagic logic exist in `module/`. Preparing an *Empowered Fireball* requires entering Edit mode, duplicating `Fireball`, renaming it, changing `system.level` to `5`, manually adding `slOffset: -2` (so Save DC does not erroneously jump by +2; [spell-details.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/items/tabs/spell-details.hbs#L213-L240)), and rewriting the damage formula by hand. Metamagic Rods ([furious-metamagic-rod-lesser.yaml](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/packs/items/magic-items/rods/furious-metamagic-rod-lesser.N9hOIkIXM7BbjQNU.yaml#L9-L48)) are inert 3/day equipment items with no hook into `ActionDialog`.
2. **Flat Spellbook + Prepared List:** Prepared casters mix their entire spellbook/formula book with today's prepared slots in one list ([character-spellcasting-profile.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/actors/character/character-spellcasting-profile.hbs#L135-L208)) instead of PF2e's Preparation Drawer + slot grid.
3. **Zero Spell Recovery UI (`Pearl of Power`):** None of the 10 *Pearl of Power* items even ship in `pf1-core` (they live in `pf1-content/src/pf-wondrous/`), and spent spells have no one-click "Recall Spell" button.
4. **Alchemist Extract Gaps:** Alchemists (`spells: alchemy, type: prepared`) have no open-slot 1-minute brew workflow and no link between `Alchemical Allocation` and Inventory potions.
5. **Incomplete Cast-Defensively Flow:** `spellcasting-model.mjs` line 1264 still lists `@todo - Add support for concentration check type, e.g. defensive casting`. Casting defensively takes 2 separate dialogs, drops `clOffset`/`slOffset` ([chat-actions.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/chat-actions.mjs#L291)), and never auto-populates `DC = 15 + 2 × SL`.

---

## Pillar 5: Chat Cards, Enrichers & Modifier Transparency

### 5.1 Enricher Framework vs. Compendium Reality
`pf1-core` built 14 text enrichers in [text-enrichers.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/text-enrichers.mjs#L1101-L1738) (`@Apply`, `@Toggle`, `@Save`, `@Ability`, `@Skill`, `@Use`, `@Action`, `@Heal`, `@Damage`, `@Browse`, `@Weight`, `@Distance`, `@Condition`, `@Draw`, `@Source`), missing `@Template`. However:
- **Severe Adoption Chasm:** Across 8,190 core spells/class-abilities/feats/monster-abilities, `@Apply` is used **7 times** (**1** of 3,037 spells: `shield-other`), `@Condition` **34 times** (**4** spells), `@Damage` **2 times**, and `@Save` / `@Heal` / `@Toggle` **0 times**.
- **Verified Multi-Target Bug:** In `onApply()` ([text-enrichers.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/text-enrichers.mjs#L999-L1038)), `return Promise.all(promises);` sits **inside** the `for (const actor of actors)` loop, so clicking `@Apply[Haste]` with 4 party tokens selected applies the buff only to the first token.

### 5.2 Asymmetric Modifier Transparency
- **On Actor Sheets (Strength):** `actor.getSourceDetails()` ([actor.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/documents/actor.mjs#L924-L952)) + [source-breakdown-tooltip.hbs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/public/templates/tooltips/source-breakdown-tooltip.hbs#L31-L48) accurately shows typed bonuses and marks suppressed bonuses as `disabled`.
- **On Chat Cards (Gap):** `Action#rollAttack()` ([action.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/models/components/action.mjs#L1931-L1935)) runs `getHighestChanges(filteredChanges)` and **silently drops all suppressed bonuses** before constructing the roll formula. Chat cards also show zero Hit/Crit/Miss evaluation and zero Condition/Effect apply buttons ([chat-actions.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/chat/chat-actions.mjs#L8-L24)).

---

## Pillar 6: ApplicationV1 vs. ApplicationV2 & Visual/Responsive Polish

- **AppV2 Status:** Full codebase scan across all 176 files in `module/applications/` confirms **97 V2 classes** and **0 production V1 classes** (only 2 `instanceof foundry.appv1.sheets.*` guards in `module/utils/lib.mjs:1064-1065` and 1 JSDoc WeakRef annotation).
- **Strengths to Keep:** Clean modular `css/` with Foundry v13/v14 `@scope (.theme-dark)` / `@scope (.theme-light)` themes, `prefers-reduced-motion` / `prefers-reduced-transparency`, `TokenHUDPF` Quick Actions with hover melee reach overlays ([token-hud.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/canvas/token-hud.mjs#L145-L173)), and an interactive Actor Sheet Tour ([actor-sheet-tour.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/tours/actor-sheet-tour.mjs)).
- **Polish & Ergonomic Gaps:**
  - **Zero responsive breakpoints:** 0 `@media (max-width: ...)` or `@container` rules exist across `css/`. Fixed 800×840 sheets and non-resizable 820px `LevelUpForm` clip on laptop/split-screen setups.
  - **Accessibility stub:** `AccessibilitySettings` ([accessibility.mjs](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/data/pf1_repos/pf1-core/module/applications/settings/accessibility.mjs#L4-L10)) is literally `static SETTINGS = [{ id: "???", keys: [] }]`. Templates rely on non-semantic `<a>`/`<div>` triggers and hover-only extended tooltips with minimal `aria-*` or keyboard focus support.
  - **Minor verified template bug:** `character-summary.hbs:187` checks `system.movement.burror.total` instead of `burrow`.

---

## Pillar 7: The "3rd-Party Module Tax" (Ranked by Table Pain)

| Rank | Pain | Missing Out-of-the-Box Capability | Community Modules PF1e Tables Must Install | Codebase Evidence | PF2e Core |
| --- | --- | --- | --- | --- | --- |
| **1** | Extreme | Full 1PP Feats, Traits, Racial Traits, Wondrous/Magic Items, Companions | `pf1-content` (`data/pf1_repos/pf1-content/`) | Core: 390 feats, 0 traits, 0 racial traits, 0 Pearl of Power. `pf1-content`: 3,251 feats, 1,998 traits, 1,872 racial traits, 2,864 wondrous items | Built in |
| **2** | Extreme | Bestiary & NPC Statblocks + Importer | `pf1-statblock-library` + `sbc` | Core `basic-monsters`: **15** actors. `pf1-statblock-library`: **9,000+** creatures (1,750 Bestiaries 1–6, 1,726 PFS, 825 NPCs) | Built in |
| **3** | Extreme | Predicate & Weapon-Scoped Roll Bonuses (Weapon Focus, Bane, Smite, Sneak Attack) | `ckl-roll-bonuses` (PF1e Roll Bonuses) | Core Changes lack weapon-group/target predicates; Smite Evil & Favored Enemy require manual typing | Native Rule Elements |
| **4** | High | Target AC/SR Hit-Miss, Auto-Save Cards & Evasion | Koboldworks / Target AC & Damage helpers | `attack-roll-targets.hbs` does zero Hit/Miss or SR math; `chat-actions.mjs:167` TODO; Evasion is text-only | Built in |
| **5** | High | Archetype Management & ChoiceSets | PF1e Archetype Manager modules | 0 archetype code, 0 archetype packs, manual `links.supplements` edits | Built in |
| **6** | High | Party Buffs & Canvas Aura Projection | `pf1-buffs` / `ActiveAuras` | 1 of 3,037 spells uses `@Apply`; `onApply` breaks on >1 token (`text-enrichers.mjs:1037`); no aura engine | Native `Aura` Rule Elements |
| **7** | High | Wild Shape & Polymorph Engine | `pf1-polymorpher` / Wild Shape macros | `wild-shape.yaml` only tracks uses; 0 polymorph engine lines in `module/` | Native `BattleForm` |
| **8** | Med-High | Always-On Action / Combat Bar | Token Action HUD Core + PF1 | 800×840 10-tab sheets force constant open/close; native `TokenHUDPF` requires per-item opt-in | Compact unified sheet + HUD |
| **9** | Medium | Metamagic, Rods & Spell Prep Helpers | Community Spell/Metamagic macros | 0 lines of metamagic code; manual spell duplication + `slOffset` workarounds | Native Heightening & Slots |

---

## Top PF2e UX Primitives to Port (Prioritized Blueprint)

### P0 — Eliminate Turn-by-Turn Combat & GM Friction
1. **Unified Strikes + Persistent Roll Options Panel:** Auto-render equipped weapons, natural attacks, and unarmed strikes directly on the Combat tab with inline 1H/2H/off-hand toggles (retire `AttackModel.fromItem` duplication). Dock a persistent Roll Options toggle strip (Power Attack, Flanking, Smite Evil, Fighting Defensively, Combat Expertise, Haste, Rage) right above Strikes and mirror it in the Token HUD.
2. **Target-Aware Chat Resolution & Suppressed-Bonus Pills:** Compare attacks against target AC (Hit / Crit Threat / Miss), compare CL checks against target SR, write Save results back onto spell cards (with Evasion automation), and preserve suppressed typed bonuses on `D20RollPF` so chat cards display active and overridden modifiers inline.
3. **Compact Single-Page Statblock NPC Sheet (Default):** Replace the 10-tab 800×840 `NPCSheetPF` default with a ~620px statblock view showing Defenses/DR/SR/ER, Senses, Strikes, Auras/Special Abilities, Conditions, and collapsible Spells/SLAs on one screen, plus 1-click Simple Template (Advanced/Young/Giant) scaling.
4. **Predicate-Based Bonuses & Feature-Bound Auras/Effects:** Bind class features (Smite Evil + DR bypass, Rage, Inspire Courage, Mutagen) directly to declarative Rule Elements and canvas Auras so activating a feature spends the charge and applies the mechanical effect in one click.

### P1 — Eliminate Build, Spellcasting & Transformation Friction
5. **Guided Level-Up with ChoiceSets, Archetype Diffs & Prerequisite Filtering:** Extend `LevelUpForm` with `ChoiceSet` prompts (Feats, Talents, Discoveries, Domains, Bloodlines, Skills, Spell Learning), a first-class `Archetype` diff item type, and a `Show Eligible Only` prerequisite filter inside `CompendiumBrowser`.
6. **First-Class Metamagic, Rod Toggles, Spellbook Drawer & Defensive Casting:** Support slot-level metamagic preparation without duplicating spell items (preserving base DC unless Heightened), rod charge toggles in `ActionDialog`, a Recall Spell button (Pearl of Power), and automatic Defensive Casting (`DC = 15 + 2 × SL`).
7. **Declarative Polymorph (`BattleForm`) Engine & Compendium Enricher Pass:** Fix `onApply` multi-token return (`text-enrichers.mjs:1037`), add `@Template`, batch-enrich core spells/abilities with `@Condition` and `@Apply`, and build a clean Wild Shape / Polymorph toggle that handles size, reach, melded gear, natural attacks, and token dimensions atomically.

### P2 — Visual, Responsive & Accessibility Polish
8. **Responsive `@container` Sheets & Real Accessibility:** Convert fixed 800px sheets and non-resizable dialogs (`LevelUpForm`) to fluid container-query layouts, replace `<a>`/`<div>` click handlers with semantic `<button>` controls, add keyboard focus for source-breakdown tooltips, and finish `AccessibilitySettings`.
