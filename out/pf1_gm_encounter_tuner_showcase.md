# Party-Aware GM Encounter & Campaign Balance Tuner Showcase

- **Provenance:** `original_book_verified: false` (all priors derive from community-digitized AP statblocks, Bestiary datasets, and verified build JSONs).
- **Corpora Linked:** `23` Adventure Path / campaign priors, `3658` Bestiary priors, and `41` verified build files.
- **Target 'Tense & Fair' Zone:** `win_rate` in `[0.70, 0.95]`, `cakewalk_rate <= 0.35`, `tpk_rate <= 0.25`, `mean_hp_attrition_pct` in `[0.20, 0.70]`, `spotlight_gini <= 0.35`.
- **Simulation Budget:** `8` seeded 4-encounter adventuring days (`32` live `CombatSimV2` battles per configuration).

## Before vs After Tuning Summary

| Scenario | AP | Diagnosis | Selected Minimal Tweak | Win Rate (B -> A) | TPK Rate (B -> A) | Cakewalk (B -> A) | HP Attrition (B -> A) | Spotlight Gini (B -> A) | Target Zone |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Scenario A: Balanced Standard-4 vs Rise of the Runelords | Rise of the Runelords | `TOO_LETHAL_TPK_RISK` | Shift CR -1 + Mid-Day Rest & Scroll Cache | 25% -> 75% | 75% -> 25% | 7% -> 28% | 54.4% -> 36.5% | 0.158 -> 0.158 | IN ZONE |
| Scenario B: Mixed Spotlight Table (3 Standard + Cave Ooze Druid Carry) vs Strange Aeons | Strange Aeons | `TOO_EASY_CAKEWALK` | Apply Giant (Quick) Template to Frontliners | 100% -> 75% | 0% -> 25% | 44% -> 31% | 21.1% -> 33.8% | 0.218 -> 0.180 | IN ZONE |
| Scenario C: Creative Illusionist Party vs Skull & Shackles | Skull & Shackles | `TOO_LETHAL_TPK_RISK` | Remove -1 Minion per Multi-Foe Room | 38% -> 75% | 62% -> 25% | 12% -> 19% | 49.7% -> 37.3% | 0.091 -> 0.112 | IN ZONE |
| Scenario D: Large 6-PC Table vs Tyrant's Grasp | Tyrant's Grasp | `TOO_LETHAL_TPK_RISK` | Remove -1 Minion per Multi-Foe Room | 38% -> 88% | 62% -> 12% | 7% -> 34% | 49.4% -> 24.0% | 0.225 -> 0.208 | IN ZONE |

## Scenario A: Balanced Standard-4 vs Rise of the Runelords

- **Party:** Balanced Standard-4 (Fighter, Unchained Rogue, Reach Cleric, Conjurer Wizard) (`4` PCs, Lv `12`, Effective APL `12.0`, Role Coverage `75%`).
- **AP Benchmarks (Rise of the Runelords, CR 9–15):** Mean Attack `+18.2`, Touch `+14.1`, Fort DC `23.4`, Ref DC `21.5`, Will DC `23.1`, SR prevalence `20.0%` (mean SR `22.5`).
- **Baseline Diagnosis:** `TOO_LETHAL_TPK_RISK` (`zone_distance = 2.6250`).
- **Recommended Minimal GM Tweak:** **Shift CR -1 + Mid-Day Rest & Scroll Cache** (`cr_minus_1_and_rest`, cost `2.5`). Lower encounter budgets by -1 CR and add a mid-day rest/supply cache between Encounters 2 and 3.
- **Post-Tweak Status:** `IN TARGET ZONE` — Win `25% -> 75%`, TPK `75% -> 25%`, Cakewalk `7% -> 28%`, HP Attrition `54.4% -> 36.5%`, Mean Rounds `6.5 -> 8.2`.

### Party Threat-Vector Audit

| PC | Role | HP | Eff AC / Touch | Fort / Ref / Will Fail % | Primary / Touch Hit % | SR Bypass % |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Greatsword Weapon Master (Fighter 12) | frontliner | 142 | 28 / 14 | 37% / 59% / 59% | 56% / 89% | N/A |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 117 | 27 / 19 | 42% / 8% / 44% | 60% / 74% | N/A |
| Reach Battle-Buffer (Cleric 12) | support | 94 | 26 / 15 | 47% / 54% / 26% | 65% / 87% | 52% |
| Conjurer Battlefield Controller (Wizard 12) | controller | 104 | 19 / 14 | 57% / 54% / 49% | 88% / 89% | 62% |

