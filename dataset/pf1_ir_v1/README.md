# PF1e Rules-IR v3.4 Dataset

Standalone, schema-validated, errata-reconciled, Paizo-cited Pathfinder 1st Edition rules dataset.
Backed by a two-layer formal verification core and campaign priors across 22 official Paizo Adventure Paths plus The Emerald Spire Superdungeon:
- **Lean 4.31.0 Trusted Kernel (`formal/PF1e/`, `v1.2.0`):** 191 machine-checked PF1e rules theorems (`0 sorryAx`, `0` custom axioms) covering Tier-0 Specific-Overrides-General precedence, universal `AbilityKind` (`Spell` / `Sp` / `Su` / `Ex` / `Na`) CRB/FAQ lattice, full `List.Perm` bonus stacking, embedded 54-class/480-feature anti-spoof character legality, multi-body DependentLink lifecycles, Combat Maneuvers, Universal Monster Rules, 2/3/4-player Shapley power algebra, Tier-3 Eidolon Evolution DAG / Drawbacks / Fractional Base Bonuses / Exploit-Loop Guards, Tier-4 Occult/Kineticist / Mythic / Firearms & Class Pools, universal Inherited-Rules (`X inherits from Y, EXCEPT Z`) theorems, and decidable build certificates (`by decide`).
- **Z3 5.5.0 SMT Solver (`pf1_sys/z3_legality_prover.py`):** Full-catalog legality verification across 3,069 catalog spells (2,905 25-class catalog + 164 Artemis delta spells), chronological level 1-20 progression checking, coupled Eidolon/Companion/Summon/Combat/Tier-3/Tier-4/AbilityType/InheritedRules/CEGAR-Round-2 sub-provers, minimal `unsat_core()` citations across 66 tracked axioms (`20/20` legal builds proven, `135/135` trap builds caught with exact axiom citations), and level 1-20 progression synthesis.
- **Campaign & Bestiary Priors (`pf1_sys/all23_ap_priors_engine.py`):** Empirical statblock priors across 22 official PF1e Adventure Paths plus The Emerald Spire Superdungeon, cross-checked against 3,658 Artemis structured creatures.
- **Ability-Type Matrix (`ability_type_matrix.json`):** Machine-readable CRB Special Ability Types + Paizo 2015 SLA Prerequisite FAQ + Mythic `Amazing Initiative` policy matrix (`block_spells_and_sla` vs `raw_spells_only`).
- **Inherited-Rules Matrix (`inherited_rules_matrix.json`):** Machine-readable 6-chain `X inherits from Y, EXCEPT Z` resolution matrix (`engine/inherited_rules.py`) covering Alchemist Extracts vs Spells/Potions, Rays & Weapon-Like Spells vs Ranged Weapons/Firearms, Monk vs Non-Monk Unarmed Strike, Combat Maneuvers vs Attack Rolls, Scroll vs Wand vs Staff, and Polymorph Subschool vs Target Creature with Tier 0 precedence traces.

## Files (20,484 Total Active IR Records)

- `classes.jsonl` — 54 official classes (base, hybrid, occult, unchained, alternate, and 10 prestige classes; 480 canonical `class_feature:*` definitions).
- `archetypes.jsonl` — 40 iconic archetypes with canonical replacement/alteration diffs and optional swap semantics.
- `conditions.jsonl` — 36 PF1e conditions with escalation lattices and CRB Appendix 2 penalties.
- `races.jsonl` — 80 official PF1e races with SKU book citations.
- `traits.jsonl` — 1987 character traits (including 25 errata-verified iconic traits) with category exclusivity tags.
- `weapons.jsonl` — 499 weapons with crit ranges, handedness, damage types, and special qualities.
- `armors_shields.jsonl` — 76 armors, shields, and special materials (Mithral, Adamantine, Cold Iron, Silver, Darkwood, Dragonhide).
- `enchantments.jsonl` — 25 iconic weapon and armor special abilities with errata exclusions.
- `subclasses.jsonl` — 34 PSRD-Data verbatim Cleric domains, Sorcerer bloodlines, Oracle mysteries, and Witch patrons.
- `afflictions.jsonl` — 10 iconic poisons, diseases, and curses.
- `feats_dag.jsonl` — 2,929 structured feat prerequisite DAG nodes (`first_level_only`, BAB, ability, skill, and feat prerequisites).
- `spells_catalog.jsonl` — 2,905 spells across 25 class spell lists (including `summoner_unchained`), 25 descriptors, saves, and SR.
- `artemis_delta_spells.jsonl` (164) — Artemis Tabletop API delta spells closing the remaining spell catalog gap (3,069 total catalog spells).
- `artemis_bestiary_structured.jsonl` (3,658) — Artemis Tabletop API structured creatures with CR, saves, AC/touch/flat-footed, BAB/CMB/CMD, DR/SR, immunities, resistances, and attack counts.
- `artemis_delta_items.jsonl` (2,783) — Artemis Tabletop API delta items closing the magic/equipment item catalog gap.
- `items_standalone.jsonl` (1,131), `items_dependent.jsonl` (218), & `items_deferred_queue.jsonl` (0) — 100% of class-dependent items unblocked (`0` deferred).
- `feats.jsonl` (181), `spells.jsonl` (1,763), `buffs.jsonl` (189) — rich prose & Foundry direct combat records.
- `eidolon_evolutions.jsonl` (80) — Tier 3 Eidolon Evolution DAG nodes with APG/Unchained overrides, base-form gates, and prerequisite evolutions.
- `alternate_racial_traits.jsonl` (1,642) — Tier 3 racial and alternate racial traits with explicit replaced base-trait mappings.
- `drawbacks_and_fcb.json` — 67 character drawbacks, 341 racial favored class bonuses, and Unchained fractional base bonus rules.
- `mythic_adventures_catalog.json` — Tier 4 Mythic Adventures catalog (6 paths, 162 feats, 276 mythic spell entries, 511 abilities).
- `occult_and_kineticist_catalog.json` — Tier 4 Occult & Kineticist catalog (6 occult classes, 81 rituals, Psychic & Burn rules).
- `class_pools_and_firearms_catalog.json` — Tier 4 Firearms & Class Pools catalog (35 firearms, 7 class resource pools).
- `multibody_summon_tables.json` — Verbatim PSRD Multi-Body & Summon I-IX tables (95 Summon Monster, 90 Summon Nature's Ally).
- `universal_monster_rules.json` — 10 Universal Monster Rules IR definitions.
- `z3_lean_axioms.json` & `formal_rules_axioms.json` — formal axiom citations linked to source books, Paizo FAQs, Z3 axioms (66), and Lean 4 theorems (191).
- `inherited_rules_matrix.json` & `ability_type_matrix.json` — machine-readable 6-chain Inherited-Rules (`X inherits from Y, EXCEPT Z`) and Ability-Type policy matrices with Tier 0 precedence traces.
- `three_way_triangulation.json`, `rules_digest.json`, & `schema.json` — three-way provenance snapshot, core rules digest, and IR JSON schema.
- `manifest.json` — Build provenance, counts, errata audit totals, and verifier log.
