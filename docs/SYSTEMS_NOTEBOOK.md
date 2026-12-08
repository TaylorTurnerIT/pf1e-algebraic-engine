# PF1e Algebraic Engine — Permanent Systems Notebook

> **Provenance:** `"original_book_verified": false` across all code, datasets, builds, and reports in this repository because printed Paizo sourcebooks are not stored on disk.

This notebook catalogs every separate system built or designed in this repository so architectural decisions, exact file paths, run commands, empirical results, and honest caveats stay preserved outside chat history.

---

## System 1: Formal RAW Legality Prover (`Z3 QF_LIA` + `Lean 4 v1.3.0`)

- **Purpose:** Machine-verify Pathfinder 1e character builds against strict Paizo 1PP RAW and optional *Elephant in the Room* (2021) rules without weakening legality checks.
- **Core Files:**
  - `pf1_sys/z3_legality_prover.py` — `67` tracked Z3 axioms, `20/20` legal anchors, `135/135` adversarial traps, `14/14` EitR checks, generalized IR rule-shape parsers (class-level prerequisites, archetype feature propagation, spell-level casting, alignment, generalized class-proficiency feat auto-grants).
  - `formal/PF1e/` — `215` Lean 4 `v1.3.0` theorems (`0` `sorry`) covering bonus stacking algebra, feat scheduling, WBL/enchantment bounds, and EitR overrides.
  - `pf1_sys/build_inventory.py` — Canonical 10-build benchmark inventory (`builds/entries/`, `builds/registry.json`).
  - `tests/test_cegar_50.py`, `tests/test_discovery_tier1.py`, `tests/test_eitr_2021.py`.
- **Commands:**
  ```bash
  export PATH="$HOME/.elan/bin:$PATH"
  PYTHONPATH=. .venv/bin/python pf1_sys/z3_legality_prover.py
  PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all
  ```
- **Known Prover Hardening Backlog (`out/cegar_opt1_defense_dips_backprop.json`):** `7` adversarial backprop findings remain queued for future sealing, including grounding free `BonusLedgerEntry` claims (`A_DEFENSE_GROUNDING_01`), enforcing armor max-Dex on `is_stat_replacement` AC entries (`Sidestep Secret`), requiring non-empty `ability_mod` on stat replacements, bounding `base_abilities` point-buy caps, pricing `Bracers of Armor +N` / custom slotless items, canonicalizing `Haste`/`Boots of Speed`/`Blessing of Fervor` dodge aliases, and fixing the `class:shifter` alignment shard mismatch (`"Any neutral"` vs `"Any non-neutral"`) in `dataset/pf1_ir_v1/shards/classes_occult_final.json`.

---

## System 2: Programmatic Build Discovery, Standard 30 Yardstick & Cross-Bound Analysis

- **Purpose:** Establish empirical Lower, Middle, and Upper bounds of PF1e power across Short (`6` rd), Normal (`16` rd), and Grueling Crawl (`32` rd) adventuring days, and classify items, feats, and class abilities across all three bounds.
- **Core Files:**
  - `pf1_sys/overnight_qd_search.py` — Multi-core resumable CEGAR MAP-Elites search (`14,352,000` cumulative evaluated builds across `610` cells, `paizo_1pp` + `elephant_in_the_room_2021`).
  - `pf1_sys/build_value_function.py` & `pf1_sys/adventuring_day_regimes.py` — 6-axis value function and 3-regime resource conservation engine.
  - `pf1_sys/standard_builds_30.py`, `builds/standard_30/INDEX.md`, `builds/standard_30/registry.json` — `30` single-class Level 12 Paizo 1PP standard-table builds (`30/30` Z3 + Lean 4 + AMF legal, `HEALTHY_TABLE_VIABLE`, Normal Day PI `47.37–62.75`, median `58.77`, mean `56.38`).
  - `builds/custom/custom_01_gnome_illusionist_tactician.json` — Verified creative-play Level 12 Gnome Illusionist (`47.52` Normal Day PI, `HEALTHY_TABLE_VIABLE`).
  - `pf1_sys/render_cross_bound_report.py`, `out/pf1_cross_bound_power_analysis.md`, `out/cross_bound/{items,feats,abilities}_analysis.json` — `129`-entry 6-tier taxonomy (`33` items, `55` feats, `41` abilities/spells/traits/dips).
  - `tests/test_value_function_and_optimizer.py`, `tests/test_standard_30_and_cross_bound.py`.
- **Commands:**
  ```bash
  export PATH="$HOME/.elan/bin:$PATH"
  PYTHONPATH=. .venv/bin/python pf1_sys/standard_builds_30.py --verify-all --render
  PYTHONPATH=. .venv/bin/python pf1_sys/render_cross_bound_report.py
  ```