**Weak-Link Flags:**
- `[HIGH]` Conjurer Battlefield Controller (Wizard 12) fails 57% of Rise of the Runelords Fort saves (Fort +11 vs AP CR-band mean DC 23.4; energy_drain/death 20%, grab/paralyze 22%).
- `[HIGH]` Greatsword Weapon Master (Fighter 12) fails 59% of Rise of the Runelords Ref saves (Ref +9 vs AP CR-band mean DC 21.5; fire/AoE 11%).
- `[HIGH]` Greatsword Weapon Master (Fighter 12) fails 59% of Rise of the Runelords Will saves (Will +11 vs AP CR-band mean DC 23.1; compulsion/summon 28%, fear 5%).
- `[MODERATE]` Reach Battle-Buffer (Cleric 12) fails 47% of Rise of the Runelords Fort saves (Fort +13 vs AP CR-band mean DC 23.4; energy_drain/death 20%, grab/paralyze 22%).
- `[MODERATE]` Conjurer Battlefield Controller (Wizard 12) is hit on 88% of Rise of the Runelords primary attacks (eff. AC 19 vs AP CR-band mean attack +18.2).
- `[MODERATE]` Conjurer Battlefield Controller (Wizard 12) fails 54% of Rise of the Runelords Ref saves (Ref +10 vs AP CR-band mean DC 21.5; fire/AoE 11%).

### Spotlight Share (Post-Tuning)

| PC | Role | Composite Share | Damage Share | Total Dmg | Total Heal | Control/Buff Actions | KOs | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Greatsword Weapon Master (Fighter 12) | frontliner | 26.9% | 52.9% | 5918 | 74 | 1 | 6 | `BALANCED` |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 11.7% | 21.8% | 2442 | 169 | 0 | 3 | `SIDELINED` |
| Reach Battle-Buffer (Cleric 12) | support | 29.3% | 17.8% | 1988 | 1287 | 65 | 3 | `BALANCED` |
| Conjurer Battlefield Controller (Wizard 12) | controller | 32.0% | 7.5% | 840 | 94 | 123 | 0 | `BALANCED` |

**Spotlight Equalization Tips:**
- Carry spotlight concentration detected (composite Gini 0.158, damage Gini 0.351): Greatsword Weapon Master (Fighter 12) drives disproportionate encounter output. Add split-arena secondary objectives (disrupting a ritual, disabling a haunt, or holding a flanking choke) so one carry cannot solve every threat alone.
- Deploy targeted anti-carry counterplay rather than global stat inflation: pair bosses with a Dispel Magic caster (stripping Barkskin/Strong Jaw/Haste) or terrain/elevation barriers instead of boosting global monster AC/DCs that punish non-carry PCs.
- Elevate sidelined flanker (Halfling Finesse Shadowblade (Unchained Rogue 12)): include tight corridors, rear-line enemy casters, and non-ooze/non-elemental targets vulnerable to precision damage and flanking.
- Protect repeat-KO target (Greatsword Weapon Master (Fighter 12), 6 KOs across 8 trials): telegraph Rise of the Runelords save/ambush hazards and seed tactical cover or a single-use ward scroll.

**Candidate Tweaks Tested:**
- `midday_rest_scroll_cache` (cost 1.0): Win `25%`, TPK `75%`, Cakewalk `6%`, Attrition `50.3%` (dist=2.625).
- `remove_1_minion` (cost 1.2): Win `62%`, TPK `38%`, Cakewalk `29%`, Attrition `28.7%` (dist=0.562).
- `strip_elite_template` (cost 1.3): Win `25%`, TPK `75%`, Cakewalk `7%`, Attrition `54.4%` (dist=2.625).
- `smooth_pacing_early_mook_trim_boss` (cost 1.4): Win `25%`, TPK `75%`, Cakewalk `0%`, Attrition `58.7%` (dist=2.625).
- `template_young` (cost 1.5): Win `38%`, TPK `62%`, Cakewalk `17%`, Attrition `42.9%` (dist=1.938).
- `cr_minus_1` (cost 1.8): Win `50%`, TPK `50%`, Cakewalk `19%`, Attrition `44.9%` (dist=1.250).
- `cr_minus_1_and_rest` (cost 2.5): Win `75%`, TPK `25%`, Cakewalk `28%`, Attrition `36.5%` (SELECTED/IN-ZONE).

