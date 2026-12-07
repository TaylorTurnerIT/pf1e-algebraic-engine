# PF1e Cross-Bound Power Analysis: Items, Feats, and Class Abilities

This report compares Pathfinder 1e items (`33`), feats (`55`), and class abilities, spells, traits, and dips (`41`) across three empirical power bounds (`129` total analyzed entries):

- **Lower Bound:** Undertuned 15-point-buy roguelike parties (`0%` 3-Act clear), `UNDERPOWERED_TRAP` anchors (`Fast Bombs` `39.3`, `Franken-Dip` `36.3`), and bottom-quartile MAP-Elites cells (`< 50` Normal Day index).
- **Middle Bound (Standard 30):** `30` single-class Level 12 Paizo 1PP builds in [INDEX.md](../builds/standard_30/INDEX.md) (`20-point-buy`, `<= 108,000 gp` WBL, `30/30` Z3 `PROVEN_LEGAL`, Lean 4 `v1.3.0`, AMF legal, `HEALTHY_TABLE_VIABLE`, Normal Day `47.37`–`62.75`, median `58.77`, mean `56.38`).
- **Upper Bound:** `14,352,000` cumulative CEGAR QD search evaluations (`7,176,500` Paizo 1PP + `7,175,500` EitR 2021, `610` MAP-Elites cells, Top-50 Hall of Fame, Top-50 Healthy Workhorses), certified high-op anchors (`builds/entries/`), and `360` multi-fight 3-Act roguelike campaigns.

> `original_book_verified: false` across all data sources and findings because printed Paizo sourcebooks are not on disk.

## 1. Unified 6-Tier Taxonomy Across All 129 Entries

| Power Tier | Items (`33`) | Feats (`55`) | Abilities, Spells, Traits & Dips (`41`) | Total |
|---|---:|---:|---:|---:|
| **Universally Great (All Bounds)** | 8 | 10 | 11 | **29** |
| **Floor-Raising & Middle-Bound Heroes** | 8 | 10 | 10 | **28** |
| **Ceiling-Breaking Upper Enablers** | 3 | 11 | 5 | **19** |
| **Situational / Chassis-Specific Powerhouses** | 10 | 16 | 9 | **35** |
| **Pacing / Regime Traps (Short-Day Stars, Crawl Burnouts)** | 2 | 2 | 3 | **7** |
| **Universally Bad / Trap Options** | 2 | 6 | 3 | **11** |

## 2. Tier-by-Tier Breakdown

### Universally Great (All Bounds)
- **Items (8):** Cloak of Resistance (+3/+4/+5), Belt of Physical Stat (+2/+4/+6 Single-Stat), Headband of Mental Stat (+2/+4/+6 & Mental Prowess), Pure Weapon Enhancement (+1 to +5 Scaling & DR Bypass), Armor & Shield Enhancement (Mithral / Full Plate / Buckler), Ring of Protection (+1/+2/+3), Boots of Speed, Dusty Rose Prism Ioun Stone (Standard & Cracked)
- **Feats (10):** Power Attack (EitR: Risky Strike), Deadly Aim (EitR: Risky Strike), Weapon Focus, Improved Critical, Combat Reflexes, Precise Shot (1PP vs EitR 2021), Rapid Shot, Clustered Shots, Improved Initiative, Iron Will
- **Abilities / Spells / Traits / Dips (11):** Animal Companion (Druid / Ranger / Hunter + Boon Companion), Weapon Training (Fighter + Gloves of Dueling), Smite Evil & Divine Grace (Paladin 12 / Oath of Vengeance), Inspire Courage (Bard + Dervish Sikke + Discordant Voice), Eidolon (Unchained Summoner Multibody Chassis), Haste & Blessing of Fervor (Party Action-Economy Accelerators), Mirror Image, Blur & Displacement (Concealment & Miss-Chance Stack), Dispel Magic & Greater Dispel Magic (Buff-Strip Counterplay), Barkskin & Mage Armor (Cross-Room 10-min/lvl & Hour/lvl Buff Clocks), Glitterdust, Web & Wall of Stone (SR-Bypassing Battlefield Control), Reactionary (+2 Trait Bonus to Initiative)

### Floor-Raising & Middle-Bound Heroes
- **Items (8):** Belt of Physical Might (+4 Dual-Stat, 40,000 gp), Celestial Armor, Amulet of Natural Armor (+1/+2/+3), Metamagic Rod, Lesser Extend, Handy Haversack, Winged Boots (Flight Items), Pearls of Power / Runestones of Power, Wand of Cure Light Wounds (50 charges)
- **Feats (10):** Furious Focus, Lunge, Improved Precise Shot, Toughness (Lower vs Middle vs Upper Bound), Shield Focus (1PP vs EitR 2021), Spell Focus / Greater Spell Focus, Spell Penetration, Boon Companion, Selective Channeling, Lingering Performance
- **Abilities / Spells / Traits / Dips (10):** Wild Shape (Standard Beast & Elemental Forms), Unchained Monk 12 Chassis (Wis-to-AC + Flying Kick + Full-BAB Flurry), Rage & Superstition (Barbarian 12 / Invulnerable Rager), Bane & Judgment (Inquisitor / Sanctified Slayer), Fervor Swift Self-Buff (Warpriest), Paced Standard Bombs (1-2 Touch-AC Bombs/Round + Debuff Discoveries), Sneak Attack & Debilitating Injury (Unchained Rogue / Slayer / Vivisectionist), Studied Target (Slayer / Sanctified Slayer), Witch & Shaman Hexes (Slumber / Evil Eye / Cackle-Chant / Misfortune), Channel Energy, Lay on Hands & Life Link (In-Combat Triage & Recovery)