---

## System 3: Level 1–20 Career Curves & Tier-Inversion Engine

- **Purpose:** Break out of the Level 12 snapshot by tracking full `1–20` character trajectories (`Levels 1, 5, 8, 12, 16, 20`), Bestiary CR scaling (`n = 3,658`), martial-vs-caster crossovers, pre-20 soft caps, and spell/feat/item tier inversions.
- **Core Files:**
  - `pf1_sys/career_curves.py`
  - `out/pf1_career_curves_1_to_20.json` & `out/pf1_career_curves_1_to_20.md`
  - `tests/test_career_curves.py` (`6/6` tests passed; `72/72` live Z3 checkpoints legal).
- **Key Findings:**
  - Full 9th-level casters overtake pure martials at **Level `13.12` (Short)**, **Level `13.70` (Normal)**, and **Level `16.03` (Crawl)** (pure Wizards cross at **Level `16.63–17.46`**).
  - CR 20 Bestiary monsters jump to **`42.6%` `True Seeing`** (`63.8%` anti-illusion senses), `83.0%` SR, `85.1%` DR, and `68.1%` Huge+ size, capping pure Trip Fighters and pure visual figments before Level 20.
  - Largest tier inversions: `Sleep` (`-85.2`), `Color Spray` (`-83.0`), `Wand of CLW` (`-64.0`), `Toughness` (`-60.3`), `Silent Image` (`-45.5`) decline, while `Solid Shadows` (`+36.0`), `Alchemical Allocation` (`+33.0`), `Shadow Conjuration` (`+31.0`), `Rapid Shot` (`+29.0`), and `True Seeing` (`+15.0`) climb.
- **Command:**
  ```bash
  export PATH="$HOME/.elan/bin:$PATH"
  PYTHONPATH=. .venv/bin/python pf1_sys/career_curves.py
  ```

---

## System 4: Core Tactical Combat Engine & Creative Illusion/Belief Runtime

- **Purpose:** Simulate zero-leak tactical Pathfinder 1e combat (`engine/`) including 3D geometry, Epoch-TMS belief boards, active maneuvers, dispels, Spring Attack, Shadow Magic disbelief, and creative illusion mechanics.
- **Core Files:**
  - Core combat engine: `engine/sim.py`, `engine/tactical_ai.py`, `engine/belief.py`, `engine/maneuvers.py`, `engine/shadow_magic.py`, `engine/spatial.py`, `engine/types.py`, `engine/pf1_ingest.py`.
  - Creative magic subsystem: `engine/illusion_runtime.py` (`IllusoryEffect`, `IllusionBoard`, `Effortless Trickery` swift concentration, `Extended Illusions` autopilot, `Threatening Illusion` flanking, `Shadow Gambit` snap, `Fleeting Spell` swift dismissal, `Conceal Spell` opposed checks, `Gloves of Reconnaissance` surprise scouting, `True Seeing` / `Mind Blank` / `Blindsight` / `Tremorsense` / `Scent`, and Wave-2 `IllusionSimAdapter`).
  - Benchmark & tests: `out/pf1_illusion_combat_benchmark.json`, `tests/test_illusion_and_belief_runtime.py` (`11/11` passed).
- **Important Benchmark Caveat (Gnome Illusionist Power Calibration):**
  - The `+45%` win-rate jump (`55.0% -> 100.0%`) in `out/pf1_illusion_combat_benchmark.json` **does not mean the Gnome Illusionist is broken**. It isolates creative illusion mechanics against a deliberately weak `naive_blaster_baseline` that had zero defensive buffs (`0%` caster survival), zero scouting (`0%` vs `100%` surprise round), and stood in the open casting DC 20 `Fireball` into an ambush corridor with a counterspeller.
  - Across three independent general evaluators, the exact same Gnome Illusionist scores squarely in the **healthy middle table band**: `47.52` Normal Day PI (`build_value_function.py`), `58.1` at L12 / `64.8` at L20 (`career_curves.py`), and `26.0%` composite spotlight share with `0.112` Gini in standard 4-room campaign play (`gm_encounter_tuner.py` Scenario C).

---

## System 5: Playable 3-Act Branching Roguelike & Interactive Web UI

