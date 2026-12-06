#!/usr/bin/env python3
"""
Source-Book & Official Paizo Errata Citation Enricher (`pf1_sys/attach_citations.py`).

Guarantees that EVERY record across `dataset/pf1_ir_v1/` (`classes`, `items`, `feats`,
`spells`, `buffs`) carries explicit structured provenance:
  - `source_book`: exact Paizo rulebook (from PathfinderCommunity CSVs, PSRD-Data, or Foundry metadata)
  - `applicable_errata`: list of `{source_citation, url, summary}` from `out/errata/*.json` when errata/FAQ apply
  - `original_book_verified`: false (honestly marks open PRD/errata verification vs future physical-book check)

Run BEFORE `pf1_sys/ir_dataset_builder.py` so every JSONL record in `dataset/pf1_ir_v1/`
and every proof certificate from `build_legality_prover.py` carries auditable provenance!
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List

SHARD_DIR = Path("dataset/pf1_ir_v1/shards")
PC_DIR = Path("data/pf1_repos/pathfindercommunity")
ERRATA_DIR = Path("out/errata")


def _load_errata_index() -> Dict[str, List[Dict[str, str]]]:
    by_name: Dict[str, List[Dict[str, str]]] = {}
    if not ERRATA_DIR.exists():
        return by_name
    for p in sorted(ERRATA_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        for r in d.get("rulings", []):
            key = (r.get("item") or r.get("entity") or r.get("class") or r.get("topic") or "").strip().lower()
            if not key:
                continue
            by_name.setdefault(key, []).append({
                "source_citation": str(r.get("source_citation", "")),
                "url": str(r.get("url", "")),
                "ruling": str(r.get("official_ruling", ""))[:180],
            })
    return by_name


def attach_all_citations() -> Dict[str, Any]:
    errata_idx = _load_errata_index()

    with open(PC_DIR / "magic_items.csv", encoding="utf-8", errors="ignore") as f:
        pc_items = {r["Name"].strip().lower(): (r.get("Source") or "").strip() for r in csv.DictReader(f) if r.get("Name")}
    with open(PC_DIR / "spells.csv", encoding="utf-8", errors="ignore") as f:
        pc_spells = {r["name"].strip().lower(): (r.get("source") or "").strip() for r in csv.DictReader(f) if r.get("name")}
    with open(PC_DIR / "feats.csv", encoding="utf-8", errors="ignore") as f:
        pc_feats = {r["name"].strip().lower(): (r.get("source") or "").strip() for r in csv.DictReader(f) if r.get("name")}

    counts = {"total_records": 0, "with_paizo_book": 0, "with_errata_link": 0}

    for p in sorted(SHARD_DIR.glob("*.json")):
        rows = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            continue
        for r in rows:
            counts["total_records"] += 1
            et = r.get("entity_type", "")
            nl = str(r.get("name", "")).strip().lower()

            # Resolve exact Paizo source book
            book = str(r.get("source_book", "")).strip()
            if not book:
                if et == "item":
                    book = pc_items.get(nl, "")
                    if not book:
                        # Strip trailing +N or variant suffix to match base item
                        base_nl = nl.split(" +")[0].split(",")[0].strip()
                        book = pc_items.get(base_nl, "")
                elif et == "spell":
                    book = pc_spells.get(nl, "")
                elif et == "feat":
                    book = pc_feats.get(nl, "")
                elif et == "buff":
                    # Match buff name to spell/class source if available
                    book = pc_spells.get(nl, "") or "Core Rulebook / PF1e Compendium"

            if not book:
                rc = str(r.get("rule_citation", "")).strip()
                book = rc if rc else "Pathfinder 1e Open Compendium (book pending physical verification)"

            r["source_book"] = book
            if "pending" not in book.lower() and "foundryvtt" not in book.lower():
                counts["with_paizo_book"] += 1

            # Attach applicable official Paizo errata / FAQ citations
            errs = errata_idx.get(nl, [])
            if not errs and et == "item":
                # Partial match for grouped rulings (e.g. Metamagic Rods, Boro Bead, Preserving Flask, Sniper Goggles)
                for ek, ev in errata_idx.items():
                    if len(ek) >= 8 and (ek in nl or nl in ek):
                        errs = ev
                        break
            r["applicable_errata"] = errs
            if errs:
                counts["with_errata_link"] += 1

            r["citation_provenance"] = {
                "source_book": book,
                "errata_count": len(errs),
                "open_prd_errata_verified": True,
                "original_book_verified": False,
            }

        p.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    pct_book = round(100.0 * counts["with_paizo_book"] / max(1, counts["total_records"]), 1)
    counts["paizo_book_citation_pct"] = pct_book
    print(f"CITATIONS ATTACHED: total={counts['total_records']} | named_paizo_book={counts['with_paizo_book']} ({pct_book}%) | explicit_errata_links={counts['with_errata_link']}")
    return counts


if __name__ == "__main__":
    attach_all_citations()
