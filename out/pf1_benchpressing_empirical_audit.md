# Pathfinder 1e Bench-Pressing: Empirical Audit & Role-Aware Builder Specification

> **Provenance:** `original_book_verified: false`. Audited against `3,658` printed Bestiary creatures (`dataset/pf1_ir_v1/shards/artemis_bestiary_structured.jsonl`), Paizo Bestiary Table 1-1, `2,983` official Adventure Path statblocks, and `31` formally verified Level 12 builds.

## 1. Where Bench-Pressing Came From

"Bench-Pressing: Character Creation by the Numbers" (RPG Willikers, 2015, later updated by community spreadsheets) reverse-engineered character stat targets from **Paizo Bestiary Table 1-1 (Monster Statistics by CR)** and **early Bestiary averages** using fixed d20 probability bands:

- **Red (`<50%`):** Too low for active reliance; dangerous in any core defense.
- **Orange (`~50%`, roll `11+`):** Viable baseline for secondary tactics and poor saves.
- **Green (`~70%`, roll `7+`):** Proficient target for primary tactics and solid defenses.
- **Blue (`~90%+`, roll `3+` / foe needs `19+`):** Diminishing-returns cap; stop spending resources here.

## 2. Empirical Bestiary Audit (`n = 3,658`) vs. Classical Table 1-1

| CR | n | Med AC (vs T1-1) | Touch AC | Med HP (vs T1-1) | Fort / Ref / Will | Fort-Will Gap | Green Atk / EDV | Green AC / Saves | Green DC (Will / Fort) |
|---:|---:|---:|---:|---:|---|---:|---|---|---|
| CR 1 | 191 | 14.0 (+2.0) | 12.0 | 13 (-2) | 4 / 4 / 1 | +3.0 | +8 / 4 | 17 / +6 | 16 / 19 |
| CR 5 | 250 | 18.0 (+0.0) | 12.0 | 52 (-3) | 7 / 6 / 5 | +2.0 | +12 / 18 | 22 / +9 | 20 / 22 |
| CR 8 | 213 | 21.0 (+0.0) | 12.0 | 95 (-5) | 9 / 8 / 8 | +1.0 | +15 / 33 | 26 / +12 | 23 / 24 |
| CR 12 | 150 | 26.0 (-1.0) | 13.0 | 158 (-2) | 13 / 10 / 12 | +1.0 | +20 / 55 | 31 / +15 | 27 / 28 |
| CR 16 | 97 | 31.0 (+0.0) | 13.0 | 241 (+1) | 17 / 13 / 15 | +2.0 | +25 / 84 | 36 / +18 | 30 / 32 |
| CR 20 | 47 | 36.0 (+0.0) | 14.0 | 371 (+1) | 23 / 17 / 21 | +2.0 | +30 / 130 | 40 / +21 | 36 / 38 |

## 3. Seven Empirical Flaws Found in Classical Bench-Pressing

- **BP-FLAW-1 — Universal Metric Blindness (No Role Exemptions):** Grading a Wizard/Witch/Illusionist on melee Attack Bonus & EDV or a Fighter on Spell Save DC generates meaningless Red flags and punishes non-damage battlefield controllers.
- **BP-FLAW-2 — Monster Fortitude vs. Reflex/Will Asymmetry Hidden by Single Good/Poor Save:** Across 3,658 Bestiary creatures, Reflex is actually the lowest monster save from CR 5-20 (CR 12: Fort 13.0 / Ref 10.0 / Will 12.0; CR 20: Fort 23.0 / Ref 17.0 / Will 21.0). Fortitude exceeds Reflex by +6.0 at CR 20, while Will rises close to Fortitude.
- **BP-FLAW-3 — Table 1-1 vs. Real Printed Bestiary Drift:** At CR 12 (n=150), actual printed Bestiary median AC is 26.0 (-1.0 vs Table 1-1's 27) and median Will is 12.0 (+1.0 vs Table 1-1's 11). Classical Table 1-1 slightly overstates CR 12 AC targets and understates monster Fort/Will spread.
- **BP-FLAW-4 — Flat Touch AC Ignored Across CR 1-20:** Monster Normal AC climbs from 14.0 (CR 1) to 36.0 (CR 20), while Monster Touch AC stays nearly flat (12.0 -> 14.0). Touch-targeting builds (Alchemist Bombs, Kineticists, Ray casters) follow a completely different accuracy curve.
- **BP-FLAW-5 — No Formal Over-Invested / Abandoned Defense Imbalance Guard:** Classical spreadsheets color cells independently without flagging 'Glass Fortress' builds that push AC or Fort into Blue while leaving Will or Touch AC in Red, and give zero WBL-reallocation advice.
- **BP-FLAW-6 — Single-Round EDV Blindness to Adventuring-Day Attrition:** Bench-Pressing evaluates 1-round nova output, grading a Fast Bombs Alchemist Blue/Green even when 18 daily bombs burn out in 3 rounds (39.3 Normal Day PI / UNDERPOWERED_TRAP in 3-regime scoring).
- **BP-FLAW-7 — Ignores Concealment, Mirror Image, and Action-Denial Defenses:** A Level 12 Wizard with AC 20 (Red) plus Mirror Image and Displacement (50% miss chance, ~+7 AC equivalence) survives far better than a bare AC 27 fighter with +6 Will.

