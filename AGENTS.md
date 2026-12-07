# PF1e Algebraic Engine — Repository Guidelines

These rules govern all formal verification, combat modeling, build discovery, and testing work in this repository.

## 1. Generalize Rule Shapes Before Patching Specifics

- When an audit, trap, or suspicious build exposes a missing rule (for example, `Greater Weapon Focus` missing `fighter level 8th`, `Cave Druid` delaying `wild shape` to level 6, or `Swashbuckler` Parry applied to a Longbow), **first scan the IR catalog** (`dataset/pf1_ir_v1/feats.jsonl`, `archetypes.jsonl`, `classes.jsonl`, `items.jsonl`) to find the generalized shape of the rule.
- Prefer data-driven rule-shape parsers over single-feat or single-class special cases whenever a recurring pattern exists:
  - **Class-level prerequisites:** `<class> level Nth` and `Nth-level <class>`, including disjunctive `or` clauses (`base attack bonus +X or fighter level N`) and official PF1e class equivalences (Unchained classes, Fighter-level equivalents).
  - **Class-feature prerequisites with archetype propagation:** `<feature> class feature` resolved against base class unlocks AND each active archetype's `replaces_features`, `alters_features`, and `adds_features.min_level` fields.
  - **Spell-level casting prerequisites:** `ability to cast Nth-level [arcane|divine|psychic] spells` at acquisition level (excluding Alchemist extracts per Paizo FAQ 2013).
  - **Alignment prerequisites:** `<lawful|chaotic|good|evil|neutral|non-...> alignment` constrained directly on the Z3 alignment variable.
  - **Action, weapon, and resource preconditions:** Check weapon-type eligibility (e.g., light/one-handed piercing melee for Parry), state exclusivity (e.g., Rage blocks spellcasting), and resource slot conservation (e.g., exact 2nd-level extract slots for Alchemical Allocation) across every chassis, not only the one that triggered the bug.
- Pair every newly sealed Z3 axiom with **both**:
  1. At least one negative trap asserting `PROVEN_ILLEGAL_UNSAT` with the expected `axiom_id` in `unsat_core`.
  2. At least one positive boundary or class-equivalence test asserting `PROVEN_LEGAL`.

## 2. Iterative CEGAR Discovery Workflow

- Prefer bounded multi-core batches (`pf1_sys/overnight_qd_search.py --minutes ... --resume`) followed by forensic review over unattended blind runs.
- After every batch, audit:
  1. Top Hall of Fame and Top Healthy Workhorses (`paizo_1pp` and `elephant_in_the_room_2021`).
  2. All 15 Per-Chassis winners (watch for one dip or strategy winning across unrelated chassis).
  3. Every Sentinel flag category (`HIGH_AC`, `HIGH_DPR`, `HIGH_NORM`, `HIGH_MINSAVE`, `HIGH_CTRL`, `HIGH_EFF_MV`).
  4. Cross-Class Brokenness DNA (`elite_share_pct` and `mean_delta_power_index` spikes often point to un-gated trait/dip bonuses).
- Separate **Z3 Prover Cracks** (RAW-illegal builds passing verification) from **Combat/Endurance Model Cracks** (RAW-legal builds receiving phantom uptime, free action economy, stacked typed bonuses, or unconserved resource pools).
- Bump `MODEL_VERSION` in `pf1_sys/overnight_qd_search.py` whenever combat or endurance scoring changes, so `--resume` re-verifies and re-scores all prior genomes while resetting stale DNA statistics.
- **Never edit imported Python modules while multiprocessing search or Lean worker processes are running.** Wait for the batch to finish first.

## 3. Strict RAW Honesty, Conservation Laws, and Provenance

- Keep `original_book_verified: false` in every generated report, catalog entry, and archive unless verified directly against physical or official Paizo sourcebooks.
- Never weaken assertions or edit existing trap fixtures (such as `Trap_130`) to hide prover behavior changes.
- Keep the built-in self-test in `pf1_sys/z3_legality_prover.py` at `20/20` legal, `135/135` traps, and `14/14` EitR checks (`tests/test_cegar_50.py` asserts `traps_total == 135`). Add all new CEGAR prover regression traps and positive boundary checks to `tests/test_discovery_tier1.py`.
- Enforce conservation across all three regimes (Short Day, Normal Day, Grueling Crawl):
  - Never floor short-duration buffs (`10 min/lvl` Mutagen dips) up to 30+ minutes.
  - Apply `hour_buff_dpr_fraction` decay across `consumable_martial`, `daily_ammo`, and `unlimited` regimes whenever a build relies on finite-duration combat buffs.
  - Require exact spell-list and caster-level eligibility for `Brew Potion` (CRB p. 549: potions cannot bypass missing spell prerequisites).
  - Do not grant `Accelerated Drinker` bonuses to builds with zero combat potions or to Alchemist extracts (Paizo FAQ 2013).
  - Restrict `top_50_healthy_workhorses` to `HEALTHY_TABLE_VIABLE` builds in `ALL_DAY_WORKHORSE` or `MODERATE_ATTRITION` (exclude `GOLD_BLEED_BURNER` and `FIFTEEN_MINUTE_NOVA`).

## 4. Z3 and Lean 4 Performance and Safety Invariants

- Use `z3.SolverFor("QF_LIA")` through the safe Python Z3 API with `_Z3_CONST_CACHE` and `_Z3_SLOT_CLAUSE_CACHE`.
  - Never use raw `z3core` C-API calls without explicit AST refcounting.
  - Never encode feat-slot assignment with uninterpreted EUF `Function` + `Distinct` (causes Ackermann blowup).
- Keep `static_false_tags` merging in `track()` / `track_bool()` (`if expr is z3_false or z3.is_false(expr):`) so static `False` checks never mask other violated axioms in `unsat_core`.
- Initialize `PF1Catalog` lookup caches before `self._load_all()` and clear them at the end of `_load_all()`.
- Always catch `subprocess.TimeoutExpired` and `OSError` around `lake env lean` calls.
- Derive `build_id` from the exact compiled `_z3_cache_key(spec)` (preserving `class_progression` and ordered feats) so Lean certification flags cannot collide across distinct builds.

## 5. Local Environment and Verification Commands

- Prefix all Lean, Lake, and prover commands with:
  ```bash
  export PATH="$HOME/.elan/bin:$PATH"
  ```
- Invoke Python using the workspace virtualenv (note: `pytest` and `pyyaml` are not installed in `.venv`):
  ```bash
  PYTHONPATH=. .venv/bin/python <script_or_test.py>
  ```
- Before committing prover, simulator, or discovery-engine changes, verify:
  1. All 10 test suites in `tests/test_*.py` pass.
  2. `pf1_sys/z3_legality_prover.py` self-test passes (`20/20` legal Z3+Lean, `135/135` traps, `14/14` EitR).
  3. `pf1_sys/build_inventory.py --verify-all` passes (`10/10` builds).
- Keep multi-megabyte raw CEGAR search archives gitignored under `out/cegar_batches/`, and store compact, git-tracked summary reports under `out/`.
