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

## Tactics

- Benchmark build demonstrating the exact +27 combined save inflation caused by standard CRB +2 first-level good-save multiclassing versus Pathfinder Unchained p. 88 Fractional Base Bonuses.
- Not intended as an optimal damage dealer due to BAB +6 under standard multiclassing (though Fractional Base Bonuses raises BAB to +10).

## Strict-RAW Notes

- All 11 classes are Lawful Good legal and avoid Core-vs-Unchained mutual exclusions.
- Uses 20 base Cha (18 + 2 Human), which exceeds standard 20-point buy (32-point array); categorized under legal_raw_extreme rather than player_viable.
- Switching to Pathfinder Unchained Fractional Base Bonuses is legally supported and verified PROVEN_LEGAL in both Z3 and Lean 4 v1.2.0.
