# Fast Bombs Touch-AC Nova (Alchemist 12, EitR 2021)

- **Build ID:** `alchemist12_fast_bombs_eitr`
- **Category:** `player_viable` | **Ruleset:** `EitR 2021 (3PP)` (`elephant_in_the_room_2021`) | **Role:** Ranged Touch-AC Striker / AoE Controller
- **Chassis:** Human Alchemist 12 (CN, Level 12, 20-point buy)
- **Verification:** Z3 `PROVEN_LEGAL` | Lean 4 `v1.3.0` `True` | AMF No-Gear `True` | `original_book_verified: false`
- **Wealth:** `101,100 gp` / `108,000 gp` WBL (max single item `36,000 gp`)
- **Tags:** `eitr-2021`, `alchemist`, `fast-bombs`, `touch-ac`, `twf`, `gtwf`, `rapid-shot`, `20-point-buy`

## Concept

20-point-buy Human Alchemist 12 under Elephant in the Room (2021) using EitR's reversed Precise Shot -> Point-Blank Shot order and Greater Two-Weapon Fighting (replacing removed Improved Two-Weapon Fighting at BAB +6, Dex 15, and auto-scaling to a 3rd off-hand attack at BAB +11) to deliver 5 Touch-AC bombs per full-round action (6 hasted) from a 22-bomb daily pool.

## Ability Scores

| Stat | Base (with Race) | Level Bumps | Gear | Final | Mod |
|---|---:|---:|---:|---:|---:|
| **STR** | 10 | +0 | +0 | **10** | `+0` |
| **DEX** | 16 | +1 | +4 | **21** | `+5` |
| **CON** | 12 | +0 | +0 | **12** | `+1` |
| **INT** | 18 | +2 | +6 | **26** | `+8` |
| **WIS** | 10 | +0 | +0 | **10** | `+0` |
| **CHA** | 8 | +0 | +0 | **8** | `-1` |

Level-up bumps: level_4: DEX, level_8: INT, level_12: INT.

## Traits

- Reactionary
- Indomitable Faith

## Feat Progression

| Level | Feat | Purpose |
|---:|---|---|
| 1 | `Precise Shot` | 0 prerequisites under EitR 2021; eliminates -4 penalty throwing bombs into melee from Level 1 |
| 1 | `Point-Blank Shot` | +1 attack/damage within 30 ft (requires Precise Shot in EitR 2021) |
| 3 | `Rapid Shot` | +1 bomb per full-attack at full BAB (-2 all attacks) |
| 5 | `Two-Weapon Fighting` | +1 off-hand bomb with Fast Bombs |
| 7 | `Improved Initiative` | +4 Initiative to nova before enemy defenses come online |
| 9 | `Greater Two-Weapon Fighting` | Replaces removed Improved TWF at Dex 15, BAB +6 (+1 second off-hand bomb now, auto-scales to third off-hand at BAB +11) |
| 11 | `Extra Bombs` | +2 daily bombs (total 22/day at Int 26) |

## Skill Ranks

Craft (alchemy) `12`, Perception `12`, Spellcraft `12`, Stealth `12` (total `48` ranks).

## Gear Loadout

| Slot | Item | Cost (gp) | Notes |
|---|---|---:|---|
| `headband` | Headband of Vast Intelligence +6 | 36,000 | Raises Int to 26 (+8) for bomb damage, splash, DC, and daily pool |
| `belt` | Belt of Incredible Dexterity +4 | 16,000 | Raises Dex to 21 (+5) for Touch AC accuracy and Reflex |
| `feet` | Boots of Speed | 12,000 | 10 rounds/day free-action Haste (+1 bomb, +1 attack/AC/Ref) |
| `armor` | +2 Mithral Chain Shirt | 5,100 | +6 AC, Max Dex +6, 0 ACP |
| `shoulders` | Cloak of Resistance +4 | 16,000 | +4 resistance to all saves |
| `ring` | Ring of Protection +2 | 8,000 | +2 deflection AC |
| `neck` | Amulet of Natural Armor +2 | 8,000 | +2 natural armor enhancement |

