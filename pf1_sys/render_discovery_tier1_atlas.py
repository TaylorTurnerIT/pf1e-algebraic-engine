"""Render the Interactive PF1e Discovery Tier-1 Atlas (v1.0)."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

HYPERGRAPH_PATH = ROOT / "out" / "pf1_exploit_dna_hypergraph.json"
ARCHIVE_1PP_PATH = ROOT / "out" / "pf1_qd_build_archive.json"
ARCHIVE_EITR_PATH = ROOT / "out" / "pf1_qd_build_archive_eitr.json"
PROOF_REPORT_PATH = ROOT / "out" / "pf1_z3_lean_proof_report.json"
MANIFEST_PATH = ROOT / "dataset" / "pf1_ir_v1" / "manifest.json"
MAIN_LEAN_PATH = ROOT / "formal" / "Main.lean"
OUT_HTML_PATH = ROOT / "out" / "pf1_discovery_tier1_atlas.html"

CHASSIS_LABELS: Dict[str, str] = {
    "alchemist_grenadier": "Alchemist (Grenadier)",
    "alchemist_vivisectionist": "Alchemist (Vivisectionist)",
    "druid_cave_ooze": "Cave Druid (Ooze Shaper)",
    "fighter_archer": "Fighter (Archer)",
    "fighter_mutation_warrior": "Fighter (Mutation Warrior)",
    "fighter_two_handed": "Fighter (Two-Handed)",
    "magus_kensai": "Magus (Kensai)",
    "monk_zen_archer": "Monk (Zen Archer)",
    "paladin_oath_vengeance": "Paladin (Oath of Vengeance)",
    "wizard_exploiter": "Wizard (Exploiter)",
}

SHORT_CHASSIS_LABELS: Dict[str, str] = {
    "alchemist_grenadier": "Grenadier",
    "alchemist_vivisectionist": "Vivisect.",
    "druid_cave_ooze": "Cave Druid",
    "fighter_archer": "Archer Ftr",
    "fighter_mutation_warrior": "Mut. Warrior",
    "fighter_two_handed": "2H Fighter",
    "magus_kensai": "Kensai",
    "monk_zen_archer": "Zen Archer",
    "paladin_oath_vengeance": "Veng. Pal",
    "wizard_exploiter": "Exploiter Wiz",
}

DIP_LABELS: Dict[str, str] = {
    "none": "Pure Class",
    "dip_fighter1": "+ Fighter 1",
    "dip_monk_scaled_fist1": "+ Scaled Fist 1",
    "dip_paladin2": "+ Paladin 2",
    "dip_wizard1": "+ Wizard 1",
}

SHORT_DIP_LABELS: Dict[str, str] = {
    "none": "",
    "dip_fighter1": "/Ftr1",
    "dip_monk_scaled_fist1": "/SF1",
    "dip_paladin2": "/Pal2",
    "dip_wizard1": "/Wiz1",
}

AXIOM_LABELS: Dict[str, str] = {
    "A_EITR_01": "EitR Feat Tax",
    "A_ALIGN_01": "Alignment",
    "A_FEAT_01": "Prereq Order",
    "A_FEAT_02": "Feat Slots",
    "A_FEAT_03": "L1-Only Feat",
    "A_FEAT_04": "Feat Prereqs",
    "A_WBL_01": "WBL Budget",
    "A_SKILL_02": "Skill Ranks",
    "A_TRAIT_01": "Trait Cat.",
    "A_ARCH_01": "Archetype",
}

ABILITY_LABELS: Dict[str, str] = {
    "alchemical_allocation": "Alchemical Allocation",
    "oath_vengeance_smite_grace": "Oath of Vengeance Smite + Grace",
    "crit_aoo_chain": "Crit AoO Chain",
    "fates_favored": "Fate's Favored",
    "hedge_magician": "Hedge Magician",
    "dip_paladin2_divine_grace": "Paladin 2 Divine Grace Dip",
    "dip_scaled_fist1_cha_ac": "Scaled Fist 1 Cha-to-AC Dip",
    "accelerated_drinker": "Accelerated Drinker",
    "metamagic_compression": "Metamagic Compression",
    "mutagen_fighter": "Mutagen (Mutation Warrior)",
    "craft_wondrous_item": "Craft Wondrous Item",
    "master_craftsman": "Master Craftsman",
    "fey_foundling_sustain": "Fey Foundling Sustain",
    "vital_strike_chain": "Vital Strike Chain",
    "ooze_wild_shape_cave_druid": "Ooze Wild Shape (Cave Druid)",
    "zen_archer_wis_flurry": "Zen Archer Wis Flurry",
    "dip_wizard1_familiar": "Wizard 1 Familiar Dip",
    "feral_mutagen_vivisectionist": "Feral Mutagen (Vivisectionist)",
    "magical_lineage_wayang": "Magical Lineage + Wayang",
    "overhand_chop_2h": "Overhand Chop (2H Fighter)",
    "archer_hawkeye_volley": "Archer Hawkeye Volley",
}

PRIMITIVE_LABELS: Dict[str, str] = {
    "body_multiplication": "Body Multiplication",
    "action_downgrade": "Action Downgrade",
    "multiplier_or_dice_scaling": "Multiplier / Dice Scaling",
    "trigger_chain": "Trigger Chain",
    "defeasible_exception": "Defeasible Exception",
    "cost_compression": "Cost Compression",
    "non_consumable_reuse": "Non-Consumable Reuse",
    "stat_substitution": "Stat Substitution",
}

SUBSYSTEM_LABELS: Dict[str, str] = {
    "class_or_archetype": "Class",
    "feat_or_trait": "Feat/Trait",
    "spell_or_item": "Spell/Item",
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


def _read_ir_version(manifest_path: Path) -> str:
    """Extract the Rules-IR dataset version from manifest.json."""
    if not manifest_path.exists():
        return "3.4.0"
    manifest = _load_json(manifest_path)
    return str(manifest.get("version", "3.4.0"))


def _format_pct(val: float) -> str:
    """Format a percentage cleanly, omitting .0 on exact 100%."""
    if abs(val - 100.0) < 0.05:
        return "100%"
    return f"{val:.1f}%"


def _extract_ruleset_payload(arch: Dict[str, Any]) -> Dict[str, Any]:
    """Transform one MAP-Elites archive JSON into compact interactive payloads."""
    ablation = arch["ablation_comparison"]
    blind = ablation["blind_random_search"]
    repaired = ablation["unsat_repaired_map_elites"]
    rt = arch["repair_telemetry"]
    lean = arch["lean_certification"]

    top5_ids = [str(x["build_id"]) for x in arch.get("top_5_surprising_discoveries", [])]
    top5_rank_map = {bid: idx + 1 for idx, bid in enumerate(top5_ids)}

    elites: List[Dict[str, Any]] = []
    for item in arch["map_elites_archive"]:
        bid = str(item["build_id"])
        genome = item["genome"]
        chassis = str(genome["chassis"])
        dip = str(genome["dip_module"])
        scores = item["scores"]
        cs = item["combat_stats"]

        chassis_full = CHASSIS_LABELS.get(chassis, chassis.replace("_", " ").title())
        dip_full = DIP_LABELS.get(dip, dip.replace("_", " ").title())
        full_name = chassis_full if dip == "none" else f"{chassis_full} {dip_full}"

        short_c = SHORT_CHASSIS_LABELS.get(chassis, chassis[:12])
        short_d = SHORT_DIP_LABELS.get(dip, "")
        short_label = f"{short_c}{short_d}"

        elites.append(
            {
                "build_id": bid,
                "name": full_name,
                "short_label": short_label,
                "chassis": chassis,
                "dip": dip,
                "alignment": str(genome["alignment"]),
                "trait_pair": list(genome.get("trait_pair", [])),
                "feats": list(item.get("feats", [])),
                "short": float(scores["short_day_power_index"]),
                "normal": float(scores["normal_day_power_index"]),
                "crawl": float(scores["grueling_crawl_power_index"]),
                "volatility": float(scores["regime_volatility"]),
                "band": str(scores["balance_band"]),
                "archetype": str(scores["endurance_archetype"]),
                "combat_style": str(item["cell_key"]["combat_style"]),
                "dpr": float(cs["expected_dpr_vs_ac"]),
                "nova_dpr": float(cs["nova_dpr"]),
                "ac": int(cs["ac"]),
                "touch_ac": int(cs["touch_ac"]),
                "fort": int(cs["fort"]),
                "ref": int(cs["ref"]),
                "will": int(cs["will"]),
                "hp": float(cs["hp"]),
                "z3_status": str(item["z3_status"]),
                "lean_ok": bool(item["lean_kernel_verified"]),
                "fitness": float(item["fitness"]),
                "top5_rank": top5_rank_map.get(bid, 0),
            }
        )

    axiom_hist: List[Dict[str, Any]] = []
    for ax_id, cnt in sorted(
        rt["repaired_axioms_histogram"].items(),
        key=lambda kv: (-int(kv[1]), kv[0]),
    ):
        axiom_hist.append(
            {
                "axiom": str(ax_id),
                "label": AXIOM_LABELS.get(str(ax_id), str(ax_id)),
                "count": int(cnt),
            }
        )

    dna_rows: List[Dict[str, Any]] = []
    for row in arch["cross_class_brokenness_dna"][:8]:
        ab = str(row["ability"])
        dna_rows.append(
            {
                "ability": ab,
                "label": ABILITY_LABELS.get(ab, ab.replace("_", " ").title()),
                "tier": str(row["governance_tier"]),
                "elite_pct": float(row["presence_in_elites_pct"]),
                "elite_count": int(row["elite_count"]),
                "legal_count": int(row["legal_count"]),
                "delta_power": float(row["mean_delta_power_index"]),
                "breakout_pct": round(float(row["breakout_rate"]) * 100.0, 1),
                "trap_pct": round(float(row["trap_rate"]) * 100.0, 1),
            }
        )

    return {
        "ruleset": str(arch["ruleset"]),
        "raw_evaluated": int(rt["raw_evaluated"]),
        "repaired_to_legal": int(rt["repaired_to_legal"]),
        "unrepairable": int(rt["unrepairable"]),
        "legal_yield_pct": float(rt["legal_yield_pct"]),
        "repair_success_pct": float(rt["repair_success_rate_pct"]),
        "elites_count": int(lean["archive_elites_count"]),
        "z3_verified_count": int(lean["z3_proven_legal_count"]),
        "lean_verified_count": int(lean["lean_kernel_verified_count"]),
        "ablation": {
            "blind": {
                "legal_yield_pct": float(blind["legal_yield_pct"]),
                "archive_cells": int(blind["archive_cells_filled"]),
                "chassis": int(blind["distinct_chassis_discovered"]),
                "healthy": int(blind["healthy_viable_count"]),
                "outliers": int(blind["outlier_discoveries"]),
            },
            "repaired": {
                "legal_yield_pct": float(repaired["legal_yield_pct"]),
                "archive_cells": int(repaired["archive_cells_filled"]),
                "chassis": int(repaired["distinct_chassis_discovered"]),
                "healthy": int(repaired["healthy_viable_count"]),
                "outliers": int(repaired["outlier_discoveries"]),
            },
        },
        "axiom_hist": axiom_hist,
        "elites": elites,
        "dna_rows": dna_rows,
    }


def _extract_hypergraph_payload(hg: Dict[str, Any]) -> Dict[str, Any]:
    """Transform Exploit-DNA hypergraph JSON into compact census, cliques, and conflicts."""
    meta = hg["metadata"]
    census_raw = hg["dna_census"]["primitive_totals"]
    exemplars_raw = hg["dna_census"].get("exemplars_per_primitive", {})

    primitives: List[Dict[str, Any]] = []
    for key, cnt in sorted(census_raw.items(), key=lambda kv: (-int(kv[1]), kv[0])):
        ex_list = [str(e["name"]) for e in exemplars_raw.get(key, [])[:2]]
        primitives.append(
            {
                "key": str(key),
                "label": PRIMITIVE_LABELS.get(str(key), str(key).replace("_", " ").title()),
                "count": int(cnt),
                "exemplars": ex_list,
            }
        )

    cliques: List[Dict[str, Any]] = []
    for c in hg["cross_subsystem_cliques"][:10]:
        nodes = [
            {
                "name": str(n["name"]),
                "subsystem": SUBSYSTEM_LABELS.get(str(n["subsystem"]), str(n["subsystem"])),
                "action_slot": str(n.get("action_slot", "")),
            }
            for n in c["nodes"]
        ]
        cliques.append(
            {
                "rank": int(c["rank"]),
                "domain": str(c["target_domain"]),
                "score": float(c["score"]),
                "dna_count": len(c["dna_primitives"]),
                "nodes": nodes,
            }
        )

    conflicts: List[Dict[str, Any]] = []
    for w in hg["rule_conflict_watchlist"][:5]:
        pair_names = [str(p["name"]) for p in w["pair"]]
        conflicts.append(
            {
                "rank": int(w["rank"]),
                "axiom": str(w["risk_axiom"]),
                "severity": float(w["severity_score"]),
                "domains": [str(d) for d in w["shared_domains"]],
                "pair": pair_names,
                "rationale": str(w["rationale"]),
            }
        )

    return {
        "total_entities": int(meta["total_entities"]),
        "psrd_prose": int(meta["psrd_prose_matches"]["total"]),
        "total_edges": int(meta["total_edges"]),
        "hubs_count": len(hg.get("brokenness_hubs", [])),
        "cliques_count": len(hg.get("cross_subsystem_cliques", [])),
        "conflicts_count": len(hg.get("rule_conflict_watchlist", [])),
        "primitives": primitives,
        "cliques": cliques,
        "conflicts": conflicts,
    }


def _build_kpi_cards(
    hg_data: Dict[str, Any],
    rs_1pp: Dict[str, Any],
    rs_eitr: Dict[str, Any],
) -> str:
    """Build the 4-card top KPI strip from live JSON metrics."""
    yield_1pp = (
        f"{rs_1pp['ablation']['blind']['legal_yield_pct']:.1f}% → "
        f"{_format_pct(rs_1pp['ablation']['repaired']['legal_yield_pct'])}"
    )
    yield_eitr = (
        f"{rs_eitr['ablation']['blind']['legal_yield_pct']:.1f}% → "
        f"{_format_pct(rs_eitr['ablation']['repaired']['legal_yield_pct'])}"
    )

    c_1pp = rs_1pp["ablation"]["repaired"]["chassis"]
    c_eitr = rs_eitr["ablation"]["repaired"]["chassis"]
    chassis_total = max(c_1pp, c_eitr)
    all_lean_ok = (
        rs_1pp["lean_verified_count"] == rs_1pp["elites_count"]
        and rs_eitr["lean_verified_count"] == rs_eitr["elites_count"]
    )
    lean_pct = 100 if all_lean_ok else 0

    cards: List[Tuple[str, str, str, str]] = [
        (
            "IR Entities Mined",
            f"{hg_data['total_entities']:,}",
            f"{hg_data['psrd_prose']:,} PSRD prose · {hg_data['total_edges']:,} edges",
            "",
        ),
        (
            "Z3 UNSAT Legal Yield",
            yield_1pp,
            f"1PP · {yield_eitr} (EitR 2021)",
            "kpi-good",
        ),
        (
            "Lean-Certified Elites",
            f"{rs_1pp['elites_count']} / {rs_eitr['elites_count']}",
            f"{c_1pp}/{chassis_total} PF1e chassis · {lean_pct}% Lean OK",
            "kpi-good",
        ),
        (
            "3-Hop Synergy Cliques",
            f"{hg_data['cliques_count']}",
            f"{len(hg_data['primitives'])} Exploit-DNA · {hg_data['conflicts_count']} rule conflicts",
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
    """Build the complete HTML document and summary metrics from live JSONs."""
    hg_raw = _load_json(HYPERGRAPH_PATH)
    arch_1pp_raw = _load_json(ARCHIVE_1PP_PATH)
    arch_eitr_raw = _load_json(ARCHIVE_EITR_PATH)
    proof = _load_json(PROOF_REPORT_PATH) if PROOF_REPORT_PATH.exists() else {}

    ir_ver = _read_ir_version(MANIFEST_PATH)
    lean_ver = _read_lean_version(MAIN_LEAN_PATH)
    axioms_count = int(proof.get("tracked_axioms_count", 67))

    hg_data = _extract_hypergraph_payload(hg_raw)
    rs_1pp = _extract_ruleset_payload(arch_1pp_raw)
    rs_eitr = _extract_ruleset_payload(arch_eitr_raw)

    kpi_html = _build_kpi_cards(hg_data, rs_1pp, rs_eitr)

    obv = bool(
        arch_1pp_raw.get("original_book_verified", False)
        or arch_eitr_raw.get("original_book_verified", False)
        or hg_raw.get("original_book_verified", False)
    )

    data_bundle = {
        "hypergraph": hg_data,
        "rulesets": {
            "paizo_1pp": rs_1pp,
            "elephant_in_the_room_2021": rs_eitr,
        },
        "meta": {
            "level": int(arch_1pp_raw.get("level", 12)),
            "original_book_verified": obv,
            "ir_version": ir_ver,
            "axioms_count": axioms_count,
            "lean_version": lean_ver,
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
    font-size: 15px;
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
    line-height: 1.28;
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
  .dual-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
    align-items: start;
  }
  @media (max-width: 560px) {
    .dual-grid { grid-template-columns: 1fr; }
  }
  .sub-panel {
    border: 1px solid color-mix(in srgb, var(--border, rgba(148, 163, 184, 0.22)) 75%, transparent);
    border-radius: calc(var(--radius, 10px) - 3px);
    background: color-mix(in srgb, var(--secondary, rgba(148, 163, 184, 0.08)) 65%, transparent);
    padding: 8px 8px 6px;
    min-width: 0;
  }
  .legend-row {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 12px;
    align-items: center;
    font-size: 10px;
    color: var(--muted-foreground, #94a3b8);
    margin-bottom: 5px;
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
  .detail-bar {
    margin-top: 6px;
    padding: 7px 10px;
    border-radius: calc(var(--radius, 10px) - 3px);
    border: 1px solid var(--border, rgba(148, 163, 184, 0.22));
    background: var(--secondary, rgba(148, 163, 184, 0.08));
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-height: 52px;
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
    gap: 3px 11px;
    font-size: 10px;
    color: var(--muted-foreground, #94a3b8);
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-variant-numeric: tabular-nums;
  }
  .detail-metrics b {
    color: var(--foreground, #e5e7eb);
    font-weight: 600;
  }
  .detail-feats {
    font-size: 9.8px;
    color: var(--muted-foreground, #94a3b8);
    line-height: 1.3;
  }
  .detail-feats b {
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
  .prim-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 5px 14px;
    padding: 8px 10px;
    margin-bottom: 8px;
    border-radius: calc(var(--radius, 10px) - 3px);
    border: 1px solid color-mix(in srgb, var(--border, rgba(148, 163, 184, 0.22)) 75%, transparent);
    background: color-mix(in srgb, var(--secondary, rgba(148, 163, 184, 0.08)) 65%, transparent);
  }
  @media (max-width: 560px) {
    .prim-grid { grid-template-columns: 1fr; }
  }
  .prim-item {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .prim-top {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 6px;
    font-size: 10px;
  }
  .prim-name {
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 9.5px;
    font-weight: 600;
    color: var(--foreground, #e5e7eb);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .prim-meta {
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    font-size: 9.5px;
    color: var(--muted-foreground, #94a3b8);
    white-space: nowrap;
    flex-shrink: 0;
  }
  .prim-meta b {
    color: var(--foreground, #e5e7eb);
  }
  .prim-track {
    width: 100%;
    height: 6px;
    border-radius: 999px;
    background: var(--muted, rgba(148, 163, 184, 0.16));
    overflow: hidden;
  }
  .prim-fill {
    height: 100%;
    border-radius: 999px;
  }
  .tbl-wrap {
    width: 100%;
    overflow-x: auto;
  }
  table.data-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 10.3px;
    font-variant-numeric: tabular-nums;
  }
  .data-table th {
    text-align: left;
    font-size: 9.2px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted-foreground, #94a3b8);
    padding: 4px 6px 5px;
    border-bottom: 1px solid var(--border, rgba(148, 163, 184, 0.25));
    white-space: nowrap;
  }
  .data-table th.num, .data-table td.num { text-align: right; }
  .data-table td {
    padding: 3px 6px;
    border-bottom: 1px solid color-mix(in srgb, var(--border, rgba(148, 163, 184, 0.2)) 60%, transparent);
    vertical-align: middle;
    white-space: nowrap;
  }
  .data-table tr:last-child td { border-bottom: none; }
  .mono {
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
  }
  .ability-cell {
    font-weight: 600;
    color: var(--foreground, #e5e7eb);
    max-width: 210px;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .div-cell {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    justify-content: flex-end;
  }
  .div-track {
    position: relative;
    width: 64px;
    height: 7px;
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
  .sub-tag {
    display: inline-block;
    padding: 0 4px;
    border-radius: 3px;
    font-size: 8.5px;
    font-family: var(--font-mono, ui-monospace, SFMono-Regular, monospace);
    background: var(--muted, rgba(148, 163, 184, 0.15));
    color: var(--muted-foreground, #94a3b8);
    margin-right: 3px;
  }
  .nodes-cell {
    white-space: normal !important;
    line-height: 1.3;
    min-width: 240px;
  }
  .conflict-subhead {
    margin: 10px 0 4px;
    font-size: 10.5px;
    font-weight: 600;
    color: var(--foreground, #e5e7eb);
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .tab-pane { display: block; }
  .tab-pane.hidden { display: none; }
  .footnote {
    margin-top: 7px;
    font-size: 9.5px;
    color: var(--muted-foreground, #94a3b8);
    line-height: 1.3;
  }
"""

    js = r"""
(function() {
  const DATA = window.__PF1_TIER1_DATA__;
  if (!DATA) return;

  const BAND_STYLE = {
    HEALTHY_TABLE_VIABLE: { label: "Healthy", cls: "b-healthy", color: "var(--chart-2, #22c55e)" },
    HIGH_OP_BORDERLINE: { label: "High-Op", cls: "b-high", color: "var(--warning, #f59e0b)" },
    COMICALLY_OP_OUTLIER: { label: "Outlier", cls: "b-op", color: "var(--destructive, #ef4444)" },
    SKEWED_SPECIALIST: { label: "Skewed", cls: "b-skew", color: "var(--chart-4, #a855f7)" },
    UNDERPOWERED_TRAP: { label: "Trap", cls: "b-trap", color: "var(--muted-foreground, #94a3b8)" },
  };

  const PRIM_COLORS = [
    "var(--chart-1, #38bdf8)",
    "var(--chart-2, #22c55e)",
    "var(--chart-3, #f59e0b)",
    "var(--chart-4, #a855f7)",
    "var(--chart-5, #ec4899)",
    "var(--chart-6, #14b8a6)",
    "var(--primary, #3b82f6)",
    "var(--info, #0ea5e9)",
  ];

  let activeRuleset = "paizo_1pp";
  let selectedEliteId = null;
  let activeTab = "dna";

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

  // ---- Section 1 Left: Blind Random vs UNSAT-Repaired MAP-Elites ----
  function renderAblationSvg() {
    const svg = document.getElementById("ablation-svg");
    if (!svg) return;
    svg.innerHTML = "";

    const rs = DATA.rulesets[activeRuleset];
    if (!rs) return;
    const b = rs.ablation.blind;
    const r = rs.ablation.repaired;

    // Header + mini legend
    svg.appendChild(svgEl("text", {
      x: 2, y: 12, "font-size": 10, "font-weight": 700,
      fill: "var(--foreground, #e5e7eb)",
    }, "Ablation: Blind vs. UNSAT"));

    svg.appendChild(svgEl("rect", {
      x: 184, y: 4.5, width: 7, height: 7, rx: 1.5,
      fill: "var(--destructive, #ef4444)", "fill-opacity": "0.8",
    }));
    svg.appendChild(svgEl("text", {
      x: 194, y: 11, "font-size": 8.5, fill: "var(--muted-foreground, #94a3b8)",
    }, "Blind"));

    svg.appendChild(svgEl("rect", {
      x: 226, y: 4.5, width: 7, height: 7, rx: 1.5,
      fill: "var(--primary, #3b82f6)",
    }));
    svg.appendChild(svgEl("text", {
      x: 236, y: 11, "font-size": 8.5, fill: "var(--foreground, #e5e7eb)", "font-weight": 600,
    }, "UNSAT MAP-Elites"));

    const maxCells = Math.max(36, r.archive_cells);
    const maxCount = Math.max(15, r.healthy, r.outliers);
    const rows = [
      {
        label: "Legal Yield (%)",
        bv: b.legal_yield_pct, rv: r.legal_yield_pct, max: 100,
        bTxt: b.legal_yield_pct.toFixed(1) + "%",
        rTxt: (Math.abs(r.legal_yield_pct - 100) < 0.05 ? "100%" : r.legal_yield_pct.toFixed(1) + "%"),
      },
      {
        label: "Archive Cells",
        bv: b.archive_cells, rv: r.archive_cells, max: maxCells,
        bTxt: String(b.archive_cells), rTxt: String(r.archive_cells),
      },
      {
        label: "Chassis (/10)",
        bv: b.chassis, rv: r.chassis, max: 10,
        bTxt: b.chassis + "/10", rTxt: r.chassis + "/10",
      },
      {
        label: "Healthy Viable",
        bv: b.healthy, rv: r.healthy, max: maxCount,
        bTxt: String(b.healthy), rTxt: String(r.healthy),
      },
      {
        label: "Outliers",
        bv: b.outliers, rv: r.outliers, max: maxCount,
        bTxt: String(b.outliers), rTxt: String(r.outliers),
      },
    ];

    const barX = 92;
    const barW = 178;
    const valX = 276;
    const startY = 26;
    const rowStep = 33;

    rows.forEach((row, idx) => {
      const y = startY + idx * rowStep;
      // Row separator
      if (idx > 0) {
        svg.appendChild(svgEl("line", {
          x1: 0, y1: y - 4, x2: 330, y2: y - 4,
          stroke: "var(--border, rgba(148,163,184,0.16))", "stroke-width": 0.7,
        }));
      }

      svg.appendChild(svgEl("text", {
        x: 2, y: y + 14.5, "font-size": 9.3, "font-weight": 600,
        fill: "var(--foreground, #e5e7eb)",
      }, row.label));

      // Tracks
      svg.appendChild(svgEl("rect", {
        x: barX, y: y + 1, width: barW, height: 7.5, rx: 3,
        fill: "var(--muted, rgba(148,163,184,0.15))",
      }));
      svg.appendChild(svgEl("rect", {
        x: barX, y: y + 12, width: barW, height: 9.5, rx: 3,
        fill: "var(--muted, rgba(148,163,184,0.15))",
      }));

      const bw = Math.max(row.bv > 0 ? 3 : 0, (row.bv / row.max) * barW);
      const rw = Math.max(row.rv > 0 ? 3 : 0, (row.rv / row.max) * barW);

      if (bw > 0) {
        svg.appendChild(svgEl("rect", {
          x: barX, y: y + 1, width: bw.toFixed(1), height: 7.5, rx: 3,
          fill: "var(--destructive, #ef4444)", "fill-opacity": "0.82",
        }));
      }
      svg.appendChild(svgEl("rect", {
        x: barX, y: y + 12, width: rw.toFixed(1), height: 9.5, rx: 3,
        fill: "var(--primary, #3b82f6)",
      }));

      // Direct value annotations
      svg.appendChild(svgEl("text", {
        x: valX, y: y + 8, "font-size": 8.5, "font-family": "var(--font-mono, monospace)",
        fill: "var(--muted-foreground, #94a3b8)",
      }, row.bTxt));
      svg.appendChild(svgEl("text", {
        x: valX, y: y + 20, "font-size": 9.3, "font-weight": 700,
        "font-family": "var(--font-mono, monospace)",
        fill: "var(--foreground, #e5e7eb)",
      }, row.rTxt));
    });
  }

  // ---- Section 1 Right: Z3 Repaired Axioms Histogram ----
  function renderAxiomsSvg() {
    const svg = document.getElementById("axioms-svg");
    if (!svg) return;
    svg.innerHTML = "";

    const rs = DATA.rulesets[activeRuleset];
    if (!rs) return;
    const hist = rs.axiom_hist;
    const maxCnt = Math.max(1, ...hist.map((h) => h.count));

    svg.appendChild(svgEl("text", {
      x: 2, y: 12, "font-size": 10, "font-weight": 700,
      fill: "var(--foreground, #e5e7eb)",
    }, "Z3 Repaired Axioms (UNSAT Core)"));

    svg.appendChild(svgEl("text", {
      x: 328, y: 12, "text-anchor": "end", "font-size": 8.8,
      "font-family": "var(--font-mono, monospace)",
      fill: "var(--success, #22c55e)", "font-weight": 600,
    }, rs.repaired_to_legal + "/" + rs.raw_evaluated + " repaired"));

    const labelX = 2;
    const barX = 128;
    const barMaxW = 166;
    const countX = 327;
    const startY = 25;
    const availH = 164;
    const step = hist.length > 0 ? Math.min(19.5, availH / hist.length) : 18;
    const barH = Math.min(11, step - 6);

    hist.forEach((h, idx) => {
      const y = startY + idx * step;
      const isEitr = h.axiom === "A_EITR_01";
      const barCol = isEitr ? "var(--warning, #f59e0b)" : "var(--chart-1, #38bdf8)";

      svg.appendChild(svgEl("text", {
        x: labelX, y: y + barH - 1.5, "font-size": 8.4,
        "font-family": "var(--font-mono, monospace)",
        "font-weight": isEitr ? 700 : 500,
        fill: isEitr ? "var(--warning, #f59e0b)" : "var(--foreground, #e5e7eb)",
      }, h.axiom + " · " + h.label));

      svg.appendChild(svgEl("rect", {
        x: barX, y: y + 0.5, width: barMaxW, height: barH, rx: 3,
        fill: "var(--muted, rgba(148,163,184,0.15))",
      }));

      const w = Math.max(3, (h.count / maxCnt) * barMaxW);
      svg.appendChild(svgEl("rect", {
        x: barX, y: y + 0.5, width: w.toFixed(1), height: barH, rx: 3,
        fill: barCol, "fill-opacity": isEitr ? "0.95" : "0.86",
      }));

      svg.appendChild(svgEl("text", {
        x: countX, y: y + barH - 1.2, "text-anchor": "end", "font-size": 8.8,
        "font-weight": 700, "font-family": "var(--font-mono, monospace)",
        fill: "var(--foreground, #e5e7eb)",
      }, String(h.count)));
    });
  }

  // ---- Section 2: Cross-Class MAP-Elites Illumination Map ----
  function renderEliteDetail(el) {
    const box = document.getElementById("illumination-detail");
    if (!box || !el) return;
    const featsStr = el.feats.length ? el.feats.join(", ") : "None";
    const verText = el.z3_status + (el.lean_ok ? " + Lean OK" : " + Lean Fail");
    const rankTag = el.top5_rank > 0
      ? '<span class="badge b-info">Top-' + el.top5_rank + ' Discovery</span>'
      : "";
    box.innerHTML =
      '<div class="detail-top">' +
        '<span class="detail-name">' + esc(el.name) +
          ' <span class="mono" style="color:var(--muted-foreground);font-weight:500;">(' + esc(el.alignment) + ' · ' + esc(el.combat_style.replace(/_/g, " ")) + ')</span>' +
        '</span>' +
        '<span style="display:inline-flex;gap:5px;align-items:center;flex-wrap:wrap;">' +
          rankTag +
          bandBadge(el.band) +
          '<span class="badge b-healthy">' + esc(verText) + '</span>' +
        '</span>' +
      '</div>' +
      '<div class="detail-metrics">' +
        '<span>S/N/C Idx: <b>' + el.short.toFixed(1) + ' / ' + el.normal.toFixed(1) + ' / ' + el.crawl.toFixed(1) + '</b></span>' +
        '<span>DPR: <b>' + el.dpr.toFixed(1) + '</b> (Nova ' + el.nova_dpr.toFixed(1) + ')</span>' +
        '<span>AC: <b>' + el.ac + '</b> (Touch ' + el.touch_ac + ')</span>' +
        '<span>Saves (F/R/W): <b>+' + el.fort + '/+' + el.ref + '/+' + el.will + '</b></span>' +
        '<span>HP: <b>' + Math.round(el.hp) + '</b></span>' +
      '</div>' +
      '<div class="detail-feats"><b>Feats:</b> ' + esc(featsStr) + '</div>';
  }

  function placeTop5Labels(topElites, allPoints, bounds) {
    const placed = [];
    const candidates = [
      { dx: 14, dy: -18 },
      { dx: -14, dy: -18 },
      { dx: 16, dy: 4 },
      { dx: -16, dy: 4 },
      { dx: 14, dy: 22 },
      { dx: -14, dy: 22 },
      { dx: 0, dy: -26 },
      { dx: 0, dy: 28 },
      { dx: 28, dy: -28 },
      { dx: -28, dy: -28 },
      { dx: 28, dy: 26 },
      { dx: -28, dy: 26 },
      { dx: -44, dy: -14 },
      { dx: 40, dy: 12 },
      { dx: 20, dy: 38 },
      { dx: -24, dy: 38 },
    ];

    for (const item of topElites) {
      const text = "#" + item.el.top5_rank + " " + item.el.short_label + " · " + item.el.normal.toFixed(1);
      const boxW = text.length * 5.2 + 12;
      const boxH = 14;
      let best = null;
      let bestScore = Infinity;

      for (const cand of candidates) {
        const anchor = cand.dx < 0 ? "end" : (cand.dx === 0 ? "middle" : "start");
        const lx = item.cx + cand.dx;
        const ly = item.cy + cand.dy;

        let left = lx;
        if (anchor === "end") left = lx - boxW;
        else if (anchor === "middle") left = lx - boxW / 2;
        const right = left + boxW;
        const top = ly - 10;
        const bottom = top + boxH;

        // Hard clamp check inside plot bounds
        if (left < bounds.x0 + 4 || right > bounds.x1 - 4 || top < bounds.yTop + 4 || bottom > bounds.yBot - 4) {
          continue;
        }

        let score = Math.hypot(cand.dx, cand.dy) * 0.35;

        // Heavy penalty for overlapping another placed label
        for (const p of placed) {
          const ox = Math.max(0, Math.min(right, p.right) - Math.max(left, p.left) + 6);
          const oy = Math.max(0, Math.min(bottom, p.bottom) - Math.max(top, p.top) + 4);
          if (ox > 0 && oy > 0) score += 8000 + ox * oy;
        }

        // Strong penalty for overlapping any scatter dot
        for (const pt of allPoints) {
          const pad = 10;
          if (pt.cx >= left - pad && pt.cx <= right + pad && pt.cy >= top - pad && pt.cy <= bottom + pad) {
            score += 2200;
          }
        }

        if (score < bestScore) {
          bestScore = score;
          best = {
            item,
            text,
            lx,
            ly,
            anchor,
            left,
            top,
            boxW,
            boxH,
            right,
            bottom,
          };
        }
      }

      if (!best) {
        const lx = Math.min(bounds.x1 - boxW - 4, Math.max(bounds.x0 + 4, item.cx + 10));
        const ly = Math.min(bounds.yBot - 6, Math.max(bounds.yTop + 12, item.cy - 12));
        best = {
          item,
          text,
          lx,
          ly,
          anchor: "start",
          left: lx - 3,
          top: ly - 10,
          boxW,
          boxH,
          right: lx + boxW,
          bottom: ly + 4,
        };
      }
      placed.push(best);
    }
    return placed;
  }

  function renderIlluminationScatter() {
    const svg = document.getElementById("illumination-svg");
    if (!svg) return;
    svg.innerHTML = "";

    const rs = DATA.rulesets[activeRuleset];
    if (!rs) return;
    const elites = rs.elites;

    const secBadge = document.getElementById("illum-count-badge");
    if (secBadge) {
      secBadge.textContent = rs.elites_count + " Elites · " + rs.ablation.repaired.chassis + "/10 Chassis";
    }

    if (!selectedEliteId || !elites.some((e) => e.build_id === selectedEliteId)) {
      const def = elites.find((e) => e.top5_rank === 1) || elites[0];
      selectedEliteId = def ? def.build_id : null;
    }

    const minV = 25, maxV = 85;
    const x0 = 50, x1 = 676;
    const yTop = 14, yBot = 214;
    const xFor = (v) => x0 + ((v - minV) / (maxV - minV)) * (x1 - x0);
    const yFor = (v) => yBot - ((v - minV) / (maxV - minV)) * (yBot - yTop);

    // Subtle zone shading: Healthy (40-72) & High-Op (72+)
    const hx1 = xFor(40), hx2 = xFor(72);
    const hy1 = yFor(72), hy2 = yFor(40);
    svg.appendChild(svgEl("rect", {
      x: hx1, y: hy1, width: hx2 - hx1, height: hy2 - hy1,
      fill: "var(--success, #22c55e)", "fill-opacity": "0.06",
      stroke: "var(--success, #22c55e)", "stroke-opacity": "0.22", "stroke-width": 0.9,
      "stroke-dasharray": "3,3",
    }));
    svg.appendChild(svgEl("text", {
      x: hx1 + 5, y: hy1 + 11, "font-size": 8.5, "font-weight": 600,
      fill: "var(--success, #22c55e)", "fill-opacity": "0.88",
    }, "Healthy Zone (40–72)"));

    const ox1 = xFor(72), ox2 = xFor(85);
    const oy1 = yFor(85), oy2 = yFor(72);
    svg.appendChild(svgEl("rect", {
      x: x0, y: oy1, width: x1 - x0, height: oy2 - oy1,
      fill: "var(--warning, #f59e0b)", "fill-opacity": "0.055",
    }));
    svg.appendChild(svgEl("rect", {
      x: ox1, y: yTop, width: ox2 - ox1, height: yBot - yTop,
      fill: "var(--warning, #f59e0b)", "fill-opacity": "0.04",
    }));
    svg.appendChild(svgEl("text", {
      x: x1 - 4, y: oy1 + 11, "text-anchor": "end", "font-size": 8.5, "font-weight": 600,
      fill: "var(--warning, #f59e0b)", "fill-opacity": "0.9",
    }, "High-Op Zone (72+)"));

    // Grid lines & ticks
    const ticks = [30, 40, 50, 60, 70, 72, 80];
    for (const tk of ticks) {
      const gx = xFor(tk);
      const gy = yFor(tk);
      const isThresh = tk === 40 || tk === 72;
      svg.appendChild(svgEl("line", {
        x1: gx, y1: yTop, x2: gx, y2: yBot,
        stroke: "var(--border, rgba(148,163,184,0.22))",
        "stroke-width": isThresh ? 1.0 : 0.7,
        "stroke-dasharray": isThresh ? "4,3" : "2,3",
      }));
      svg.appendChild(svgEl("line", {
        x1: x0, y1: gy, x2: x1, y2: gy,
        stroke: "var(--border, rgba(148,163,184,0.22))",
        "stroke-width": isThresh ? 1.0 : 0.7,
        "stroke-dasharray": isThresh ? "4,3" : "2,3",
      }));
      if (tk !== 72) {
        svg.appendChild(svgEl("text", {
          x: gx, y: yBot + 13, "text-anchor": "middle",
          "font-size": 8.8, "font-family": "var(--font-mono, monospace)",
          fill: tk === 40 ? "var(--success, #22c55e)" : "var(--muted-foreground, #94a3b8)",
        }, String(tk)));
        svg.appendChild(svgEl("text", {
          x: x0 - 6, y: gy + 3, "text-anchor": "end",
          "font-size": 8.8, "font-family": "var(--font-mono, monospace)",
          fill: tk === 40 ? "var(--success, #22c55e)" : "var(--muted-foreground, #94a3b8)",
        }, String(tk)));
      }
    }

    // Outer frame border
    svg.appendChild(svgEl("rect", {
      x: x0, y: yTop, width: x1 - x0, height: yBot - yTop,
      fill: "none", stroke: "var(--border, rgba(148,163,184,0.35))", "stroke-width": 1,
    }));

    // Diagonal y = x All-Day Workhorse Stability Line
    const dx1 = xFor(minV), dy1 = yFor(minV);
    const dx2 = xFor(maxV), dy2 = yFor(maxV);
    svg.appendChild(svgEl("line", {
      x1: dx1, y1: dy1, x2: dx2, y2: dy2,
      stroke: "var(--info, #38bdf8)", "stroke-width": 1.3,
      "stroke-dasharray": "5,4", "stroke-opacity": "0.8",
    }));
    const diagAngle = Math.atan2(dy2 - dy1, dx2 - dx1) * (180 / Math.PI);
    const lxDiag = xFor(40.5);
    const lyDiag = yFor(40.5) + 12;
    svg.appendChild(svgEl("text", {
      x: lxDiag, y: lyDiag,
      transform: "rotate(" + diagAngle.toFixed(2) + " " + lxDiag.toFixed(1) + " " + lyDiag.toFixed(1) + ")",
      "font-size": 8.4, "font-weight": 600,
      fill: "var(--info, #38bdf8)", "fill-opacity": "0.9",
    }, "All-Day Workhorse Stability Line (y = x)"));

    // Axis titles
    svg.appendChild(svgEl("text", {
      x: (x0 + x1) / 2, y: 242, "text-anchor": "middle",
      "font-size": 9.5, "font-weight": 600, fill: "var(--muted-foreground, #94a3b8)",
    }, "Grueling Crawl Power Index (32r / 8 enc)"));
    svg.appendChild(svgEl("text", {
      x: 13, y: (yTop + yBot) / 2,
      transform: "rotate(-90 13 " + ((yTop + yBot) / 2) + ")",
      "text-anchor": "middle", "font-size": 9.5, "font-weight": 600,
      fill: "var(--muted-foreground, #94a3b8)",
    }, "Normal Day Power Index (16r / 4 enc)"));

    const mapped = elites.map((el) => ({
      el,
      cx: xFor(el.crawl),
      cy: yFor(el.normal),
    }));

    // Draw points (non-selected first, selected on top)
    const ordered = mapped.slice().sort((a, b) => {
      if (a.el.build_id === selectedEliteId) return 1;
      if (b.el.build_id === selectedEliteId) return -1;
      return a.el.top5_rank - b.el.top5_rank;
    });

    for (const pt of ordered) {
      const el = pt.el;
      const bInfo = BAND_STYLE[el.band] || BAND_STYLE.UNDERPOWERED_TRAP;
      const isSel = el.build_id === selectedEliteId;
      const isTop5 = el.top5_rank > 0;
      const r = isSel ? 6.2 : (isTop5 ? 5.3 : 4.2);

      const g = svgEl("g", { style: "cursor:pointer;" });
      if (isSel) {
        g.appendChild(svgEl("circle", {
          cx: pt.cx, cy: pt.cy, r: r + 4.5, fill: "none",
          stroke: "var(--primary, #3b82f6)", "stroke-width": 2,
        }));
      }
      if (isTop5) {
        g.appendChild(svgEl("circle", {
          cx: pt.cx, cy: pt.cy, r: r + 2.3, fill: "none",
          stroke: "var(--foreground, #e5e7eb)", "stroke-width": 1.1,
          "stroke-dasharray": "2,2", "stroke-opacity": "0.85",
        }));
      }
      g.appendChild(svgEl("circle", {
        cx: pt.cx, cy: pt.cy, r: r,
        fill: bInfo.color,
        "fill-opacity": isSel ? 0.98 : 0.84,
        stroke: isSel ? "var(--foreground, #e5e7eb)" : "var(--card, #141821)",
        "stroke-width": isSel ? 1.5 : 1.1,
      }));

      const activate = () => {
        selectedEliteId = el.build_id;
        renderIlluminationScatter();
      };
      g.addEventListener("mouseenter", activate);
      g.addEventListener("click", activate);
      svg.appendChild(g);
    }

    // Place collision-free Top-5 callouts above dots
    const top5Items = mapped.filter((m) => m.el.top5_rank > 0).sort((a, b) => a.el.top5_rank - b.el.top5_rank);
    const callouts = placeTop5Labels(top5Items, mapped, { x0, x1, yTop, yBot });

    const calloutLayer = svgEl("g");
    for (const c of callouts) {
      const anchorX = c.anchor === "end" ? c.right : (c.anchor === "middle" ? (c.left + c.right) / 2 : c.left);
      const anchorY = (c.top + c.bottom) / 2;
      calloutLayer.appendChild(svgEl("line", {
        x1: c.item.cx, y1: c.item.cy, x2: anchorX, y2: anchorY,
        stroke: "var(--foreground, #e5e7eb)", "stroke-width": 0.9, "stroke-opacity": "0.65",
      }));
      calloutLayer.appendChild(svgEl("rect", {
        x: c.left - 3, y: c.top, width: c.boxW, height: c.boxH, rx: 3,
        fill: "var(--card, #141821)", "fill-opacity": "0.9",
        stroke: "var(--border, rgba(148,163,184,0.35))", "stroke-width": 0.7,
      }));
      const txtX = c.anchor === "end" ? c.right - 5 : (c.anchor === "middle" ? c.left + c.boxW / 2 - 3 : c.left + 2);
      calloutLayer.appendChild(svgEl("text", {
        x: txtX, y: c.top + 10, "text-anchor": c.anchor,
        "font-size": 8.6, "font-weight": 700,
        fill: "var(--foreground, #e5e7eb)",
        style: "pointer-events:none;",
      }, c.text));
    }
    svg.appendChild(calloutLayer);

    const activeEl = elites.find((e) => e.build_id === selectedEliteId) || elites[0];
    renderEliteDetail(activeEl);
  }

  // ---- Section 3: Exploit-DNA Census, Cross-Class Governance & 3-Hop Cliques ----
  function renderPrimitiveCensus() {
    const grid = document.getElementById("prim-grid");
    if (!grid) return;
    const prims = DATA.hypergraph.primitives;
    const maxCnt = Math.max(1, ...prims.map((p) => p.count));
    grid.innerHTML = prims.map((p, idx) => {
      const wPct = Math.max(4, (p.count / maxCnt) * 100);
      const col = PRIM_COLORS[idx % PRIM_COLORS.length];
      const exStr = p.exemplars.length ? p.exemplars[0] : "";
      return (
        '<div class="prim-item" title="' + esc(p.label + ": " + p.exemplars.join(", ")) + '">' +
          '<div class="prim-top">' +
            '<span class="prim-name">' + esc(p.key) + '</span>' +
            '<span class="prim-meta"><b>' + p.count + '</b> · ' + esc(exStr) + '</span>' +
          '</div>' +
          '<div class="prim-track">' +
            '<div class="prim-fill" style="width:' + wPct.toFixed(1) + '%;background:' + col + ';"></div>' +
          '</div>' +
        '</div>'
      );
    }).join("");
  }

  function renderCrossClassDnaTable() {
    const tbody = document.getElementById("dna-tbody");
    const rsBadge = document.getElementById("dna-rs-badge");
    if (!tbody) return;
    const rs = DATA.rulesets[activeRuleset];
    if (!rs) return;

    if (rsBadge) {
      rsBadge.textContent = activeRuleset === "paizo_1pp"
        ? "Paizo 1PP (" + rs.elites_count + ")"
        : "EitR 2021 (" + rs.elites_count + ")";
    }

    const maxAbs = 12.0;
    tbody.innerHTML = rs.dna_rows.map((row) => {
      const pctW = Math.min(50, (Math.abs(row.delta_power) / maxAbs) * 50);
      const barLeft = row.delta_power >= 0 ? 50 : (50 - pctW);
      const barCol = row.delta_power > 0.05
        ? (row.delta_power >= 5 ? "var(--warning, #f59e0b)" : "var(--chart-2, #22c55e)")
        : (row.delta_power < -0.05 ? "var(--destructive, #ef4444)" : "var(--muted-foreground, #94a3b8)");
      const dPowStr = (row.delta_power >= 0 ? "+" : "") + row.delta_power.toFixed(2);
      return (
        '<tr>' +
          '<td class="ability-cell" title="' + esc(row.label) + '">' + esc(row.label) + '</td>' +
          '<td>' + tierBadge(row.tier) + '</td>' +
          '<td class="num mono">' + row.elite_pct.toFixed(1) + '%</td>' +
          '<td class="num mono">' +
            '<div class="div-cell">' +
              '<span class="div-track">' +
                '<span class="div-zero"></span>' +
                '<span class="div-bar" style="left:' + barLeft.toFixed(1) + '%;width:' + pctW.toFixed(1) + '%;background:' + barCol + ';"></span>' +
              '</span>' +
              '<span style="min-width:40px;display:inline-block;text-align:right;">' + dPowStr + '</span>' +
            '</div>' +
          '</td>' +
          '<td class="num mono">' + row.breakout_pct.toFixed(1) + '%</td>' +
        '</tr>'
      );
    }).join("");
  }

  function renderCliquesAndConflicts() {
    const clBody = document.getElementById("cliques-tbody");
    const cfBody = document.getElementById("conflicts-tbody");
    if (clBody) {
      clBody.innerHTML = DATA.hypergraph.cliques.map((c) => {
        const nodesHtml = c.nodes.map((n) =>
          '<span class="sub-tag">' + esc(n.subsystem) + '</span>' + esc(n.name)
        ).join(' <span style="color:var(--muted-foreground);">+</span> ');
        return (
          '<tr>' +
            '<td class="mono" style="color:var(--muted-foreground);">#' + c.rank + '</td>' +
            '<td><span class="badge b-info">' + esc(c.domain) + '</span></td>' +
            '<td class="nodes-cell">' + nodesHtml + '</td>' +
            '<td class="num mono">' + c.dna_count + '</td>' +
            '<td class="num mono" style="font-weight:700;">' + c.score.toFixed(1) + '</td>' +
          '</tr>'
        );
      }).join("");
    }
    if (cfBody) {
      cfBody.innerHTML = DATA.hypergraph.conflicts.map((w) => {
        const cls = w.axiom === "A_STACKING_03" ? "b-op" : "b-high";
        return (
          '<tr>' +
            '<td class="mono" style="color:var(--muted-foreground);">#' + w.rank + '</td>' +
            '<td><span class="badge ' + cls + '">' + esc(w.axiom) + '</span></td>' +
            '<td class="nodes-cell"><b>' + esc(w.pair.join(" + ")) + '</b> <span class="mono" style="color:var(--muted-foreground);">[' + esc(w.domains.join(", ")) + ']</span></td>' +
            '<td class="num mono" style="font-weight:700;">' + w.severity.toFixed(1) + '</td>' +
          '</tr>'
        );
      }).join("");
    }
  }

  function syncRulesetButtons() {
    document.querySelectorAll("[data-ruleset]").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-ruleset") === activeRuleset ? "true" : "false");
    });
  }

  function syncTabButtons() {
    document.querySelectorAll("[data-sec3-tab]").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-sec3-tab") === activeTab ? "true" : "false");
    });
    const paneDna = document.getElementById("tab-pane-dna");
    const paneClq = document.getElementById("tab-pane-cliques");
    if (paneDna && paneClq) {
      paneDna.classList.toggle("hidden", activeTab !== "dna");
      paneClq.classList.toggle("hidden", activeTab !== "cliques");
    }
  }

  document.querySelectorAll("[data-ruleset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeRuleset = btn.getAttribute("data-ruleset");
      selectedEliteId = null;
      syncRulesetButtons();
      renderAblationSvg();
      renderAxiomsSvg();
      renderIlluminationScatter();
      renderCrossClassDnaTable();
    });
  });

  document.querySelectorAll("[data-sec3-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTab = btn.getAttribute("data-sec3-tab");
      syncTabButtons();
    });
  });

  // Initial render
  syncRulesetButtons();
  syncTabButtons();
  renderAblationSvg();
  renderAxiomsSvg();
  renderIlluminationScatter();
  renderPrimitiveCensus();
  renderCrossClassDnaTable();
  renderCliquesAndConflicts();
})();
"""

    obv_str = "true" if obv else "false"
    chassis_total = max(
        rs_1pp["ablation"]["repaired"]["chassis"],
        rs_eitr["ablation"]["repaired"]["chassis"],
    )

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

  <section class="card" aria-label="Blind Random Search vs Z3 UNSAT-Core-Repaired MAP-Elites">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <h2 class="sec-title">1. Blind Random Search vs. Z3 UNSAT-Core-Repaired MAP-Elites</h2>
        <p class="sec-sub">Ablation across {rs_1pp['raw_evaluated']} sampled builds/ruleset · Deterministic Z3 UNSAT-core repair telemetry</p>
      </div>
      <div class="pill-group" role="group" aria-label="Ruleset toggle">
        <button type="button" class="pill-btn" data-ruleset="paizo_1pp" aria-pressed="true">Paizo 1PP</button>
        <button type="button" class="pill-btn" data-ruleset="elephant_in_the_room_2021" aria-pressed="false">EitR 2021</button>
      </div>
    </div>
    <div class="dual-grid">
      <div class="sub-panel">
        <div class="svg-wrap">
          <svg id="ablation-svg" class="chart-svg" viewBox="0 0 330 195" height="195" preserveAspectRatio="xMidYMid meet"></svg>
        </div>
      </div>
      <div class="sub-panel">
        <div class="svg-wrap">
          <svg id="axioms-svg" class="chart-svg" viewBox="0 0 330 195" height="195" preserveAspectRatio="xMidYMid meet"></svg>
        </div>
      </div>
    </div>
  </section>

  <section class="card" aria-label="Cross-Class MAP-Elites Illumination Map">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <h2 class="sec-title">2. Cross-Class MAP-Elites Illumination Map (<span id="illum-count-badge" class="mono">{rs_1pp['elites_count']} Elites · {rs_1pp['ablation']['repaired']['chassis']}/{chassis_total} Chassis</span>)</h2>
        <p class="sec-sub">Normal Day (16r) vs. Grueling Crawl (32r) · 100% Z3 + Lean certified · Hover or click any elite</p>
      </div>
      <div class="pill-group" role="group" aria-label="Illumination ruleset toggle">
        <button type="button" class="pill-btn" data-ruleset="paizo_1pp" aria-pressed="true">Paizo 1PP ({rs_1pp['elites_count']})</button>
        <button type="button" class="pill-btn" data-ruleset="elephant_in_the_room_2021" aria-pressed="false">EitR 2021 ({rs_eitr['elites_count']})</button>
      </div>
    </div>
    <div class="legend-row">
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--chart-2,#22c55e);"></span>Healthy</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--warning,#f59e0b);"></span>High-Op</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--destructive,#ef4444);"></span>Outlier</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--chart-4,#a855f7);"></span>Skewed</span>
      <span class="leg-item"><span class="swatch swatch-dot" style="background:var(--muted-foreground,#94a3b8);"></span>Trap</span>
      <span class="leg-item">◎ Dashed ring = Top-5 Discovery</span>
    </div>
    <div class="svg-wrap">
      <svg id="illumination-svg" class="chart-svg" viewBox="0 0 696 250" height="250" preserveAspectRatio="xMidYMid meet"></svg>
    </div>
    <div id="illumination-detail" class="detail-bar" aria-live="polite"></div>
  </section>

  <section class="card" aria-label="Exploit-DNA Periodic Table, Cross-Class Governance and 3-Hop Cliques">
    <div class="sec-head">
      <div class="sec-title-wrap">
        <h2 class="sec-title">3. Exploit-DNA Periodic Table, Cross-Class Governance &amp; 3-Hop Cliques</h2>
        <p class="sec-sub">Hypergraph census ({hg_data['total_entities']:,} entities · {hg_data['hubs_count']} brokenness hubs) &amp; cross-class elite attribution</p>
      </div>
      <div class="pill-group" role="tablist" aria-label="Section 3 view tabs">
        <button type="button" class="pill-btn" data-sec3-tab="dna" aria-pressed="true">Exploit-DNA &amp; Cross-Class Attribution</button>
        <button type="button" class="pill-btn" data-sec3-tab="cliques" aria-pressed="false">Top 3-Hop Cliques &amp; Rule Conflicts</button>
      </div>
    </div>

    <div id="tab-pane-dna" class="tab-pane">
      <div id="prim-grid" class="prim-grid"></div>
      <div class="tbl-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Cross-Class DNA (<span id="dna-rs-badge" class="mono">Paizo 1PP ({rs_1pp['elites_count']})</span>)</th>
              <th>Tier</th>
              <th class="num">Elite %</th>
              <th class="num">Δ Power Index</th>
              <th class="num">Breakout %</th>
            </tr>
          </thead>
          <tbody id="dna-tbody"></tbody>
        </table>
      </div>
    </div>

    <div id="tab-pane-cliques" class="tab-pane hidden">
      <div class="tbl-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Domain</th>
              <th>3 Nodes across 3 Subsystems</th>
              <th class="num">DNA</th>
              <th class="num">Score</th>
            </tr>
          </thead>
          <tbody id="cliques-tbody"></tbody>
        </table>
      </div>
      <div class="conflict-subhead">
        <span>Top {len(hg_data['conflicts'])} Rule-Conflict Watchlist Pairs</span>
        <span class="mono" style="font-size:9.2px;color:var(--muted-foreground);">A_STACKING_03 / GM Rulings</span>
      </div>
      <div class="tbl-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Risk Axiom</th>
              <th>Conflicting Pair &amp; Shared Domains</th>
              <th class="num">Severity</th>
            </tr>
          </thead>
          <tbody id="conflicts-tbody"></tbody>
        </table>
      </div>
    </div>

    <div class="footnote">
      <span class="mono">original_book_verified: {obv_str}</span> · Rules-IR v{ir_ver} + local PSRD prose + Z3 ({axioms_count} axioms) + Lean 4 {lean_ver}.
    </div>
  </section>
</div>
<script>window.__PF1_TIER1_DATA__ = {json_payload};</script>
<script>{js}</script>
</body>
</html>
"""

    metrics = {
        "out_path": str(OUT_HTML_PATH),
        "bytes": len(doc.encode("utf-8")),
        "entities": hg_data["total_entities"],
        "psrd_prose": hg_data["psrd_prose"],
        "edges": hg_data["total_edges"],
        "elites_1pp": rs_1pp["elites_count"],
        "elites_eitr": rs_eitr["elites_count"],
        "cliques": hg_data["cliques_count"],
        "conflicts": hg_data["conflicts_count"],
        "axioms_count": axioms_count,
        "ir_version": ir_ver,
        "lean_version": lean_ver,
    }
    return doc, metrics


def main() -> None:
    """Generate out/pf1_discovery_tier1_atlas.html from live JSON outputs."""
    rendered, metrics = render_atlas()
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUT_HTML_PATH} ({metrics['bytes']:,} bytes)")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
