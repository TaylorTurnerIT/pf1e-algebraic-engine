# Pathfinder 1e Algebraic Engine & Rules-IR (v10.0)

This repository implements a formal legality prover, a tactical combat engine, a cross-bound power analyzer, and a standalone Rules-IR dataset for Pathfinder First Edition.

> **Provenance (`original_book_verified: false`):** Printed Paizo rulebooks are not on disk. Every proof, catalog record, and benchmark report sets `original_book_verified: false`. All results derive from the local Rules-IR `v3.4.0` dataset, PSRD SQLite databases, `pf1-statblock-library`, and modeled Paizo FAQ rules.

## Release v10.0 Snapshot

- **Formal Prover:** `67` Z3 `QF_LIA` axioms and `215` Lean 4 `v1.3.0` theorems (`0 sorryAx`). Self-tests cover `20/20` legal Z3+Lean certificates, `135/135` exact-axiom traps, and `14/14` optional Elephant in the Room (2021) checks.
- **Rules-IR `v3.4.0`:** `54` classes, `41` archetypes, `2,928`-feat DAG, `3,069` spells, `1,987` traits, `1,349` items, `499` weapons, `76` armors and shields, `80` races, `1,642` alternate racial traits, `80` eidolon evolutions, `67` drawbacks, and `36` conditions.
- **Verified Build Library:** `41` Z3+Lean verified Level 12 builds (`30` Standard Table builds, `10` Benchmark builds, and `1` Custom Tactical Illusionist).
- **Empirical Coverage:** `14,352,000` CEGAR QD genomes evaluated (`610` MAP-Elites cells), `129` cross-bound options stratified across `6` tiers, `360` multi-fight roguelike campaigns (`3–8` PCs), and `23` campaign priors (`2,983` unique printed statblocks).

## Core Pillars & Artifacts

### 1. Public Offline Compendium
- Open [out/pf1_algebraic_compendium.html](out/pf1_algebraic_compendium.html) in any browser with zero external CDN dependencies.
- Regenerate the compendium from live JSON reports with [pf1_sys/render_compendium.py](pf1_sys/render_compendium.py).
- The compendium unifies Prover Status, the `129`-entry Cross-Bound Power Matrix, the `41`-build Verified Library, `23` AP Priors, and `360` Roguelike Benchmarks.

### 2. Formal Legality Prover & Rules-IR
- [pf1_sys/z3_legality_prover.py](pf1_sys/z3_legality_prover.py) verifies character legality in Z3 `QF_LIA` and exports Lean 4 certificates checked by [formal/Main.lean](formal/Main.lean).
- Generalized IR rule-shape evaluators enforce class-level prerequisites, archetype feature propagation, spell-level casting gates, and feat alignment bounds across all `2,928` catalog feats.
- [dataset/pf1_ir_v1/README.md](dataset/pf1_ir_v1/README.md) documents the schema-validated Rules-IR `v3.4.0` files.

### 3. Verified Build Library (41 Builds)
- **Standard 30 (Middle-Bound Yardstick):** [builds/standard_30/INDEX.md](builds/standard_30/INDEX.md) and [builds/standard_30/registry.json](builds/standard_30/registry.json) hold `30` single-class Paizo 1PP builds (`20-point-buy`, `<= 108,000 gp` WBL, Normal Day `47.37–62.75`, median `58.77`, `30/30` `HEALTHY_TABLE_VIABLE`).
- **Certified Benchmarks (10 Builds):** [builds/INDEX.md](builds/INDEX.md) and [builds/registry.json](builds/registry.json) track high-optimization anchors, EitR 2021 counterparts, and trap stress-tests verified by [pf1_sys/build_inventory.py](pf1_sys/build_inventory.py).
- **Custom Tactical Showcase (1 Build):** [builds/custom/custom_01_gnome_illusionist_tactician.json](builds/custom/custom_01_gnome_illusionist_tactician.json) demonstrates creative illusion and action-economy play under strict RAW verification.