- **Purpose:** Run multi-fight branching 3-Act PF1e dungeon campaigns for `3–8` PCs with persistent HP/slots/buff clocks, Merchant/Rest/Trap/Boss nodes, 2D animated combat grid replays, and spotlight Gini tracking.
- **Core Files:**
  - Headless campaign engine: `pf1_sys/roguelike/{models,party_factory,map_gen,encounter_director,runner}.py`, `scripts/run_roguelike_cli.py`, `out/pf1_roguelike_benchmark_report.json` (`360` campaigns).
  - Verified roster & interactive UI: `pf1_sys/roguelike/roster_loader.py` (loads all `41` verified builds: `30` Standard + `10` Benchmark + `1` Custom), `pf1_sys/roguelike/interactive_session.py`, `scripts/play_roguelike.py`, `sandbox/roguelike.html`.
  - Tests: `tests/test_roguelike_and_enemy_ai.py` (`8/8`), `tests/test_playable_roguelike_ui.py` (`7/7`).
- **Commands:**
  ```bash
  PYTHONPATH=. .venv/bin/python scripts/play_roguelike.py --host 127.0.0.1 --port 8770
  PYTHONPATH=. .venv/bin/python scripts/play_roguelike.py --smoke-test
  ```

---

## System 6: Player Build Auditor, Multi-Format Importer & Upgrade Advisor

- **Purpose:** Import character sheets from native repo JSON, Foundry VTT PF1e Actor JSON, or Pathbuilder-style JSON; run live Z3 + Lean 4 + AMF checks; detect `BonusLedger` overlaps and errata traps; benchmark against the Standard 30; compare 1PP vs. EitR 2021; and output Z3-verified upgrade prescriptions with exact `gp` and Power Index deltas.
- **Core Files:**
  - `pf1_sys/build_auditor.py`
  - `scripts/audit_build_cli.py`
  - `out/pf1_standard_30_audit_report.md` (`31` audited sheets, `43` overlap/errata findings, `190,000 gp` recoverable WBL, `74` live Z3-verified upgrades)
  - `tests/test_build_auditor.py` (`6/6`).
- **Commands:**
  ```bash
  export PATH="$HOME/.elan/bin:$PATH"
  PYTHONPATH=. .venv/bin/python scripts/audit_build_cli.py --input builds/custom/custom_01_gnome_illusionist_tactician.json
  PYTHONPATH=. .venv/bin/python scripts/audit_build_cli.py --audit-standard-30
  ```

---

## System 7: Party-Aware GM Encounter & Campaign Balance Tuner

- **Purpose:** Connect all `23` official Adventure Path priors (`out/pf1_all23_ap_campaign_priors_report.json`) and `3,658` Bestiary priors (`out/pf1_artemis_3658_bestiary_priors.json`) to live 4-room gauntlet simulation for any `3–8` PC table, flag weak-link saves and carry spotlight hogging (Gini), and automatically test minimal GM encounter tweaks to land in the target Tense & Fair zone (`70%–95%` win rate, `<=35%` cakewalk, `<=25%` TPK, `20%–70%` HP attrition).
- **Core Files:**
  - `pf1_sys/gm_encounter_tuner.py`
  - `scripts/gm_tuner_cli.py`
  - `out/pf1_gm_encounter_tuner_showcase.json` & `out/pf1_gm_encounter_tuner_showcase.md` (`4/4` showcase tables tuned cleanly to `zone_distance = 0.000`)
  - `tests/test_gm_encounter_tuner.py` (`6/6`).
- **Command:**
  ```bash
  PYTHONPATH=. .venv/bin/python scripts/gm_tuner_cli.py --party role_balanced_4 --ap rise_of_the_runelords --tune
  ```

---

## System 8: Searchable Public Web Compendium

- **Purpose:** Bundle all verified builds (`41`), cross-bound tiers (`129`), Adventure Path priors (`23`), roguelike benchmarks (`360`), prover metrics, and `v10.0` engines into a single zero-CDN, offline-ready dark-mode HTML explorer.
- **Core Files:**
  - `pf1_sys/render_compendium.py`
  - `out/pf1_algebraic_compendium.html` (`414.7 KiB`)
  - `tests/test_compendium_and_prover_polish.py` (`5/5`).
- **Command:**
  ```bash
  PYTHONPATH=. .venv/bin/python pf1_sys/render_compendium.py
  ```

---

## System 9 (Dedicated Project Created): `PF1e-Next` — Independent FoundryVTT PF1e Ecosystem

