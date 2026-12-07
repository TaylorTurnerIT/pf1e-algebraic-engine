# PF1e Verified Build Inventory

Every build in this directory is stored as canonical JSON under `builds/entries/`, verified live against Z3 (`66` axioms) and Lean 4 `v1.2.0` (`191` theorems, `0 sorryAx`), and rendered to a synchronized character sheet under `builds/sheets/`.

Regenerate and verify the full inventory at any time:

```bash
PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all --render
```

| Build | Category | Chassis | Point Buy | WBL Spent | Headline Metric | Z3 + Lean | Sheet |
|---|---|---|---:|---:|---|---|---|
| **Fast Bombs Touch-AC Nova (Alchemist 12)** | `player_viable` | Human Alchemist 12 | 20 pt | `101,100 / 108,000 gp` | 5 Touch-AC bombs/round (6 hasted), 6d6+8 direct + 14 splash | `PASS` | [alchemist12_fast_bombs_nova.md](sheets/alchemist12_fast_bombs_nova.md) |
| **Spring-Heeled Reach Reaper (Fighter 12)** | `player_viable` | Human Fighter 12 | 20 pt | `106,513 / 108,000 gp` | 115.0 mean CR 12 DPR (Reaping + AoO) / 127.7 solo DPR | `PASS` | [fighter12_spring_heeled_reach_reaper.md](sheets/fighter12_spring_heeled_reach_reaper.md) |
| **Dual-Trait Metamagic Compressor (Wizard 12)** | `player_viable` | Human Wizard 12 | 20 pt | `103,000 / 108,000 gp` | Empowered Maximized Fireball in 6th slot (+9 packed w/ Rod); DC 27 6th-lvl control | `PASS` | [wizard12_metamagic_fireball_compressor.md](sheets/wizard12_metamagic_fireball_compressor.md) |
| **11-Class Lawful Good Save Dip Monster (L12)** | `legal_raw_extreme` | Human 11-Class Multiclass (L12) | 32 pt | `61,000 / 108,000 gp` | +96 combined saves (Fort +37 / Ref +28 / Will +31) | +69 Fractional | `PASS` | [l12_11class_franken_save_dip.md](sheets/l12_11class_franken_save_dip.md) |

> `original_book_verified: false` across all entries because printed Paizo rulebook PDFs are not on disk. All legality checks use the local Rules-IR `v3.4.0` catalog, PSRD SQLite databases, and Paizo FAQ rules modeled in this repository.
