# Valet Crafter & Potion Pareto Champion (Alchemist 12)

- **Build ID:** `alchemist12_valet_craft_potion_champion`
- **Category:** `player_viable` | **Ruleset:** `1PP` (`paizo_1pp`) | **Role:** Wondrous/Potion Crafter & Consumable Melee Skirmisher
- **Chassis:** Human Alchemist 12 (N, Level 12, 20-point buy)
- **Verification:** Z3 `PROVEN_LEGAL` | Lean 4 `v1.3.0` `True` | AMF No-Gear `True` | `original_book_verified: false`
- **Wealth:** `107,510 gp` / `108,000 gp` WBL (max single item `16,000 gp`)
- **Tags:** `alchemist`, `vivisectionist`, `crafting`, `master-craftsman`, `craft-wondrous-item`, `valet-familiar`, `alchemical-allocation`, `accelerated-drinker`, `pareto-champion`, `20-point-buy`

## Concept

20-point-buy Human Alchemist (Vivisectionist) 12 Pareto-frontier champion combining Master Craftsman (CRB p. 130) + Craft Wondrous Item + Tumor Familiar (Valet, 4x accelerated crafting speed) + Hedge Magician + Alchemical Allocation + Enhance/Extend Potion + Accelerated Drinker. Compresses full crafting downtime by 4x (~35 days vs ~140 days) while pushing effective wealth above 1.9x WBL and preserving zero-ammo Feral Mutagen melee across Normal and Grueling days.

## Ability Scores

| Stat | Base (with Race) | Level Bumps | Gear | Final | Mod |
|---|---:|---:|---:|---:|---:|
| **STR** | 17 | +1 | +0 | **18** | `+4` |
| **DEX** | 14 | +0 | +0 | **14** | `+2` |
| **CON** | 13 | +1 | +0 | **14** | `+2` |
| **INT** | 15 | +1 | +4 | **20** | `+5` |
| **WIS** | 10 | +0 | +0 | **10** | `+0` |
| **CHA** | 8 | +0 | +0 | **8** | `-1` |

Level-up bumps: level_4: CON, level_8: INT, level_12: STR.

## Traits

- Accelerated Drinker
- Hedge Magician

## Feat Progression

| Level | Feat | Purpose |
|---:|---|---|
| 1 | `Improved Initiative` | +4 Initiative to trigger Sipping Jacket Displacement and combat potions first |
| 1 | `Toughness` | +12 HP to reinforce front-line d8 melee chassis |
| 3 | `Power Attack` | Earliest legal BAB +2 melee damage scaling on Bite and Claws |
| 5 | `Master Craftsman` | Uses Craft (alchemy) ranks as CL for Craft Wondrous Item (CRB p. 130; Alchemist extracts lack CL) |
| 7 | `Craft Wondrous Item` | Crafts Headband, Cloak, Boro Beads, Sipping Jacket, Poisoner's Gloves, and Elixirs at 47.5% cost |
| 9 | `Iron Will` | +2 Will to shore up Alchemist weak Will save |
| 11 | `Extra Discovery` | Fits Tumor Familiar (Valet) alongside Vestigial Arm, Feral Mutagen, Enhance/Extend Potion, Infusion, and Greater Mutagen |

## Skill Ranks

Craft (alchemy) `12`, Perception `12`, Spellcraft `12`, Stealth `12`, Use Magic Device `12` (total `60` ranks).

## Gear Loadout