## Scenario B: Mixed Spotlight Table (3 Standard + Cave Ooze Druid Carry) vs Strange Aeons

- **Party:** Mixed Spotlight-4 (Invulnerable Rager, Unchained Rogue, Channel Cleric, Cave Ooze Druid Carry) (`4` PCs, Lv `12`, Effective APL `12.0`, Role Coverage `75%`).
- **AP Benchmarks (Strange Aeons, CR 9–15):** Mean Attack `+16.5`, Touch `+14.8`, Fort DC `23.2`, Ref DC `21.1`, Will DC `22.4`, SR prevalence `29.0%` (mean SR `22.1`).
- **Baseline Diagnosis:** `TOO_EASY_CAKEWALK` (`zone_distance = 0.2350`).
- **Recommended Minimal GM Tweak:** **Apply Giant (Quick) Template to Frontliners** (`template_giant`, cost `1.4`). Apply the Giant (Quick) simple template (+1 size step, reach, Str/Con boost) to lead bruisers and bosses.
- **Post-Tweak Status:** `IN TARGET ZONE` — Win `100% -> 75%`, TPK `0% -> 25%`, Cakewalk `44% -> 31%`, HP Attrition `21.1% -> 33.8%`, Mean Rounds `6.8 -> 7.9`.

### Party Threat-Vector Audit

| PC | Role | HP | Eff AC / Touch | Fort / Ref / Will Fail % | Primary / Touch Hit % | SR Bypass % |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Half-Orc Invulnerable Rager (Barbarian 12) | frontliner | 203 | 22 / 12 | 10% / 49% / 37% | 74% / 94% | N/A |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 117 | 27 / 19 | 41% / 10% / 37% | 53% / 78% | N/A |
| Bastion Caster & Channeler (Dwarf Cleric 12) | support | 106 | 29 / 13 | 41% / 59% / 13% | 44% / 93% | 64% |
| Well-Rounded Living Ooze (Unchained Monk 1 / Cave Druid 11) | tank | 96 | 30 / 22 | 24% / 34% / 16% | 39% / 67% | 54% |

**Weak-Link Flags:**
- `[HIGH]` Bastion Caster & Channeler (Dwarf Cleric 12) fails 59% of Strange Aeons Ref saves (Ref +9 vs AP CR-band mean DC 21.1; fire/AoE 4%).
- `[HIGH]` Bastion Caster & Channeler (Dwarf Cleric 12) faces 93% hit rate against Strange Aeons touch/incorporeal attacks (Touch AC 13 vs AP mean touch +14.8; incorporeal 8.7%).
- `[HIGH]` Half-Orc Invulnerable Rager (Barbarian 12) faces 94% hit rate against Strange Aeons touch/incorporeal attacks (Touch AC 12 vs AP mean touch +14.8; incorporeal 8.7%).
- `[MODERATE]` Half-Orc Invulnerable Rager (Barbarian 12) is hit on 74% of Strange Aeons primary attacks (eff. AC 22 vs AP CR-band mean attack +16.5).
- `[MODERATE]` Half-Orc Invulnerable Rager (Barbarian 12) fails 49% of Strange Aeons Ref saves (Ref +11 vs AP CR-band mean DC 21.1; fire/AoE 4%).
- `[MODERATE]` Bastion Caster & Channeler (Dwarf Cleric 12) penetrates only 64% of Strange Aeons Spell Resistance checks (CL+2 vs AP CR-band mean SR 22.1, SR in 29% of statblocks). Mitigated by SR-ignoring spells.

### Spotlight Share (Post-Tuning)

| PC | Role | Composite Share | Damage Share | Total Dmg | Total Heal | Control/Buff Actions | KOs | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Half-Orc Invulnerable Rager (Barbarian 12) | frontliner | 23.9% | 33.1% | 5632 | 33 | 0 | 3 | `BALANCED` |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 13.9% | 18.5% | 3155 | 60 | 1 | 4 | `BALANCED` |
| Bastion Caster & Channeler (Dwarf Cleric 12) | support | 24.4% | 3.5% | 605 | 1877 | 50 | 1 | `BALANCED` |
| Well-Rounded Living Ooze (Unchained Monk 1 / Cave Druid 11) | tank | 37.8% | 44.9% | 7646 | 413 | 12 | 2 | `BALANCED` |

