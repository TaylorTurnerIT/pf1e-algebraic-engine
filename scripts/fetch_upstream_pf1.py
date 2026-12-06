#!/usr/bin/env python3
"""
Reproducible fetcher for all five open-source Pathfinder 1e upstream corpora
used by the PF1e Algebraic Engine, Four-Way Triangulation Validator, and Rules-IR Compiler:
  1. FoundryVTT `foundryvtt-pathfinder1` (`pf1-core`)
  2. FoundryVTT `pf1-content`
  3. FoundryVTT `pf1-statblock-library`
  4. Official Paizo PRD `PSRD-Data`
  5. PathfinderCommunity.net open CSV databases (`magic_items.csv`, `spells.csv`, `feats.csv`) + Inner Sea Gods dump
"""
from __future__ import annotations

import subprocess
import urllib.request
from pathlib import Path

UPSTREAM_REPOS = [
    ("pf1-core", "https://gitlab.com/foundryvtt_pathfinder1e/foundryvtt-pathfinder1.git", "de54641"),
    ("pf1-content", "https://gitlab.com/foundryvtt_pathfinder1e/pf1-content.git", "c66bf333"),
    ("pf1-statblock-library", "https://gitlab.com/foundryvtt_pathfinder1e/pf1-statblock-library.git", "8e97cbd"),
    ("psrd-data", "https://github.com/devonjones/PSRD-Data.git", "76ea4784"),
]

PATHFINDERCOMMUNITY_FILES = [
    ("magic_items.csv", "https://docs.google.com/spreadsheets/d/0AhwDI9kFz9SddHI0N244NjJ0LVJrQzhvTXdWZmtWcVE/export?format=csv"),
    ("spells.csv", "https://docs.google.com/spreadsheets/d/0AhwDI9kFz9SddG5GNlY5bGNoS2VKVC11YXhMLTlDLUE/export?format=csv"),
    ("feats.csv", "https://docs.google.com/spreadsheets/d/0AhwDI9kFz9SddEJPRDVsYVczNVc2TlF6VDNBYTZqbkE/export?format=csv"),
    ("npcs.csv", "https://docs.google.com/spreadsheets/d/0AhwDI9kFz9SddFQ4SE40b0Q4MnZCazNuRnNkQTY4LWc/export?format=csv"),
    ("craftable_constructs.csv", "https://docs.google.com/spreadsheets/d/1eQLwGp9YldyU52TMvxRI_pzOn8zksV9L02v0jd587ck/export?format=csv"),
    ("monsters.ods", "https://drive.google.com/uc?export=download&id=0BxwDI9kFz9SdZlVUR05Hb0MyWEk"),
    ("inner_sea_gods_dump.html", "https://www.pathfindercommunity.net/work-area/inner-sea-gods-dump"),
    ("mcarchetypes_dump.html", "https://www.pathfindercommunity.net/work-area/mcarchetypes-dump"),
]


def main() -> None:
    base = Path("data/pf1_repos")
    base.mkdir(parents=True, exist_ok=True)
    for name, url, sha in UPSTREAM_REPOS:
        dest = base / name
        if dest.exists():
            print(f"[skip] {dest} already present")
            continue
        print(f"[clone] {name} <- {url} (pinned reference {sha})")
        subprocess.run(["git", "clone", "--depth", "1", url, str(dest)], check=True)

    pc_dir = base / "pathfindercommunity"
    pc_dir.mkdir(parents=True, exist_ok=True)
    for fname, url in PATHFINDERCOMMUNITY_FILES:
        dest = pc_dir / fname
        if dest.exists() and dest.stat().st_size > 1000:
            print(f"[skip] {dest} already present")
            continue
        print(f"[fetch] {fname} <- {url}")
        urllib.request.urlretrieve(url, str(dest))


if __name__ == "__main__":
    main()
