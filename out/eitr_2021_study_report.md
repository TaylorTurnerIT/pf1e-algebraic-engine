# Elephant in the Room (2021) Rules Study Report

This report summarizes the 42-page PDF `The-Elephant-in-the-Room-Feat-Taxes-in-Pathfinder (2021).pdf` (Third printing, v2.2, April 2021) by Mathew Iantorno and Michael Iantorno. It provides exact counts, 2021-vs-2012 differences, and an implementation blueprint for an optional third-party branch across Lean 4, Z3, and `engine/`.

Structured rules data is saved in [eitr_2021_overrides.json](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/dataset/pf1_ir_v1/eitr_2021_overrides.json).

## 1. Summary Counts (Verified Against PDF and Local IR Catalog)

| Category | Count | Notes |
| --- | ---: | --- |
| PDF pages studied | 42 | Cover (1), Front Matter & OGL (2), TOC & Intro (3), Ch. 1 Feats (4–31), Ch. 2 Appendices (32–41), Ads (42) |
| Total feats in 2021 PDF | 187 | 174 in Chapter 1 (155 Table 1-1 + 8 Item Creation + 11 Metamagic) + 13 Monster Feats in Appendix V |
| Universal combat options | 3 | `Risky Strike` (BAB +1), `Defensive Stance` (BAB +1), `Finesse Melee Weapons` (universal Dex-to-hit & finesse CMB) |
| New combat maneuvers & combat tweaks | 2 | `Hamstring` maneuver; lethal weapons deal nonlethal damage without -4 attack penalty (no crit confirmation) |
| Removed 1PP feats (Appendix I) | 19 | All 19 match existing IDs in `feats_dag.jsonl` |
| New / consolidated / renamed feats | 13 | 10 Table 2-1 new feats + 1 renamed (`Agile Combatant`) + 2 merged existing (`Dodge`, `Greater Two-Weapon Fighting`) |
| New feat IDs absent from `feats_dag.jsonl` (`null`) | 10 | `Deft Maneuvers`, `Greater Hamstring`, `Iron Guard`, `Powerful Maneuvers`, `Powerful Stride`, `Savage Charge`, `Scorpion Stance`, `Unarmed Combatant`, `Weapon Proficiency`, `Whirling Cleave` |
| Altered existing 1PP feats | 50 | 11 in Appendix I Table 2-2 + 39 additional feats with prerequisite, weapon-group, or mechanical updates |
| Added APG feats (Appendix I) | 6 | `Elemental Focus`, `Elemental Spell`, `Extra Rogue Talent`, `Greater Elemental Focus`, `Parting Shot`, `Point-Blank Master` |
| Weapon-group scoped feats | 13 | Governed by Fighter Weapon Training groups (plus Unchained Rogue `Finesse Training` weapon groups) |
| Class & archetype override entries | 8 | Barbarian, Druid, Fighter, Monk/Unchained Monk, Ranger, Rogue/Unchained Rogue, Sorcerer, Wizard |

## 2. Page-by-Page Map (Pages 1–42)

- **PDF p. 1–3**: Cover, OGL v1.0a (`Third printing (v2.2) April 2021`), Table of Contents, and Introduction. States Core Campaign compatibility, Unchained Barbarian/Monk/Rogue support, and notes that core mechanics can be appended to full Pathfinder rulebooks.
- **PDF p. 4–12**: Chapter 1 splash, Overview, Table 1-1: Feats (pp. 7–11), Item Creation & Metamagic tables (p. 12), and feats `Acrobatic` through `Brew Potion`.
- **PDF p. 13–31**: Alphabetical feat descriptions from `Catch Off-Guard` through `Wind Stance`, including Table 1-2: Leadership (p. 22).
- **PDF p. 32–34**: Chapter 2 splash and **Appendix I: Patch Notes** (Table 2-1 New Feats, Table 2-2 Altered Feats, 6 Added APG Feats, 19 Removed Feats).
- **PDF p. 34**: **Appendix II: Combat Errata** (`Hamstring` maneuver, `Risky Strike`, `Defensive Stance`, `Nonlethal Damage`).
- **PDF p. 35–36**: **Appendix III: Class Errata** (Druid Animal Feats, Unchained Monk Unarmed Strike & Bonus Feats, Ranger Archery & Two-Weapon Combat Styles, Unchained Rogue Finesse Training & Combat Swipe removal, Sorcerer Bloodline swap table).
- **PDF p. 36–37**: **Appendix IV: Equipment Errata** (Light weapons renamed to Finesse melee weapons; `Agile` weapon quality added for elven curve blade, rapier, spiked chain, and whip).
- **PDF p. 37–39**: **Appendix V: Bestiary Errata** (Method I Quick Adjustment, Method II Feat Swapping Table 2-3 on p. 36, and 13 Monster Feats on pp. 37–39).
- **PDF p. 39–41**: **Appendix VI: Original Article** (unedited September 5, 2012 blog post).
- **PDF p. 42**: Promotional advertisements.

