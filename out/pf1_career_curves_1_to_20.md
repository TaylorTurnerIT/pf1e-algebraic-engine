# PF1e Level 1-20 Career Curves & Tier Inversion Report

This report extends the PF1e Algebraic Engine beyond its Level 12 snapshot. It evaluates 12 canonical character trajectories and 20 iconic spells, feats, and items across six campaign milestone levels (`1, 5, 8, 12, 16, 20`).

- **Formal Verification:** `72/72` level checkpoints passed live Z3 chronological legality checks (`PROVEN_LEGAL`), and `48/48` passed Antimagic Field no-gear checks.
- **Role Coverage:** `{'frontliner': 3, 'tank': 2, 'ranged': 2, 'flanker': 2, 'support': 1, 'controller': 2}` across pure martials (`6`), full 9th-level casters (`4`), and 6th-level Alchemist specialists (`2`).
- **Full-Caster vs Pure-Martial Crossover:** Short Day `L13.12`, Normal Day `L13.7`, Grueling Crawl `L16.03`.
- **Pure-Arcane vs Pure-Martial Crossover:** Short Day `L16.7`, Normal Day `L16.63`, Grueling Crawl `L17.46`.
- **Provenance:** `original_book_verified: false` across all empirical tables and outputs because printed Paizo sourcebooks are not on disk.

## 1. Empirical CR 1-20 Bestiary & WBL Ladder (n=3,658 Artemis Creatures)

Every build checkpoint is scored against the exact empirical monster cohort at that CR tier and the three adventuring-day conservation regimes (Short 6 rounds, Normal 16 rounds, Grueling Crawl 32 rounds).

| Level | WBL Cap (gp) | Loot/PC | n | Med HP | Mean AC / Touch | Med F/R/W | Table 1-1 Atk / Dmg / DC | SR% | DR% | Huge+% | Fly% | True Seeing% | Anti-Illusion% |
|---:|---:|---:|---:|---:|---|---|---|---:|---:|---:|---:|---:|---:|
| **L1** | `150` | `65` | 191 | 13 | 14.2 / 12.2 | +4/+4/+1 | +4 / 7 / DC 12 | 6.8% | 12.0% | 0.0% | 15.7% | 0.0% | 11.0% |
| **L5** | `10,500` | `388` | 250 | 52 | 18.0 / 12.5 | +7/+6/+5 | +10 / 20 / DC 15 | 14.0% | 26.8% | 4.4% | 25.6% | 0.0% | 9.2% |
| **L8** | `33,000` | `838` | 213 | 95 | 20.5 / 12.7 | +9/+8/+8 | +15 / 35 / DC 18 | 22.5% | 31.9% | 14.1% | 26.8% | 0.5% | 12.7% |
| **L12** | `108,000` | `2,250` | 150 | 158 | 25.6 / 13.6 | +13/+10/+12 | +20 / 56 / DC 21 | 33.3% | 44.7% | 20.0% | 28.0% | 4.7% | 16.7% |
| **L16** | `315,000` | `6,250` | 97 | 241 | 30.1 / 13.2 | +17/+13/+15 | +26 / 85 / DC 24 | 50.5% | 67.0% | 51.5% | 38.1% | 8.2% | 28.9% |
| **L20** | `880,000` | `16,750` | 47 | 371 | 36.5 / 14.8 | +23/+17/+21 | +30 / 130 / DC 27 | 83.0% | 85.1% | 68.1% | 63.8% | 42.6% | 63.8% |

## 2. 12 Canonical Level 1-20 Career Trajectories (Normal Day Power Index)

Each cell reports the conserved Normal Day Power Index (`0-100`). Online Level marks the first milestone at or above `50.0` with zero floor failures.

