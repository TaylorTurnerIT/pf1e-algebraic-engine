"""Render the Interactive PF1e Build Value & Crafting/Potion Pareto Atlas (v1.0)."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

CALIBRATION_PATH = ROOT / "out" / "pf1_build_value_calibration.json"
PARETO_PATH = ROOT / "out" / "pf1_multi_goal_crafting_potion_pareto.json"
REGISTRY_PATH = ROOT / "builds" / "registry.json"
PROOF_REPORT_PATH = ROOT / "out" / "pf1_z3_lean_proof_report.json"
MAIN_LEAN_PATH = ROOT / "formal" / "Main.lean"
OUT_HTML_PATH = ROOT / "out" / "pf1_value_pareto_atlas.html"

SHORT_BUILD_LABELS: Dict[str, str] = {
    "druid12_cave_ooze_shaper": "Cave Druid 12 Ooze (1PP)",
    "fighter12_spring_heeled_reach_reaper": "Fighter 12 Reach (1PP)",
    "fighter12_spring_heeled_savage_reaper_eitr": "Fighter 12 Savage (EitR)",
    "alchemist12_valet_craft_potion_champion": "Valet Craft Champ (1PP)",
    "alchemist12_valet_craft_potion_eitr": "Valet Craft Champ (EitR)",
    "alchemist12_vivisectionist_potion_master": "Vivisectionist Master",
    "wizard12_metamagic_fireball_compressor": "Wizard 12 Compressor",
    "alchemist12_fast_bombs_nova": "Fast Bombs Alch (1PP)",
    "alchemist12_fast_bombs_eitr": "Fast Bombs Alch (EitR)",
    "l12_11class_franken_save_dip": "Franken Save Dip",
    "CALIB_ONE_SHOT_POTION_BURNER": "One-Shot Potion Burner",
    "CALIB_TERRIBLE_TRAP_FIGHTER12": "Terrible Trap Anchor",
    "CALIB_COMICALLY_OP_SOLO_DELETER": "Comically OP Anchor",
}

KEY_BUILD_IDS = {
    "druid12_cave_ooze_shaper",
    "fighter12_spring_heeled_reach_reaper",
    "alchemist12_valet_craft_potion_champion",
    "alchemist12_vivisectionist_potion_master",
    "wizard12_metamagic_fireball_compressor",
    "alchemist12_fast_bombs_nova",
    "CALIB_ONE_SHOT_POTION_BURNER",
    "l12_11class_franken_save_dip",
    "CALIB_TERRIBLE_TRAP_FIGHTER12",
    "CALIB_COMICALLY_OP_SOLO_DELETER",
}

ALCHEMIST_SHOWDOWN_IDS = {
    "alchemist12_valet_craft_potion_eitr",
    "alchemist12_valet_craft_potion_champion",
    "alchemist12_vivisectionist_potion_master",
    "alchemist12_fast_bombs_nova",
    "alchemist12_fast_bombs_eitr",
    "CALIB_ONE_SHOT_POTION_BURNER",
}

ABILITY_LABELS: Dict[str, str] = {
    "enhance_extend_potion": "Enhance + Extend Potion",
    "alchemical_allocation": "Alchemical Allocation",
    "feral_mutagen_vivisectionist": "Feral Mutagen (Vivisectionist)",
    "eitr_risky_strike_dodge": "EitR Risky Strike + Dodge",
    "brew_potion": "Brew Potion",
    "sipping_jacket_poisoners_gloves": "Sipping Jacket + Poisoner's Gloves",
    "craft_wondrous_item": "Craft Wondrous Item",
    "tumor_familiar_valet": "Tumor Familiar (Valet)",
    "accelerated_drinker_vestigial_arm": "Accelerated Drinker + Vestigial Arm",
    "master_craftsman": "Master Craftsman",
    "hedge_magician": "Hedge Magician",
    "fast_bombs": "Fast Bombs",
    "wizard1_cl_dip": "Wizard 1 CL Dip",
}

CHAMPION_LABELS: Dict[str, str] = {
    "CHAMPION_BALANCED_HEALTHY": "Balanced Healthy",
    "CHAMPION_MAX_CASH_EFFICIENCY": "Max Cash + Valet",
    "CHAMPION_ZERO_DOWNTIME": "Zero Downtime",
}


def _load_json(path: Path) -> Dict[str, Any]:
    """Load and parse a UTF-8 JSON file from disk."""
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _read_lean_version(main_path: Path) -> str:
    """Extract the Lean 4 formal kernel version tag from Main.lean."""
    if not main_path.exists():
        return "v1.3.0"
    text = main_path.read_text(encoding="utf-8")
    match = re.search(r"Formal Kernel\s+(v\d+\.\d+\.\d+)", text)
    return match.group(1) if match else "v1.3.0"


def _count_jsonl_lines(rel_path: str) -> int:
    """Count lines in a workspace JSONL dataset file."""
    target = ROOT / rel_path
    if not target.exists():
        return 0
    with target.open("r", encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


def _extract_calibration_payload(cal: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Transform calibration build reports into compact interactive chart records."""
    rows: List[Dict[str, Any]] = []
    for rep in cal["reports"]:
        bid = str(rep["build_id"])
        audit = rep["regime_audit"]
        regimes: Dict[str, Dict[str, Any]] = {}
        for rk in ("short_day", "normal_day", "grueling_crawl"):
            rd = audit[rk]
            regimes[rk] = {
                "power_index": float(rd["power_index"]),
                "effective_dpr": float(rd["effective_dpr"]),
                "effective_ac": int(rd["effective_ac"]),
                "effective_miss_chance": float(rd["effective_miss_chance"]),
                "encounters_dry": float(rd["encounters_dry_of_primary"]),
                "gp_burn_pct": float(rd["gp_burn_pct_of_loot"]),
                "band": str(rd["balance_band"]),
            }
        rows.append(
            {
                "build_id": bid,
                "short_label": SHORT_BUILD_LABELS.get(bid, str(rep["name"])[:26]),
                "name": str(rep["name"]),
                "ruleset": str(rep["ruleset"]),
                "balance_band": str(rep["balance_band"]),
                "endurance_archetype": str(rep["endurance_archetype"]),
                "regime_volatility": float(rep["regime_volatility"]),
                "short": float(rep["short_day_power_index"]),
                "normal": float(rep["normal_day_power_index"]),
                "crawl": float(rep["grueling_crawl_power_index"]),
                "is_anchor": bid.startswith("CALIB_"),
                "is_dash_guide": bid in {
                    "CALIB_TERRIBLE_TRAP_FIGHTER12",
                    "CALIB_COMICALLY_OP_SOLO_DELETER",
                },
                "is_key": bid in KEY_BUILD_IDS,
                "is_alchemist": bid in ALCHEMIST_SHOWDOWN_IDS,
                "regimes": regimes,
            }
        )
    return rows