**Spotlight Equalization Tips:**
- Carry spotlight concentration detected (composite Gini 0.180, damage Gini 0.346): Well-Rounded Living Ooze (Unchained Monk 1 / Cave Druid 11) drives disproportionate encounter output. Add split-arena secondary objectives (disrupting a ritual, disabling a haunt, or holding a flanking choke) so one carry cannot solve every threat alone.
- Deploy targeted anti-carry counterplay rather than global stat inflation: pair bosses with a Dispel Magic caster (stripping Barkskin/Strong Jaw/Haste) or terrain/elevation barriers instead of boosting global monster AC/DCs that punish non-carry PCs.
- Protect repeat-KO target (Halfling Finesse Shadowblade (Unchained Rogue 12), 4 KOs across 8 trials): telegraph Strange Aeons save/ambush hazards and seed tactical cover or a single-use ward scroll.

**Candidate Tweaks Tested:**
- `reinforce_early_rooms_mook` (cost 0.9): Win `62%`, TPK `38%`, Cakewalk `25%`, Attrition `38.7%` (dist=0.562).
- `add_1_mook` (cost 1.0): Win `62%`, TPK `38%`, Cakewalk `18%`, Attrition `38.6%` (dist=0.562).
- `template_advanced` (cost 1.2): Win `62%`, TPK `38%`, Cakewalk `21%`, Attrition `38.4%` (dist=0.562).
- `template_giant` (cost 1.4): Win `75%`, TPK `25%`, Cakewalk `31%`, Attrition `33.8%` (SELECTED/IN-ZONE).

## Scenario C: Creative Illusionist Party vs Skull & Shackles

- **Party:** Creative Illusionist-4 (Standard Fighter, Reach Cleric, Unchained Rogue, Custom Gnome Illusionist) (`4` PCs, Lv `12`, Effective APL `12.0`, Role Coverage `75%`).
- **AP Benchmarks (Skull & Shackles, CR 9–15):** Mean Attack `+15.8`, Touch `+19.5`, Fort DC `22.2`, Ref DC `22.1`, Will DC `19.8`, SR prevalence `5.9%` (mean SR `22.3`).
- **Baseline Diagnosis:** `TOO_LETHAL_TPK_RISK` (`zone_distance = 1.9375`).
- **Recommended Minimal GM Tweak:** **Remove -1 Minion per Multi-Foe Room** (`remove_1_minion`, cost `1.2`). Remove 1 supporting minion from multi-enemy rooms to reduce incoming flanking and focus-fire spikes.
- **Post-Tweak Status:** `IN TARGET ZONE` — Win `38% -> 75%`, TPK `62% -> 25%`, Cakewalk `12% -> 19%`, HP Attrition `49.7% -> 37.3%`, Mean Rounds `8.6 -> 5.1`.

### Party Threat-Vector Audit

| PC | Role | HP | Eff AC / Touch | Fort / Ref / Will Fail % | Primary / Touch Hit % | SR Bypass % |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Greatsword Weapon Master (Fighter 12) | frontliner | 142 | 28 / 14 | 31% / 62% / 40% | 45% / 92% | N/A |
| Reach Battle-Buffer (Cleric 12) | support | 94 | 26 / 15 | 41% / 57% / 10% | 54% / 92% | 53% |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 117 | 27 / 19 | 36% / 8% / 24% | 49% / 88% | N/A |
| Smoke & Shadow Tactician (Gnome Illusionist Wizard 12) | controller | 92 | 20 / 16 | 51% / 57% / 34% | 80% / 91% | 53% |