| Trajectory | Role | Group | L1 | L5 | L8 | L12 | L16 | L20 | Online | Early Drag (L1-5 vs L12) | Soft Cap | Z3 |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| **Greatsword Weapon Master (Fighter 1-20)** | `frontliner` | `pure_martial` | 63.1 | 56.2 | 58.2 | 61.8 | 64.3 | 61.8 | L1 | `-2.2` (SMOOTH_SCALER) | `SOFT_SCALING_PLATEAU` (L16) | `6/6 PASS` |
| **Reach Polearm Tripper (Fighter 1-20)** | `tank` | `pure_martial` | 63.0 | 59.9 | 59.4 | 63.6 | 64.2 | 59.3 | L1 | `-2.1` (SMOOTH_SCALER) | `HARD_MECHANICAL_CAP` (L16) | `6/6 PASS` |
| **Half-Orc Invulnerable Rager (Barbarian 1-20)** | `frontliner` | `pure_martial` | 65.5 | 55.6 | 59.6 | 64.1 | 63.0 | 59.7 | L1 | `-3.6` (SMOOTH_SCALER) | `SOFT_SCALING_PLATEAU` (L12) | `6/6 PASS` |
| **Greatsword Smite Tank (Paladin 1-20)** | `tank` | `pure_martial` | 60.5 | 55.2 | 58.6 | 67.3 | 68.0 | 63.8 | L1 | `-9.5` (MODERATE_EARLY_DRAG) | `SOFT_SCALING_PLATEAU` (L16) | `6/6 PASS` |
| **Elven Longbow Turret (Ranger 1-20)** | `ranged` | `pure_martial` | 53.6 | 51.4 | 57.8 | 61.9 | 66.0 | 63.9 | L1 | `-9.4` (MODERATE_EARLY_DRAG) | `SOFT_SCALING_PLATEAU` (L16) | `6/6 PASS` |
| **Halfling Finesse Shadowblade (Unchained Rogue 1-20)** | `flanker` | `pure_martial` | 56.6 | 54.9 | 57.9 | 60.6 | 63.6 | 60.5 | L1 | `-4.9` (SMOOTH_SCALER) | `SOFT_SCALING_PLATEAU` (L16) | `6/6 PASS` |
| **Conjurer Battlefield Controller (Wizard 1-20)** | `controller` | `full_caster` | 37.2 | 53.3 | 54.0 | 60.1 | 64.7 | 66.5 | L5 | `-14.8` (SEVERE_EARLY_DRAG) | `NONE` | `6/6 PASS` |
| **Smoke & Shadow Tactician (Gnome Illusionist 1-20)** | `controller` | `full_caster` | 38.7 | 55.0 | 52.3 | 58.1 | 63.4 | 64.8 | L5 | `-11.2` (MODERATE_EARLY_DRAG) | `NONE` | `6/6 PASS` |
| **Well-Rounded Living Ooze (UMonk 1 / Cave Druid 19)** | `frontliner` | `full_caster` | 60.8 | 62.3 | 63.5 | 70.6 | 73.0 | 78.4 | L1 | `-9.0` (MODERATE_EARLY_DRAG) | `MELEE_CAP_MITIGATED_BY_9TH_SPELLS` (L16) | `6/6 PASS` |
| **Reach Battle-Buffer (Cleric 1-20)** | `support` | `full_caster` | 62.9 | 49.1 | 58.8 | 59.1 | 64.9 | 69.9 | L1 | `-3.1` (SMOOTH_SCALER) | `NONE` | `6/6 PASS` |
| **Tactical Standard Bomber (Alchemist 1-20)** | `ranged` | `hybrid_6th_caster` | 48.5 | 53.1 | 54.4 | 61.4 | 63.8 | 62.4 | L5 | `-10.6` (MODERATE_EARLY_DRAG) | `SOFT_SCALING_PLATEAU` (L16) | `6/6 PASS` |
| **Valet Crafter & Potion Champion (Vivisectionist 1-20)** | `flanker` | `hybrid_6th_caster` | 57.4 | 65.4 | 65.8 | 72.4 | 70.0 | 65.0 | L1 | `-11.0` (MODERATE_EARLY_DRAG) | `HARD_MECHANICAL_CAP` (L12) | `6/6 PASS` |