- **T3 Code Project & Workspace:** Registered as **`PF1e-Next`** (`id: mcp:4ae476ae-a35d-4334-9685-f23b3b92d4ad`) at `/Users/taylor/Projects/pf1e-next`, with `pf1e-algebraic-engine` linked as a tracked folder.
- **Purpose:** Build a standalone next-generation FoundryVTT Pathfinder 1e system (`pf1-next`) on top of `pf1-core` v11.11 (`ApplicationV2` + `TypeDataModel`) that delivers ***Pathfinder: Wrath of the Righteous* (WotR)** UI/UX ergonomics and **FoundryVTT PF2e** Rule-Element automation while strictly preserving **Paizo 1PP RAW** (zero WotR balance changes; optional EitR 2021 world toggle).
- **Unified Ecosystem Vision (Captured in `/Users/taylor/Projects/pf1e-next/docs/VISION_AND_ECOSYSTEM.md`):**
  - **Core `pf1-next` System:** Pure-TS algebraic `BonusLedger`, `14` Rule Elements, 5-stage acyclic pipeline, Unified Strikes, WotR hoverable math breakdowns, glowing stance bar, and target-aware combat/spell cards.
  - **Player Builder & Power Level Suite:** Guided automated character builder (prerequisites, archetypes, choice sets) paired with a live Standard-30 Power Level Meter, `BonusLedger` overlap/errata linter, and upgrade advisor.
  - **Party-Aware GM Encounter Tuner:** Measure any encounter or multi-room day directly against the GM's live Foundry party with TPK/cakewalk/weak-save/spotlight Gini diagnostics and minimal tuning tweaks.
  - **Playable Roguelike Mode:** Multi-Act PF1e roguelike sharing the `pf1-next` engine and character sheets (as either a Foundry companion module or standalone game).
  - **Encounter-by-Encounter Adventure Path Automation Pipeline (Future North Star):** Incremental agent workflow that converts an Adventure Path encounter by encounter into ready-to-play Foundry scenes with fully automated RAW monsters/NPCs, official or superior community battlemaps (walls, lighting, elevation), encounter-themed audio/music playlists, and pre-flight GM balance checks (keeping all copyrighted AP/map/audio assets strictly local to the user's private world).
- **Distribution & Licensing Policy (Locked In):**
  - Published **independently** via a self-hosted GitHub Releases `system.json` manifest URL, **not** listed on the official FoundryVTT package directory (respecting upstream's AI policy).
  - Uses distinct system ID **`pf1-next`** for safe side-by-side installation with upstream `pf1`, paired with a built-in one-click importer for `pf1` worlds, actors, `pf1-content`, and `pf1-statblock-library`.
  - Strictly complies with **GPL-3.0** for all code (retaining upstream copyright notices, `CREDITS.md`, modification logs, and full source) and **OGL v1.0a** for all game content (preserving the full `OGL.txt` Section 15 copyright chain while excluding Paizo Product Identity).
- **Audit & Blueprint Files (`out/foundry_pf1_audit/`):**
  - Master summary: `out/foundry_pf1_audit/FOUNDRY_PF1E_ADVERSARIAL_REVIEW_AND_PF1E_NEXT_BLUEPRINT.md`
  - Content audit (`28,179` docs, `63.9%` prose-only, `0.10%` spell-to-buff links, `54.47%` auto-compilable): `out/foundry_pf1_audit/audit_content_automation.py`, `out/foundry_pf1_audit/content_automation_report.json`
  - Rules-engine source audit (`42` ranked flaws: `12 CRITICAL`, `15 HIGH`, `34`-condition matrix): `out/foundry_pf1_audit/rules_engine_audit.md`, `out/foundry_pf1_audit/rules_engine_audit.json`
  - UX & PF2e gap audit (`3.5x–15x` click friction, `0/507` weapons in combat, `0` lines of metamagic/archetype/polymorph code): `out/foundry_pf1_audit/ux_pf2e_gap_analysis.md`, `out/foundry_pf1_audit/ux_pf2e_gap_analysis.json`
  - Technical architecture (`14` Rule Elements, pure-TS algebraic `BonusLedger`, 5-stage acyclic pipeline, WotR UX specs, 4-phase 30-week roadmap): `out/foundry_pf1_audit/pf1e_next_architecture.md`, `out/foundry_pf1_audit/pf1e_next_roadmap.json`
- **Target UX Pillar Mapping (*WotR* Ergonomics on Strict 1PP RAW):**
  1. Hoverable itemized bonus & shadowed-duplicate breakdowns on every stat and combat log roll.
  2. Persistent glowing action/stance toggle bar (`Power Attack`, `Smite`, `Rage`, `Inspire`, `Studied Target`, `Bane`, `Rapid Shot`, `Fighting Defensively`, quick-slots).
  3. Guided prerequisite-filtered Level-Up wizard and visual Archetype Diff swapper (`2,929`-feat DAG).
  4. Strict-1PP battlefield previews (hover-path AoO arrows, opposite-sides Flanking lines, Cover/Concealment icons, DR-bypass checks, token duration-ring buff badges).
  5. Spellbook Metamagic & Rod drawer without spell cloning, plus Target-Aware Combat Cards and Creative Magic UX (Figment markers, GM Disbelief Tracker, `Fleeting Spell` dismiss, `Shadow Gambit` snap, `Conceal Spell` opposed prompt).
