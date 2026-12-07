---
name: cegar-rule-refinement
description: Run an iterative CEGAR build-discovery and generalized rule-shape refinement cycle across PF1e Z3/Lean proofs and combat models.
---

# CEGAR Build Discovery & Generalized Rule-Shape Refinement

Use this procedure whenever auditing a discovery batch or sealing newly exposed PF1e rule cracks.

## Step 1: Audit Batch Outputs Before Editing

Inspect `out/cegar_batches/overnight_qd_archive_1pp.json`, `overnight_qd_archive_eitr.json`, and `overnight_suspicious_builds.json`:

1. Check Top-10 Hall of Fame and Top-10 Healthy Workhorses in both rulesets.
2. Check all 15 `per_chassis_best` winners. Flag any single dip, feat, trait, or item strategy dominating unrelated chassis.
3. Inspect top builds in every Sentinel category (`HIGH_AC`, `HIGH_DPR`, `HIGH_NORM`, `HIGH_MINSAVE`, `HIGH_CTRL`, `HIGH_EFF_MV`).
4. Check `cross_class_brokenness_dna` for unexpected `elite_share_pct` or `mean_delta_power_index` outliers (often caused by un-gated trait or dip bonuses).

## Step 2: Mine the Generalized Rule Shape in the IR

Before writing a patch for any single feat, archetype, or class crack, scan `dataset/pf1_ir_v1/` (`feats.jsonl`, `archetypes.jsonl`, `classes.jsonl`, `items.jsonl`) to identify the broader syntactic or structural rule shape:

- Prerequisite text shapes: `<class> level Nth`, `Nth-level <class>`, `<X> class feature`, `ability to cast Nth-level spells`, `<X> alignment`, `or` alternatives, `see special`.
- Archetype IR fields: `replaces_features`, `alters_features`, `adds_features[].min_level`.
- Combat/resource shapes: weapon-category restrictions, state exclusions (e.g., Rage vs. casting), finite buff duration clocks, per-spell-list crafting gates, and typed bonus non-stacking.

Implement the generalized parser or conservation rule rather than a single-entity patch whenever the shape covers multiple IR entities.

## Step 3: Patch Prover, Model, and Regression Tests

1. Ensure no background multiprocessing workers are running before editing Python modules.
2. Seal RAW legality cracks in `pf1_sys/z3_legality_prover.py` (preserving `QF_LIA` performance, `static_false_tags`, and existing `20/20` legal / `135/135` traps / `14/14` EitR self-test counts).
3. Seal combat/endurance model cracks in `pf1_sys/adventuring_day_regimes.py` and `pf1_sys/overnight_qd_search.py`, and bump `MODEL_VERSION` if scoring changed.
4. Add both negative trap tests (`PROVEN_ILLEGAL_UNSAT` + exact `axiom_id`) and positive boundary/equivalence tests (`PROVEN_LEGAL`) to `tests/test_discovery_tier1.py`.

## Step 4: Verify Regressions, Resume Next Batch, and Certify

1. Run `tests/test_discovery_tier1.py`, `tests/test_value_function_and_optimizer.py`, and `pf1_sys/z3_legality_prover.py`.
2. Run the next bounded batch with `--resume --out-dir out/cegar_batches` and verify score recalibration, CEGAR evictions, Sentinel convergence, and parallel Lean 4 `v1.3.0` certification.
3. Before committing, run all 10 `tests/test_*.py` suites and `pf1_sys/build_inventory.py --verify-all`.