**Weak-Link Flags:**
- `[HIGH]` Greatsword Weapon Master (Fighter 12) fails 62% of Skull & Shackles Ref saves (Ref +9 vs AP CR-band mean DC 22.1; fire/AoE 4%).
- `[HIGH]` Reach Battle-Buffer (Cleric 12) fails 57% of Skull & Shackles Ref saves (Ref +10 vs AP CR-band mean DC 22.1; fire/AoE 4%).
- `[HIGH]` Smoke & Shadow Tactician (Gnome Illusionist Wizard 12) fails 57% of Skull & Shackles Ref saves (Ref +10 vs AP CR-band mean DC 22.1; fire/AoE 4%).
- `[HIGH]` Greatsword Weapon Master (Fighter 12) faces 92% hit rate against Skull & Shackles touch/incorporeal attacks (Touch AC 14 vs AP mean touch +19.5; incorporeal 3.2%).
- `[HIGH]` Halfling Finesse Shadowblade (Unchained Rogue 12) faces 88% hit rate against Skull & Shackles touch/incorporeal attacks (Touch AC 19 vs AP mean touch +19.5; incorporeal 3.2%).
- `[HIGH]` Reach Battle-Buffer (Cleric 12) faces 92% hit rate against Skull & Shackles touch/incorporeal attacks (Touch AC 15 vs AP mean touch +19.5; incorporeal 3.2%).

### Spotlight Share (Post-Tuning)

| PC | Role | Composite Share | Damage Share | Total Dmg | Total Heal | Control/Buff Actions | KOs | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Greatsword Weapon Master (Fighter 12) | frontliner | 27.4% | 53.0% | 5059 | 58 | 0 | 5 | `BALANCED` |
| Reach Battle-Buffer (Cleric 12) | support | 30.5% | 11.9% | 1139 | 1857 | 44 | 4 | `BALANCED` |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 16.1% | 30.8% | 2937 | 76 | 0 | 4 | `BALANCED` |
| Smoke & Shadow Tactician (Gnome Illusionist Wizard 12) | controller | 26.0% | 4.3% | 408 | 36 | 75 | 2 | `BALANCED` |

**Spotlight Equalization Tips:**
- Carry spotlight concentration detected (composite Gini 0.112, damage Gini 0.413): Greatsword Weapon Master (Fighter 12) drives disproportionate encounter output. Add split-arena secondary objectives (disrupting a ritual, disabling a haunt, or holding a flanking choke) so one carry cannot solve every threat alone.
- Deploy targeted anti-carry counterplay rather than global stat inflation: pair bosses with a Dispel Magic caster (stripping Barkskin/Strong Jaw/Haste) or terrain/elevation barriers instead of boosting global monster AC/DCs that punish non-carry PCs.
- Protect repeat-KO target (Greatsword Weapon Master (Fighter 12), 5 KOs across 8 trials): telegraph Skull & Shackles save/ambush hazards and seed tactical cover or a single-use ward scroll.

**Candidate Tweaks Tested:**
- `midday_rest_scroll_cache` (cost 1.0): Win `62%`, TPK `38%`, Cakewalk `17%`, Attrition `49.6%` (dist=0.562).
- `remove_1_minion` (cost 1.2): Win `75%`, TPK `25%`, Cakewalk `19%`, Attrition `37.3%` (SELECTED/IN-ZONE).

## Scenario D: Large 6-PC Table vs Tyrant's Grasp

