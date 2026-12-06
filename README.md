# Pathfinder 1e Algebraic Tactical Engine & Rules-IR Dataset

A zero-leak Pathfinder 1e tactical combat engine, algebraic bonus-stacking optimizer, multi-chapter Adventure Path simulator, and standalone reusable Rules-IR dataset (`dataset/pf1_ir_v1/`).

## Components

- `engine/`: Zero-leak tactical combat engine (3D spatial geometry, `IncrementalThreatGrid`, Epoch-TMS `BeliefBoardV2`, native `6x16` CMA-ES weights, live `Summon Monster`, live `Polymorph`, exact `Mirror Image` image-pop physics).
- `pf1_sys/`: Join-semilattice `BonusLedger`, Foundry AST formula evaluator, `3,028`-spell compiler, `198`-template composer, `12`-class WBL optimizer, `3,564`-feat DAG + `10` Prestige Class compiler, 8-AP campaign runner, and the Rules-IR compiler & deterministic verifier.
- `dataset/pf1_ir_v1/`: Standalone, schema-validated, dependency-ordered Pathfinder 1e Rules-IR dataset (`classes`, `standalone items`, `class-feature-dependent items`, `feats`, `spells`, and official PRD rule cross-references).
- `sandbox/` & `scripts/play_sandbox.py`: Local interactive web tabletop & 8-AP campaign sandbox.

## Quickstart

```sh
python3 -m venv .venv && .venv/bin/pip install numpy scipy scikit-learn
.venv/bin/python scripts/fetch_upstream_pf1.py
.venv/bin/python scripts/play_sandbox.py
```