### Three-Regime Stress Spread at Key Tiers (Short / Normal / Grueling Crawl)

| Trajectory | L1 (S / N / C) | L5 (S / N / C) | L12 (S / N / C) | L20 (S / N / C) | L12 Endurance | L20 Endurance |
|---|---|---|---|---|---|---|
| Greatsword Weapon Master (Fighter 1-20) | `63.1 / 63.1 / 63.1` | `56.2 / 56.2 / 56.2` | `62.3 / 61.8 / 61.4` | `62.2 / 61.8 / 61.4` | `ALL_DAY_WORKHORSE` | `ALL_DAY_WORKHORSE` |
| Reach Polearm Tripper (Fighter 1-20) | `63.0 / 63.0 / 63.0` | `59.9 / 59.9 / 59.9` | `63.6 / 63.6 / 63.6` | `59.3 / 59.3 / 59.3` | `ALL_DAY_WORKHORSE` | `ALL_DAY_WORKHORSE` |
| Half-Orc Invulnerable Rager (Barbarian 1-20) | `66.8 / 65.5 / 64.6` | `55.6 / 55.6 / 55.6` | `65.0 / 64.1 / 63.4` | `60.9 / 59.7 / 58.6` | `ALL_DAY_WORKHORSE` | `ALL_DAY_WORKHORSE` |
| Greatsword Smite Tank (Paladin 1-20) | `60.5 / 60.5 / 60.5` | `55.2 / 55.2 / 55.2` | `67.8 / 67.3 / 66.8` | `64.7 / 63.8 / 63.1` | `ALL_DAY_WORKHORSE` | `ALL_DAY_WORKHORSE` |
| Elven Longbow Turret (Ranger 1-20) | `53.6 / 53.6 / 53.6` | `51.4 / 51.4 / 51.4` | `61.9 / 61.9 / 61.9` | `64.7 / 63.9 / 63.3` | `ALL_DAY_WORKHORSE` | `ALL_DAY_WORKHORSE` |
| Halfling Finesse Shadowblade (Unchained Rogue 1-20) | `56.6 / 56.6 / 56.6` | `54.9 / 54.9 / 54.9` | `60.6 / 60.6 / 60.6` | `61.0 / 60.5 / 60.1` | `ALL_DAY_WORKHORSE` | `ALL_DAY_WORKHORSE` |
| Conjurer Battlefield Controller (Wizard 1-20) | `42.9 / 37.2 / 36.2` | `56.7 / 53.3 / 44.7` | `61.1 / 60.1 / 56.9` | `66.8 / 66.5 / 65.3` | `MODERATE_ATTRITION` | `MODERATE_ATTRITION` |
| Smoke & Shadow Tactician (Gnome Illusionist 1-20) | `48.6 / 38.7 / 37.5` | `57.0 / 55.0 / 47.3` | `59.2 / 58.1 / 56.0` | `65.1 / 64.8 / 63.5` | `MODERATE_ATTRITION` | `MODERATE_ATTRITION` |
| Well-Rounded Living Ooze (UMonk 1 / Cave Druid 19) | `60.8 / 60.8 / 60.8` | `62.8 / 62.3 / 61.7` | `70.6 / 70.6 / 68.8` | `78.4 / 78.4 / 77.5` | `MODERATE_ATTRITION` | `ALL_DAY_WORKHORSE` |
| Reach Battle-Buffer (Cleric 1-20) | `62.9 / 62.9 / 62.9` | `55.2 / 49.1 / 45.9` | `60.7 / 59.1 / 55.3` | `70.2 / 69.9 / 67.9` | `MODERATE_ATTRITION` | `MODERATE_ATTRITION` |
| Tactical Standard Bomber (Alchemist 1-20) | `58.7 / 48.5 / 42.7` | `54.8 / 53.1 / 44.9` | `61.4 / 61.4 / 54.0` | `63.3 / 62.4 / 57.2` | `MODERATE_ATTRITION` | `MODERATE_ATTRITION` |
| Valet Crafter & Potion Champion (Vivisectionist 1-20) | `57.1 / 57.4 / 55.6` | `65.5 / 65.4 / 61.1` | `72.9 / 72.4 / 65.3` | `65.4 / 65.0 / 63.0` | `MODERATE_ATTRITION` | `ALL_DAY_WORKHORSE` |