def _extract_pareto_payload(par: Dict[str, Any]) -> Dict[str, Any]:
    """Transform Pareto frontier and governance data for both rulesets."""
    by_ruleset: Dict[str, Any] = {}
    for rs_key, rs_data in par["results_by_ruleset"].items():
        champion_by_id: Dict[str, List[str]] = {}
        for ck, cv in rs_data["champions"].items():
            cid = str(cv["config_id"])
            champion_by_id.setdefault(cid, []).append(ck)

        points: List[Dict[str, Any]] = []
        seen_ids = set()

        def _append_point(pt: Dict[str, Any], in_frontier: bool) -> None:
            cid = str(pt["config_id"])
            if cid in seen_ids:
                return
            seen_ids.add(cid)
            champ_keys = champion_by_id.get(cid, [])
            points.append(
                {
                    "config_id": cid,
                    "chassis": str(pt["chassis"]),
                    "crafting_engine": str(pt["crafting_engine"]),
                    "trait_set": str(pt["trait_set"]),
                    "wbl_split": str(pt["wbl_split"]),
                    "balance_band": str(pt["balance_band"]),
                    "short": float(pt["short_day_power_index"]),
                    "normal": float(pt["normal_day_power_index"]),
                    "crawl": float(pt["grueling_crawl_power_index"]),
                    "wealth_mult": float(pt["wealth_multiplier"]),
                    "consumable_pct": float(pt["consumable_share_pct"]),
                    "days": float(pt["downtime_crafting_days"]),
                    "z3_status": str(pt["z3_status"]),
                    "lean_ok": bool(pt["lean_kernel_verified"]),
                    "in_frontier": in_frontier,
                    "champion_keys": champ_keys,
                    "champion_label": ", ".join(
                        CHAMPION_LABELS.get(k, k) for k in champ_keys
                    ),
                }
            )

        for pt in rs_data["pareto_frontier"]:
            _append_point(pt, True)
        for cv in rs_data["champions"].values():
            _append_point(cv, False)

        governance: List[Dict[str, Any]] = []
        for row in rs_data["ability_commonality_report"]:
            ab = str(row["ability"])
            governance.append(
                {
                    "ability": ab,
                    "label": ABILITY_LABELS.get(ab, ab.replace("_", " ").title()),
                    "tier": str(row["governance_tier"]),
                    "pareto_pct": float(row["pareto_presence_pct"]),
                    "frontier_count": int(row["frontier_count"]),
                    "delta_power": float(row["mean_delta_power_index"]),
                    "delta_wealth": float(row["mean_delta_wealth_multiplier"]),
                    "delta_days": float(row["mean_delta_downtime_days"]),
                    "breakout_pct": round(float(row["ceiling_breakout_rate"]) * 100.0, 1),
                    "flip_pct": round(float(row["causal_breakout_flip_rate"]) * 100.0, 1),
                    "recommendation": str(row["recommendation"]),
                }
            )

        by_ruleset[rs_key] = {
            "total_configs": int(rs_data["total_configurations_searched"]),
            "z3_legal": int(rs_data["z3_legal_configurations"]),
            "z3_rejected": int(rs_data["z3_rejected_configurations"]),
            "pareto_count": int(rs_data["pareto_frontier_count"]),
            "all_z3_ok": bool(rs_data["all_pareto_z3_verified"]),
            "all_lean_ok": bool(rs_data["all_pareto_z3_and_lean_verified"]),
            "points": points,
            "governance": governance,
        }
    return by_ruleset


def _build_kpi_cards(
    reg: Dict[str, Any],
    par: Dict[str, Any],
    proof: Dict[str, Any],
    lean_ver: str,
) -> str:
    """Build the 4-card top KPI strip from live verification and Pareto artifacts."""
    reg_total = int(reg["build_count"])
    dual_ok = sum(
        1
        for b in reg["builds"]
        if b.get("verification", {}).get("z3_status") == "PROVEN_LEGAL"
        and b.get("verification", {}).get("lean_kernel_verified") is True
    )
    axioms = int(proof.get("tracked_axioms_count", 0))

    rs_1pp = par["results_by_ruleset"]["paizo_1pp"]
    rs_eitr = par["results_by_ruleset"]["elephant_in_the_room_2021"]
    p_1pp = int(rs_1pp["pareto_frontier_count"])
    p_eitr = int(rs_eitr["pareto_frontier_count"])
    lean_pct = 100 if (rs_1pp["all_pareto_z3_and_lean_verified"] and rs_eitr["all_pareto_z3_and_lean_verified"]) else 0

    tweak_items = [
        ABILITY_LABELS.get(r["ability"], r["ability"])
        for r in rs_1pp["ability_commonality_report"]
        if r["governance_tier"] == "TWEAK_OR_BAN_CANDIDATE"
    ]
    tweak_count = len(tweak_items)
    tweak_sub = " · ".join(tweak_items) if tweak_items else "None flagged"

    cards: List[Tuple[str, str, str, str]] = [
        (
            "Inventory Builds",
            f"{dual_ok} / {reg_total}",
            f"Z3 {axioms} axioms + Lean {lean_ver}",
            "kpi-good",
        ),
        (
            "Pareto Frontier",
            f"{p_1pp} / {p_eitr}",
            f"1PP / EitR 2021 · {lean_pct}% Lean",
            "kpi-good",
        ),
        (
            "3-Regime Stress",
            "6r / 16r / 32r",
            "Short (2e) · Normal (4e) · Crawl (8e)",
            "",
        ),
        (
            "Tweak/Ban Flags",
            f"{tweak_count}",
            tweak_sub,
            "kpi-warn",
        ),
    ]

    html_cards: List[str] = []
    for label, val, sub, cls in cards:
        val_cls = f"kpi-val {cls}".strip()
        html_cards.append(
            '<div class="kpi-card">'
            f'<div class="kpi-label">{html.escape(label)}</div>'
            f'<div class="{val_cls}">{html.escape(val)}</div>'
            f'<div class="kpi-sub">{html.escape(sub)}</div>'
            "</div>"
        )
    return '<div class="kpi-grid">' + "".join(html_cards) + "</div>"


