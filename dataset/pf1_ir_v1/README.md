# PF1e Rules-IR v1.1 Dataset

Standalone, schema-validated, errata-reconciled, dependency-ordered Pathfinder 1st Edition rules dataset.
Zero FoundryVTT runtime dependency. Every record passes `pf1_sys/ir_schema.py` algebraic verification,
three-way triangulation (`foundryvtt-pathfinder1` vs official Paizo `PSRD-Data` + Paizo Errata/FAQ),
and supports formal character build-legality proofs via `pf1_sys/build_legality_prover.py`.

## Files

- `schema.json` — Canonical JSON schema, official PF1e bonus types, stacking rules (CRB p.208), targets, and activations.
- `formal_rules_axioms.json` — 26 quantified machine-checkable PF1e PRD + Errata axioms for build-legality proofs.
- `classes.jsonl` — 26 holistic class IR graphs (279 canonical `class_feature:*` definitions, 173 interaction hooks).
- `items_standalone.jsonl` — 1131 verified standalone magic/wondrous items (zero-token Foundry ports + Codex Luna high-fidelity prose).
- `items_dependent.jsonl` — 218 verified class-feature-dependent items unblocked across all 26 holistic classes.
- `items_deferred_queue.jsonl` — 0 remaining deferred items.
- `feats.jsonl` — 181 verified feats (Codex Luna prose + Foundry direct structured changes).
- `spells.jsonl` — 1763 verified spells (Codex Luna complex/utility spells + Foundry deterministic spells, three-way SR verified).
- `buffs.jsonl` — 189 verified structured combat buffs.
- `three_way_triangulation.json` — Automated three-way validation report (`pf1-core` vs `PSRD-Data` + Errata vs Rules-IR).
- `manifest.json` — Build provenance, counts, errata audit totals, and verifier log.
