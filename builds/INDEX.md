# PF1e Verified Build Inventory

Every build in this directory is stored as canonical JSON under `builds/entries/`, verified live against Z3 (`67` axioms) and Lean 4 `v1.3.0` (`215` theorems, `0 sorryAx`), and rendered to a synchronized character sheet under `builds/sheets/`.

Regenerate and verify the full inventory at any time:

```bash
PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all --render
```

| Build | Category | Ruleset | Chassis | Point Buy | WBL Spent | Headline Metric | Short / Norm / Crawl | Band & Endurance | Z3 + Lean | Sheet |
|---|---|---|---|---:|---:|---|---|---|---|---|
| **Fast Bombs Touch-AC Nova (Alchemist 12, EitR 2021)** | `player_viable` | EitR 2021 (3PP) | Human Alchemist 12 | 20 pt | `101,100 / 108,000 gp` | 5 Touch-AC bombs/round (6 hasted), 6d6+8 direct + 14 splash (EitR GTWF) | `54.2 / 39.3 / 35.8` | `UNDERPOWERED_TRAP` / `FIFTEEN_MINUTE_NOVA` | `PASS` | [alchemist12_fast_bombs_eitr.md](sheets/alchemist12_fast_bombs_eitr.md) |
| **Fast Bombs Touch-AC Nova (Alchemist 12)** | `player_viable` | 1PP | Human Alchemist 12 | 20 pt | `101,100 / 108,000 gp` | 5 Touch-AC bombs/round (6 hasted), 6d6+8 direct + 14 splash | `54.2 / 39.3 / 35.8` | `UNDERPOWERED_TRAP` / `FIFTEEN_MINUTE_NOVA` | `PASS` | [alchemist12_fast_bombs_nova.md](sheets/alchemist12_fast_bombs_nova.md) |
| **Valet Crafter & Potion Pareto Champion (Alchemist 12)** | `player_viable` | 1PP | Human Alchemist 12 | 20 pt | `107,510 / 108,000 gp` | Master Craftsman + CWI + Valet (4x craft speed) | ~1.93x eff. WBL | AC 33-37 + 50% Displacement + 6d6 SA | `72.3 / 72.0 / 65.4` | `HIGH_OP_BORDERLINE` / `MODERATE_ATTRITION` | `PASS` | [alchemist12_valet_craft_potion_champion.md](sheets/alchemist12_valet_craft_potion_champion.md) |
| **Valet Crafter & Potion Champion (Alchemist 12, EitR 2021)** | `player_viable` | EitR 2021 (3PP) | Human Alchemist 12 | 20 pt | `107,510 / 108,000 gp` | EitR 2021 Risky Strike + Dodge (+5 AoO AC) + Master Craftsman + CWI + Valet (4x) | AC 34-38 + 50% Displacement | `72.9 / 72.6 / 65.9` | `HIGH_OP_BORDERLINE` / `MODERATE_ATTRITION` | `PASS` | [alchemist12_valet_craft_potion_eitr.md](sheets/alchemist12_valet_craft_potion_eitr.md) |
| **Consumable Potion Cheese Vivisectionist (Alchemist 12)** | `player_viable` | 1PP | Human Alchemist 12 | 20 pt | `107,510 / 108,000 gp` | 60,200 gp (56% WBL) in potions/elixirs | AC 33-37 + 50% Displacement + 6d6 Sneak Attack | `72.0 / 71.7 / 65.1` | `HIGH_OP_BORDERLINE` / `MODERATE_ATTRITION` | `PASS` | [alchemist12_vivisectionist_potion_master.md](sheets/alchemist12_vivisectionist_potion_master.md) |
| **Well-Rounded Living Ooze (Unchained Monk 1 / Cave Druid 11)** | `player_viable` | 1PP | Half-Orc Unchained Monk 1 / Druid 11 | 20 pt | `108,000 / 108,000 gp` | 24/7 Unarmored Ooze (AC 30 / Touch 22, Sv +18/+14/+19) | 72.3 zero-spell / 115.5 Strong-Jaw DPR + Full-HD Companion | `69.3 / 69.3 / 67.7` | `HEALTHY_TABLE_VIABLE` / `MODERATE_ATTRITION` | `PASS` | [druid12_cave_ooze_shaper.md](sheets/druid12_cave_ooze_shaper.md) |
| **Spring-Heeled Reach Reaper (Fighter 12)** | `player_viable` | 1PP | Human Fighter 12 | 20 pt | `106,513 / 108,000 gp` | 115.0 mean CR 12 DPR (Reaping + AoO) / 127.7 solo DPR | `61.4 / 61.2 / 61.0` | `HEALTHY_TABLE_VIABLE` / `ALL_DAY_WORKHORSE` | `PASS` | [fighter12_spring_heeled_reach_reaper.md](sheets/fighter12_spring_heeled_reach_reaper.md) |
| **Spring-Heeled Savage Reaper (Fighter 12, EitR 2021)** | `player_viable` | EitR 2021 (3PP) | Human Fighter 12 | 20 pt | `106,513 / 108,000 gp` | 118.9 mean CR 12 DPR (2-target Reaping w/ IVS + AoO) / 83.7 single-target + AoO | `62.3 / 61.9 / 61.5` | `HEALTHY_TABLE_VIABLE` / `ALL_DAY_WORKHORSE` | `PASS` | [fighter12_spring_heeled_savage_reaper_eitr.md](sheets/fighter12_spring_heeled_savage_reaper_eitr.md) |
| **Dual-Trait Metamagic Compressor (Wizard 12)** | `player_viable` | 1PP | Human Wizard 12 | 20 pt | `103,000 / 108,000 gp` | Empowered Maximized Fireball in 6th slot (+9 packed w/ Rod); DC 27 6th-lvl control | `50.2 / 47.9 / 41.0` | `HEALTHY_TABLE_VIABLE` / `MODERATE_ATTRITION` | `PASS` | [wizard12_metamagic_fireball_compressor.md](sheets/wizard12_metamagic_fireball_compressor.md) |
| **11-Class Lawful Good Save Dip Monster (L12)** | `legal_raw_extreme` | 1PP | Human 11-Class Multiclass (L12) | 32 pt | `61,000 / 108,000 gp` | +96 combined saves (Fort +37 / Ref +28 / Will +31) | +69 Fractional | `36.3 / 36.3 / 36.3` | `SKEWED_SPECIALIST` / `ALL_DAY_WORKHORSE` | `PASS` | [l12_11class_franken_save_dip.md](sheets/l12_11class_franken_save_dip.md) |

> `original_book_verified: false` across all entries because printed Paizo rulebook PDFs are not on disk. All legality checks use the local Rules-IR `v3.4.0` catalog, PSRD SQLite databases, and Paizo FAQ rules modeled in this repository.
