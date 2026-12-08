# PF1e Standard 30 + Gnome Illusionist Build Audit Report

This report audits all 30 Standard Table builds (`builds/standard_30/entries/*.json`) plus the custom Gnome Illusionist Tactician (`builds/custom/custom_01_gnome_illusionist_tactician.json`) using `pf1_sys/build_auditor.py` and `scripts/audit_build_cli.py --audit-standard-30`.

- **Provenance:** `original_book_verified: false` (verified against local Rules-IR v3.4.0 catalog, Z3 67 axioms, and `BonusLedger`).
- **Sheets Audited:** `31` (`30` Standard Table builds + `1` Gnome Illusionist Tactician)
- **Formal RAW Legality:** Z3 `PROVEN_LEGAL` `31/31` | AMF No-Gear Legal `31/31` | WBL & Half-WBL Cap `31/31`
- **BonusLedger Overlaps & Traps:** `43` total diagnostic findings across `22/31` sheets (`190,000 gp` estimated recoverable WBL)
- **Paizo 1PP vs EitR 2021:** `22/31` sheets fail raw EitR due to 1PP tax feats or inverted `Point-Blank Shot` ordering; `30/31` pass live Z3 after automated EitR migration, freeing `24` guaranteed feat slots (+`7` optional PBS/Piranha slots)
- **Legality-Verified Upgrade Prescriptions:** `74` live Z3-verified upgrades across `31/31` sheets

## Diagnostic Finding Taxonomy Across All 31 Sheets

| Finding Code | Sheets Affected | Example Build IDs |
|---|---:|---|
| `LOW_CLOAK_OF_RESISTANCE` | `15` | `std_01_fighter_greatsword_2h`, `std_02_fighter_reach_trip`, `std_03_fighter_sword_and_board`, `std_04_barbarian_invulnerable_rager`, `std_05_paladin_2h_smiter`, `std_06_cavalier_gendarme_charger` (+9 more) |
| `DUAL_BELT_LOW_CLOAK` | `9` | `std_01_fighter_greatsword_2h`, `std_02_fighter_reach_trip`, `std_04_barbarian_invulnerable_rager`, `std_05_paladin_2h_smiter`, `std_06_cavalier_gendarme_charger`, `std_07_ranger_switch_hitter` (+3 more) |
| `MISSING_BOOTS_OF_SPEED` | `8` | `std_02_fighter_reach_trip`, `std_07_ranger_switch_hitter`, `std_08_ranger_pure_archer`, `std_09_slayer_twf_kukri`, `std_10_urogue_twf_finesse`, `std_11_umonk_flying_kick_striker` (+2 more) |
| `AONA_BARKSKIN_OVERLAP` | `5` | `std_07_ranger_switch_hitter`, `std_15_alchemist_standard_bomber`, `std_23_usummoner_biped_eidolon`, `std_29_shaman_spirit_support`, `std_30_hunter_pack_flanker` |
| `AOMF_GMF_OVERLAP` | `1` | `std_27_druid_wildshape_companion` |
| `HUNTER_ANIMAL_FOCUS_BELT_OVERLAP` | `1` | `std_30_hunter_pack_flanker` |
| `JINGASA_ERRATA_2016` | `1` | `std_15_alchemist_standard_bomber` |
| `PIRANHA_STRIKE_HIGH_SA_ROGUE` | `1` | `std_10_urogue_twf_finesse` |
| `QUADRATIC_WBL_QUICKEN_ROD` | `1` | `std_19_wizard_conjurer_controller` |
| `RING_SHIELD_OF_FAITH_OVERLAP` | `1` | `std_17_warpriest_fervor_2h` |

## Highest-Impact Z3-Verified Upgrades (Top 15 by Normal PI Delta)

| Rank | Build | Recommended Z3-Verified Swap | GP Delta | Normal PI Delta | New PI |
|---:|---|---|---:|---:|---:|
| 1 | `std_07_ranger_switch_hitter` | Swap 40k Dual Belt -> Belt of Incredible Dexterity +4 (16k) + Boots of Speed (12k) + Cloak +4 | `-5,000 gp` | `+3.01` | `61.78` |
| 2 | `std_19_wizard_conjurer_controller` | Replace Lesser Quicken Rod (35k) -> Cloak +5 + Belt Con +4 + Dusty Rose Prism + Lesser Persistent Rod | `+0 gp` | `+2.17` | `50.63` |
| 3 | `std_08_ranger_pure_archer` | Swap 40k Dual Belt -> Belt of Incredible Dexterity +4 (16k) + Boots of Speed (12k) + Cloak +4 | `-5,000 gp` | `+1.68` | `62.37` |
| 4 | `std_15_alchemist_standard_bomber` | Purge Jingasa + Barkskin-shadowed AoNA -> Cloak +5 + Dusty Rose Prism + Cracked DRP | `+1,500 gp` | `+1.54` | `54.41` |
| 5 | `std_02_fighter_reach_trip` | Swap 40k Dual Belt -> Belt of Giant Strength +4 (16k) + Boots of Speed (12k) + Cloak +4 | `-10,500 gp` | `+1.38` | `60.91` |
| 6 | `custom_01_gnome_illusionist_tactician` | Consolidate Metamagic Rod, Reach, Lesser, Metamagic Rod, Bouncing, Lesser, Pearl of Power (2nd) x2, Pearl of Power (3rd) -> Headband of Vast Intelligence +6 | `-3,000 gp` | `+1.32` | `48.84` |
| 7 | `std_01_fighter_greatsword_2h` | Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) | `-8,000 gp` | `+1.19` | `61.47` |
| 8 | `std_11_umonk_flying_kick_striker` | Step Bracers of Armor +5 -> +3 -> Boots of Speed (12k) + Cracked Pale Green Prism (4k) | `+0 gp` | `+1.18` | `63.93` |
| 9 | `std_06_cavalier_gendarme_charger` | Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) | `-8,000 gp` | `+1.12` | `59.97` |
| 10 | `std_09_slayer_twf_kukri` | Swap 40k Dual Belt -> Belt of Giant Strength +4 (16k) + Boots of Speed (12k) + Cloak +4 | `-5,000 gp` | `+1.09` | `61.07` |
| 11 | `std_18_bloodrager_arcane_reach` | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) | `-2,000 gp` | `+1.03` | `62.98` |
| 12 | `std_30_hunter_pack_flanker` | Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) | `-3,000 gp` | `+0.95` | `60.18` |
| 13 | `std_27_druid_wildshape_companion` | Downgrade AoMF to pure Frost (4k) -> Cloak of Resistance +5 + Cracked DRP | `-2,500 gp` | `+0.85` | `56.97` |
| 14 | `std_03_fighter_sword_and_board` | Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) | `+4,000 gp` | `+0.74` | `61.79` |
| 15 | `std_28_oracle_life_healer` | Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) | `+4,000 gp` | `+0.74` | `49.75` |