### Ceiling-Breaking Upper Enablers
- **Items (3):** Boro Beads (1st/2nd-Level Extract Recovery), Alchemical Allocation Reusable Master Potion Vault (CL 10-20 Potions/Elixirs), Sipping Jacket
- **Feats (11):** Greater Weapon Focus, Weapon Specialization (incl. Greater Weapon Specialization), Spring Attack / Spring-Heeled Style / Spring-Heeled Reaping, Manyshot, Fencing Grace (and Dervish Dance Dex-to-Damage), Noble Scion (Scion of War), Fey Foundling, Empower Spell (incl. Intensified Spell Compression), Persistent Spell, Craft Wondrous Item, Master Craftsman
- **Abilities / Spells / Traits / Dips (5):** Paladin 2 Dip (Divine Grace Cross-Class Splashing), Opportune Parry & Riposte (Swashbuckler 12 / Inspired Blade), Alchemical Allocation (2nd-Level Extract Reusable Potion Engine), Accelerated Drinker (Move-Action Combat Potion Economy), Hedge Magician (+ Craft Wondrous Item / Valet Familiar Crafting Engine)

### Situational / Chassis-Specific Powerhouses
- **Items (10):** Weapon Special Abilities (Keen / Furious / Holy / Corrosive), Metamagic Rod, Lesser Empower / Persistent / Reach, Gloves of Dueling, Bane Baldric, Dervish Sikke, Monk's Robe, Bracers of Armor (Unarmored & Melded Polymorph/Wild Shape), Wild Armor (+1 Wild Dragonhide Breastplate), Amulet of Mighty Fists, Corset of Dire Witchcraft & Cackling Hag's Blouse
- **Feats (16):** Piranha Strike, Cornugon Smash (and Shatter Defenses Chain), Dodge (1PP vs EitR 2021), Point-Blank Shot (1PP Tax vs EitR Optional Scaler), Two-Weapon Fighting / ITWF / GTWF (1PP vs EitR 2021), Weapon Finesse (1PP vs EitR 2021), Vital Strike / Improved Vital Strike (1PP vs EitR Savage Charge), Improved Trip (1PP vs EitR Deft Maneuvers), Improved Grapple (1PP vs EitR Unarmed Combatant / Powerful Maneuvers), Twist Away, Raging Vitality, Natural Spell, Augment Summoning, Discordant Voice, Accomplished Sneak Attacker, Teamwork Feats (Outflank / Pack Flanking / Paired Opportunists)
- **Abilities / Spells / Traits / Dips (9):** Cave Druid Ooze Wild Shape (Archetype + Unchained Monk 1 Pairing), Swashbuckler 1 Dip (Standalone Cross-Class Splash), Unarmored Stat-to-AC Dip (Unchained Monk 1 WIS-AC vs. Scaled Fist 1 CHA-AC), Fighter 1 / Fighter 2 Dip (Bonus Combat Feats & Heavy Armor Proficiency), Spell Combat & Spellstrike (Magus / Kensai), Kinetic Burn & Gather Power (Kineticist), Strong Jaw (Double Effective Size Dice for Natural Attacks), Fate's Favored (+ Half-Orc Sacred Tattoo / Divine Favor Synergy), Magical Lineage + Wayang Spellhunter (Dual-Trait -2 Metamagic Compression)

### Pacing / Regime Traps (Short-Day Stars, Crawl Burnouts)
- **Items (2):** Metamagic Rod, Lesser Quicken, One-Shot Combat Potion Spam (Burnable Displacement / Haste / Shield of Faith)
- **Feats (2):** Quicken Spell, Extra Bombs
- **Abilities / Spells / Traits / Dips (3):** Mutagen Dip (Alchemist 1-2 10-min/lvl Clock vs. Full Alchemist), Fast Bombs Nova (5-6 Bombs/Round TWF + Rapid Shot), Barbarian 1 Dip (4+Con Rounds/Day Rage Splash)

### Universally Bad / Trap Options
- **Items (2):** Jingasa of the Fortunate Soldier (Post-2016 Errata), Single-Slot Over-Investment & BonusLedger Overlap Traps (>50% WBL, Belt +6 / Ring +3 Cascades, Barkskin/SoF/Animal Focus Collisions)
- **Feats (6):** Cleave / Power Cleave, Mobility (1PP vs EitR 2021), Double Slice, Combat Expertise (1PP Tax vs EitR Defensive Stance), Alertness, Skill Focus (Combat Use)
- **Abilities / Spells / Traits / Dips (3):** One-Shot Combat Potion Spam (Non-AA Gold-Bleed Strategy), Unchained Rogue 3 Dip (Multiclass Finesse-Training Splash), 11-Class Multiclass Save-Dip Stacking (Franken-Save Monoculture)