## 3. Martial-vs-Caster Crossover Across All 3 Adventuring-Day Regimes

Daily pacing directly shifts when casters overtake martials. In a 15-minute day (6 rounds), spell slots never run dry and casters cross earlier. In an 8-encounter crawl (32 rounds), martials hold the lead until casters build a 35+ slot pool at high levels.

| Comparison & Regime | Crossover Level | L1 Gap | L5 Gap | L8 Gap | L12 Gap | L16 Gap | L20 Gap |
|---|---:|---:|---:|---:|---:|---:|---:|
| All 4 Full Casters vs 6 Pure Martials (Short Day (6 rds)) | **L13.12** | -6.8 | +2.4 | +0.1 | -0.6 | +1.6 | +8.0 |
| All 4 Full Casters vs 6 Pure Martials (Normal Day (16 rds)) | **L13.70** | -10.4 | -0.6 | -1.4 | -1.2 | +1.7 | +8.4 |
| All 4 Full Casters vs 6 Pure Martials (Grueling Crawl (32 rds)) | **L16.03** | -10.8 | -5.6 | -4.3 | -3.7 | -0.1 | +7.6 |
| 2 Pure Arcane Wizards vs 6 Pure Martials (Short Day (6 rds)) | **L16.70** | -14.8 | +1.4 | -3.2 | -3.4 | -0.8 | +3.9 |
| 2 Pure Arcane Wizards vs 6 Pure Martials (Normal Day (16 rds)) | **L16.63** | -22.4 | -1.4 | -5.5 | -4.1 | -0.8 | +4.2 |
| 2 Pure Arcane Wizards vs 6 Pure Martials (Grueling Crawl (32 rds)) | **L17.46** | -23.4 | -9.5 | -9.7 | -6.5 | -2.0 | +3.4 |

### Cohort Mean Power Index Curves (Normal Day)

| Cohort | L1 | L5 | L8 | L12 | L16 | L20 |
|---|---:|---:|---:|---:|---:|---:|
| **Pure Martials (n=6)** | 60.4 | 55.5 | 58.6 | 63.2 | 64.8 | 61.5 |
| **Full 9th-Level Casters (n=4)** | 49.9 | 55.0 | 57.1 | 62.0 | 66.5 | 69.9 |
| **Pure Arcane Wizards (n=2)** | 38.0 | 54.2 | 53.1 | 59.1 | 64.0 | 65.7 |
| **Alchemist 6th-Level Specialists (n=2)** | 53.0 | 59.2 | 60.1 | 66.9 | 66.9 | 63.7 |

### Alchemist Career Divergence: Paced Standard Bomber vs Valet Potion Master

| Level | Paced Bomber (Norm / Crawl) | Valet Potion Master (Norm / Crawl) | Valet - Bomber (Norm) | Valet WBL Multiplier |
|---:|---|---|---:|---:|
| **L1** | `48.5 / 42.7` | `57.4 / 55.6` | `+8.9` | `1.00x` |
| **L5** | `53.1 / 44.9` | `65.4 / 61.1` | `+12.3` | `1.40x` |
| **L8** | `54.4 / 46.9` | `65.8 / 62.3` | `+11.4` | `1.65x` |
| **L12** | `61.4 / 54.0` | `72.4 / 65.3` | `+11.1` | `1.90x` |
| **L16** | `63.8 / 57.0` | `70.0 / 67.7` | `+6.2` | `1.73x` |
| **L20** | `62.4 / 57.2` | `65.0 / 63.0` | `+2.7` | `1.53x` |

