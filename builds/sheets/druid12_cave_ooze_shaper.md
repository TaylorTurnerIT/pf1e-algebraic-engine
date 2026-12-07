# Living Crystalline & Acidic Ooze (Cave Druid 12)

- **Build ID:** `druid12_cave_ooze_shaper`
- **Category:** `player_viable` | **Ruleset:** `1PP` (`paizo_1pp`) | **Role:** 24/7 Ooze Wild-Shaper / Vital-Strike Bruiser & Acid Controller
- **Chassis:** Human Druid 12 (N, Level 12, 20-point buy)
- **Verification:** Z3 `PROVEN_LEGAL` | Lean 4 `v1.3.0` `True` | AMF No-Gear `True` | `original_book_verified: false`
- **Wealth:** `102,950 gp` / `108,000 gp` WBL (max single item `16,700 gp`)
- **Tags:** `druid`, `cave-druid`, `ooze`, `wild-shape`, `carnivorous-crystal`, `deathtrap-ooze`, `vital-strike`, `natural-spell`, `powerful-shape`, `20-point-buy`

## Concept

20-point-buy Human Cave Druid 12 (Caves Subdomain) that lives permanently in Ooze Wild Shape (5 uses/day x 10 hours = 50 hours/day with Druid's Vestment), gaining no discernible anatomy and full immunity to critical hits, sneak attacks, and poison. Switches seamlessly between Medium Carnivorous Crystal (Beast Shape III: 7d8 slam -> 14d8 Vital Strike -> 28d8 with Strong Jaw, zero Furious Focus Power Attack penalty) and Large Deathtrap Ooze (Beast Shape IV: 10-ft reach Grab + Constrict treated as Huge via Powerful Shape, Resist Acid 20, Blindsense 60 ft) while casting Resinous Skin, Touch of Slime, Acid Pit, and Tar Pool via Natural Spell.

## Ability Scores

| Stat | Base (with Race) | Level Bumps | Gear | Final | Mod |
|---|---:|---:|---:|---:|---:|
| **STR** | 18 | +2 | +4 | **24** | `+7` |
| **DEX** | 12 | +0 | +0 | **12** | `+1` |
| **CON** | 14 | +0 | +0 | **14** | `+2` |
| **INT** | 10 | +0 | +0 | **10** | `+0` |
| **WIS** | 15 | +1 | +4 | **20** | `+5` |
| **CHA** | 7 | +0 | +0 | **7** | `-2` |

Level-up bumps: level_4: WIS, level_8: STR, level_12: STR.

## Traits

- Reactionary
- Indomitable Faith

## Feat Progression

| Level | Feat | Purpose |
|---:|---|---|
| 1 | `Toughness` | +12 HP to anchor front-line d8 ooze melee chassis |
| 1 | `Improved Initiative` | +4 Initiative so the slow ooze form acts first with Air Walk or Tar Pool |
| 3 | `Power Attack` | Earliest legal BAB +2 (+9 damage with 1.5x sole natural slam scaling at BAB +9) |
| 5 | `Furious Focus` | Eliminates Power Attack penalty on the single giant Vital Strike ooze slam |
| 7 | `Natural Spell` | Casts Resinous Skin, Strong Jaw, Touch of Slime, Acid Pit, and Tar Pool while in Ooze form (Wild Shape unlocks at Cave Druid 6) |
| 9 | `Vital Strike` | Doubles Carnivorous Crystal 7d8 slam to 14d8 (28d8 with Strong Jaw) on a Standard Action, keeping Move Action free |
| 11 | `Powerful Shape` | Treats Large Deathtrap Ooze or Ochre Jelly as Huge for CMB, CMD, and Grab/Constrict |

## Skill Ranks

Knowledge (dungeoneering) `12`, Knowledge (nature) `12`, Perception `12`, Spellcraft `12`, Survival `12` (total `60` ranks).

## Gear Loadout

| Slot | Item | Cost (gp) | Notes |
|---|---|---:|---|
| `armor` | +1 Wild Dragonhide Breastplate | 16,700 | Nonmetal Druid-legal armor (+7 AC) retained in full while melded in Ooze Wild Shape |
| `neck` | Amulet of Mighty Fists (+1 Corrosive) | 16,000 | Constant passive bonus active while melded (CRB p. 212): adds +1d6 acid damage to every Ooze slam and constrict |
| `belt` | Belt of Giant Strength +4 | 16,000 | Constant passive Str 24 -> Str 28 (+9) in Medium Carnivorous Crystal or Str 30 (+10) in Large Deathtrap Ooze |
| `headband` | Headband of Inspired Wisdom +4 | 16,000 | Constant passive Wis 20 (+5) for 6th-level Druid spells (DC 21) and Will save |
| `shoulders` | Cloak of Resistance +4 | 16,000 | Constant passive +4 resistance to all saves while melded |
| `ring` | Ring of Protection +2 | 8,000 | Constant passive +2 deflection AC while melded |
| `slotless` | Dusty Rose Prism Ioun Stone | 5,000 | +1 insight AC (orbits outside Wild Shape meld) |
| `body` | Druid's Vestment | 3,750 | +1 Wild Shape use/day (5 uses x 10 hours = 50 hours/day permanent ooze form) |
| `slotless` | Lesser Metamagic Rod of Extend | 3,000 | Used before shifting to double Barkskin (+5 nat AC, 4 hrs) and Resinous Skin (DR 5/piercing, 4 hrs) |
| `slotless` | Handy Haversack | 2,000 | Stores backup scrolls, wands, and components |
| `slotless` | Cracked Dusty Rose Prism Ioun Stone | 500 | +1 competence bonus to Initiative |

## Combat Summary

- **Headline Metric:** 24/7 Ooze Wild Shape (Crit/Sneak/Poison Immune) | 75.5 zero-spell DPR (127.8 Strong-Jawed 28d8 Vital Strike) | AC 26 + DR 5/piercing
- **Hp:** ~105 avg (8 + 11d8 + 24 Con + 12 Toughness + 12 FCB; 117 HP in Large Deathtrap Ooze form)
- **Ac:** 26 in Carnivorous Crystal form (+7 Wild Breastplate, +5 Barkskin, +2 Ring, +1 Dex, +1 Ioun; Touch 14, Flat-Footed 25) + DR 5/piercing (Resinous Skin) + Crit/Sneak/Poison immunity
- **Saves:** Fort +14, Ref +9, Will +18 (+2 vs oozes and aberrations)
- **Initiative:** +8 (+1 Dex, +4 Improved Initiative, +2 Reactionary, +1 Cracked Dusty Rose)
- **Ooze Forms:** Medium Carnivorous Crystal (Beast Shape III: +4 Str, Blindsense 30 ft, 7d8 slam -> 14d8 Vital Strike -> 28d8 Strong Jaw) | Large Deathtrap Ooze / Ochre Jelly (Beast Shape IV: +6 Str, -2 Dex, +2 Con, 10-ft reach, Blindsense 60 ft, Resist Acid 20, Grab + Constrict treated as Huge via Powerful Shape)
- **Signature Ooze Spells:** Greater Magic Fang +3 (12h), Longstrider (12h), Barkskin +5 (4h Extended), Resinous Skin (4h Extended: DR 5/piercing + sticky weapon trap + +2 grapple), Air Walk (2h), Strong Jaw (12m), Touch of Slime (green slime Con drain), Acid Pit & Hungry Pit (Caves Subdomain), Tar Pool (6th), Wall of Thorns (5th)

## Build Value & Balance Band

- **Overall Power Index (Normal Day):** `62.7` / 100 (CR 12 benchmark, `original_book_verified: false`)
- **Balance Band (Normal Day):** `HEALTHY_TABLE_VIABLE` | **Endurance Archetype:** `MODERATE_ATTRITION`
- **3-Regime Curve (Short / Normal / Grueling):** `62.7` / `62.7` / `61.2` (volatility `+1.5` pts)
- **GM Pacing Diagnosis:** Gradual daily attrition: Short 62.7 -> Normal 62.7 -> Grueling 61.2 (-1.5 pts across 32 rounds as short buffs or spell slots thin out).

| Offense | Defense | Saves | Action/Sustain | Economy | Versatility |
|---:|---:|---:|---:|---:|---:|
| 75.4 | 56.0 | 56.0 | 74.5 | 50.0 | 69.7 |

### 3-Regime Adventuring Day Stress Profile

| Regime | Power Index | Band | Eff. DPR | Eff. AC | Miss% | Dry Enc. | GP Burn (% Loot) |
|---|---:|---|---:|---:|---:|---:|---:|
| Short Day (2 enc / 6 rds) | `62.7` | `HEALTHY_TABLE_VIABLE` | 139.9 | 26 | 0% | 0.0 | `0 gp` (0.0%) |
| Normal Day (4 enc / 16 rds) | `62.7` | `HEALTHY_TABLE_VIABLE` | 139.9 | 26 | 0% | 0.0 | `0 gp` (0.0%) |
| Grueling Crawl (8 enc / 32 rds) | `61.2` | `HEALTHY_TABLE_VIABLE` | 111.2 | 26 | 0% | 0.0 | `0 gp` (0.0%) |

- **Floor Failures:** None
- **Ceiling Breakouts:** None

## Tactics

- Pre-buff before shifting using Lesser Extend Rod on Barkskin (+5 nat AC, 4 hrs) and Resinous Skin (DR 5/piercing + sticky weapon trap, 4 hrs), plus 12-hour Greater Magic Fang +3 and Longstrider, then enter 10-hour Ooze Wild Shape.
- Default combat form is Medium Carnivorous Crystal: move freely with Air Walk or Tunnelrunner (squeeze through cracks with zero penalty) and strike as a Standard Action with Furious Focus + Vital Strike (75.5 expected DPR with zero spell slots spent; 127.8 DPR with Strong Jaw active).
- Against casters, flyers, or Large/Huge grapplable foes, shift to Large Deathtrap Ooze (Beast Shape IV: Resist Acid 20, 10-ft reach, Blindsense 60 ft) and lock them down with Powerful Shape Grab + Constrict (+2 Resinous Skin grapple) or drop Acid Pit, Hungry Pit, Touch of Slime, and Tar Pool via Natural Spell.

## Strict-RAW Notes

- Cave Druid (APG) Wild Shape gives 0 base natural armor in ooze form, which this build explicitly solves via +1 Wild Dragonhide Breastplate (+7 armor AC) and Extended Barkskin (+5 natural armor enhancement).
- Strict RAW Polymorph discipline: Carnivorous Crystal form uses ONLY its base 7d8 slam (20/x2) plus Beast Shape III Blindsense 30 ft and Climb 10 ft; it intentionally does NOT claim illegal Supernatural Subsonic Hum, Crystallize, Razor Sharp 18-20 crit range, or Split.
- Powerful Shape (Ultimate Magic FAQ) does NOT increase weapon damage dice; it applies strictly to CMB, CMD, carrying capacity, and size-dependent Grab/Constrict in Large Ooze form.
- All worn combat gear provides constant passive bonuses (CRB p. 212) so every bonus remains active while melded in Ooze form without needing activated items like Boots of Speed.
- Carnivorous Crystal has a sonic vulnerability on its base statblock; tables applying Beast Shape IV vulnerability inheritance to Beast Shape III should track sonic vulnerability in Crystal form and switch to Deathtrap Ooze vs sonic foes.