## Master 31-Sheet Audit Summary

| # | Build ID | Role | WBL (gp) | Norm PI (Pct) | Z3 / AMF | Traps | EitR Freed (+Opt) | Top Verified Upgrade (GP / PI Delta) |
|---:|---|---|---:|---|---|---:|---|---|
| 1 | `std_01_fighter_greatsword_2h` | `frontliner` | `108,000` | `60.28` (`72%`) | `PASS` / `OK` | `2` | `1` (+`0`) | Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) (`-8,000 gp`, `+1.19` PI) |
| 2 | `std_02_fighter_reach_trip` | `tank` | `105,459` | `59.53` (`62%`) | `PASS` / `OK` | `3` | `2` (+`0`) | Swap 40k Dual Belt -> Belt of Giant Strength +4 (16k) + Boots of Speed (12k) + Cloak +4 (`-10,500 gp`, `+1.38` PI) |
| 3 | `std_03_fighter_sword_and_board` | `tank` | `102,132` | `61.05` (`78%`) | `PASS` / `OK` | `1` | `1` (+`0`) | Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) (`+4,000 gp`, `+0.74` PI) |
| 4 | `std_04_barbarian_invulnerable_rager` | `frontliner` | `105,575` | `61.90` (`88%`) | `PASS` / `OK` | `2` | `1` (+`0`) | Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) (`-8,000 gp`, `+0.47` PI) |
| 5 | `std_05_paladin_2h_smiter` | `tank` | `106,000` | `58.53` (`48%`) | `PASS` / `OK` | `2` | `1` (+`0`) | Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) (`-8,000 gp`, `+0.21` PI) |
| 6 | `std_06_cavalier_gendarme_charger` | `frontliner` | `107,625` | `58.85` (`55%`) | `PASS` / `OK` | `2` | `1` (+`0`) | Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) (`-8,000 gp`, `+1.12` PI) |
| 7 | `std_07_ranger_switch_hitter` | `ranged` | `107,750` | `58.77` (`52%`) | `PASS` / `OK` | `4` | `2` (+`1`) PBS-inv | Swap 40k Dual Belt -> Belt of Incredible Dexterity +4 (16k) + Boots of Speed (12k) + Cloak +4 (`-5,000 gp`, `+3.01` PI) |
| 8 | `std_08_ranger_pure_archer` | `ranged` | `107,800` | `60.69` (`75%`) | `PASS` / `OK` | `3` | `1` (+`1`) PBS-inv | Swap 40k Dual Belt -> Belt of Incredible Dexterity +4 (16k) + Boots of Speed (12k) + Cloak +4 (`-5,000 gp`, `+1.68` PI) |
| 9 | `std_09_slayer_twf_kukri` | `flanker` | `106,716` | `59.98` (`68%`) | `PASS` / `OK` | `3` | `1` (+`0`) | Swap 40k Dual Belt -> Belt of Giant Strength +4 (16k) + Boots of Speed (12k) + Cloak +4 (`-5,000 gp`, `+1.09` PI) |
| 10 | `std_10_urogue_twf_finesse` | `flanker` | `107,220` | `59.88` (`65%`) | `PASS` / `OK` | `2` | `0` (+`1`) | Swap Piranha Strike -> Toughness (+12 HP, 0 gp) (`+0 gp`, `+0.52` PI) |
| 11 | `std_11_umonk_flying_kick_striker` | `frontliner` | `108,000` | `62.75` (`98%`) | `PASS` / `OK` | `2` | `2` (+`0`) | Step Bracers of Armor +5 -> +3 -> Boots of Speed (12k) + Cracked Pale Green Prism (4k) (`+0 gp`, `+1.18` PI) |
| 12 | `std_12_swashbuckler_rapier` | `frontliner` | `99,925` | `61.52` (`85%`) | `PASS` / `OK` | `2` | `1` (+`0`) | Upgrade Cloak of Resistance +3 -> +4 (+7,000 gp) (`+7,000 gp`, `+0.73` PI) |
| 13 | `std_13_magus_shocking_scimitar` | `frontliner` | `106,415` | `57.54` (`45%`) | `PASS` / `OK` | `1` | `1` (+`0`) | Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) (`+500 gp`, `+0.07` PI) |
| 14 | `std_14_inquisitor_archer_bane` | `ranged` | `106,300` | `62.33` (`95%`) | `PASS` / `OK` | `1` | `1` (+`1`) PBS-inv | Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) (`+500 gp`, `+0.07` PI) |
| 15 | `std_15_alchemist_standard_bomber` | `ranged` | `97,975` | `52.87` (`32%`) | `PASS` / `OK` | `2` | `0` (+`1`) PBS-inv | Purge Jingasa + Barkskin-shadowed AoNA -> Cloak +5 + Dusty Rose Prism + Cracked DRP (`+1,500 gp`, `+1.54` PI) |
| 16 | `std_16_bard_support_archer` | `support` | `107,475` | `55.92` (`38%`) | `PASS` / `OK` | `0` | `1` (+`1`) PBS-inv | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+0.30` PI) |
| 17 | `std_17_warpriest_fervor_2h` | `frontliner` | `105,025` | `61.19` (`82%`) | `PASS` / `OK` | `2` | `1` (+`0`) | Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) (`+500 gp`, `+0.11` PI) |
| 18 | `std_18_bloodrager_arcane_reach` | `frontliner` | `104,513` | `61.95` (`92%`) | `PASS` / `OK` | `0` | `1` (+`0`) | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+1.03` PI) |
| 19 | `std_19_wizard_conjurer_controller` | `controller` | `107,500` | `48.46` (`12%`) | `PASS` / `OK` | `1` | `0` (+`0`) | Replace Lesser Quicken Rod (35k) -> Cloak +5 + Belt Con +4 + Dusty Rose Prism + Lesser Persistent Rod (`+0 gp`, `+2.17` PI) |
| 20 | `std_20_sorcerer_draconic_blaster` | `controller` | `108,000` | `48.19` (`5%`) | `PASS` / `OK` | `0` | `0` (+`0`) | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+0.34` PI) |
| 21 | `std_21_witch_slumber_hexer` | `controller` | `108,000` | `47.37` (`2%`) | `PASS` / `OK` | `0` | `0` (+`0`) | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+0.68` PI) |
| 22 | `std_22_arcanist_quick_study` | `controller` | `108,000` | `48.44` (`8%`) | `PASS` / `OK` | `0` | `0` (+`0`) | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+0.46` PI) |
| 23 | `std_23_usummoner_biped_eidolon` | `support` | `107,700` | `52.51` (`28%`) | `PASS` / `OK` | `1` | `0` (+`0`) | Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) (`-3,000 gp`, `+0.42` PI) |
| 24 | `std_24_kineticist_earth_blaster` | `ranged` | `107,800` | `54.69` (`35%`) | `PASS` / `OK` | `2` | `1` (+`1`) PBS-inv | Swap 40k Dual Belt + Cloak +3 -> Belt of Mighty Constitution +4 (16k) + Cloak +5 (25k) (`-8,000 gp`, `+0.28` PI) |
| 25 | `std_25_cleric_reach_buffer` | `support` | `106,255` | `52.06` (`25%`) | `PASS` / `OK` | `0` | `1` (+`0`) | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+0.15` PI) |
| 26 | `std_26_cleric_caster_channeler` | `support` | `104,769` | `48.63` (`15%`) | `PASS` / `OK` | `0` | `0` (+`0`) | Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) (`-2,000 gp`, `+0.05` PI) |
| 27 | `std_27_druid_wildshape_companion` | `frontliner` | `106,450` | `56.12` (`42%`) | `PASS` / `OK` | `1` | `1` (+`0`) | Downgrade AoMF to pure Frost (4k) -> Cloak of Resistance +5 + Cracked DRP (`-2,500 gp`, `+0.85` PI) |
| 28 | `std_28_oracle_life_healer` | `support` | `103,765` | `49.01` (`18%`) | `PASS` / `OK` | `0` | `0` (+`0`) | Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) (`+4,000 gp`, `+0.74` PI) |
| 29 | `std_29_shaman_spirit_support` | `support` | `104,513` | `51.08` (`22%`) | `PASS` / `OK` | `1` | `0` (+`0`) | Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) (`-3,000 gp`, `+0.68` PI) |
| 30 | `std_30_hunter_pack_flanker` | `flanker` | `107,575` | `59.23` (`58%`) | `PASS` / `OK` | `3` | `2` (+`0`) | Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) (`-3,000 gp`, `+0.95` PI) |
| 31 | `custom_01_gnome_illusionist_tactician` | `controller` | `106,800` | `47.52` (`3%`) | `PASS` / `OK` | `0` | `0` (+`0`) | Consolidate Metamagic Rod, Reach, Lesser, Metamagic Rod, Bouncing, Lesser, Pearl of Power (2nd) x2, Pearl of Power (3rd) -> Headband of Vast Intelligence +6 (`-3,000 gp`, `+1.32` PI) |