| Slot | Item | Cost (gp) | Notes |
|---|---|---:|---|
| `headband` | Headband of Vast Intelligence +4 | 16,000 | Crafted wondrous item (7,600 gp actual craft outlay with Hedge Magician); Int 20 (+5) |
| `shoulders` | Cloak of Resistance +3 | 9,000 | Crafted wondrous item (4,275 gp actual outlay); +3 resistance to all saves |
| `slotless` | Boro Bead (2nd) #1 | 4,000 | Crafted wondrous item (1,900 gp outlay); extra Alchemical Allocation recast |
| `slotless` | Boro Bead (2nd) #2 | 4,000 | Crafted wondrous item (1,900 gp outlay); extra Alchemical Allocation recast |
| `chest` | Sipping Jacket | 5,000 | Crafted wondrous item (2,375 gp outlay); absorbs 1 round/level potion/day (5 rds Displacement) |
| `hands` | Poisoner's Gloves | 5,000 | Crafted wondrous item (2,375 gp outlay); pre-loads 2 potions/day |
| `armor` | +1 Mithral Chain Shirt | 2,100 | 0 ACP base armor upgraded to +3 via Enhance Potion + Magic Vestment |
| `slotless` | Handy Haversack | 2,000 | Crafted wondrous item (950 gp outlay); organizes full potion vault |
| `slotless` | Formula Alembic | 200 | Distills potions into formula book entries |
| `slotless` | Spring-Loaded Wrist Sheaths (pair) | 10 | Swift-action draw for 2 emergency potions |
| `slotless` | Potion of Greater Magic Fang +5 (CL 20) | 3,000 | Reusable Alchemical Allocation master vial: +5 to one natural weapon (20 hrs) |
| `slotless` | Potion of Heroism (CL 12) | 1,800 | Reusable Alchemical Allocation vial: +2 morale atk/saves/skills (4 hrs Extended) |
| `slotless` | Potion of Barkskin (CL 12) | 1,200 | Reusable Alchemical Allocation vial: +5 enhancement natural armor (4 hrs Extended) |
| `slotless` | Potion of Haste (CL 10) | 1,500 | Reusable Alchemical Allocation vial: 10 rounds Haste |
| `slotless` | Potion of Fly (CL 10) | 1,500 | Reusable Alchemical Allocation vial: 10 min Fly (20 min Extended) |
| `slotless` | Potion of Protection from Energy (CL 10) | 1,500 | Reusable Alchemical Allocation vial: 120 pts energy absorption |
| `slotless` | Potion of Resist Energy (CL 11) | 1,100 | Reusable Alchemical Allocation vial: Resist 30 (220 min Extended) |
| `slotless` | Elixir of Shadewalking | 3,500 | Crafted wondrous elixir (1,662.5 gp outlay) + reusable Alchemical Allocation escape |
| `slotless` | Elixir of Spirit Sight | 1,000 | Crafted wondrous elixir (475 gp outlay) + reusable See Invisibility / Ghost Touch |
| `slotless` | Elixir of Vision | 250 | Crafted wondrous elixir (118.75 gp outlay) + reusable +10 Perception |
| `slotless` | 12x Potion of Shield of Faith (CL 1, Enhance->CL12 +4 Defl) | 600 | Brewed at 23.75 gp each (Hedge Magician) -> +4 deflection AC for 12 min |
| `slotless` | 10x Potion of Enlarge Person (CL 1, Enhance->CL12) | 500 | 12 min Large reach via Enhance Potion |
| `slotless` | 6x Potion of Protection from Evil (CL 1, Enhance->CL12) | 300 | 12 min anti-compulsion ward via Enhance Potion |
| `slotless` | 8x Potion of Displacement (CL 5, Sipping Jacket) | 6,000 | Daily Sipping Jacket fuel + backup 5-rd combat Displacement |
| `slotless` | 8x Potion of Haste (CL 5, Sipping Jacket / Move Drink) | 6,000 | Accelerated Drinker move-action Haste |
| `slotless` | 8x Potion of Cure Serious Wounds (CL 5, Enhance->CL12) | 6,000 | 3d8+12 healing via Enhance Potion |
| `slotless` | 6x Potion of Good Hope (CL 7) | 6,300 | +2 morale attack, damage, saves, skills |
| `slotless` | 6x Potion of Magic Vestment (CL 5, Enhance->CL12 +3) | 4,500 | +3 armor enhancement for 12 hrs via Enhance Potion |
| `slotless` | 6x Potion of Invisibility (CL 3) | 1,800 | Move-action vanish via Accelerated Drinker for 6d6 Sneak Attack |
| `slotless` | 6x Potion of Blur (CL 3, Enhance->CL12) | 1,800 | 12 min 20% concealment via Enhance Potion |
| `slotless` | 6x Potion of Lesser Restoration (CL 3) | 1,800 | Emergency ability damage recovery |
| `slotless` | 6x Potion of Neutralize Poison / Remove Curse (CL 5) | 4,500 | Status removal bandolier |
| `slotless` | 5x Potion of Fly (CL 5) | 3,750 | Party backup flight consumables |

## Combat Summary

