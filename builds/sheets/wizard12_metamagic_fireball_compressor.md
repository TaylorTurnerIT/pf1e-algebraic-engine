# Dual-Trait Metamagic Compressor (Wizard 12)

- **Build ID:** `wizard12_metamagic_fireball_compressor`
- **Category:** `player_viable` | **Ruleset:** `1PP` (`paizo_1pp`) | **Role:** Full Arcane Caster / Metamagic Blaster-Controller
- **Chassis:** Human Wizard 12 (N, Level 12, 20-point buy)
- **Verification:** Z3 `PROVEN_LEGAL` | Lean 4 `v1.3.0` `True` | AMF No-Gear `True` | `original_book_verified: false`
- **Wealth:** `103,000 gp` / `108,000 gp` WBL (max single item `36,000 gp`)
- **Tags:** `wizard`, `metamagic`, `magical-lineage`, `wayang-spellhunter`, `fireball`, `20-point-buy`

## Concept

20-point-buy Human Wizard 12 stacking Magical Lineage (-1, Magic trait) and Wayang Spellhunter (-1, Regional trait) on Fireball to cast Empowered Maximized Fireball inside a 6th-level slot, plus a Lesser Metamagic Rod of Quicken for double-cast nova turns.

## Ability Scores

| Stat | Base (with Race) | Level Bumps | Gear | Final | Mod |
|---|---:|---:|---:|---:|---:|
| **STR** | 8 | +0 | +0 | **8** | `-1` |
| **DEX** | 14 | +0 | +0 | **14** | `+2` |
| **CON** | 14 | +0 | +0 | **14** | `+2` |
| **INT** | 19 | +3 | +6 | **28** | `+9` |
| **WIS** | 11 | +0 | +0 | **11** | `+0` |
| **CHA** | 8 | +0 | +0 | **8** | `-1` |

Level-up bumps: level_4: INT, level_8: INT, level_12: INT.

## Traits

- Magical Lineage
- Wayang Spellhunter

## Feat Progression

| Level | Feat | Purpose |
|---:|---|---|
| 1 | `Improved Initiative` | +4 Initiative to act before enemy casters |
| 1 | `Spell Focus` | +1 Save DC (Evocation or Conjuration) |
| 3 | `Greater Spell Focus` | +2 total Save DC |
| 5 | `Empower Spell` | +50% variable numeric spell effects (+2 slot) |
| 5 | `Spell Penetration` | +2 CL vs Spell Resistance (Wizard L5 bonus slot) |
| 7 | `Maximize Spell` | Max variable dice (+3 slot) |
| 9 | `Greater Spell Penetration` | +4 total CL vs CR 12+ Spell Resistance |
| 10 | `Quicken Spell` | Swift-action metamagic option (Wizard L10 bonus slot) |
| 11 | `Persistent Spell` | Force targets to roll saving throws twice on control spells |

## Skill Ranks

Spellcraft `12`, Knowledge (arcana) `12`, Perception `12` (total `36` ranks).

## Gear Loadout

| Slot | Item | Cost (gp) | Notes |
|---|---|---:|---|
| `headband` | Headband of Vast Intelligence +6 | 36,000 | Raises Int to 28 (+9 modifier) for Save DC and bonus slots |
| `slotless` | Metamagic Rod, Quicken, Lesser | 35,000 | 3/day swift-action cast on <= 3rd-level spells (max 1 rod per spell) |
| `shoulders` | Cloak of Resistance +4 | 16,000 | +4 resistance to all saves |
| `ring` | Ring of Protection +2 | 8,000 | +2 deflection AC |
| `neck` | Amulet of Natural Armor +2 | 8,000 | +2 natural armor enhancement |

## Combat Summary

- **Headline Metric:** Empowered Maximized Fireball in 6th slot (+9 packed w/ Rod); DC 27 6th-lvl control
- **Hp:** ~80 avg (6 + 11d6 + 24 Con + 12 FCB; 86 PFS avg)
- **Ac:** 16 base (20 with Mage Armor, 24 with Shield)
- **Saves:** Fort +10, Ref +10, Will +12
- **Initiative:** +6 (+2 Dex, +4 Improved Initiative)
- **Casting Stat:** Int 28 (+9 mod) | Spell Resistance Check: +16 (CL 12 + 4 GSP)
- **Signature Nova:** Empowered Maximized Fireball (6th slot: 60 + 0.5*10d6 = 77.5 avg AoE) + Quickened 3rd-level spell via Lesser Quicken Rod

## Build Value & Balance Band

- **Overall Power Index (Normal Day):** `47.9` / 100 (CR 12 benchmark, `original_book_verified: false`)
- **Balance Band (Normal Day):** `HEALTHY_TABLE_VIABLE` | **Endurance Archetype:** `MODERATE_ATTRITION`
- **3-Regime Curve (Short / Normal / Grueling):** `50.2` / `47.9` / `41.0` (volatility `+9.1` pts)
- **GM Pacing Diagnosis:** Gradual daily attrition: Short 50.2 -> Normal 47.9 -> Grueling 41.0 (-9.1 pts across 32 rounds as short buffs or spell slots thin out).

| Offense | Defense | Saves | Action/Sustain | Economy | Versatility |
|---:|---:|---:|---:|---:|---:|
| 56.8 | 36.8 | 51.5 | 58.6 | 50.0 | 49.4 |

### 3-Regime Adventuring Day Stress Profile

| Regime | Power Index | Band | Eff. DPR | Eff. AC | Miss% | Dry Enc. | GP Burn (% Loot) |
|---|---:|---|---:|---:|---:|---:|---:|
| Short Day (2 enc / 6 rds) | `50.2` | `HEALTHY_TABLE_VIABLE` | 71.0 | 24 | 0% | 0.0 | `50 gp` (1.1%) |
| Normal Day (4 enc / 16 rds) | `47.9` | `HEALTHY_TABLE_VIABLE` | 48.0 | 24 | 0% | 0.0 | `100 gp` (1.1%) |
| Grueling Crawl (8 enc / 32 rds) | `41.0` | `HEALTHY_TABLE_VIABLE` | 32.1 | 22 | 0% | 3.0 | `200 gp` (1.1%) |

- **Floor Failures:** None
- **Ceiling Breakouts:** None

## Tactics

- Open with Persistent Slow or Persistent Glitterdust to lock down enemy action economy, or unleash Empowered Maximized Fireball (6th slot) plus a Lesser Quicken Rod spell on round 1.
- At Level 15 (15 ranks in Spellcraft), add Spell Perfection (Fireball) to legally push total compression even higher.

## Strict-RAW Notes

- Magical Lineage (Magic) and Wayang Spellhunter (Regional) come from different trait categories, so stacking them is legal.
- Paizo FAQ forbids reducing a spell's effective slot below its original spell level, and CRB p. 542 caps usage to 1 metamagic rod per spell.
- Non-Heighten metamagic (Empower, Maximize, Quicken) does not raise the spell's Save DC (Fireball stays a 3rd-level spell for DC purposes).