## 3. Critical Differences Between 2021 PDF and 2012 Blog Post

Do not rely on memory of the 2012 blog post. The 2021 edition differs in nine concrete ways:

1. **`Point-Blank Shot` is NOT removed**: In 2012, it was deleted. In 2021 (PDF p. 24), `Point-Blank Shot` stays as a feat (+1 attack and damage within 30 ft) and requires `Precise Shot`. `Precise Shot` (PDF p. 25) has no prerequisites and replaces `Point-Blank Shot` across archery chains.
2. **`Risky Strike` replaces both `Power Attack` and `Deadly Aim`**: In 2012, those stayed separate options. In 2021 (PDF p. 34), `Risky Strike` (BAB +1) covers melee, ranged, and natural attacks (`-1` attack/CMB for `+2` damage per step, `+50%` 2H/primary 1.5x Str, `-50%` off-hand/secondary natural, scaling at BAB +4 and every +4).
3. **`Defensive Stance` merges `Combat Expertise` and `Fighting Defensively`**: BAB +1 option giving `-1` melee attack/CMB for `+1` dodge AC per step, scaling at BAB +4 and every +4 (PDF p. 34).
4. **CRB-scoped maneuver bundles + new `Hamstring` maneuver**: In 2012, `Deft Maneuvers` included Dirty Trick, Reposition, and Steal, and `Powerful Maneuvers` included Drag. In 2021 (PDF pp. 15, 24, 34), `Deft Maneuvers` (Dex 13) covers trip, disarm, and feint; `Powerful Maneuvers` (Str 13, BAB +1) covers bull rush, the new `Hamstring` maneuver, overrun, and sunder.
5. **`Greater Two-Weapon Fighting` lowered to Dex 15**: In 2012, it required Dex 17. In 2021 (PDF p. 19), prerequisites are `Dex 15, Two-Weapon Fighting, BAB +6`, automatically adding the 3rd off-hand attack at BAB +11.
6. **`Dodge` movement AoO bonus is +5 total (+4 additional)**: Clarifies the 2012 `+4` phrasing as `+1` dodge AC increasing to `+5` against movement AoOs (PDF pp. 8, 15).
7. **`Agile Combatant` replaces `Agile Maneuvers`**: Wielding a finesse weapon gives Dex-to-CMB on disarm, sunder, and trip for free; `Agile Combatant` (no prereq) adds Dex-to-CMB on bull rush, grapple, hamstring, and overrun (PDF p. 5).
8. **10 New/Revised Feats & Expanded Changes**: Adds `Unarmed Combatant` (Dex 13, 1d6/1d4 unarmed, lethal/nonlethal, Improved Grapple), `Scorpion Stance` (replaces `Scorpion Style`), `Iron Guard`, `Savage Charge`, `Powerful Stride`, `Whirling Cleave`, `Greater Hamstring`, `Weapon Proficiency`; changes `Whirlwind Attack` to require `Combat Reflexes` (dropping Int 13, Combat Expertise, Mobility); expands `Shield Focus` (+5 AC vs ranged), `Greater Shield Focus` (applies vs ranged touch), `Deflect Arrows` (works with `Shield Focus`), `Catch Off-Guard` (Dex 13, Unarmed Combatant, absorbs `Throw Anything`), `Manyshot` (allows crossbow and sling), `Rapid Reload` (free action slings), `Run` (5x speed), and `Natural Spell` (works with Wizard change shape).
9. **PDF Internal Discrepancies**: Four Table 1-1 entries omit or lag behind full feat text (`Catch Off-Guard` p. 7 vs p. 13; `Improvised Weapon Mastery` p. 7 vs p. 21; `Parting Shot` p. 10 vs p. 24; `Unseat` p. 9 vs p. 30). Per PDF pp. 5 and 33, feat descriptions govern over summary tables.

