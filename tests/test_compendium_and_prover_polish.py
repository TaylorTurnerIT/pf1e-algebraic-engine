#!/usr/bin/env python3
"""Validation suite for v10.0 Public Compendium, README refresh, and read-only proficiency IR invariants.

Run via:
    PYTHONPATH=. .venv/bin/python tests/test_compendium_and_prover_polish.py
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
COMPENDIUM_SCRIPT = ROOT / "pf1_sys" / "render_compendium.py"
COMPENDIUM_HTML = ROOT / "out" / "pf1_algebraic_compendium.html"
README_PATH = ROOT / "README.md"


def _extract_embedded_json(html_text: str) -> dict:
    m = re.search(r'<script id="compendium-data" type="application/json">(.*?)</script>', html_text, re.S)
    assert m is not None, "Missing <script id='compendium-data' type='application/json'> payload"
    return json.loads(m.group(1).replace("<\\/", "</"))


def test_render_compendium_and_html_structure() -> None:
    proc = subprocess.run(
        [sys.executable, str(COMPENDIUM_SCRIPT)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"render_compendium.py failed: {proc.stderr}\n{proc.stdout}"
    assert COMPENDIUM_HTML.exists(), "out/pf1_algebraic_compendium.html was not generated"
    html_text = COMPENDIUM_HTML.read_text(encoding="utf-8")
    assert len(html_text) > 100_000, f"Unexpectedly small compendium HTML: {len(html_text)} bytes"

    # Zero-CDN invariant
    ext_refs = re.findall(r'(?:src|href)\s*=\s*["\']https?://', html_text, re.I)
    assert ext_refs == [], f"Found disallowed external CDN references: {ext_refs}"

    # Prominent provenance statement in visible HTML
    assert "original_book_verified: false" in html_text, "Missing visible original_book_verified: false badge"

    # All 5 core tab panels present
    for panel_id in ("panel-overview", "panel-crossbound", "panel-builds", "panel-aps", "panel-roguelike"):
        assert f'id="{panel_id}"' in html_text, f"Missing tab panel {panel_id}"

    # Syntax-check inline JS with node when available
    if shutil.which("node"):
        scripts = re.findall(r"<script>(.*?)</script>", html_text, re.S)
        assert len(scripts) == 1, f"Expected 1 inline JS block, found {len(scripts)}"
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(scripts[0])
            js_path = pathlib.Path(tf.name)
        try:
            chk = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True, check=False)
            assert chk.returncode == 0, f"Inline JS syntax error: {chk.stderr}"
        finally:
            js_path.unlink(missing_ok=True)


def test_compendium_embedded_payload_exact_counts() -> None:
    html_text = COMPENDIUM_HTML.read_text(encoding="utf-8")
    data = _extract_embedded_json(html_text)

    assert data["original_book_verified"] is False
    assert data["release_version"] == "v10.0"

    ov = data["overview"]
    assert ov["z3_axioms_count"] == 67
    assert len(ov["z3_axioms"]) == 67
    assert ov["lean_version"] == "v1.3.0"
    assert ov["lean_theorems_count"] >= 245
    assert ov["legal_passed"] == 20 and ov["legal_total"] == 20
    assert ov["traps_caught"] == 135 and ov["traps_total"] == 135
    assert ov["eitr_passed"] == 14 and ov["eitr_total"] == 14
    assert ov["searched_genomes"] == 14352000
    assert ov["verified_builds_count"] == 41
    assert ov["standard_30_count"] == 30
    assert ov["benchmark_10_count"] == 10
    assert ov["custom_builds_count"] == 1
    assert ov["cross_bound_count"] == 129
    assert ov["roguelike_campaigns"] == 360
    assert ov["ap_priors_count"] == 23

    # Cross-bound matrix: 129 entries (33 items, 55 feats, 41 abilities) across 6 tiers
    cb = data["cross_bound"]
    assert len(cb) == 129
    assert sum(1 for r in cb if r["domain"] == "items") == 33
    assert sum(1 for r in cb if r["domain"] == "feats") == 55
    assert sum(1 for r in cb if r["domain"] == "abilities") == 41
    tier_counts = {}
    for r in cb:
        tier_counts[r["category"]] = tier_counts.get(r["category"], 0) + 1
        assert r["name"].strip()
        assert r["evidence_lower"].strip()
        assert r["evidence_middle"].strip()
        assert r["evidence_upper"].strip()
        assert r["verdict"].strip()
        assert isinstance(r["has_eitr_shift"], bool)
    assert tier_counts == {
        "universally_great": 29,
        "floor_raising_mid_hero": 28,
        "ceiling_breaking_upper_enabler": 19,
        "situational_chassis_specific": 35,
        "pacing_regime_trap": 7,
        "universally_bad_or_trap": 11,
    }, f"Unexpected tier counts: {tier_counts}"
    shifted = sum(1 for r in cb if r["has_eitr_shift"])
    assert 30 <= shifted <= 90, f"Unexpected shifted count: {shifted}"

    # Verified build library: 41 unique builds
    builds = data["builds"]
    assert len(builds) == 41
    assert len({b["build_id"] for b in builds}) == 41
    assert sum(1 for b in builds if b["collection"] == "standard_30") == 30
    assert sum(1 for b in builds if b["collection"] == "benchmark_10") == 10
    assert sum(1 for b in builds if b["collection"] == "custom_1") == 1
    for b in builds:
        assert b["z3_status"] == "PROVEN_LEGAL"
        assert b["lean_kernel_verified"] is True
        assert b["wbl_spent_gp"] > 0
        assert b["normal_day_pi"] > 0
        assert b["online_level"] >= 1
        assert b["early_vs_late_tradeoff"].strip()
        assert b["cap_before_20"].strip()

    # 23 Campaign priors (22 official APs + Emerald Spire)
    ap = data["ap_priors"]
    assert ap["count"] == 23
    assert ap["official_ap_count"] == 22
    assert len(ap["campaigns"]) == 23
    assert ap["baseline"]["statblock_count"] == 1750
    for c in ap["campaigns"]:
        assert c["statblock_count"] > 0
        assert c["full_ac_mean"] > 0
        assert 0.0 < c["shadow_conj_specialist_pct"] <= 100.0
        assert c["tactical_profile"].strip()

    # 360 Roguelike campaigns (36 configs, 3-8 PCs, 1PP vs EitR) + 10 takeaways
    rl = data["roguelike"]
    assert rl["total_campaigns"] == 360
    assert len(rl["summaries"]) == 36
    assert {s["ruleset"] for s in rl["summaries"]} == {"paizo_1pp", "eitr_2021"}
    assert {s["party_size"] for s in rl["summaries"]} == {3, 4, 5, 6, 8}
    assert len(rl["top_10_takeaways"]) == 10


def test_optional_wave2_v10_engine_detection() -> None:
    from pf1_sys.render_compendium import _collect_optional_v10_engines

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = pathlib.Path(tmp)
        out_dir = tmp_root / "out"
        out_dir.mkdir(parents=True)

        # Empty -> zero engines, no crash
        empty_res = _collect_optional_v10_engines(tmp_root)
        assert empty_res == {"available": []}

        # Populated with all 3 optional Wave-2 artifacts
        for fname in (
            "pf1_career_curves_1_to_20.json",
            "pf1_gm_encounter_tuner_showcase.json",
            "pf1_illusion_combat_benchmark.json",
        ):
            (out_dir / fname).write_text(
                json.dumps({
                    "original_book_verified": False,
                    "total_runs": 42,
                    "summary": {"status": "ok", "score": 99.5},
                    "records": [1, 2, 3],
                }),
                encoding="utf-8",
            )
        full_res = _collect_optional_v10_engines(tmp_root)
        assert len(full_res["available"]) == 3
        assert {e["key"] for e in full_res["available"]} == {
            "career_curves",
            "gm_encounter_tuner",
            "illusion_benchmark",
        }
        assert all(e["original_book_verified"] is False for e in full_res["available"])


def test_readme_v10_completeness_and_links() -> None:
    text = README_PATH.read_text(encoding="utf-8")
    required_snippets = [
        "v10.0",
        "original_book_verified: false",
        "67",
        "215",
        "v1.3.0",
        "135/135",
        "41",
        "129",
        "360",
        "23",
        'export PATH="$HOME/.elan/bin:$PATH"',
        "PYTHONPATH=. .venv/bin/python",
        "out/pf1_algebraic_compendium.html",
        "builds/standard_30/INDEX.md",
        "out/pf1_cross_bound_power_analysis.md",
        "out/pf1_roguelike_benchmark_report.json",
        "Career Curves",
        "Illusion",
        "Build Auditor",
        "GM Encounter Tuner",
    ]
    for snippet in required_snippets:
        assert snippet in text, f"README.md missing required v10.0 content: {snippet!r}"

    # Verify every local markdown link in README.md resolves to an existing file/directory
    for _, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", text):
        if target.startswith(("http://", "https://", "#")):
            continue
        resolved = ROOT / target
        assert resolved.exists(), f"Broken local link in README.md: {target}"


def test_readonly_proficiency_ir_audit_invariants() -> None:
    """Confirm IR class count and proficiency-prereq feat IDs used by the Wave-2 Z3 rule-shape spec."""
    classes = [
        json.loads(line)
        for line in (ROOT / "dataset" / "pf1_ir_v1" / "classes.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(classes) == 54, f"Expected 54 classes in classes.jsonl, got {len(classes)}"

    dag = json.loads((ROOT / "dataset" / "pf1_ir_v1" / "shards" / "pc_feats_dag.json").read_text(encoding="utf-8"))
    by_id = {f["id"]: f for f in dag}
    expected_prof_ids = {
        "feat:shield_proficiency",
        "feat:tower_shield_proficiency",
        "feat:light_armor_proficiency",
        "feat:medium_armor_proficiency",
        "feat:heavy_armor_proficiency",
        "feat:simple_weapon_proficiency",
        "feat:martial_weapon_proficiency",
    }
    missing = expected_prof_ids - set(by_id)
    assert not missing, f"Missing expected proficiency feat IDs in pc_feats_dag.json: {missing}"

    gated = [
        f["name"]
        for f in dag
        if any(
            "proficiency" in str(p).lower() and "exotic" not in str(p).lower()
            for p in (f.get("prerequisite_feats") or [])
        )
    ]
    assert len(gated) >= 21, f"Expected >=21 non-exotic proficiency-gated feats in DAG, found {len(gated)}"
    for iconic in ("Shield Focus", "Improved Shield Bash", "Tower Shield Specialist", "Arcane Armor Training", "Arcane Armor Mastery", "Hellknight Aegis"):
        assert iconic in gated, f"Expected iconic proficiency-gated feat {iconic!r} in DAG"


def main() -> None:
    tests = [
        test_render_compendium_and_html_structure,
        test_compendium_embedded_payload_exact_counts,
        test_optional_wave2_v10_engine_detection,
        test_readme_v10_completeness_and_links,
        test_readonly_proficiency_ir_audit_invariants,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nALL {len(tests)}/{len(tests)} COMPENDIUM & PROVER POLISH TESTS PASSED.")


if __name__ == "__main__":
    main()
