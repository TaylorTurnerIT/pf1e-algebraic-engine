# 11-Class Lawful Good Save Dip Monster (L12)

- **Build ID:** `l12_11class_franken_save_dip`
- **Category:** `legal_raw_extreme` | **Ruleset:** `1PP` (`paizo_1pp`) | **Role:** Save-Immunity RAW Benchmark (CEGAR T04)
- **Chassis:** Human Paladin 2 / Monk 1 / Warpriest 1 / Inquisitor 1 / Cleric 1 / Ranger 1 / Slayer 1 / Brawler 1 / Gunslinger 1 / Vigilante 1 / Magus 1 (LG, Level 12, 32-point buy)
- **Verification:** Z3 `PROVEN_LEGAL` | Lean 4 `v1.3.0` `True` | AMF No-Gear `None` | `original_book_verified: false`
- **Wealth:** `61,000 gp` / `108,000 gp` WBL (max single item `36,000 gp`)
- **Tags:** `legal-raw-extreme`, `multiclass-dips`, `saving-throws`, `divine-grace`, `fractional-saves-comparison`, `cegar-t04`

## Concept

CEGAR T04 legal RAW extreme anchor: an 11-class Lawful Good Human stacking Paladin 2 Divine Grace (+9 Cha to all saves), Monk 1 (+2/+2/+2), and nine 1-level dual-good-save dips to reach +96 combined saves (+37 Fort / +28 Ref / +31 Will) under standard CRB multiclassing, or +69 under Unchained Fractional Base Bonuses.

## Ability Scores

| Stat | Base (with Race) | Level Bumps | Gear | Final | Mod |
|---|---:|---:|---:|---:|---:|
| **STR** | 10 | +0 | +0 | **10** | `+0` |
| **DEX** | 14 | +0 | +0 | **14** | `+2` |
| **CON** | 14 | +0 | +0 | **14** | `+2` |
| **INT** | 10 | +0 | +0 | **10** | `+0` |
| **WIS** | 14 | +0 | +0 | **14** | `+2` |
| **CHA** | 20 | +3 | +6 | **29** | `+9` |

Level-up bumps: level_4: CHA, level_8: CHA, level_12: CHA.

## Gear Loadout

| Slot | Item | Cost (gp) | Notes |
|---|---|---:|---|
| `headband` | Headband of Alluring Charisma +6 | 36,000 | Raises Cha to 29 (+9 mod) for Paladin 2 Divine Grace (+27 combined saves) |
| `shoulders` | Cloak of Resistance +5 | 25,000 | +5 resistance to Fort, Ref, and Will (+15 combined saves) |

## Combat Summary

- **Headline Metric:** +96 combined saves (Fort +37 / Ref +28 / Will +31) | +69 Fractional
- **Standard Base Saves:** Fort +21, Ref +12, Will +15 (sum 48; BAB +6)
- **Fractional Base Saves:** Fort +7, Ref +7, Will +7 (sum 21; BAB +10)
- **Total Standard Saves:** Fort +37, Ref +28, Will +31 (sum +96; fails typical CR 12 saves only on Natural 1)
- **Total Fractional Saves:** Fort +23, Ref +23, Will +23 (sum +69; -27 dip inflation gap)
- **Unspent Wbl:** 47,000 gp remaining out of 108,000 gp Level-12 WBL

## Build Value & Balance Band

- **Overall Power Index (Normal Day):** `36.3` / 100 (CR 12 benchmark, `original_book_verified: false`)
- **Balance Band (Normal Day):** `SKEWED_SPECIALIST` | **Endurance Archetype:** `ALL_DAY_WORKHORSE`
- **3-Regime Curve (Short / Normal / Grueling):** `36.3` / `36.3` / `36.3` (volatility `+0.0` pts)
- **GM Pacing Diagnosis:** Flat all-day endurance curve: Short 36.3 -> Normal 36.3 -> Grueling 36.3 (only 0.0 pt drop across 32 rounds, 0.0% loot burn).

| Offense | Defense | Saves | Action/Sustain | Economy | Versatility |
|---:|---:|---:|---:|---:|---:|
| 1.3 | 30.8 | 94.7 | 67.5 | 48.5 | 45.4 |

### 3-Regime Adventuring Day Stress Profile

| Regime | Power Index | Band | Eff. DPR | Eff. AC | Miss% | Dry Enc. | GP Burn (% Loot) |
|---|---:|---|---:|---:|---:|---:|---:|
| Short Day (2 enc / 6 rds) | `36.3` | `SKEWED_SPECIALIST` | 1.9 | 12 | 0% | 0.0 | `0 gp` (0.0%) |
| Normal Day (4 enc / 16 rds) | `36.3` | `SKEWED_SPECIALIST` | 1.9 | 12 | 0% | 0.0 | `0 gp` (0.0%) |
| Grueling Crawl (8 enc / 32 rds) | `36.3` | `SKEWED_SPECIALIST` | 1.9 | 12 | 0% | 0.0 | `0 gp` (0.0%) |

- **Floor Failures:**
  - offense: Offense output (1.8 equiv DPR, solo TTK 84.5 rds) is critically below CR-12 expectations.
- **Ceiling Breakouts:**
  - saves: Save-immunity ceiling breakout: +96 combined saves (95.0% mean pass rate vs DC 21; fails mostly on Nat 1).

## Tactics

- Benchmark build demonstrating the exact +27 combined save inflation caused by standard CRB +2 first-level good-save multiclassing versus Pathfinder Unchained p. 88 Fractional Base Bonuses.
- Not intended as an optimal damage dealer due to BAB +6 under standard multiclassing (though Fractional Base Bonuses raises BAB to +10).

## Strict-RAW Notes

- All 11 classes are Lawful Good legal and avoid Core-vs-Unchained mutual exclusions.
- Uses 20 base Cha (18 + 2 Human), which exceeds standard 20-point buy (32-point array); categorized under legal_raw_extreme rather than player_viable.
- Switching to Pathfinder Unchained Fractional Base Bonuses is legally supported and verified PROVEN_LEGAL in both Z3 and Lean 4 v1.2.0.