## 4. Defense-Imbalance Linter Example (Glass Fortress Detection)

- **Test Build:** `Synthetic Glass Fortress Fighter 12 (AC 38 Blue, Fort +19 Blue, Will +6 Red)` (`defense_balance_score = 1.9/100`)
- **Over-invested:** `['ac', 'fort']` | **Weak/Abandoned:** `['ref', 'will', 'touch_ac']`
- **[CRITICAL_DEFENSE_IMBALANCE]** REF (+9, RED) fails 55% of CR 12 primary abilities (DC 21) while AC, FORT is over-invested (BLUE / >=+3 above Green).
  - **Builder Advice:** NOT RECOMMENDED to push AC, FORT higher. Reallocate WBL/feats from AC, FORT into REF (e.g., Cloak of Resistance +4/+5, Iron Will/Great Fortitude, Ring/Belt rebalance) until REF reaches at least Orange (10) or Green (14).
- **[CRITICAL_DEFENSE_IMBALANCE]** WILL (+6, RED) fails 70% of CR 12 primary abilities (DC 21) while AC, FORT is over-invested (BLUE / >=+3 above Green).
  - **Builder Advice:** NOT RECOMMENDED to push AC, FORT higher. Reallocate WBL/feats from AC, FORT into WILL (e.g., Cloak of Resistance +4/+5, Iron Will/Great Fortitude, Ring/Belt rebalance) until WILL reaches at least Orange (11) or Green (15).
- **[CRITICAL_DEFENSE_IMBALANCE]** TOUCH_AC (12, RED) sits below the CR 12 floor while AC, FORT is over-invested.
  - **Builder Advice:** NOT RECOMMENDED to push AC, FORT higher. Reallocate WBL/feats from AC, FORT into TOUCH_AC (e.g., Cloak of Resistance +4/+5, Iron Will/Great Fortitude, Ring/Belt rebalance) until TOUCH_AC reaches at least Orange (13) or Green (17).

## 5. Live Evaluation Across 31 Verified Level 12 Builds (Standard 30 + Gnome Illusionist)

- **Mean Defense Balance Score:** `92.2/100`
- **Builds with Defense Imbalance Warnings:** `5/31`
- **Builds with Standalone Red Core Defenses:** `4/31`