def render_atlas() -> Tuple[str, Dict[str, Any]]:
    """Build the complete HTML document and summary metrics from disk JSONs."""
    cal = _load_json(CALIBRATION_PATH)
    par = _load_json(PARETO_PATH)
    reg = _load_json(REGISTRY_PATH)
    proof = _load_json(PROOF_REPORT_PATH) if PROOF_REPORT_PATH.exists() else {}

    lean_ver = _read_lean_version(MAIN_LEAN_PATH)
    bestiary_count = _count_jsonl_lines(str(cal["bestiary_source"]))
    cr12_n = int(cal["cr12_empirical_benchmark"]["creature_count"])

    cal_rows = _extract_calibration_payload(cal)
    pareto_by_rs = _extract_pareto_payload(par)
    l8_1pp = int(par["level_8_comparison"]["paizo_1pp"]["pareto_frontier_count"])
    l8_eitr = int(par["level_8_comparison"]["elephant_in_the_room_2021"]["pareto_frontier_count"])

    kpi_html = _build_kpi_cards(reg, par, proof, lean_ver)

    data_bundle = {
        "calibration": cal_rows,
        "pareto": pareto_by_rs,
        "meta": {
            "level": int(par["level"]),
            "original_book_verified": bool(par["original_book_verified"]),
            "bestiary_count": bestiary_count,
            "cr12_n": cr12_n,
            "l8_1pp": l8_1pp,
            "l8_eitr": l8_eitr,
        },
    }
    json_payload = json.dumps(data_bundle, separators=(",", ":")).replace("</", "<\\/")

    css = """
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    background: transparent;
    color: var(--foreground, #e5e7eb);
    font-family: var(--font-sans, ui-sans-serif, system-ui, -apple-system, sans-serif);
    font-size: 12px;
    line-height: 1.35;
  }
  .atlas-stack {
    display: flex;
    flex-direction: column;
    gap: 8px;
    width: 100%;
    max-width: 100%;
    margin: 0;
    padding: 0;
    background: transparent;
  }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
  }
  @media (max-width: 560px) {
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .kpi-card {
    background: var(--card, #141821);
    color: var(--card-foreground, var(--foreground, #e5e7eb));
    border: 1px solid var(--border, rgba(148, 163, 184, 0.22));
    border-radius: var(--radius, 10px);
    padding: 16px;
    min-width: 0;
  }
  .kpi-label {
    font-size: 9.5px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted-foreground, #94a3b8);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .kpi-val {
    font-size: 16px;
    font-weight: 700;
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-variant-numeric: tabular-nums;
    margin: 3px 0 3px;
    color: var(--foreground, #e5e7eb);
    white-space: nowrap;
  }
  .kpi-good { color: var(--success, #22c55e); }
  .kpi-warn { color: var(--warning, #f59e0b); }
  .kpi-sub {
    font-size: 10px;
    line-height: 1.3;
    color: var(--muted-foreground, #94a3b8);
  }
  .card {
    background: var(--card, #141821);
    color: var(--card-foreground, var(--foreground, #e5e7eb));
    border: 1px solid var(--border, rgba(148, 163, 184, 0.22));
    border-radius: var(--radius, 10px);
    padding: 16px;
    min-width: 0;
  }
  .sec-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    margin-bottom: 6px;
  }
  .sec-title-wrap { min-width: 0; flex: 1 1 260px; }
  .sec-title {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
    color: var(--foreground, #e5e7eb);
  }
  .sec-sub {
    margin: 2px 0 0;
    font-size: 10.5px;
    color: var(--muted-foreground, #94a3b8);
  }
  .pill-group {
    display: inline-flex;
    flex-wrap: wrap;
    gap: 4px;
    align-items: center;
  }
  .pill-btn {
    appearance: none;
    border: 1px solid var(--border, rgba(148, 163, 184, 0.28));
    background: var(--secondary, rgba(148, 163, 184, 0.1));
    color: var(--muted-foreground, #94a3b8);
    border-radius: 999px;
    padding: 4px 10px;
    font-size: 10.5px;
    font-weight: 600;
    font-family: inherit;
    cursor: pointer;
    white-space: nowrap;
    transition: border-color 0.12s, background 0.12s, color 0.12s;
  }
  .pill-btn:hover {
    color: var(--foreground, #e5e7eb);
    border-color: var(--ring, #60a5fa);
  }
  .pill-btn[aria-pressed="true"] {
    background: var(--primary, #3b82f6);
    color: var(--primary-foreground, #ffffff);
    border-color: var(--primary, #3b82f6);
  }
  .legend-row {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 12px;
    align-items: center;
    font-size: 10px;
    color: var(--muted-foreground, #94a3b8);
    margin-bottom: 6px;
  }
  .leg-item {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    white-space: nowrap;
  }
  .swatch {
    width: 9px;
    height: 9px;
    border-radius: 2px;
    display: inline-block;
    flex-shrink: 0;
  }
  .swatch-dot { border-radius: 999px; }
  .svg-wrap {
    width: 100%;
    overflow: hidden;
  }
  .chart-svg {
    display: block;
    width: 100%;
    user-select: none;
  }
  @media (max-width: 560px) {
    .chart-svg { height: 155px; }
  }
  .detail-bar {
    margin-top: 6px;
    padding: 6px 10px;
    border-radius: calc(var(--radius, 10px) - 3px);
    border: 1px solid var(--border, rgba(148, 163, 184, 0.22));
    background: var(--secondary, rgba(148, 163, 184, 0.08));
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-height: 42px;
  }
  .detail-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: wrap;
  }
  .detail-name {
    font-size: 11px;
    font-weight: 600;
    color: var(--foreground, #e5e7eb);
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .detail-metrics {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 12px;
    font-size: 10px;
    color: var(--muted-foreground, #94a3b8);
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-variant-numeric: tabular-nums;
  }
  .detail-metrics b {
    color: var(--foreground, #e5e7eb);
    font-weight: 600;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 0.02em;
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    white-space: nowrap;
    border: 1px solid transparent;
  }
  .b-healthy {
    color: var(--success, #22c55e);
    background: color-mix(in srgb, var(--success, #22c55e) 14%, transparent);
    border-color: color-mix(in srgb, var(--success, #22c55e) 40%, transparent);
  }
  .b-high {
    color: var(--warning, #f59e0b);
    background: var(--warning-surface, color-mix(in srgb, var(--warning, #f59e0b) 15%, transparent));
    border-color: color-mix(in srgb, var(--warning, #f59e0b) 42%, transparent);
  }
  .b-op {
    color: var(--destructive, #ef4444);
    background: var(--destructive-surface, color-mix(in srgb, var(--destructive, #ef4444) 15%, transparent));
    border-color: color-mix(in srgb, var(--destructive, #ef4444) 42%, transparent);
  }
  .b-skew {
    color: var(--chart-4, #a855f7);
    background: color-mix(in srgb, var(--chart-4, #a855f7) 14%, transparent);
    border-color: color-mix(in srgb, var(--chart-4, #a855f7) 40%, transparent);
  }
  .b-trap {
    color: var(--muted-foreground, #94a3b8);
    background: var(--muted, rgba(148, 163, 184, 0.14));
    border-color: var(--border, rgba(148, 163, 184, 0.3));
  }
  .b-info {
    color: var(--info, #38bdf8);
    background: color-mix(in srgb, var(--info, #38bdf8) 14%, transparent);
    border-color: color-mix(in srgb, var(--info, #38bdf8) 40%, transparent);
  }
  .gov-wrap {
    width: 100%;
    overflow-x: auto;
  }
  table.gov-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 10.5px;
    font-variant-numeric: tabular-nums;
  }
  .gov-table th {
    text-align: left;
    font-size: 9.5px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted-foreground, #94a3b8);
    padding: 4px 6px 5px;
    border-bottom: 1px solid var(--border, rgba(148, 163, 184, 0.25));
    white-space: nowrap;
  }
  .gov-table th.num, .gov-table td.num { text-align: right; }
  .gov-table td {
    padding: 2.5px 6px;
    border-bottom: 1px solid color-mix(in srgb, var(--border, rgba(148, 163, 184, 0.2)) 60%, transparent);
    vertical-align: middle;
    white-space: nowrap;
  }
  .gov-row {
    cursor: pointer;
    transition: background 0.1s;
  }
  .gov-row:hover {
    background: color-mix(in srgb, var(--accent, #3b82f6) 10%, transparent);
  }
  .gov-row.active {
    background: var(--accent-surface, color-mix(in srgb, var(--primary, #3b82f6) 16%, transparent));
  }
  .gov-ability {
    font-weight: 600;
    color: var(--foreground, #e5e7eb);
    max-width: 195px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .mono {
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
  }
  .div-cell {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    justify-content: flex-end;
  }
  .div-track {
    position: relative;
    width: 68px;
    height: 8px;
    border-radius: 999px;
    background: var(--muted, rgba(148, 163, 184, 0.16));
    overflow: hidden;
    flex-shrink: 0;
  }
  .div-zero {
    position: absolute;
    left: 50%;
    top: 0;
    bottom: 0;
    width: 1px;
    background: var(--muted-foreground, #94a3b8);
    opacity: 0.65;
  }
  .div-bar {
    position: absolute;
    top: 1px;
    bottom: 1px;
    border-radius: 2px;
  }
  .gov-rec-box {
    margin-top: 6px;
    padding: 6px 10px;
    border-radius: calc(var(--radius, 10px) - 3px);
    border: 1px solid var(--border, rgba(148, 163, 184, 0.22));
    background: var(--secondary, rgba(148, 163, 184, 0.08));
    font-size: 10.5px;
    line-height: 1.35;
  }
  .gov-rec-head {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    margin-bottom: 2px;
  }
  .footnote {
    margin-top: 5px;
    font-size: 9.5px;
    color: var(--muted-foreground, #94a3b8);
    line-height: 1.3;
  }
"""

    js = r"""
(function() {
  const DATA = window.__PF1_ATLAS_DATA__;
  if (!DATA) return;

  const BAND_STYLE = {
    HEALTHY_TABLE_VIABLE: { label: "Healthy", cls: "b-healthy", color: "var(--chart-2, #22c55e)" },
    HIGH_OP_BORDERLINE: { label: "High-Op", cls: "b-high", color: "var(--warning, #f59e0b)" },
    COMICALLY_OP_OUTLIER: { label: "Outlier", cls: "b-op", color: "var(--destructive, #ef4444)" },
    SKEWED_SPECIALIST: { label: "Skewed", cls: "b-skew", color: "var(--chart-4, #a855f7)" },
    UNDERPOWERED_TRAP: { label: "Trap", cls: "b-trap", color: "var(--muted-foreground, #94a3b8)" },
  };

  const LINE_PALETTE = [
    "var(--chart-1, #38bdf8)",
    "var(--chart-2, #22c55e)",
    "var(--chart-3, #f59e0b)",
    "var(--chart-4, #a855f7)",
    "var(--chart-5, #ec4899)",
    "var(--chart-6, #14b8a6)",
    "var(--primary, #3b82f6)",
    "var(--info, #0ea5e9)",
    "var(--warning, #eab308)",
    "var(--success, #10b981)",
  ];

  let regimeFilter = "key";
  let selectedBuildId = "alchemist12_valet_craft_potion_champion";
  let activeRuleset = "paizo_1pp";
  let selectedConfigId = null;
  let selectedAbility = null;

  function esc(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function svgEl(tag, attrs, text) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        el.setAttribute(k, String(v));
      }
    }
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function bandBadge(band) {
    const info = BAND_STYLE[band] || BAND_STYLE.UNDERPOWERED_TRAP;
    return '<span class="badge ' + info.cls + '">' + esc(info.label) + "</span>";
  }

  function tierBadge(tier) {
    if (tier === "TWEAK_OR_BAN_CANDIDATE") return '<span class="badge b-op">TWEAK/BAN</span>';
    if (tier === "FORCE_MULTIPLIER_WATCH") return '<span class="badge b-high">WATCH</span>';
    return '<span class="badge b-trap">CORE</span>';
  }

  // ---- Section 1: 3-Regime Slope Chart ----
  function getFilteredBuilds() {
    const all = DATA.calibration;
    if (regimeFilter === "key") return all.filter((b) => b.is_key);
    if (regimeFilter === "alchemist") return all.filter((b) => b.is_alchemist);
    return all.slice();
  }

  function buildColor(b, idx) {
    if (b.build_id === "CALIB_TERRIBLE_TRAP_FIGHTER12") return "var(--muted-foreground, #94a3b8)";
    if (b.build_id === "CALIB_COMICALLY_OP_SOLO_DELETER") return "var(--destructive, #ef4444)";
    if (b.build_id === "CALIB_ONE_SHOT_POTION_BURNER") return "var(--warning, #f59e0b)";
    return LINE_PALETTE[idx % LINE_PALETTE.length];
  }

  function resolveVerticalCollisions(items, minY, maxY, minGap) {
    if (!items.length) return [];
    const sorted = items.map((d) => ({ ...d, y: d.targetY })).sort((a, b) => a.targetY - b.targetY);
    // Forward push down
    for (let i = 0; i < sorted.length; i++) {
      if (i === 0) {
        sorted[i].y = Math.max(minY, sorted[i].y);
      } else {
        sorted[i].y = Math.max(sorted[i].y, sorted[i - 1].y + minGap);
      }
    }
    // Backward push up from bottom bound
    const lastIdx = sorted.length - 1;
    if (sorted[lastIdx].y > maxY) {
      sorted[lastIdx].y = maxY;
      for (let i = lastIdx - 1; i >= 0; i--) {
        sorted[i].y = Math.min(sorted[i].y, sorted[i + 1].y - minGap);
      }
      // If top overflowed, distribute evenly inside [minY, maxY]
      if (sorted[0].y < minY) {
        const span = Math.max(1, maxY - minY);
        const step = sorted.length > 1 ? span / (sorted.length - 1) : 0;
        for (let i = 0; i < sorted.length; i++) {
          sorted[i].y = minY + i * step;
        }
      }
    }
    return sorted;
  }

  function renderBuildDetail(build) {
    const box = document.getElementById("regime-detail");
    if (!box || !build) return;
    const norm = build.regimes.normal_day;
    const shortR = build.regimes.short_day;
    const crawlR = build.regimes.grueling_crawl;
    box.innerHTML =
      '<div class="detail-top">' +
        '<span class="detail-name">' + esc(build.name) + ' <span class="mono" style="color:var(--muted-foreground);font-weight:500;">(' + esc(build.ruleset === "paizo_1pp" ? "1PP" : "EitR 2021") + ')</span></span>' +
        '<span style="display:inline-flex;gap:5px;align-items:center;">' +
          bandBadge(build.balance_band) +
          '<span class="badge b-info">' + esc(build.endurance_archetype) + '</span>' +
        '</span>' +
      '</div>' +
      '<div class="detail-metrics">' +
        '<span>Idx S/N/C: <b>' + build.short.toFixed(1) + ' / ' + build.normal.toFixed(1) + ' / ' + build.crawl.toFixed(1) + '</b></span>' +
        '<span>Norm DPR: <b>' + norm.effective_dpr.toFixed(1) + '</b></span>' +
        '<span>AC: <b>' + norm.effective_ac + '</b></span>' +
        '<span>Miss: <b>' + Math.round(norm.effective_miss_chance * 100) + '%</b></span>' +
        '<span>Dry Enc (N/C): <b>' + norm.encounters_dry.toFixed(1) + '/' + crawlR.encounters_dry.toFixed(1) + '</b></span>' +
        '<span>GP Burn (S/N/C): <b>' + shortR.gp_burn_pct.toFixed(1) + '% / ' + norm.gp_burn_pct.toFixed(1) + '% / ' + crawlR.gp_burn_pct.toFixed(1) + '%</b></span>' +
      '</div>';
  }

  function renderSlopeChart() {
    const svg = document.getElementById("slope-svg");
    if (!svg) return;
    svg.innerHTML = "";
    const builds = getFilteredBuilds();
    if (!builds.some((b) => b.build_id === selectedBuildId)) {
      selectedBuildId = builds[0] ? builds[0].build_id : null;
    }

    const xAxes = [74, 256, 438];
    const axisLabels = [
      { title: "Short Day", sub: "6r / 2 enc" },
      { title: "Normal Day", sub: "16r / 4 enc" },
      { title: "Grueling Crawl", sub: "32r / 8 enc" },
    ];
    const yTop = 31;
    const yBot = 204;
    const plotH = yBot - yTop;
    const yFor = (val) => yBot - (Math.max(0, Math.min(100, val)) / 100) * plotH;

    // Balance-band shading
    const bands = [
      { lo: 0, hi: 40, fill: "var(--destructive, #ef4444)", op: "0.06", tag: "Trap <40" },
      { lo: 40, hi: 72, fill: "var(--success, #22c55e)", op: "0.07", tag: "Healthy 40-72" },
      { lo: 72, hi: 84, fill: "var(--warning, #f59e0b)", op: "0.08", tag: "High-Op 72-84" },
      { lo: 84, hi: 100, fill: "var(--destructive, #ef4444)", op: "0.09", tag: "Outlier 84+" },
    ];
    const xLeft = xAxes[0];
    const xRight = xAxes[2];
    for (const bd of bands) {
      const y1 = yFor(bd.hi);
      const y2 = yFor(bd.lo);
      svg.appendChild(svgEl("rect", {
        x: xLeft, y: y1, width: xRight - xLeft, height: y2 - y1,
        fill: bd.fill, "fill-opacity": bd.op,
      }));
      svg.appendChild(svgEl("text", {
        x: xLeft + 5, y: y1 + 10, "font-size": 8.5,
        fill: "var(--muted-foreground, #94a3b8)", "fill-opacity": "0.85",
      }, bd.tag));
    }

    // Horizontal Y grid ticks
    for (const tick of [0, 20, 40, 60, 80, 100]) {
      const ty = yFor(tick);
      svg.appendChild(svgEl("line", {
        x1: xLeft, y1: ty, x2: xRight, y2: ty,
        stroke: "var(--border, rgba(148,163,184,0.22))",
        "stroke-width": tick === 40 || tick === 72 ? 1 : 0.8,
        "stroke-dasharray": tick === 0 || tick === 100 ? "" : "2,3",
      }));
      svg.appendChild(svgEl("text", {
        x: xLeft - 7, y: ty + 3, "text-anchor": "end",
        "font-size": 9, "font-family": "var(--font-mono, monospace)",
        fill: "var(--muted-foreground, #94a3b8)",
      }, String(tick)));
    }

    // Y-axis caption
    svg.appendChild(svgEl("text", {
      x: 13, y: (yTop + yBot) / 2,
      transform: "rotate(-90 13 " + ((yTop + yBot) / 2) + ")",
      "text-anchor": "middle", "font-size": 9, "font-weight": 600,
      fill: "var(--muted-foreground, #94a3b8)",
    }, "Power Index (0-100)"));

    // 3 vertical regime axes
    xAxes.forEach((ax, i) => {
      svg.appendChild(svgEl("line", {
        x1: ax, y1: yTop, x2: ax, y2: yBot,
        stroke: "var(--border, rgba(148,163,184,0.45))", "stroke-width": 1.2,
      }));
      svg.appendChild(svgEl("text", {
        x: ax, y: 11, "text-anchor": "middle", "font-size": 10, "font-weight": 600,
        fill: "var(--foreground, #e5e7eb)",
      }, axisLabels[i].title));
      svg.appendChild(svgEl("text", {
        x: ax, y: 21, "text-anchor": "middle", "font-size": 8.5,
        fill: "var(--muted-foreground, #94a3b8)",
      }, axisLabels[i].sub));
    });

    // Build color assignment & lines
    let nonAnchorIdx = 0;
    const styled = builds.map((b) => {
      const col = buildColor(b, b.is_dash_guide ? 0 : nonAnchorIdx++);
      return { build: b, color: col };
    });

    const labelCandidates = styled.map((s) => ({
      id: s.build.build_id,
      targetY: yFor(s.build.crawl),
      build: s.build,
      color: s.color,
    }));
    const placedLabels = resolveVerticalCollisions(labelCandidates, yTop + 2, yBot - 2, 14.5);
    const labelYMap = new Map(placedLabels.map((p) => [p.id, p.y]));

    // Draw non-selected lines first, then selected line on top
    const ordered = styled.slice().sort((a, b) => {
      if (a.build.build_id === selectedBuildId) return 1;
      if (b.build.build_id === selectedBuildId) return -1;
      return 0;
    });

    const labelX = 468;
    for (const item of ordered) {
      const b = item.build;
      const isSel = b.build_id === selectedBuildId;
      const isEitrDup = b.build_id === "alchemist12_fast_bombs_eitr" && regimeFilter === "alchemist";
      const pts = [
        [xAxes[0], yFor(b.short)],
        [xAxes[1], yFor(b.normal)],
        [xAxes[2], yFor(b.crawl)],
      ];
      const dStr = pts.map((p, idx) => (idx === 0 ? "M" : "L") + p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ");
      const g = svgEl("g", { style: "cursor:pointer;" });

      const strokeW = isSel ? 3.0 : (b.is_dash_guide ? 1.5 : 1.9);
      const opacity = selectedBuildId && !isSel ? (b.is_dash_guide ? 0.55 : 0.52) : 1.0;

      const pathAttrs = {
        d: dStr,
        fill: "none",
        stroke: item.color,
        "stroke-width": strokeW,
        "stroke-opacity": opacity,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      };
      if (b.is_dash_guide) {
        pathAttrs["stroke-dasharray"] = "5,4";
      } else if (isEitrDup) {
        pathAttrs["stroke-dasharray"] = "3,3";
      }
      g.appendChild(svgEl("path", pathAttrs));

      // Hit target wider invisible path
      g.appendChild(svgEl("path", {
        d: dStr, fill: "none", stroke: "transparent", "stroke-width": 12,
      }));

      // Points on the 3 axes
      for (const p of pts) {
        g.appendChild(svgEl("circle", {
          cx: p[0], cy: p[1], r: isSel ? 4.2 : 2.8,
          fill: item.color, "fill-opacity": opacity,
          stroke: "var(--card, #141821)", "stroke-width": 1.1,
        }));
      }

      // Leader line + de-collided right-side label
      const ly = labelYMap.get(b.build_id) ?? pts[2][1];
      const elbowX = xRight + 10;
      g.appendChild(svgEl("path", {
        d: "M" + xRight + "," + pts[2][1].toFixed(1) + " L" + elbowX + "," + ly.toFixed(1) + " L" + (labelX - 4) + "," + ly.toFixed(1),
        fill: "none", stroke: item.color, "stroke-width": isSel ? 1.3 : 0.8,
        "stroke-opacity": isSel ? 0.95 : 0.5,
      }));

      const labelTxt = b.short_label + " · " + b.crawl.toFixed(1);
      g.appendChild(svgEl("text", {
        x: labelX, y: ly + 3.2,
        "font-size": isSel ? 10 : 9.4,
        "font-weight": isSel ? 700 : 500,
        fill: isSel ? "var(--foreground, #e5e7eb)" : item.color,
        "fill-opacity": isSel ? 1 : 0.92,
      }, labelTxt));

      const activate = () => {
        selectedBuildId = b.build_id;
        renderSlopeChart();
      };
      g.addEventListener("mouseenter", activate);
      g.addEventListener("click", activate);
      svg.appendChild(g);
    }

    const activeBuild = builds.find((b) => b.build_id === selectedBuildId) || builds[0];
    renderBuildDetail(activeBuild);
  }

  // ---- Section 2: Pareto Frontier Scatter Plot ----
  function renderParetoDetail(pt) {
    const box = document.getElementById("pareto-detail");
    if (!box || !pt) return;
    const champHtml = pt.champion_label
      ? '<span class="badge b-info">' + esc(pt.champion_label) + '</span>'
      : "";
    const verText = pt.z3_status + (pt.lean_ok ? " + Lean OK" : " + Lean Fail");
    box.innerHTML =
      '<div class="detail-top">' +
        '<span class="detail-name mono" style="font-size:10.3px;">' + esc(pt.config_id) + '</span>' +
        '<span style="display:inline-flex;gap:5px;align-items:center;">' +
          champHtml +
          bandBadge(pt.balance_band) +
          '<span class="badge b-healthy">' + esc(verText) + '</span>' +
        '</span>' +
      '</div>' +
      '<div class="detail-metrics">' +
        '<span>S/N/C Idx: <b>' + pt.short.toFixed(1) + ' / ' + pt.normal.toFixed(1) + ' / ' + pt.crawl.toFixed(1) + '</b></span>' +
        '<span>Wealth Mult: <b>' + pt.wealth_mult.toFixed(2) + 'x</b></span>' +
        '<span>Consumable: <b>' + pt.consumable_pct.toFixed(1) + '%</b></span>' +
        '<span>Downtime: <b>' + pt.days.toFixed(1) + 'd</b></span>' +
      '</div>';
  }

  function renderParetoScatter() {
    const svg = document.getElementById("pareto-svg");
    if (!svg) return;
    svg.innerHTML = "";

    const rs = DATA.pareto[activeRuleset];
    if (!rs) return;
    const pts = rs.points;
    if (!selectedConfigId || !pts.some((p) => p.config_id === selectedConfigId)) {
      const defChamp = pts.find((p) => p.champion_keys.includes("CHAMPION_MAX_CASH_EFFICIENCY")) || pts[0];
      selectedConfigId = defChamp ? defChamp.config_id : null;
    }

    const x0 = 50, x1 = 676;
    const yTop = 16, yBot = 188;
    const maxDays = Math.max(280, Math.ceil(Math.max(...pts.map((p) => p.days)) / 40) * 40);
    const minW = 0.4, maxW = 2.5;

    const xFor = (d) => x0 + (d / maxDays) * (x1 - x0);
    const yFor = (w) => yBot - ((w - minW) / (maxW - minW)) * (yBot - yTop);

    // Horizontal wealth grid
    const yTicks = [0.5, 1.0, 1.25, 1.5, 2.0, 2.5];
    for (const wt of yTicks) {
      const ty = yFor(wt);
      const isGuide = wt === 1.25 || wt === 1.5;
      svg.appendChild(svgEl("line", {
        x1: x0, y1: ty, x2: x1, y2: ty,
        stroke: isGuide ? "var(--warning, #f59e0b)" : "var(--border, rgba(148,163,184,0.22))",
        "stroke-width": isGuide ? 1.2 : 0.8,
        "stroke-dasharray": isGuide ? "5,4" : "2,3",
        "stroke-opacity": isGuide ? 0.85 : 1,
      }));
      svg.appendChild(svgEl("text", {
        x: x0 - 6, y: ty + 3, "text-anchor": "end",
        "font-size": 9, "font-family": "var(--font-mono, monospace)",
        fill: isGuide ? "var(--warning, #f59e0b)" : "var(--muted-foreground, #94a3b8)",
        "font-weight": isGuide ? 600 : 400,
      }, wt.toFixed(2).replace(/\.00$/, ".0") + "x"));
    }

    // Ultimate Campaign guideline labels
    svg.appendChild(svgEl("text", {
      x: x1 - 4, y: yFor(1.25) - 4, "text-anchor": "end", "font-size": 8.5,
      fill: "var(--warning, #f59e0b)", "font-weight": 600,
    }, "UC 1-Feat Cap (1.25x)"));
    svg.appendChild(svgEl("text", {
      x: x1 - 4, y: yFor(1.50) - 4, "text-anchor": "end", "font-size": 8.5,
      fill: "var(--warning, #f59e0b)", "font-weight": 600,
    }, "UC 2+ Feats Cap (1.50x)"));

    // Vertical downtime grid
    for (let d = 0; d <= maxDays; d += 40) {
      const tx = xFor(d);
      svg.appendChild(svgEl("line", {
        x1: tx, y1: yTop, x2: tx, y2: yBot,
        stroke: "var(--border, rgba(148,163,184,0.2))",
        "stroke-width": d === 0 ? 1.1 : 0.8,
        "stroke-dasharray": d === 0 ? "" : "2,3",
      }));
      svg.appendChild(svgEl("text", {
        x: tx, y: yBot + 14, "text-anchor": "middle",
        "font-size": 9, "font-family": "var(--font-mono, monospace)",
        fill: "var(--muted-foreground, #94a3b8)",
      }, d + "d"));
    }

    // Axis titles
    svg.appendChild(svgEl("text", {
      x: (x0 + x1) / 2, y: 218, "text-anchor": "middle",
      "font-size": 9.5, "font-weight": 600, fill: "var(--muted-foreground, #94a3b8)",
    }, "Downtime Crafting Days (0-" + maxDays + "d)"));
    svg.appendChild(svgEl("text", {
      x: 13, y: (yTop + yBot) / 2,
      transform: "rotate(-90 13 " + ((yTop + yBot) / 2) + ")",
      "text-anchor": "middle", "font-size": 9.5, "font-weight": 600,
      fill: "var(--muted-foreground, #94a3b8)",
    }, "Effective Wealth Multiplier (WBL)"));

    // Draw points (largest radius first so smaller dots remain clickable on top; selected last)
    const sortedPts = pts.slice().sort((a, b) => {
      if (a.config_id === selectedConfigId) return 1;
      if (b.config_id === selectedConfigId) return -1;
      return b.normal - a.normal;
    });

    const champCallouts = {
      CHAMPION_MAX_CASH_EFFICIENCY: {
        dx: 22, dy: 4, anchor: "start",
        title: (pt) => "Max Cash + Valet (" + pt.wealth_mult.toFixed(2) + "x)",
      },
      CHAMPION_ZERO_DOWNTIME: {
        dx: 34, dy: -22, anchor: "start",
        title: (pt) => "Zero Downtime (" + pt.normal.toFixed(1) + ")",
      },
      CHAMPION_BALANCED_HEALTHY: {
        dx: 34, dy: 20, anchor: "start",
        title: (pt) => "Balanced Healthy (" + pt.normal.toFixed(1) + ")",
      },
    };

    for (const pt of sortedPts) {
      const cx = xFor(pt.days);
      const cy = yFor(pt.wealth_mult);
      const r = Math.max(4.0, Math.min(8.6, 3.8 + ((pt.normal - 40) / 40) * 4.5));
      const bInfo = BAND_STYLE[pt.balance_band] || BAND_STYLE.UNDERPOWERED_TRAP;
      const isSel = pt.config_id === selectedConfigId;
      const isChamp = pt.champion_keys.length > 0;

      const g = svgEl("g", { style: "cursor:pointer;" });
      if (isSel) {
        g.appendChild(svgEl("circle", {
          cx: cx, cy: cy, r: r + 5.5, fill: "none",
          stroke: "var(--primary, #3b82f6)", "stroke-width": 2,
        }));
      }
      if (isChamp) {
        g.appendChild(svgEl("circle", {
          cx: cx, cy: cy, r: r + 3.2, fill: "none",
          stroke: "var(--foreground, #e5e7eb)", "stroke-width": 1.3,
          "stroke-dasharray": "2.5,2",
        }));
      }

      g.appendChild(svgEl("circle", {
        cx: cx, cy: cy, r: r,
        fill: bInfo.color,
        "fill-opacity": isSel ? 0.98 : 0.82,
        stroke: isSel ? "var(--foreground, #e5e7eb)" : "var(--card, #141821)",
        "stroke-width": isSel ? 1.6 : 1.1,
      }));

      // Champion callout label
      for (const ck of pt.champion_keys) {
        const cfg = champCallouts[ck];
        if (!cfg) continue;
        const lx = cx + cfg.dx;
        const ly = cy + cfg.dy;
        g.appendChild(svgEl("line", {
          x1: cx, y1: cy, x2: lx - 3, y2: ly - 2,
          stroke: "var(--foreground, #e5e7eb)", "stroke-width": 0.9, "stroke-opacity": 0.75,
        }));
        g.appendChild(svgEl("text", {
          x: lx, y: ly + 1, "text-anchor": cfg.anchor,
          "font-size": 9.3, "font-weight": 700,
          fill: "var(--foreground, #e5e7eb)",
        }, cfg.title(pt)));
      }

      const activate = () => {
        selectedConfigId = pt.config_id;
        renderParetoScatter();
      };
      g.addEventListener("mouseenter", activate);
      g.addEventListener("click", activate);
      svg.appendChild(g);
    }

    const activePt = pts.find((p) => p.config_id === selectedConfigId) || pts[0];
    renderParetoDetail(activePt);
  }

  // ---- Section 3: Governance Matrix ----
  function renderGovernanceTable() {
    const rs = DATA.pareto[activeRuleset];
    const tbody = document.getElementById("gov-tbody");
    const recBox = document.getElementById("gov-rec");
    const rsBadge = document.getElementById("gov-rs-badge");
    if (!rs || !tbody || !recBox) return;

    if (rsBadge) {
      rsBadge.textContent = activeRuleset === "paizo_1pp" ? "Paizo 1PP (34)" : "EitR 2021 (34)";
    }

    const rows = rs.governance;
    if (!selectedAbility || !rows.some((r) => r.ability === selectedAbility)) {
      selectedAbility = rows[0] ? rows[0].ability : null;
    }

    const maxAbsPower = 26.0;
    tbody.innerHTML = rows.map((row) => {
      const isActive = row.ability === selectedAbility;
      const pctW = Math.min(50, (Math.abs(row.delta_power) / maxAbsPower) * 50);
      const barLeft = row.delta_power >= 0 ? 50 : (50 - pctW);
      const barColor = row.delta_power > 0.05
        ? (row.delta_power >= 8 ? "var(--warning, #f59e0b)" : "var(--chart-2, #22c55e)")
        : (row.delta_power < -0.05 ? "var(--destructive, #ef4444)" : "var(--muted-foreground, #94a3b8)");
      const dPowStr = (row.delta_power >= 0 ? "+" : "") + row.delta_power.toFixed(1);
      const dWealthStr = (row.delta_wealth >= 0 ? "+" : "") + row.delta_wealth.toFixed(2) + "x";
      const dDayStr = (row.delta_days >= 0 ? "+" : "") + row.delta_days.toFixed(1) + "d";

      return (
        '<tr class="gov-row' + (isActive ? ' active' : '') + '" data-ab="' + esc(row.ability) + '">' +
          '<td class="gov-ability" title="' + esc(row.label) + '">' + esc(row.label) + '</td>' +
          '<td>' + tierBadge(row.tier) + '</td>' +
          '<td class="num mono">' + row.pareto_pct.toFixed(1) + '%</td>' +
          '<td class="num mono">' +
            '<div class="div-cell">' +
              '<span class="div-track">' +
                '<span class="div-zero"></span>' +
                '<span class="div-bar" style="left:' + barLeft.toFixed(1) + '%;width:' + pctW.toFixed(1) + '%;background:' + barColor + ';"></span>' +
              '</span>' +
              '<span style="min-width:38px;display:inline-block;text-align:right;">' + dPowStr + '</span>' +
            '</div>' +
          '</td>' +
          '<td class="num mono">' + dWealthStr + '</td>' +
          '<td class="num mono">' + dDayStr + '</td>' +
          '<td class="num mono">' + row.breakout_pct.toFixed(1) + '%</td>' +
        '</tr>'
      );
    }).join("");

    tbody.querySelectorAll("tr.gov-row").forEach((tr) => {
      tr.addEventListener("click", () => {
        selectedAbility = tr.getAttribute("data-ab");
        renderGovernanceTable();
      });
    });

    const cur = rows.find((r) => r.ability === selectedAbility) || rows[0];
    if (cur) {
      recBox.innerHTML =
        '<div class="gov-rec-head">' +
          tierBadge(cur.tier) +
          '<span class="detail-name">' + esc(cur.label) + '</span>' +
          '<span class="mono" style="font-size:9.5px;color:var(--muted-foreground);">' +
            'Frontier ' + cur.frontier_count + '/' + rs.pareto_count + ' · Causal Breakout Flip ' + cur.flip_pct.toFixed(1) + '%' +
          '</span>' +
        '</div>' +
        '<div style="color:var(--foreground);">' + esc(cur.recommendation) + '</div>';
    }
  }

  function syncRulesetButtons() {
    document.querySelectorAll("[data-ruleset]").forEach((btn) => {
      const val = btn.getAttribute("data-ruleset");
      btn.setAttribute("aria-pressed", val === activeRuleset ? "true" : "false");
    });
  }

  // Bind filter pills
  document.querySelectorAll("[data-regime-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      regimeFilter = btn.getAttribute("data-regime-filter");
      document.querySelectorAll("[data-regime-filter]").forEach((b) => {
        b.setAttribute("aria-pressed", b === btn ? "true" : "false");
      });
      renderSlopeChart();
    });
  });

  document.querySelectorAll("[data-ruleset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeRuleset = btn.getAttribute("data-ruleset");
      selectedConfigId = null;
      syncRulesetButtons();
      renderParetoScatter();
      renderGovernanceTable();
    });
  });

  // Initial render
  syncRulesetButtons();
  renderSlopeChart();
  renderParetoScatter();
  renderGovernanceTable();
})();
"""

    p_1pp_n = int(par["results_by_ruleset"]["paizo_1pp"]["pareto_frontier_count"])
    p_eitr_n = int(par["results_by_ruleset"]["elephant_in_the_room_2021"]["pareto_frontier_count"])
    cal_n = int(cal["evaluated_count"])
    obv = "true" if par["original_book_verified"] else "false"

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<style>{css}</style>
</head>
<body>
<div class="atlas-stack">
  {kpi_html}

  <section class="card" aria-label="3-Regime Adventuring Day Endurance Curves">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <h2 class="sec-title">1. 3-Regime Endurance Curves (Level 12)</h2>
        <p class="sec-sub">Short (6r/2e) → Normal (16r/4e) → Grueling Crawl (32r/8e) · Hover or click any line</p>
      </div>
      <div class="pill-group" role="group" aria-label="Build filter">
        <button type="button" class="pill-btn" data-regime-filter="key" aria-pressed="true">Key Builds ({len(KEY_BUILD_IDS)})</button>
        <button type="button" class="pill-btn" data-regime-filter="all" aria-pressed="false">All {cal_n} Evaluated</button>
        <button type="button" class="pill-btn" data-regime-filter="alchemist" aria-pressed="false">Alchemist Showdown</button>
      </div>
    </div>
    <div class="svg-wrap">
      <svg id="slope-svg" class="chart-svg" viewBox="0 0 696 214" height="214" preserveAspectRatio="xMidYMid meet"></svg>
    </div>
    <div id="regime-detail" class="detail-bar" aria-live="polite"></div>
  </section>

  <section class="card" aria-label="Multi-Goal Crafting and Potion Pareto Frontier">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <h2 class="sec-title">2. Crafting &amp; Potion Pareto Frontier (Level 12)</h2>
        <p class="sec-sub">Effective Wealth vs Downtime Days · Radius = Normal Power Index · L8 reference: {l8_1pp} (1PP) / {l8_eitr} (EitR)</p>
      </div>
      <div class="pill-group" role="group" aria-label="Ruleset toggle">
        <button type="button" class="pill-btn" data-ruleset="paizo_1pp" aria-pressed="true">Paizo 1PP ({p_1pp_n})</button>
        <button type="button" class="pill-btn" data-ruleset="elephant_in_the_room_2021" aria-pressed="false">EitR 2021 ({p_eitr_n})</button>
      </div>
    </div>
    <div class="legend-row">
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--chart-2,#22c55e);"></span>Healthy</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--warning,#f59e0b);"></span>High-Op</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--destructive,#ef4444);"></span>Outlier</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--chart-4,#a855f7);"></span>Skewed</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--muted-foreground,#94a3b8);"></span>Trap</span>
      <span class="leg-item">◎ Dashed ring = Named Champion</span>
    </div>
    <div class="svg-wrap">
      <svg id="pareto-svg" class="chart-svg" viewBox="0 0 696 226" height="226" preserveAspectRatio="xMidYMid meet"></svg>
    </div>
    <div id="pareto-detail" class="detail-bar" aria-live="polite"></div>
  </section>

  <section class="card" aria-label="Ability Commonality and Tweak-or-Ban Governance Matrix">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <h2 class="sec-title">3. Ability Commonality &amp; Tweak-or-Ban Governance Matrix</h2>
        <p class="sec-sub">Marginal Pareto impact (Δ Power Index, Δ Wealth, Δ Days) · Click any row for GM ruling</p>
      </div>
      <div class="pill-group" role="group" aria-label="Governance ruleset toggle">
        <button type="button" class="pill-btn" data-ruleset="paizo_1pp" aria-pressed="true">1PP</button>
        <button type="button" class="pill-btn" data-ruleset="elephant_in_the_room_2021" aria-pressed="false">EitR 2021</button>
      </div>
    </div>
    <div class="gov-wrap">
      <table class="gov-table">
        <thead>
          <tr>
            <th>Ability (<span id="gov-rs-badge" class="mono">Paizo 1PP (34)</span>)</th>
            <th>Tier</th>
            <th class="num">Pareto %</th>
            <th class="num">Δ Power Index</th>
            <th class="num">Δ Wealth</th>
            <th class="num">Δ Days</th>
            <th class="num">Breakout %</th>
          </tr>
        </thead>
        <tbody id="gov-tbody"></tbody>
      </table>
    </div>
    <div id="gov-rec" class="gov-rec-box" aria-live="polite"></div>
    <div class="footnote">
      <span class="mono">original_book_verified: {obv}</span> · Calibrated against {bestiary_count:,} Artemis creatures (CR 12 cohort n={cr12_n}) and local PSRD Table 12-5.
    </div>
  </section>
</div>
<script>window.__PF1_ATLAS_DATA__ = {json_payload};</script>
<script>{js}</script>
</body>
</html>
"""

    metrics = {
        "out_path": str(OUT_HTML_PATH),
        "bytes": len(doc.encode("utf-8")),
        "calibration_builds": cal_n,
        "pareto_1pp": p_1pp_n,
        "pareto_eitr": p_eitr_n,
        "registry_builds": int(reg["build_count"]),
        "axioms": int(proof.get("tracked_axioms_count", 0)),
        "lean_version": lean_ver,
    }
    return doc, metrics


def main() -> None:
    """Generate out/pf1_value_pareto_atlas.html from live JSON outputs."""
    rendered, metrics = render_atlas()
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUT_HTML_PATH} ({metrics['bytes']:,} bytes)")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