### 4. Cross-Bound Power Analysis (129 Options)
- [out/pf1_cross_bound_power_analysis.md](out/pf1_cross_bound_power_analysis.md) compares `33` magic items, `55` feats, and `41` class abilities, spells, traits, and dips across Lower, Middle, and Upper bounds.
- Raw structured data lives in [out/cross_bound/items_analysis.json](out/cross_bound/items_analysis.json), [out/cross_bound/feats_analysis.json](out/cross_bound/feats_analysis.json), and [out/cross_bound/abilities_analysis.json](out/cross_bound/abilities_analysis.json).
- Each option includes Lower, Middle, and Upper evidence plus Paizo 1PP versus Elephant in the Room (2021) shift analysis.

### 5. Tactical Combat Engine, 3-Act Roguelike & 23 AP Priors
- [engine/sim.py](engine/sim.py), [engine/spatial.py](engine/spatial.py), [engine/belief.py](engine/belief.py), and [engine/tactical_ai.py](engine/tactical_ai.py) execute 3D tactical combat with threat grids, polymorph rules, maneuvers, and belief tracking.
- [pf1_sys/roguelike/](pf1_sys/roguelike/) and [scripts/run_roguelike_cli.py](scripts/run_roguelike_cli.py) run branching 3-Act campaigns across `3–8` PC parties. Benchmark telemetry is stored in [out/pf1_roguelike_benchmark_report.json](out/pf1_roguelike_benchmark_report.json).
- [out/pf1_all23_ap_campaign_priors_report.json](out/pf1_all23_ap_campaign_priors_report.json) reports AC, Fortitude, Reflex, Will, Spell Resistance, and Shadow Conjuration reality across `22` official PF1e Adventure Paths and the Emerald Spire Megadungeon.

### 6. v10.0 Tabletop & Analysis Modules
- **Illusion Combat Runtime:** [engine/illusion_runtime.py](engine/illusion_runtime.py) models figments, disbelief interaction actions, Threatening Illusion, Shadow Gambit, Conceal Spell, and Solid Shadows with benchmark data in [out/pf1_illusion_combat_benchmark.json](out/pf1_illusion_combat_benchmark.json).
- **GM Encounter Tuner:** [pf1_sys/gm_encounter_tuner.py](pf1_sys/gm_encounter_tuner.py) tunes encounter challenge ratings and pacing budgets against verified party power bands (showcase output: `out/pf1_gm_encounter_tuner_showcase.json`).
- **1–20 Career Curves:** Evaluates level-by-level progression breakpoints, online levels, and pre-20 ceilings across verified chassis (report output: `out/pf1_career_curves_1_to_20.json`).
- **Build Auditor:** Combines Z3 legality proofs, `BonusLedger` overlap checks in [pf1_sys/rules_compiler.py](pf1_sys/rules_compiler.py), and 3-regime scoring in [pf1_sys/build_value_function.py](pf1_sys/build_value_function.py). The auditor flags illegal prerequisites, wasted gold, and pacing traps.

## Verification & Local Commands

Prefix Lean and prover commands with the local `elan` toolchain path. Run Python scripts through `.venv/bin/python` with `PYTHONPATH=.` because `.venv` does not install `pytest` or `pyyaml`.

```bash
export PATH="$HOME/.elan/bin:$PATH"

# 1. Run Z3 + Lean 4 legality prover self-test (20/20 legal, 135/135 traps, 14/14 EitR)
PYTHONPATH=. .venv/bin/python pf1_sys/z3_legality_prover.py

# 2. Verify all 10 certified benchmark builds through Z3 and Lean 4
PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all

# 3. Rebuild the standalone v10.0 HTML Compendium
PYTHONPATH=. .venv/bin/python pf1_sys/render_compendium.py

# 4. Run all verification test suites
for t in tests/test_*.py; do
  PYTHONPATH=. .venv/bin/python "$t"
done
```

To run the interactive tabletop sandbox or the 3-Act roguelike CLI locally:

```bash
PYTHONPATH=. .venv/bin/python scripts/play_sandbox.py
PYTHONPATH=. .venv/bin/python scripts/run_roguelike_cli.py
```

## Provenance & Rules Discipline

- Every report, catalog file, and build entry maintains `original_book_verified: false` unless verified directly against physical or official Paizo sourcebooks.
- Elephant in the Room (2021) is an opt-in third-party ruleset (`use_elephant_in_the_room=True`) and stays strictly isolated from Paizo 1PP proofs.
- [AGENTS.md](AGENTS.md) documents the engineering guidelines and CEGAR invariants for this repository.
