# PF1e Rules-IR v1.0 Dataset (Pilot)

Standalone, schema-validated, dependency-ordered Pathfinder 1st Edition rules dataset.
Zero FoundryVTT runtime dependency. Every record passes `pf1_sys/ir_schema.py` algebraic verification against official Paizo PRD (`PSRD-Data`) bonus types and safe AST formulas.

## Files

- `schema.json` — Canonical JSON schema, official PF1e bonus types, targets, and activations.
- `classes.jsonl` — 8 holistic class IR graphs (97 canonical `class_feature:*` definitions, 64 interaction hooks).
- `items_standalone.jsonl` — 217 verified standalone magic/wondrous items (zero-token Foundry direct ports + Codex Luna compiled prose).
- `items_dependent.jsonl` — 27 verified class-feature-dependent items unblocked by compiled `classes.jsonl`.
- `items_deferred_queue.jsonl` — 379 explicitly deferred items awaiting parent class IR compilation.
- `feats.jsonl` — 45 verified prose-compiled feats with prerequisites, triggers, and combat effects.
- `spells.jsonl` — 35 verified multi-stage/utility combat spells (`Dispel Magic`, `Stoneskin`, `Dimension Door`, `Black Tentacles`, etc.).
- `manifest.json` — Build provenance, counts, and verifier audit log.
