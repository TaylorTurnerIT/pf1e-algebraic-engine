# PF1e Rules-IR v2.5 Dataset

Standalone, schema-validated, errata-reconciled, Paizo-cited Pathfinder 1st Edition rules dataset.
Backed by a two-layer formal verification core:
- **Lean 4.31.0 Trusted Kernel (`formal/PF1e/`):** 120 machine-checked PF1e rules theorems (`0 sorryAx`, `0` custom axioms) covering Tier-0 Specific-Overrides-General precedence, full `List.Perm` bonus stacking, embedded 54-class/480-feature anti-spoof character legality, multi-body DependentLink lifecycles, Combat Maneuvers, Universal Monster Rules, 2/3/4-player Shapley power algebra, Tier-3 Eidolon Evolution DAG / Drawbacks / Fractional Base Bonuses / Exploit-Loop Guards, Tier-4 Occult/Kineticist / Mythic / Firearms & Class Pools, and decidable build certificates (`by decide`).
- **Z3 5.5.0 SMT Solver (`pf1_sys/z3_legality_prover.py`):** Full-catalog legality verification, chronological level 1-20 progression checking, coupled Eidolon/Companion/Summon/Combat/Tier-3/Tier-4 sub-provers, minimal `unsat_core()` citations across 41 tracked axioms, and level 1-20 progression synthesis.

## Files (14,043 Total Active IR Records)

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
- `feats_dag.jsonl` — 2929 structured feat prerequisite DAG nodes (`first_level_only`, BAB, ability, skill, and feat prerequisites).
- `spells_catalog.jsonl` — 2905 spells across 25 class spell lists (including `summoner_unchained`), 25 descriptors, saves, and SR.
- `artemis_delta_spells.jsonl` (164) — Artemis Tabletop API delta spells closing the remaining spell catalog gap.
- `items_standalone.jsonl` (1131) & `items_dependent.jsonl` (218) — 100% of class-dependent items unblocked (`0` deferred).
- `feats.jsonl` (181), `spells.jsonl` (1763), `buffs.jsonl` (189) — rich prose & Foundry direct combat records.
- `eidolon_evolutions.jsonl` (80) — Tier 3 Eidolon Evolution DAG nodes with APG/Unchained overrides, base-form gates, and prerequisite evolutions.
- `alternate_racial_traits.jsonl` (1642) — Tier 3 racial and alternate racial traits with explicit replaced base-trait mappings.
- `drawbacks_and_fcb.json` — 67 character drawbacks, 341 racial favored class bonuses, and Unchained fractional base bonus rules.
- `mythic_adventures_catalog.json` — Tier 4 Mythic Adventures catalog (6 paths, 162 feats, 276 mythic spell entries, 511 abilities).
- `occult_and_kineticist_catalog.json` — Tier 4 Occult & Kineticist catalog (6 occult classes, 81 rituals, Psychic & Burn rules).
- `class_pools_and_firearms_catalog.json` — Tier 4 Firearms & Class Pools catalog (35 firearms, 7 class resource pools).
- `z3_lean_axioms.json` & `formal_rules_axioms.json` — formal axiom citations linked to source books, Paizo FAQs, and Lean 4 theorems.
- `manifest.json` — Build provenance, counts, errata audit totals, and verifier log.