## 4. Key Career-Curve Findings & Pre-20 Soft Caps

1. **Reach Trip Fighter Hits the Sharpest Martial Soft Cap:** Trip lockdown drops as CR 16-20 Bestiary monsters reach `51.5%` to `68.1%` Huge+ size and `38.1%` to `63.8%` flight prevalence.
2. **Pure Archer Ranger Resists Late Martial Decay:** Longbow range plus `Clustered Shots` and `Improved Precise Shot` bypasses the CR 16-20 flying engagement tax that drags ground melee.
3. **Unchained Rogue Shows Dual Bookend Friction:** Lack of Dex-to-damage before Level 3 creates early drag, while 3/4 BAB iteratives and melee positioning flatten its L16-L20 curve.
4. **Cave Ooze Druid Solves Its Own Melee Cap:** `UMonk 1 + Boon Companion` erases the Level 1-5 trough. When Ooze Vital Strike hits its BAB `+15` cap at Level 16, 9th-level Druid spells (`Shapechange`, `Foresight`, `Polar Midnight`) carry it to an apex Level 20 finish.
5. **Gnome Illusionist Pivots Around True Seeing:** Pure visual figments face `42.6%` True Seeing and `63.8%` anti-illusion senses at CR 20. `Solid Shadows` shifts play to `80%` Greater Shadow Conjuration at L16 and `100%`-real `Shades` at L20.
6. **Alchemist Divergence Opens at Level 8:** Paced Standard Bomber stays steady and low-burn across all 20 levels. Valet Potion Master breaks out once `Master Craftsman + Craft Wondrous Item + Alchemical Allocation` unlock ~1.8x-2.0x WBL leverage, though 6th-level extracts and CR 20 True Seeing cap its late ceiling below 9th-level casters.

## 5. Level 1-20 Tier Inversion Matrix (20 Iconic Spells, Feats & Items)

Numeric scores (`0-100`) derive from empirical CR-tier Bestiary distributions and WBL share. Tiers map as `S >= 85`, `A >= 70`, `B >= 55`, `C >= 40`, `D >= 25`, `F < 25`, and `N/A` when locked or unaffordable.