## Per-Sheet Detailed Findings, EitR Migration, and Verified Upgrades

### `std_01_fighter_greatsword_2h` — Greatsword Weapon Master (Fighter 12)

- **Chassis & Legality:** Human Fighter 12 (`NG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `108,000/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `60.28` (Short `60.74` / Crawl `59.91`, `ALL_DAY_WORKHORSE`) | Overall `P71.7` (`P38.9` in `frontliner`) | Strongest `action_sustainability`, Weakest `saves`.
- **Overlaps & Traps (2):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Dodge`, `Combat Reflexes`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+1.19` (to `61.47`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.87` (to `61.15`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_02_fighter_reach_trip` — Reach Polearm Tripper (Fighter 12)

- **Chassis & Legality:** Human Fighter 12 (`LN`, Role `tank`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `105,459/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `59.53` (Short `59.53` / Crawl `59.53`, `ALL_DAY_WORKHORSE`) | Overall `P61.7` (`P50.0` in `tank`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (3):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Combat Expertise`, `Power Attack` | Converted: `Improved Trip`->`Deft Maneuvers` | Freed slots: `2` guaranteed (+`0` optional) | Z3-verified fills: `Dodge`, `Lightning Reflexes`, `Blind-Fight`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt -> Belt of Giant Strength +4 (16k) + Boots of Speed (12k) + Cloak +4 — `-10,500 gp`, Normal PI `+1.38` (to `60.91`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+0.15` (to `59.68`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.00` (to `59.53`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_03_fighter_sword_and_board` — Dwarven Shield-Wall Tank (Fighter 12)

- **Chassis & Legality:** Dwarf Fighter 12 (`LG`, Role `tank`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `102,132/108,000 gp` (max item `18,312 gp`).
- **Benchmark & Endurance:** Normal PI `61.05` (Short `61.60` / Crawl `60.06`, `ALL_DAY_WORKHORSE`) | Overall `P78.3` (`P83.3` in `tank`) | Strongest `defense`, Weakest `offense`.
- **Overlaps & Traps (1):** [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Dodge`, `Combat Reflexes`.
- **Z3-Verified Upgrades:**
  1. Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) — `+4,000 gp`, Normal PI `+0.74` (to `61.79`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Dusty Rose Prism Ioun Stone (5,000 gp) — `+5,000 gp`, Normal PI `+0.51` (to `61.56`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Step AoNA +2 -> +1 (-6k) to upgrade Cloak +3 -> +4 — `+1,000 gp`, Normal PI `+0.11` (to `61.16`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_04_barbarian_invulnerable_rager` — Half-Orc Invulnerable Rager (Barbarian 12)

- **Chassis & Legality:** Half-Orc Barbarian 12 (`CG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `105,575/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `61.90` (Short `62.72` / Crawl `61.21`, `ALL_DAY_WORKHORSE`) | Overall `P88.3` (`P72.2` in `frontliner`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (2):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Dodge`, `Toughness`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+0.47` (to `62.37`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.23` (to `62.13`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Step AoNA +2 -> +1 (-6k) to upgrade Cloak +3 -> +4 — `+1,000 gp`, Normal PI `+0.23` (to `62.13`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_05_paladin_2h_smiter` — Greatsword Smite Tank (Paladin 12)

- **Chassis & Legality:** Human Paladin 12 (`LG`, Role `tank`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,000/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `58.53` (Short `59.34` / Crawl `57.59`, `ALL_DAY_WORKHORSE`) | Overall `P48.3` (`P16.7` in `tank`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (2):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Iron Will`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+0.21` (to `58.74`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.24` (to `58.77`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Step AoNA +2 -> +1 (-6k) to upgrade Cloak +3 -> +4 — `+1,000 gp`, Normal PI `+0.24` (to `58.77`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_06_cavalier_gendarme_charger` — Mounted Lance Charger (Cavalier 12)

- **Chassis & Legality:** Human Cavalier 12 (`LG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,625/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `58.85` (Short `58.85` / Crawl `58.85`, `ALL_DAY_WORKHORSE`) | Overall `P55.0` (`P27.8` in `frontliner`) | Strongest `action_sustainability`, Weakest `saves`.
- **Overlaps & Traps (2):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Companion freed slots: `1` | Z3-verified fills: `Dodge`, `Toughness`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+1.12` (to `59.97`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.98` (to `59.83`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_07_ranger_switch_hitter` — Switch-Hitter Ranger (Ranger 12)

- **Chassis & Legality:** Human Ranger 12 (`NG`, Role `ranged`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,750/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `58.77` (Short `58.77` / Crawl `58.77`, `ALL_DAY_WORKHORSE`) | Overall `P51.7` (`P50.0` in `ranged`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (4):** [HIGH] `AONA_BARKSKIN_OVERLAP` (Amulet of Natural Armor +1 shadowed by Barkskin (+4), 2,000 gp); [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack`, `Deadly Aim` | Inverted `Point-Blank Shot` before `Precise Shot` | Freed slots: `2` guaranteed (+`1` optional) | Z3-verified fills: `Improved Initiative`, `Dodge`, `Toughness`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt -> Belt of Incredible Dexterity +4 (16k) + Boots of Speed (12k) + Cloak +4 — `-5,000 gp`, Normal PI `+3.01` (to `61.78`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Swap 40k Dual Belt + Cloak +3 -> Belt of Incredible Dexterity +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+1.08` (to `59.85`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Drop Barkskin-shadowed Amulet of Natural Armor +1 (save 2,000 gp) — `-2,000 gp`, Normal PI `+0.00` (to `58.77`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_08_ranger_pure_archer` — Elven Longbow Turret (Ranger 12)

- **Chassis & Legality:** Elf Ranger 12 (`CG`, Role `ranged`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,800/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `60.69` (Short `60.69` / Crawl `60.69`, `ALL_DAY_WORKHORSE`) | Overall `P75.0` (`P70.0` in `ranged`) | Strongest `versatility_resilience`, Weakest `offense`.
- **Overlaps & Traps (3):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Deadly Aim` | Inverted `Point-Blank Shot` before `Precise Shot` | Freed slots: `1` guaranteed (+`1` optional) | Z3-verified fills: `Improved Initiative`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt -> Belt of Incredible Dexterity +4 (16k) + Boots of Speed (12k) + Cloak +4 — `-5,000 gp`, Normal PI `+1.68` (to `62.37`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_09_slayer_twf_kukri` — Twin-Kukri Studied Blender (Slayer 12)

- **Chassis & Legality:** Human Slayer 12 (`N`, Role `flanker`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,716/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `59.98` (Short `59.98` / Crawl `59.98`, `ALL_DAY_WORKHORSE`) | Overall `P68.3` (`P83.3` in `flanker`) | Strongest `action_sustainability`, Weakest `defense`.
- **Overlaps & Traps (3):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Improved Two-Weapon Fighting` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Improved Initiative`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt -> Belt of Giant Strength +4 (16k) + Boots of Speed (12k) + Cloak +4 — `-5,000 gp`, Normal PI `+1.09` (to `61.07`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Swap 40k Dual Belt + Cloak +3 -> Belt of Giant Strength +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+0.07` (to `60.05`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.10` (to `60.08`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_10_urogue_twf_finesse` — Halfling Finesse Shadowblade (Unchained Rogue 12)

- **Chassis & Legality:** Halfling Unchained Rogue 12 (`CG`, Role `flanker`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,220/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `59.88` (Short `59.88` / Crawl `59.88`, `ALL_DAY_WORKHORSE`) | Overall `P65.0` (`P50.0` in `flanker`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (2):** [MEDIUM] `PIRANHA_STRIKE_HIGH_SA_ROGUE` (Piranha Strike Penalty Trap on 6d6 Sneak Attack Rogue); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_ILLEGAL_UNSAT` | Removed taxes: `Piranha Strike` | Converted: `Improved Two-Weapon Fighting`->`Greater Two-Weapon Fighting` | Freed slots: `0` guaranteed (+`1` optional).
- **Z3-Verified Upgrades:**
  1. Swap Piranha Strike -> Toughness (+12 HP, 0 gp) — `+0 gp`, Normal PI `+0.52` (to `60.40`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.08` (to `59.96`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_11_umonk_flying_kick_striker` — Dragon-Style Flying Kick Striker (Unchained Monk 12)

- **Chassis & Legality:** Human Unchained Monk 12 (`LN`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `108,000/108,000 gp` (max item `25,000 gp`).
- **Benchmark & Endurance:** Normal PI `62.75` (Short `62.75` / Crawl `62.75`, `ALL_DAY_WORKHORSE`) | Overall `P98.3` (`P94.4` in `frontliner`) | Strongest `versatility_resilience`, Weakest `offense`.
- **Overlaps & Traps (2):** [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack`, `Mobility` | Freed slots: `2` guaranteed (+`0` optional) | Z3-verified fills: `Combat Reflexes`, `Lightning Reflexes`, `Blind-Fight`.
- **Z3-Verified Upgrades:**
  1. Step Bracers of Armor +5 -> +3 -> Boots of Speed (12k) + Cracked Pale Green Prism (4k) — `+0 gp`, Normal PI `+1.18` (to `63.93`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step Bracers of Armor +5 -> +4 to upgrade Cloak +3 -> +4 — `-2,000 gp`, Normal PI `+0.03` (to `62.78`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_12_swashbuckler_rapier` — Fencing-Grace Rapier Duelist (Swashbuckler 12)

- **Chassis & Legality:** Human Swashbuckler 12 (`CG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `99,925/108,000 gp` (max item `18,320 gp`).
- **Benchmark & Endurance:** Normal PI `61.52` (Short `61.52` / Crawl `61.52`, `ALL_DAY_WORKHORSE`) | Overall `P85.0` (`P61.1` in `frontliner`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (2):** [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Improved Initiative`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Upgrade Cloak of Resistance +3 -> +4 (+7,000 gp) — `+7,000 gp`, Normal PI `+0.73` (to `62.25`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) — `+4,000 gp`, Normal PI `+0.73` (to `62.25`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Add Dusty Rose Prism Ioun Stone (5,000 gp) — `+5,000 gp`, Normal PI `+0.72` (to `62.24`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_13_magus_shocking_scimitar` — Shocking Scimitar Magus (Magus 12)

- **Chassis & Legality:** Human Magus 12 (`NG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,415/108,000 gp` (max item `18,315 gp`).
- **Benchmark & Endurance:** Normal PI `57.54` (Short `57.95` / Crawl `57.27`, `ALL_DAY_WORKHORSE`) | Overall `P45.0` (`P16.7` in `frontliner`) | Strongest `action_sustainability`, Weakest `versatility_resilience`.
- **Overlaps & Traps (1):** [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Weapon Finesse` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Iron Will`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.07` (to `57.61`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_14_inquisitor_archer_bane` — Bane Longbow Inquisitor (Inquisitor 12)

- **Chassis & Legality:** Human Inquisitor 12 (`NG`, Role `ranged`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,300/108,000 gp` (max item `19,400 gp`).
- **Benchmark & Endurance:** Normal PI `62.33` (Short `62.77` / Crawl `62.06`, `ALL_DAY_WORKHORSE`) | Overall `P95.0` (`P90.0` in `ranged`) | Strongest `action_sustainability`, Weakest `defense`.
- **Overlaps & Traps (1):** [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Deadly Aim` | Inverted `Point-Blank Shot` before `Precise Shot` | Freed slots: `1` guaranteed (+`1` optional) | Z3-verified fills: `Iron Will`, `Improved Initiative`.
- **Z3-Verified Upgrades:**
  1. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.07` (to `62.40`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_15_alchemist_standard_bomber` — Tactical Standard Bomber (Alchemist 12)

- **Chassis & Legality:** Elf Alchemist 12 (`NG`, Role `ranged`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `97,975/108,000 gp` (max item `16,000 gp`).
- **Benchmark & Endurance:** Normal PI `52.87` (Short `52.87` / Crawl `47.39`, `ALL_DAY_WORKHORSE`) | Overall `P31.7` (`P10.0` in `ranged`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (2):** [HIGH] `AONA_BARKSKIN_OVERLAP` (Amulet of Natural Armor +2 shadowed by Barkskin (+5), 8,000 gp); [HIGH] `JINGASA_ERRATA_2016` (Post-2016 Errata Trap: Jingasa of the Fortunate Soldier, 5,000 gp).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Inverted `Point-Blank Shot` before `Precise Shot` | Freed slots: `0` guaranteed (+`1` optional).
- **Z3-Verified Upgrades:**
  1. Purge Jingasa + Barkskin-shadowed AoNA -> Cloak +5 + Dusty Rose Prism + Cracked DRP — `+1,500 gp`, Normal PI `+1.54` (to `54.41`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Cloak of Resistance +5 — `+1,000 gp`, Normal PI `+0.74` (to `53.61`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) — `-3,000 gp`, Normal PI `+0.72` (to `53.59`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_16_bard_support_archer` — Inspire & Discordant Archer (Bard 12)

- **Chassis & Legality:** Human Bard 12 (`NG`, Role `support`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,475/108,000 gp` (max item `18,375 gp`).
- **Benchmark & Endurance:** Normal PI `55.92` (Short `55.92` / Crawl `55.92`, `ALL_DAY_WORKHORSE`) | Overall `P38.3` (`P91.7` in `support`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Deadly Aim` | Inverted `Point-Blank Shot` before `Precise Shot` | Freed slots: `1` guaranteed (+`1` optional) | Z3-verified fills: `Iron Will`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.30` (to `56.22`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.08` (to `56.00`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_17_warpriest_fervor_2h` — Fervor Heavy-Armor 2H Striker (Warpriest 12)

- **Chassis & Legality:** Human Warpriest 12 (`NG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `105,025/108,000 gp` (max item `18,375 gp`).
- **Benchmark & Endurance:** Normal PI `61.19` (Short `61.65` / Crawl `60.72`, `ALL_DAY_WORKHORSE`) | Overall `P81.7` (`P50.0` in `frontliner`) | Strongest `action_sustainability`, Weakest `defense`.
- **Overlaps & Traps (2):** [LOW] `RING_SHIELD_OF_FAITH_OVERLAP` (Ring of Protection +2 partially shadowed when Shield of Faith (+4) is active, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Iron Will`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.11` (to `61.30`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_18_bloodrager_arcane_reach` — Arcane Reach Bloodrager (Bloodrager 12)

- **Chassis & Legality:** Human Bloodrager 12 (`NG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `104,513/108,000 gp` (max item `18,313 gp`).
- **Benchmark & Endurance:** Normal PI `61.95` (Short `61.95` / Crawl `61.95`, `ALL_DAY_WORKHORSE`) | Overall `P91.7` (`P83.3` in `frontliner`) | Strongest `action_sustainability`, Weakest `saves`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Dodge`, `Toughness`.
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+1.03` (to `62.98`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step AoNA +2 -> +1 (-6k) to upgrade Cloak +4 -> +5 — `+3,000 gp`, Normal PI `+1.03` (to `62.98`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.10` (to `62.05`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_19_wizard_conjurer_controller` — Conjurer Battlefield Controller (Wizard 12)

- **Chassis & Legality:** Human Wizard 12 (`NG`, Role `controller`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,500/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `48.46` (Short `52.50` / Crawl `41.84`, `MODERATE_ATTRITION`) | Overall `P11.7` (`P87.5` in `controller`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (1):** [LOW] `QUADRATIC_WBL_QUICKEN_ROD` (Level 12 Pacing-Regime Trap: Metamagic Rod, Quicken, Lesser (35,000 gp), 35,000 gp).
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Replace Lesser Quicken Rod (35k) -> Cloak +5 + Belt Con +4 + Dusty Rose Prism + Lesser Persistent Rod — `+0 gp`, Normal PI `+2.17` (to `50.63`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_20_sorcerer_draconic_blaster` — Draconic Spontaneous Blaster (Sorcerer 12)

- **Chassis & Legality:** Human Sorcerer 12 (`CG`, Role `controller`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `108,000/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `48.19` (Short `52.85` / Crawl `40.65`, `MODERATE_ATTRITION`) | Overall `P5.0` (`P37.5` in `controller`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.34` (to `48.53`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_21_witch_slumber_hexer` — Slumber & Evil Eye Hexer (Witch 12)

- **Chassis & Legality:** Elf Witch 12 (`NG`, Role `controller`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `108,000/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `47.37` (Short `51.30` / Crawl `41.56`, `MODERATE_ATTRITION`) | Overall `P1.7` (`P12.5` in `controller`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.68` (to `48.05`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_22_arcanist_quick_study` — Quick Study Exploiter (Arcanist 12)

- **Chassis & Legality:** Human Arcanist 12 (`N`, Role `controller`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `108,000/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `48.44` (Short `52.22` / Crawl `42.12`, `MODERATE_ATTRITION`) | Overall `P8.3` (`P62.5` in `controller`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.46` (to `48.90`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_23_usummoner_biped_eidolon` — Biped Eidolon & Support Caster (Unchained Summoner 12)

- **Chassis & Legality:** Human Unchained Summoner 12 (`NG`, Role `support`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,700/108,000 gp` (max item `18,350 gp`).
- **Benchmark & Endurance:** Normal PI `52.51` (Short `52.51` / Crawl `52.51`, `ALL_DAY_WORKHORSE`) | Overall `P28.3` (`P75.0` in `support`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (1):** [HIGH] `AONA_BARKSKIN_OVERLAP` (Amulet of Natural Armor +2 shadowed by Barkskin (+5), 8,000 gp).
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) — `-3,000 gp`, Normal PI `+0.42` (to `52.93`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Drop Barkskin-shadowed Amulet of Natural Armor +2 (save 8,000 gp) — `-8,000 gp`, Normal PI `+0.00` (to `52.51`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_24_kineticist_earth_blaster` — Earth/Air Gather-Power Blaster (Kineticist 12)

- **Chassis & Legality:** Dwarf Kineticist 12 (`LN`, Role `ranged`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,800/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `54.69` (Short `54.69` / Crawl `54.69`, `ALL_DAY_WORKHORSE`) | Overall `P35.0` (`P30.0` in `ranged`) | Strongest `defense`, Weakest `offense`.
- **Overlaps & Traps (2):** [HIGH] `DUAL_BELT_LOW_CLOAK` (40,000 gp Dual-Stat Belt + Cloak +3 Suboptimality, 8,000 gp); [MEDIUM] `LOW_CLOAK_OF_RESISTANCE` (Under-Funded Cloak of Resistance (+3 vs recommended +4+ at Level 12)).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Deadly Aim` | Inverted `Point-Blank Shot` before `Precise Shot` | Freed slots: `1` guaranteed (+`1` optional) | Z3-verified fills: `Improved Initiative`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Swap 40k Dual Belt + Cloak +3 -> Belt of Mighty Constitution +4 (16k) + Cloak +5 (25k) — `-8,000 gp`, Normal PI `+0.28` (to `54.97`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.17` (to `54.86`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_25_cleric_reach_buffer` — Reach Battle-Buffer (Cleric 12)

- **Chassis & Legality:** Human Cleric 12 (`NG`, Role `support`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,255/108,000 gp` (max item `18,305 gp`).
- **Benchmark & Endurance:** Normal PI `52.06` (Short `55.48` / Crawl `46.60`, `MODERATE_ATTRITION`) | Overall `P25.0` (`P58.3` in `support`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Iron Will`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.15` (to `52.21`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.10` (to `52.16`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_26_cleric_caster_channeler` — Bastion Caster & Channeler (Dwarf Cleric 12)

- **Chassis & Legality:** Dwarf Cleric 12 (`LG`, Role `support`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `104,769/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `48.63` (Short `52.17` / Crawl `42.84`, `MODERATE_ATTRITION`) | Overall `P15.0` (`P8.3` in `support`) | Strongest `defense`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Step AoNA +2 -> +1 (-6k) + add Cracked Pale Green Prism (Saves, +4k) — `-2,000 gp`, Normal PI `+0.05` (to `48.68`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.11` (to `48.74`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Step AoNA +2 -> +1 (-6k) to upgrade Cloak +4 -> +5 — `+3,000 gp`, Normal PI `+0.05` (to `48.68`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_27_druid_wildshape_companion` — Apex Wild-Shaper & Pack Companion (Druid 12)

- **Chassis & Legality:** Human Druid 12 (`NG`, Role `frontliner`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,450/108,000 gp` (max item `16,700 gp`).
- **Benchmark & Endurance:** Normal PI `56.12` (Short `56.12` / Crawl `56.12`, `ALL_DAY_WORKHORSE`) | Overall `P41.7` (`P5.6` in `frontliner`) | Strongest `action_sustainability`, Weakest `offense`.
- **Overlaps & Traps (1):** [HIGH] `AOMF_GMF_OVERLAP` (Amulet of Mighty Fists (+1 Frost) (+1 base enhancement) shadowed by Greater Magic Fang (+3), 12,000 gp).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Power Attack` | Freed slots: `1` guaranteed (+`0` optional) | Z3-verified fills: `Iron Will`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Downgrade AoMF to pure Frost (4k) -> Cloak of Resistance +5 + Cracked DRP — `-2,500 gp`, Normal PI `+0.85` (to `56.97`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Replace Amulet of Mighty Fists (+1 Frost) with pure AoMF (Frost, 4,000 gp) — `-12,000 gp`, Normal PI `+0.00` (to `56.12`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.11` (to `56.23`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_28_oracle_life_healer` — Life-Link Triage Oracle (Aasimar Oracle 12)

- **Chassis & Legality:** Aasimar Oracle 12 (`NG`, Role `support`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `103,765/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `49.01` (Short `52.48` / Crawl `43.29`, `MODERATE_ATTRITION`) | Overall `P18.3` (`P25.0` in `support`) | Strongest `defense`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Add Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) — `+4,000 gp`, Normal PI `+0.74` (to `49.75`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.10` (to `49.11`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_29_shaman_spirit_support` — Heavens-Touched Spirit Hexer (Half-Elf Shaman 12)

- **Chassis & Legality:** Half-Elf Shaman 12 (`NG`, Role `support`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `104,513/108,000 gp` (max item `36,000 gp`).
- **Benchmark & Endurance:** Normal PI `51.08` (Short `54.80` / Crawl `45.15`, `MODERATE_ATTRITION`) | Overall `P21.7` (`P41.7` in `support`) | Strongest `saves`, Weakest `offense`.
- **Overlaps & Traps (1):** [HIGH] `AONA_BARKSKIN_OVERLAP` (Amulet of Natural Armor +2 shadowed by Barkskin (+5), 8,000 gp).
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) — `-3,000 gp`, Normal PI `+0.68` (to `51.76`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Drop Barkskin-shadowed Amulet of Natural Armor +2 (save 8,000 gp) — `-8,000 gp`, Normal PI `+0.00` (to `51.08`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.07` (to `51.15`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `std_30_hunter_pack_flanker` — Outflank Pack Striker (Human Hunter 12)

- **Chassis & Legality:** Human Hunter 12 (`NG`, Role `flanker`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `107,575/108,000 gp` (max item `40,000 gp`).
- **Benchmark & Endurance:** Normal PI `59.23` (Short `59.23` / Crawl `59.23`, `ALL_DAY_WORKHORSE`) | Overall `P58.3` (`P16.7` in `flanker`) | Strongest `action_sustainability`, Weakest `defense`.
- **Overlaps & Traps (3):** [HIGH] `AONA_BARKSKIN_OVERLAP` (Amulet of Natural Armor +2 shadowed by Barkskin (+5), 8,000 gp); [MEDIUM] `HUNTER_ANIMAL_FOCUS_BELT_OVERLAP` (Hunter Animal Focus (Bull (+Str enh)) overlaps Belt of Physical Might +4 (Str/Con), 24,000 gp); [MEDIUM] `MISSING_BOOTS_OF_SPEED` (Full-Attack Martial Missing Boots of Speed).
- **EitR 2021 Delta:** Raw `PROVEN_ILLEGAL_UNSAT` -> Migrated `PROVEN_LEGAL` | Removed taxes: `Combat Expertise`, `Power Attack` | Freed slots: `2` guaranteed (+`0` optional) | Z3-verified fills: `Iron Will`, `Improved Initiative`, `Dodge`.
- **Z3-Verified Upgrades:**
  1. Swap Barkskin-shadowed Amulet of Natural Armor +2 -> Dusty Rose Prism Ioun Stone (5,000 gp) — `-3,000 gp`, Normal PI `+0.95` (to `60.18`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Drop Barkskin-shadowed Amulet of Natural Armor +2 (save 8,000 gp) — `-8,000 gp`, Normal PI `+0.00` (to `59.23`), Z3 `PROVEN_LEGAL` / AMF `True`.

### `custom_01_gnome_illusionist_tactician` — Smoke & Shadow Tactician (Gnome Illusionist Wizard 12)

- **Chassis & Legality:** Gnome Wizard 12 (`CG`, Role `controller`) | Z3 `PROVEN_LEGAL`, AMF `True`, PB `20`, WBL `106,800/108,000 gp` (max item `16,000 gp`).
- **Benchmark & Endurance:** Normal PI `47.52` (Short `51.19` / Crawl `41.42`, `MODERATE_ATTRITION`) | Overall `P3.3` (`P25.0` in `controller`) | Strongest `defense`, Weakest `offense`.
- **Overlaps & Traps (0):** Clean BonusLedger and WBL allocation.
- **EitR 2021 Delta:** Raw `PROVEN_LEGAL` -> Migrated `PROVEN_LEGAL` | Removed taxes: none | Freed slots: `0` guaranteed (+`0` optional).
- **Z3-Verified Upgrades:**
  1. Consolidate Metamagic Rod, Reach, Lesser, Metamagic Rod, Bouncing, Lesser, Pearl of Power (2nd) x2, Pearl of Power (3rd) -> Headband of Vast Intelligence +6 — `-3,000 gp`, Normal PI `+1.32` (to `48.84`), Z3 `PROVEN_LEGAL` / AMF `True`.
  2. Swap Metamagic Rod, Reach, Lesser -> Cracked Pale Green Prism Ioun Stone (Saves, 4,000 gp) — `+1,000 gp`, Normal PI `+0.74` (to `48.26`), Z3 `PROVEN_LEGAL` / AMF `True`.
  3. Add Cracked Dusty Rose Prism Ioun Stone (+1 Initiative, 500 gp) — `+500 gp`, Normal PI `+0.11` (to `47.63`), Z3 `PROVEN_LEGAL` / AMF `True`.

> `original_book_verified: false` across all entries and recommendations.
