#!/usr/bin/env python3
"""Player-Facing CLI for the PF1e Build Auditor & Legality-Verified Upgrade Advisor.

Examples:
  PYTHONPATH=. .venv/bin/python scripts/audit_build_cli.py builds/custom/custom_01_gnome_illusionist_tactician.json
  PYTHONPATH=. .venv/bin/python scripts/audit_build_cli.py player_sheet.json --format foundry --check-lean
  PYTHONPATH=. .venv/bin/python scripts/audit_build_cli.py --audit-standard-30
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import List, Optional, Sequence

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.build_auditor import (
    audit_build,
    audit_standard_30_plus_custom,
    render_audit_markdown,
    render_standard_30_audit_report,
)
from pf1_sys.z3_legality_prover import PF1Catalog

DEFAULT_STANDARD_30_REPORT_PATH = REPO_ROOT / "out" / "pf1_standard_30_audit_report.md"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="PF1e Build Auditor, Foundry/Pathbuilder Importer & Legality-Verified Upgrade Advisor"
    )
    parser.add_argument(
        "sheet",
        nargs="?",
        help="Path to a build JSON file (native repo, Foundry VTT PF1e Actor, or Pathbuilder export)",
    )
    parser.add_argument(
        "--format",
        choices=("auto", "repo", "foundry", "pathbuilder"),
        default="auto",
        help="Input sheet format (default: auto)",
    )
    parser.add_argument(
        "--audit-standard-30",
        action="store_true",
        help="Audit all 30 Standard Table builds plus Gnome Illusionist (31 sheets) and write out/pf1_standard_30_audit_report.md",
    )
    parser.add_argument(
        "--check-lean",
        action="store_true",
        help="Also run Lean 4 v1.3.0 kernel certification alongside Z3 (67 axioms)",
    )
    parser.add_argument(
        "--no-eitr",
        action="store_true",
        help="Skip Paizo 1PP vs Elephant in the Room (2021) comparison",
    )
    parser.add_argument(
        "--max-upgrades",
        type=int,
        default=5,
        help="Maximum ranked Z3-verified upgrade prescriptions to output (default: 5)",
    )
    parser.add_argument(
        "--md-out",
        type=str,
        default=None,
        help="Write rendered Markdown report to this path",
    )
    parser.add_argument(
        "--json-out",
        type=str,
        default=None,
        help="Write full structured audit JSON to this path",
    )
    parser.add_argument(
        "--strict-legal",
        action="store_true",
        help="Return exit code 2 if any audited build fails Z3 legality",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress Markdown stdout printing (still writes output files)",
    )
    args = parser.parse_args(argv)

    if not args.audit_standard_30 and not args.sheet:
        parser.print_help()
        return 1

    cat = PF1Catalog()

    if args.audit_standard_30:
        reports = audit_standard_30_plus_custom(
            check_lean=args.check_lean,
            compare_eitr=not args.no_eitr,
            catalog=cat,
        )
        md_text = render_standard_30_audit_report(reports)
        md_path = pathlib.Path(args.md_out) if args.md_out else DEFAULT_STANDARD_30_REPORT_PATH
        md_path.parent.mkdir(parents=True, exist_ok=True)
        md_path.write_text(md_text, encoding="utf-8")

        if args.json_out:
            jp = pathlib.Path(args.json_out)
            jp.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema_version": "1.0.0",
                "original_book_verified": False,
                "audited_count": len(reports),
                "reports": reports,
            }
            jp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

        if not args.quiet:
            print(
                f"Audited {len(reports)} sheets -> {md_path} "
                f"(Z3 Legal: {sum(1 for r in reports if r['legality']['z3_legal'])}/{len(reports)}, "
                f"AMF Legal: {sum(1 for r in reports if r['legality']['amf_no_gear_legal'])}/{len(reports)}, "
                f"Total Traps: {sum(r['bonus_ledger_and_traps']['finding_count'] for r in reports)}, "
                f"Verified Upgrades: {sum(len(r['verified_upgrades']) for r in reports)})"
            )
            for r in reports:
                bm = r["standard_30_benchmark"]
                tr = r["bonus_ledger_and_traps"]
                ei = r.get("eitr_comparison") or {}
                top_u = r["verified_upgrades"][0] if r["verified_upgrades"] else None
                u_s = (
                    f"{top_u['upgrade_id']} ({top_u['gp_delta']:+,}gp, {top_u['normal_day_pi_delta']:+.2f}PI)"
                    if top_u else "none"
                )
                print(
                    f"  {r['build_id']:40s} | PI={bm['normal_day_power_index']:5.2f} ({bm['overall_percentile']:4.1f}%) "
                    f"| Traps={tr['finding_count']:2d} | EitR_free={ei.get('freed_feat_slots', 0)}+{ei.get('optional_freed_slots', 0)} "
                    f"| TopUpg={u_s}"
                )

        if args.strict_legal and any(not r["legality"]["z3_legal"] for r in reports):
            return 2
        return 0

    # Single-sheet audit
    report = audit_build(
        args.sheet,
        fmt=args.format,
        check_lean=args.check_lean,
        compare_eitr=not args.no_eitr,
        max_upgrades=max(1, int(args.max_upgrades)),
        catalog=cat,
    )
    md_text = render_audit_markdown(report)

    if args.md_out:
        mp = pathlib.Path(args.md_out)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(md_text, encoding="utf-8")

    if args.json_out:
        jp = pathlib.Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if not args.quiet:
        print(md_text)

    if args.strict_legal and not report["legality"]["z3_legal"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