| Option | Type | L1 | L5 | L8 | L12 | L16 | L20 | Net Shift | Pattern | Empirical Driver |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| **Color Spray** | `spell` | **S** (89) | **F** (12) | **F** (10) | **F** (10) | **F** (8) | **F** (6) | `-83.0` | `DOWNWARD_INVERSION` | HD-capped cone stun: Bestiary HD <= 2 collapses from 83.2% (CR 1) to 1.6% (CR 5) and 0.0% (CR 16+). |
| **Sleep** | `spell` | **S** (87) | **F** (9) | **F** (6) | **F** (5) | **F** (4) | **F** (2) | `-85.2` | `DOWNWARD_INVERSION` | Hard 4-HD total cap: affects 100.0% of CR 1 creatures (before mind-immunities) but only 7.2% at CR 5 and 0.0% at CR 20. |
| **Silent Image** | `spell` | **A** (82) | **S** (88) | **S** (86) | **A** (77) | **B** (63) | **D** (36) | `-45.5` | `DOWNWARD_INVERSION` | Action-tax figment LOS blocker peaking L5-L8; decays at L16-L20 as True Seeing (42.6%) and Blindsight/Tremorsense (63.8%) proliferate. |
| **Haste** | `spell` | `N/A` | **S** (93) | **S** (93) | **S** (95) | **S** (95) | **S** (95) | `+2.0` | `STABLE_APEX` | 3rd-level party force multiplier (+1 full-BAB attack/ally, +1 AC/Ref, +30 ft speed) that stays S-tier from unlock at L5 through L20. |
| **Alchemical Allocation** | `spell` | `N/A` | **B** (62) | **A** (81) | **S** (94) | **S** (96) | **S** (95) | `+33.0` | `UPWARD_INVERSION` | 2nd-level extract recycling CL 10-20 master potions/elixirs; modest at L5 WBL (10.5k) before exploding into S-tier WBL multiplication at L8-L20. |
| **Shadow Conjuration (to Greater/Shades)** | `spell` | `N/A` | `N/A` | **B** (64) | **A** (79) | **S** (91) | **S** (95) | `+31.0` | `UPWARD_INVERSION` | Starts modest at 20% base reality (L8), scales through Solid Shadows 40% (L12) and Greater 80% (L16) to 100%-real Shades at L20. |
| **Wall of Stone** | `spell` | `N/A` | `N/A` | `N/A` | **S** (90) | **S** (92) | **S** (95) | `+5.4` | `STABLE_APEX` | SR: No, zero-save battlefield splitter; grows even stronger from L12 to L20 as Bestiary SR prevalence surges from 33.3% to 83.0%. |
| **True Seeing** | `spell` | `N/A` | `N/A` | `N/A` | **A** (83) | **S** (90) | **S** (98) | `+15.0` | `UPWARD_INVERSION` | Mandatory counterplay climbing from A-tier at L12 to S-tier at L16-L20 as Bestiary Invisibility/Illusion threats (30.7%-34.0%) and enemy spellcasting (68.7%->87.2%) surge. |
| **Mind Blank** | `spell` | `N/A` | `N/A` | `N/A` | `N/A` | **S** (92) | **S** (100) | `+8.1` | `STABLE_APEX` | 24-hour blanket immunity to mind-affecting & divinations; reaches apex S-tier as Compulsion threats climb to 35.1% (CR 16) and 55.3% (CR 20). |
| **Toughness** | `feat` | **S** (92) | **C** (53) | **C** (49) | **C** (44) | **D** (38) | **D** (32) | `-60.3` | `DOWNWARD_INVERSION` | Adds +27% total HP at L1 (+3 HP vs 7.0 CR 1 dmg, preventing instant-kill crits) but shrinks to <9% HP (+20 vs 130.0 CR 20 dmg) while feat-slot opportunity cost grows. |
| **Power Attack** | `feat` | **A** (81) | **S** (90) | **S** (92) | **S** (91) | **S** (88) | **A** (84) | `+3.0` | `STABLE_APEX` | Universal 2H/natural melee DPR engine across all tiers; peaks L5-L12 before high CR 20 AC (36.5) slightly taxes late-iterative penalties. |
| **Rapid Shot** | `feat` | **B** (63) | **A** (82) | **S** (90) | **S** (93) | **S** (94) | **S** (92) | `+29.0` | `UPWARD_INVERSION` | Early -2 penalty bites at L1 (+4 base attack vs AC 14.2), then climbs into S-tier L8-L20 once paired with Manyshot, Clustered Shots, and high Dex. |
| **Weapon Finesse** | `feat` | **A** (76) | **A** (73) | **B** (62) | **B** (56) | **C** (48) | **C** (44) | `-32.0` | `DOWNWARD_INVERSION` | Crucial early Dex accuracy gateway at L1-L5 (1PP feat tax); becomes a pure prerequisite tax by L16-L20 as class/spell scaling dominates. |
| **Effortless Trickery** | `feat` | **A** (80) | **S** (91) | **S** (92) | **S** (87) | **A** (75) | **B** (58) | `-22.0` | `DOWNWARD_INVERSION` | Swift-action illusion concentration excels L1-L12 (dual figments + Threatening Illusion); softens at L16-L20 as True Seeing reaches 42.6%. |
| **Solid Shadows** | `feat` | `N/A` | `N/A` | **B** (58) | **A** (79) | **S** (90) | **S** (94) | `+36.0` | `UPWARD_INVERSION` | +20% shadow reality (+1 metamagic): barely usable at L8, jumps to A-tier at L12 (40% Shadow Conjuration) and S-tier at L16-L20 (80%-100% reality). |
| **Wand of Cure Light Wounds** | `item` | `N/A` | **S** (95) | **S** (89) | **A** (72) | **C** (48) | **D** (31) | `-64.0` | `DOWNWARD_INVERSION` | At 750 gp (7.1% L5 WBL), solves all downtime healing L5-L8; collapses by L16-L20 where 5.5 HP/charge requires 40+ rounds vs 220+ HP pools. |
| **Cloak of Resistance (+1 to +5)** | `item` | `N/A` | **A** (83) | **S** (86) | **S** (92) | **S** (94) | **S** (97) | `+14.0` | `UPWARD_INVERSION` | Cheapest universal Big-Six save scaler; climbs from A-tier at L5 (38.8% enemy casting) to mandatory S-tier at L8-L20 (87.2% casting, DC 27). |
| **Metamagic Rod, Lesser Extend** | `item` | `N/A` | **A** (80) | **S** (90) | **S** (88) | **A** (74) | **B** (63) | `-17.0` | `PEAK_MID_INVERSION` | 3,000 gp rod peaking L8-L12 (9.1%->2.8% WBL) by solving cross-room 4h-12h Barkskin/Mage Armor/Haste clocks; tapers at L20 due to <= 3rd-lvl cap. |
| **Boots of Speed** | `item` | `N/A` | `N/A` | **B** (68) | **S** (89) | **S** (91) | **A** (81) | `+13.0` | `PEAK_MID_INVERSION` | 12,000 gp free-action Haste: steep 36.4% WBL bite at L8, peaks S-tier L12-L16 (11.1%->3.8% WBL), slightly eased at L20 by party Haste/Quicken. |
| **Headband of Mental Stat +6** | `item` | `N/A` | `N/A` | `N/A` | **A** (78) | **S** (93) | **S** (96) | `+18.0` | `UPWARD_INVERSION` | 36,000 gp apex stat booster: unaffordable/over-cap before L12, heavy 33.3% WBL stretch at L12, then effortless S-tier mandatory DC/slot anchor at L16-L20 (4.1% WBL). |