## Combat Summary

- **Headline Metric:** 5 Touch-AC bombs/round (6 hasted), 6d6+8 direct + 14 splash (EitR GTWF)
- **Hp:** ~81 avg (8 + 11d8 + 12 Con + 12 FCB; 87 PFS avg)
- **Ac:** 25 (26 hasted, Touch 17, Flat-Footed 20)
- **Saves:** Fort +13, Ref +17 (18 hasted), Will +9
- **Initiative:** +11 (+5 Dex, +4 Improved Initiative, +2 Reactionary)
- **Daily Bomb Pool:** 22 bombs/day (12 level + 8 Int + 2 Extra Bombs)
- **Bomb Damage:** 6d6 + 8 (+1 PBS = 30.0 avg direct Touch AC; 14 splash, Ref DC 24 half)

## Build Value & Balance Band

- **Overall Power Index (Normal Day):** `39.3` / 100 (CR 12 benchmark, `original_book_verified: false`)
- **Balance Band (Normal Day):** `UNDERPOWERED_TRAP` | **Endurance Archetype:** `FIFTEEN_MINUTE_NOVA`
- **3-Regime Curve (Short / Normal / Grueling):** `54.2` / `39.3` / `35.8` (volatility `+18.4` pts)
- **GM Pacing Diagnosis:** 15-minute adventuring day spike: scores 54.2 (HEALTHY_TABLE_VIABLE) in Short Day (6 rds) but drops 18.4 pts to 35.8 (UNDERPOWERED_TRAP) in Grueling Crawl (74% DPR collapse, 7.0/8 encounters dry).

| Offense | Defense | Saves | Action/Sustain | Economy | Versatility |
|---:|---:|---:|---:|---:|---:|
| 36.8 | 41.7 | 54.5 | 22.0 | 50.0 | 67.0 |

### 3-Regime Adventuring Day Stress Profile

| Regime | Power Index | Band | Eff. DPR | Eff. AC | Miss% | Dry Enc. | GP Burn (% Loot) |
|---|---:|---|---:|---:|---:|---:|---:|
| Short Day (2 enc / 6 rds) | `54.2` | `HEALTHY_TABLE_VIABLE` | 100.2 | 26 | 0% | 0.7 | `30 gp` (0.7%) |
| Normal Day (4 enc / 16 rds) | `39.3` | `UNDERPOWERED_TRAP` | 42.4 | 26 | 0% | 3.0 | `60 gp` (0.7%) |
| Grueling Crawl (8 enc / 32 rds) | `35.8` | `UNDERPOWERED_TRAP` | 26.5 | 25 | 0% | 7.0 | `120 gp` (0.7%) |

- **Floor Failures:**
  - action_sustainability: Short daily endurance (3.8 sustainable rounds/day < 6.0): pace nova resources carefully.
- **Ceiling Breakouts:** None

## Tactics

- Key discoveries: Precise Bombs (L2), Frost Bomb or Force Bomb (L4/L6), Fast Bombs (L8), Confusion Bomb (L10), Greater Mutagen (L12).
- Use 1-2 standard bombs on trash encounters and save 5-6 bomb Fast Bombs + Boots of Speed volleys for high-AC bosses with weak Touch AC; Greater Two-Weapon Fighting auto-scales at BAB +11 in longer campaigns without spending an extra feat.

## Strict-RAW Notes

- Built under optional 3PP Elephant in the Room (2021) rules: Precise Shot has 0 prerequisites and precedes Point-Blank Shot at Level 1; Improved Two-Weapon Fighting is removed and replaced by Greater Two-Weapon Fighting (Dex 15, BAB +6) which automatically grants the 3rd off-hand attack at BAB +11.
- Extra bomb dice (5d6 beyond the initial 1d6) never multiply on a critical hit (APG p. 28).
- Do not stack Targeted Bomb Admixture with splash damage: Targeted Bomb Admixture removes splash completely.