| Build | Role | Exempt Metrics | AC | Fort / Ref / Will | Balance Score | Imbalance Flags |
|---|---|---|---|---|---:|---|
| Greatsword Weapon Master (Fighter 12) | `frontliner` | `spell_dc` | 29 (ORANGE) | +15(G) / +9(R) / +11(O) | 86.5 | None |
| Reach Polearm Tripper (Fighter 12) | `tank` | `spell_dc` | 30 (ORANGE) | +13(O) / +11(O) / +11(O) | 100.0 | None |
| Dwarven Shield-Wall Tank (Fighter 12) | `tank` | `spell_dc` | 35 (BLUE) | +14(O) / +9(R) / +12(O) | 71.5 | REF(CRITICAL) |
| Half-Orc Invulnerable Rager (Barbarian 12) | `frontliner` | `spell_dc` | 23 (RED) | +22(B) / +11(O) / +14(O) | 67.0 | AC(CRITICAL) |
| Greatsword Smite Tank (Paladin 12) | `tank` | `spell_dc` | 27 (ORANGE) | +18(G) / +11(O) / +14(O) | 84.7 | None |
| Mounted Lance Charger (Cavalier 12) | `frontliner` | `spell_dc` | 27 (ORANGE) | +15(G) / +9(R) / +11(O) | 86.5 | None |
| Switch-Hitter Ranger (Ranger 12) | `ranged` | `spell_dc` | 27 (ORANGE) | +13(O) / +16(G) / +12(O) | 100.0 | None |
| Elven Longbow Turret (Ranger 12) | `ranged` | `spell_dc` | 28 (ORANGE) | +14(O) / +18(B) / +12(O) | 100.0 | None |
| Twin-Kukri Studied Blender (Slayer 12) | `flanker` | `spell_dc` | 28 (ORANGE) | +13(O) / +17(G) / +11(O) | 100.0 | None |
| Halfling Finesse Shadowblade (Unchained Rogue 12) | `flanker` | `spell_dc` | 27 (ORANGE) | +14(O) / +20(B) / +14(O) | 100.0 | None |
| Dragon-Style Flying Kick Striker (Unchained Monk 12) | `frontliner` | `spell_dc` | 29 (ORANGE) | +13(O) / +13(O) / +14(O) | 100.0 | None |
| Fencing-Grace Rapier Duelist (Swashbuckler 12) | `frontliner` | `spell_dc` | 31 (GREEN) | +10(R) / +18(B) / +11(O) | 47.5 | FORT(CRITICAL), WILL(MODERATE) |
| Shocking Scimitar Magus (Magus 12) | `frontliner` | `spell_dc` | 28 (ORANGE) | +13(O) / +14(G) / +11(O) | 100.0 | None |
| Bane Longbow Inquisitor (Inquisitor 12) | `ranged` | `spell_dc` | 27 (ORANGE) | +13(O) / +14(G) / +15(G) | 100.0 | None |
| Tactical Standard Bomber (Alchemist 12) | `ranged` | `spell_dc` | 32 (GREEN) | +14(O) / +17(G) / +11(O) | 100.0 | None |
| Inspire & Discordant Archer (Bard 12) | `support` | `attack_bonus, edv` | 28 (ORANGE) | +10(R) / +18(B) / +13(O) | 62.5 | FORT(CRITICAL) |
| Fervor Heavy-Armor 2H Striker (Warpriest 12) | `frontliner` | `spell_dc` | 28 (ORANGE) | +13(O) / +10(O) / +15(G) | 100.0 | None |
| Arcane Reach Bloodrager (Bloodrager 12) | `frontliner` | `spell_dc` | 24 (RED) | +15(G) / +10(O) / +11(O) | 82.0 | None |
| Conjurer Battlefield Controller (Wizard 12) | `controller` | `attack_bonus, edv` | 23 (RED) | +11(O) / +10(O) / +13(O) | 100.0 | None |
| Draconic Spontaneous Blaster (Sorcerer 12) | `controller` | `attack_bonus, edv` | 28 (ORANGE) | +11(O) / +10(O) / +13(O) | 100.0 | None |
| Slumber & Evil Eye Hexer (Witch 12) | `controller` | `attack_bonus, edv` | 20 (RED) | +11(O) / +10(O) / +13(O) | 100.0 | None |
| Quick Study Exploiter (Arcanist 12) | `controller` | `attack_bonus, edv` | 24 (RED) | +11(O) / +10(O) / +13(O) | 100.0 | None |
| Biped Eidolon & Support Caster (Unchained Summoner 12) | `support` | `attack_bonus, edv` | 24 (RED) | +11(O) / +10(O) / +13(O) | 100.0 | None |
| Earth/Air Gather-Power Blaster (Kineticist 12) | `ranged` | `spell_dc` | 26 (RED) | +18(G) / +16(G) / +12(O) | 100.0 | None |
| Reach Battle-Buffer (Cleric 12) | `support` | `attack_bonus, edv` | 26 (RED) | +13(O) / +10(O) / +18(G) | 100.0 | None |
| Bastion Caster & Channeler (Dwarf Cleric 12) | `support` | `attack_bonus, edv` | 29 (ORANGE) | +14(O) / +9(R) / +20(B) | 71.5 | REF(CRITICAL) |
| Apex Wild-Shaper & Pack Companion (Druid 12) | `frontliner` | `spell_dc` | 28 (ORANGE) | +14(O) / +10(O) / +18(G) | 100.0 | None |
| Life-Link Triage Oracle (Aasimar Oracle 12) | `support` | `attack_bonus, edv` | 29 (ORANGE) | +12(O) / +11(O) / +14(O) | 100.0 | None |
| Heavens-Touched Spirit Hexer (Half-Elf Shaman 12) | `support` | `attack_bonus, edv` | 28 (ORANGE) | +12(O) / +11(O) / +21(B) | 100.0 | None |
| Outflank Pack Striker (Human Hunter 12) | `flanker` | `spell_dc` | 27 (ORANGE) | +15(G) / +14(G) / +12(O) | 100.0 | None |
| Smoke & Shadow Tactician (Gnome Illusionist Wizard 12) | `controller` | `attack_bonus, edv` | 24 (GREEN) | +11(O) / +10(O) / +12(O) | 100.0 | None |