- **Party:** Large Balanced-6 (Paladin, Barbarian, Unchained Rogue, Pure Archer Ranger, Channel Cleric, Conjurer Wizard) (`6` PCs, Lv `12`, Effective APL `13.0`, Role Coverage `100%`).
- **AP Benchmarks (Tyrant's Grasp, CR 10–16):** Mean Attack `+18.8`, Touch `+12.7`, Fort DC `23.7`, Ref DC `21.7`, Will DC `20.8`, SR prevalence `21.4%` (mean SR `24.2`).
- **Baseline Diagnosis:** `TOO_LETHAL_TPK_RISK` (`zone_distance = 1.9375`).
- **Recommended Minimal GM Tweak:** **Remove -1 Minion per Multi-Foe Room** (`remove_1_minion`, cost `1.2`). Remove 1 supporting minion from multi-enemy rooms to reduce incoming flanking and focus-fire spikes.
- **Post-Tweak Status:** `IN TARGET ZONE` — Win `38% -> 88%`, TPK `62% -> 12%`, Cakewalk `7% -> 34%`, HP Attrition `49.4% -> 24.0%`, Mean Rounds `6.3 -> 5.0`.

### Party Threat-Vector Audit

| PC | Role | HP | Eff AC / Touch | Fort / Ref / Will Fail % | Primary / Touch Hit % | SR Bypass % |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| Greatsword Smite Tank (Paladin 12) | tank | 130 | 26 / 12 | 24% / 48% / 28% | 67% / 90% | N/A |
| Half-Orc Invulnerable Rager (Barbarian 12) | frontliner | 203 | 22 / 12 | 8% / 48% / 28% | 82% / 90% | N/A |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 117 | 27 / 19 | 43% / 8% / 28% | 63% / 72% | N/A |
| Elven Longbow Turret (Ranger 12) | ranged | 118 | 28 / 19 | 43% / 14% / 38% | 59% / 72% | N/A |
| Bastion Caster & Channeler (Dwarf Cleric 12) | support | 106 | 29 / 13 | 43% / 58% / 6% | 54% / 89% | 54% |
| Conjurer Battlefield Controller (Wizard 12) | controller | 104 | 19 / 14 | 58% / 54% / 33% | 89% / 86% | 54% |

**Weak-Link Flags:**
- `[HIGH]` Conjurer Battlefield Controller (Wizard 12) fails 58% of Tyrant's Grasp Fort saves (Fort +11 vs AP CR-band mean DC 23.7; energy_drain/death 26%, grab/paralyze 27%).
- `[HIGH]` Half-Orc Invulnerable Rager (Barbarian 12) is hit on 82% of Tyrant's Grasp primary attacks (eff. AC 22 vs AP CR-band mean attack +18.8).
- `[HIGH]` Bastion Caster & Channeler (Dwarf Cleric 12) fails 59% of Tyrant's Grasp Ref saves (Ref +9 vs AP CR-band mean DC 21.7; fire/AoE 6%).
- `[HIGH]` Bastion Caster & Channeler (Dwarf Cleric 12) faces 89% hit rate against Tyrant's Grasp touch/incorporeal attacks (Touch AC 13 vs AP mean touch +12.7; incorporeal 8.6%).
- `[HIGH]` Conjurer Battlefield Controller (Wizard 12) faces 86% hit rate against Tyrant's Grasp touch/incorporeal attacks (Touch AC 14 vs AP mean touch +12.7; incorporeal 8.6%).
- `[HIGH]` Greatsword Smite Tank (Paladin 12) faces 90% hit rate against Tyrant's Grasp touch/incorporeal attacks (Touch AC 12 vs AP mean touch +12.7; incorporeal 8.6%).

### Spotlight Share (Post-Tuning)

| PC | Role | Composite Share | Damage Share | Total Dmg | Total Heal | Control/Buff Actions | KOs | Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Greatsword Smite Tank (Paladin 12) | tank | 12.1% | 16.8% | 2553 | 632 | 0 | 2 | `BALANCED` |
| Half-Orc Invulnerable Rager (Barbarian 12) | frontliner | 18.2% | 32.1% | 4865 | 53 | 0 | 1 | `BALANCED` |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | flanker | 5.6% | 9.0% | 1360 | 81 | 1 | 2 | `SIDELINED` |
| Elven Longbow Turret (Ranger 12) | ranged | 19.1% | 33.9% | 5136 | 21 | 0 | 2 | `BALANCED` |
| Bastion Caster & Channeler (Dwarf Cleric 12) | support | 18.5% | 3.6% | 550 | 1304 | 49 | 1 | `BALANCED` |
| Conjurer Battlefield Controller (Wizard 12) | controller | 26.4% | 4.7% | 705 | 20 | 95 | 2 | `BALANCED` |

**Spotlight Equalization Tips:**
- Elevate sidelined flanker (Halfling Finesse Shadowblade (Unchained Rogue 12)): include tight corridors, rear-line enemy casters, and non-ooze/non-elemental targets vulnerable to precision damage and flanking.
- Protect repeat-KO target (Greatsword Smite Tank (Paladin 12), 2 KOs across 8 trials): telegraph Tyrant's Grasp save/ambush hazards and seed tactical cover or a single-use ward scroll.

**Candidate Tweaks Tested:**
- `midday_rest_scroll_cache` (cost 1.0): Win `62%`, TPK `38%`, Cakewalk `10%`, Attrition `41.5%` (dist=0.562).
- `remove_1_minion` (cost 1.2): Win `88%`, TPK `12%`, Cakewalk `34%`, Attrition `24.0%` (SELECTED/IN-ZONE).