## 3. Top 10 Cross-Bound Empirical Findings

1. **Level 12 Quadratic WBL Cliff:** In fixed `108,000 gp` WBL, pushing `Ring + Amulet` from `+2` to `+3` drops Upper QD Normal Power Index by `-3.75`, and pushing a martial `Belt` from `+4` to `+6` drops Upper Normal by `-4.09`. Even the final `+4 -> +5` step of `Cloak of Resistance` (`+0.085` per `1k gp`) beats `Ring +2 -> +3` (`+0.061` per `1k gp`) by `38%`.
2. **40,000 gp Dual-Stat Belt Substitution:** Across `9` Standard-30 martials wearing a `40k` dual-stat Belt + `9k` Cloak `+3`, switching to a `16k` single-stat Belt `+4` + `25k` Cloak `+5` raises mean Normal Power Index by `+0.12` while leaving `8,000 gp` unspent.
3. **21.3-Point Consumable Economy Chasm:** Reusable master potions via `Alchemical Allocation` add `+12.49` Upper Normal (`+13.57` on Certified Champions, `#1` DNA driver `+5.41` 1PP / `+4.19` EitR), whereas non-AA one-shot potion spam drops Upper Normal by `-8.81` and flags `134/134` builds as `GOLD_BLEED_BURNER`.
4. **Cross-Room Buff Clocks Drive Multi-Fight Survival:** In paired live roguelike ablations on `role_balanced_4`, stripping cross-room `Barkskin` and `Mage Armor` collapses 3-Act clear rate from `50%` to `0%` (`-50 pp`). Stripping `Dispel Magic` drops clear rate from `50%` to `30%` (`-20 pp`).
5. **EitR 2021 Flips the Melee Ceiling:** Free `Risky Strike` on Rapiers lifts `Fencing Grace` Swashbucklers from `14%` Hall of Fame (`0%` Workhorses) in 1PP to `100%` of both in EitR (`73.30` PI). `Savage Charge` flips `Improved Vital Strike + Spring Attack` from a `-9.81` 1PP weapon trap to a `+5.03` EitR flagship.
6. **Second-Order EitR Crafting Boom:** Removing 1PP combat feat taxes frees slots for `Master Craftsman` (`-0.76` 1PP -> `+0.89` EitR DNA delta; `40% -> 88%` Healthy Workhorses) and `Craft Wondrous Item` (`42% -> 76%` Healthy Workhorses).
7. **Endurance Splits Standard 30 into Two Regimes:** The `22` Standard-30 `ALL_DAY_WORKHORSE` builds average `59.18 / 59.00 / 58.57` (`0.61` pt drop), while the `8` full 9th-level casters average `52.98 / 49.16 / 43.01` (`9.97` pt drop). Paced Standard Bombs (`52.9 / 47.4`) beats Fast Bombs Nova (`39.3 / 35.8`) by `+13.6` Normal and `+11.6` Crawl PI.
8. **Simpson's Paradox & Execution Cliffs:** Raw archive deltas make `Natural Spell` (`-6.69`) and `Cave Druid` (`-10.23`) look bad because naive unoptimized genomes fail without synergy, yet live ablation gives `Natural Spell` `+2.80` and properly assembled `Cave Ooze Druid` reaches `69.3` PI (`+13.6` jump).
9. **Bimodal Multiclass Dips:** High-synergy 1–2 level dips deliver `+2.0` to `+7.2` PI (`Paladin 2` on Oracle `+7.17` and Swashbuckler `+5.31`, `Fighter 2` on Barbarian `+3.33`), while mismatched dips crater builds (`Unchained Rogue 3` `-7.45 / -6.93`, `Scaled Fist 1` on armored martials `-6.61` to `-7.21`).
10. **BonusLedger & Errata Traps Inside Normal Play:** Seven of the 30 Standard builds contained real table overlap or errata traps (`Amulet of Natural Armor` shadowed by `Barkskin` in 5 builds, post-2016 errata `Jingasa` giving `+0.00` AC on `std_15`, `AoMF +1` shadowed by `Greater Magic Fang` on `std_27`, and `Piranha Strike` losing `-7.64` DPR if left on during 6d6 Rogue Sneak Attack).

## 4. Source Data Files

- Standard 30 Registry & Sheets Index: [registry.json](../builds/standard_30/registry.json), [INDEX.md](../builds/standard_30/INDEX.md)
- Items & WBL Economy Data (`33` entries): [items_analysis.json](cross_bound/items_analysis.json)
- Feats 1PP & EitR Data (`55` entries): [feats_analysis.json](cross_bound/feats_analysis.json)
- Abilities, Spells, Traits & Dips Data (`41` entries): [abilities_analysis.json](cross_bound/abilities_analysis.json)
- 360-Campaign Roguelike Benchmark: [pf1_roguelike_benchmark_report.json](pf1_roguelike_benchmark_report.json)