### Biggest Downward Inversions (Early Kings That Collapse)

- **Sleep** (`spell`): `L1 S (87.0) -> L20 F (1.8)` (`-85.2` pts)
- **Color Spray** (`spell`): `L1 S (88.8) -> L20 F (5.8)` (`-83.0` pts)
- **Wand of Cure Light Wounds** (`item`): `L5 S (95.0) -> L20 D (31.0)` (`-64.0` pts)
- **Toughness** (`feat`): `L1 S (91.8) -> L20 D (31.5)` (`-60.3` pts)
- **Silent Image** (`spell`): `L1 A (82.0) -> L20 D (36.5)` (`-45.5` pts)

### Biggest Upward Inversions (Late-Game Power Explosions)

- **Solid Shadows** (`feat`): `L8 B (58.0) -> L20 S (94.0)` (`+36.0` pts)
- **Alchemical Allocation** (`spell`): `L5 B (62.0) -> L20 S (95.0)` (`+33.0` pts)
- **Shadow Conjuration (to Greater/Shades)** (`spell`): `L8 B (64.0) -> L20 S (95.0)` (`+31.0` pts)
- **Rapid Shot** (`feat`): `L1 B (63.0) -> L20 S (92.0)` (`+29.0` pts)
- **Headband of Mental Stat +6** (`item`): `L12 A (78.0) -> L20 S (96.0)` (`+18.0` pts)

## 6. Output Artifacts

- Machine-readable dataset: [pf1_career_curves_1_to_20.json](pf1_career_curves_1_to_20.json)
- Source engine: [career_curves.py](../pf1_sys/career_curves.py)
- Automated regression suite: [test_career_curves.py](../tests/test_career_curves.py)