## 4. Implementation Blueprint (Optional Proof Branch)

Keep all 1PP defaults untouched and gate EitR 2021 behind `use_elephant_in_the_room: bool = False`.

1. **Lean 4** ([CharacterLegality.lean](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/formal/PF1e/CharacterLegality.lean), [FeatSchedule.lean](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/formal/PF1e/FeatSchedule.lean), [CombatRules.lean](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/formal/PF1e/CombatRules.lean), [RuleOverride.lean](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/formal/PF1e/RuleOverride.lean)):
   - Create `formal/PF1e/ElephantInTheRoom.lean` encoding EitR prerequisite aliases (`Dodge` -> `Mobility`, `Unarmed Combatant` -> `Improved Unarmed Strike` / `Improved Grapple`, etc.), removed-feat bans, and `Savage Charge` (Tier-4 exception allowing `Vital Strike` on `.charge` and `.springAttack`).
   - Add `useElephantInTheRoom : Bool := false` to `BuildCertificate`.
2. **Z3 Prover** ([z3_legality_prover.py](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/pf1_sys/z3_legality_prover.py)):
   - Add `use_elephant_in_the_room: bool = False` to `BuildSpec`.
   - Load `dataset/pf1_ir_v1/eitr_2021_overrides.json` as an overlay over `feats_dag.jsonl`, reject the 19 removed feats, enforce altered prerequisites, update `MONK_BONUS_FEATS` / `ANIMAL_COMPANION_FEATS` / Ranger / Unchained Rogue rules, and update `CombatRoutineClaim` checks (`Risky Strike` without feat, light-weapon `Risky Strike`, `Savage Charge` Vital Strike, and `Greater Two-Weapon Fighting` BAB +11 auto-scaling).
3. **Engine** ([overrides.py](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/engine/overrides.py), [maneuvers.py](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/engine/maneuvers.py), `engine/sim.py`):
   - Add `build_eitr_2021_override_engine()` in `engine/overrides.py`.
   - Support `Deft Maneuvers`, `Powerful Maneuvers`, `Unarmed Combatant`, `Agile Combatant`, Finesse-weapon Dex-to-CMB, and the `Hamstring` maneuver (`entangled`, crit-immune/magical-flight checks) in `engine/maneuvers.py`.
   - Support `Risky Strike`, `Defensive Stance`, `Savage Charge`, `Dodge` +5 AoO AC, and `Shield Focus` +4 ranged AC in `engine/sim.py`.
4. **Impact on Verified Build Inventory** ([fighter12_spring_heeled_reach_reaper.json](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/builds/entries/fighter12_spring_heeled_reach_reaper.json)):
   - `Power Attack` (L1) and `Mobility` (L2) are removed and replaced for free by `Risky Strike` and `Dodge`, freeing **2 feat slots** while upgrading `Improved Critical`, `Weapon Focus`, and `Weapon Specialization` from Bardiche-only to the full `Polearms` group.
   - `Spring-Heeled Style/Sprint/Reaping` and `Circling Mongoose` satisfy `Mobility` via EitR `Dodge`, and `Vital Strike` + `Savage Charge` can legally combine with `Spring Attack`.
   - In [alchemist12_fast_bombs_nova.json](file:///Users/taylor/.t3/scratch/2026-12-05-i-ve-got-two-zip-87f2a769/builds/entries/alchemist12_fast_bombs_nova.json), `Precise Shot` must precede `Point-Blank Shot` at L1, and `Improved Two-Weapon Fighting` (L9) becomes `Greater Two-Weapon Fighting` (Dex 15, BAB +6).
