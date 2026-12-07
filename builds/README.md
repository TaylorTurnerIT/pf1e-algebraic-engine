# PF1e Verified Build Inventory Format

This directory stores Pathfinder 1e builds in one consistent, machine-verifiable format so every character sheet stays synchronized with live formal verification.

## Directory Layout

- `builds/entries/<build_id>.json` — Canonical source-of-truth JSON for each build.
- `builds/sheets/<build_id>.md` — Auto-generated readable character sheet (do not edit manually; regenerate from JSON).
- `builds/INDEX.md` — Auto-generated comparison table of all builds in the inventory.
- `builds/registry.json` — Auto-generated machine-readable catalog index.

## Categories

- `player_viable` — Standard 20-point buy, playable from Level 1 through target level, single-item `<= 50%` WBL guideline compliant, and AMF-resilient feat prerequisites (`check_amf_no_gear: true`).
- `legal_raw_extreme` — Legal RAW upper-bound benchmarks verified under Z3 and Lean 4 (for example, multiclass save-dip ceilings).

## Rulesets

- `"ruleset": "paizo_1pp"` (default when omitted) — Standard first-party Paizo Pathfinder 1e rules (`use_elephant_in_the_room: false`), rendered as `1PP`.
- `"ruleset": "elephant_in_the_room_2021"` — Optional third-party *Elephant in the Room: Feat Taxes in Pathfinder* (2021 edition, `use_elephant_in_the_room: true`), rendered as `EitR 2021 (3PP)`.

## Build Value, 3-Regime Endurance & Balance-Band Scoring

Each build is scored through `pf1_sys/build_value_function.py` and `pf1_sys/adventuring_day_regimes.py` across six axes (`offense`, `defense`, `saves`, `action_sustainability`, `economy_leverage`, `versatility_resilience`) and three adventuring-day regimes (`short_day`: 2 encounters / 6 rounds / 1.5h; `normal_day`: 4 encounters / 16 rounds / 4.0h; `grueling_crawl`: 8 encounters / 32 rounds / 8.0h) calibrated against empirical CR-L bestiary cohorts (`3,658` creatures), Paizo Table 1-1 baselines, WBL Table 12-4, and Medium-track Encounter Treasure Table 12-5. Running `--verify-all` (or `--render` when missing) stores `value_evaluation` (`overall_power_index`, `balance_band`, `short_day_power_index`, `normal_day_power_index`, `grueling_crawl_power_index`, `regime_volatility`, `endurance_archetype`, `gm_pacing_diagnosis`, `regimes`, `axis_scores`, `floor_failures`, `ceiling_breakouts`, `benchmark_cr`, `original_book_verified: false`) on each entry and in `builds/registry.json`, and renders the `Short / Norm / Crawl` and `Band & Endurance` columns in `builds/INDEX.md` plus the 3-regime stress table in each sheet. Balance bands are `UNDERPOWERED_TRAP`, `SKEWED_SPECIALIST`, `HEALTHY_TABLE_VIABLE`, `HIGH_OP_BORDERLINE`, and `COMICALLY_OP_OUTLIER`; endurance archetypes are `ALL_DAY_WORKHORSE`, `MODERATE_ATTRITION`, `FIFTEEN_MINUTE_NOVA`, and `GOLD_BLEED_BURNER`.

## Workflow

1. Add a new build file at `builds/entries/<build_id>.json` following `schema_version: "1.0.0"`.
2. Verify against live Z3 (`67` axioms) and Lean 4 `v1.3.0` (`215` theorems) and regenerate all sheets and index files:

```bash
PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all --render
```

All entries keep `original_book_verified: false` because printed Paizo rulebook PDFs are not on disk.