- **Headline Metric:** Master Craftsman + CWI + Valet (4x craft speed) | ~1.93x eff. WBL | AC 33-37 + 50% Displacement + 6d6 SA
- **Hp:** ~105 avg (8 + 11d8 + 24 Con + 12 Toughness + 12 FCB; +24 with Greater Mutagen)
- **Ac:** 33 potion-buffed (37 with Shield extract) + 50% Displacement miss chance
- **Saves:** Fort +17, Ref +14, Will +11 (Cloak +3, Heroism +2, Iron Will +2, Greater Con Mutagen +2)
- **Discoveries:** Feral Mutagen (L2), Enhance Potion (L4), Tumor Familiar [Valet] (L6), Vestigial Arm (L8), Extend Potion (L10), Greater Mutagen (L11 Extra), Infusion (L12)
- **Action Economy:** Swift (Sipping Jacket) + Move (Accelerated Drinker potion in Vestigial Arm) + Full-Attack (Bite + 2 Claws + 6d6 Sneak Attack)

## Build Value & Balance Band

- **Overall Power Index (Normal Day):** `72.0` / 100 (CR 12 benchmark, `original_book_verified: false`)
- **Balance Band (Normal Day):** `HIGH_OP_BORDERLINE` | **Endurance Archetype:** `MODERATE_ATTRITION`
- **3-Regime Curve (Short / Normal / Grueling):** `72.3` / `72.0` / `65.4` (volatility `+6.9` pts)
- **GM Pacing Diagnosis:** Gradual daily attrition: Short 72.3 -> Normal 72.0 -> Grueling 65.4 (-6.9 pts across 32 rounds as short buffs or spell slots thin out).

| Offense | Defense | Saves | Action/Sustain | Economy | Versatility |
|---:|---:|---:|---:|---:|---:|
| 70.4 | 86.2 | 61.2 | 84.4 | 67.3 | 78.5 |

### 3-Regime Adventuring Day Stress Profile

| Regime | Power Index | Band | Eff. DPR | Eff. AC | Miss% | Dry Enc. | GP Burn (% Loot) |
|---|---:|---|---:|---:|---:|---:|---:|
| Short Day (2 enc / 6 rds) | `72.3` | `HIGH_OP_BORDERLINE` | 124.8 | 35 | 50% | 0.0 | `746 gp` (16.6%) |
| Normal Day (4 enc / 16 rds) | `72.0` | `HIGH_OP_BORDERLINE` | 119.5 | 35 | 48% | 0.0 | `1,849 gp` (20.5%) |
| Grueling Crawl (8 enc / 32 rds) | `65.4` | `HEALTHY_TABLE_VIABLE` | 88.5 | 31 | 29% | 2.4 | `2,700 gp` (15.0%) |

- **Floor Failures:** None
- **Ceiling Breakouts:**
  - defense: Defense ceiling breakout: survives 17.8 CR-12 full attacks (AC 35, 47% miss, 0% kiting denial).

## Tactics

- Use Tumor Familiar (Valet archetype: Cooperative Crafting 2x) + +5 DC accelerated crafting (2x) for 4,000 gp/day crafting throughput on both Wondrous Items and Potions.
- Drink Enhance/Extend Potion + Alchemical Allocation pre-buffs BEFORE Greater Strength Mutagen so the -2 Int penalty never cuts daily Enhance/Extend uses.
- On grueling 8-encounter crawls with no safe 1-hour camp, preserve 3rd/4th-level extracts (Beast Shape / Monstrous Physique) to keep natural attacks active after the 2-hour Mutagen lapses.

## Strict-RAW Notes

- Alchemist extracts do not grant a Caster Level for Craft Wondrous Item (Paizo APG FAQ); Master Craftsman (CRB p. 130, 5+ Craft alchemy ranks) legally supplies the CL prerequisite and is proven in Z3 + Lean 4 v1.3.0.
- Item rows record full catalog market prices so strict Z3 A_WBL_01/A_WBL_02 ceilings stay ungameable; actual self-crafted gp outlay with Craft Wondrous Item + Brew Potion + Hedge Magician (47.5%) saves ~26,100 gp on permanent wondrous gear plus ~48,400 gp market equivalent on brewed consumables.
- Elixirs are Wondrous Items (requiring Craft Wondrous Item, not Brew Potion) and are reusable via Alchemical Allocation.
