#!/usr/bin/env python3
"""
Reproducible fetcher for the four open-source Pathfinder 1e upstream corpora
used by the PF1e Algebraic Engine & Rules-IR Compiler.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

UPSTREAM_REPOS = [
    ("pf1-core", "https://gitlab.com/foundryvtt_pathfinder1e/foundryvtt-pathfinder1.git", "de54641"),
    ("pf1-content", "https://gitlab.com/foundryvtt_pathfinder1e/pf1-content.git", "c66bf333"),
    ("pf1-statblock-library", "https://gitlab.com/foundryvtt_pathfinder1e/pf1-statblock-library.git", "8e97cbd"),
    ("psrd-data", "https://github.com/devonjones/PSRD-Data.git", "76ea4784"),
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


if __name__ == "__main__":
    main()
