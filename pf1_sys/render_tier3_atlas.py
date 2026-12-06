"""Render the Tier 3 Adventure-Path Campaign Priors & Shadow Magic HTML Atlas."""

from __future__ import annotations

import glob
import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

REPORT_PATH = ROOT / "out" / "pf1_tier3_campaign_priors_and_shadow_report.json"
PROOF_PATH = ROOT / "out" / "pf1_z3_lean_proof_report.json"
EIDOLON_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "eidolon_evolutions_dag.json"
RACIAL_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "alternate_racial_traits.json"
DRAWBACK_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "drawbacks_and_fcb.json"
Z3_PROVER_PATH = ROOT / "pf1_sys" / "z3_legality_prover.py"
FORMAL_DIR = ROOT / "formal"
OUT_HTML_PATH = ROOT / "out" / "pf1_tier3_campaign_atlas.html"

TRIGGER_COLS: List[Tuple[str, str]] = [
    ("evil_aligned", "Evil"),
    ("energy_drain_death", "Drain"),
    ("invisibility", "Invis"),
    ("grab_paralyze", "Grab"),
    ("incorporeal", "Incorp"),
    ("swarm", "Swarm"),
    ("sr", "SR"),
]

SPELL_COLS: List[Tuple[str, str]] = [
    ("Protection from Evil", "Prot. Evil"),
    ("Freedom of Movement", "Freedom"),
    ("See Invisibility", "See Invis"),
    ("Death Ward", "Death Ward"),
    ("Ghostbane Dirge", "Ghostbane"),
    ("Swarm AoE (Burning Hands/Fireball)", "Swarm AoE"),
]

AP_SHORT_LABELS: Dict[str, str] = {
    "bestiaries_1_6": "Bestiaries 1–6",
    "tyrants_grasp": "Tyrant's Grasp",
    "carrion_crown": "Carrion Crown",
    "mummys_mask": "Mummy's Mask",
    "hells_rebels": "Hell's Rebels",
    "hells_vengeance": "Hell's Veng.",
    "strange_aeons": "Strange Aeons",
    "skull_shackles": "Skull & Shack.",
    "giantslayer": "Giantslayer",
    "iron_gods": "Iron Gods",
    "reign_of_winter": "Reign of Winter",
    "kingmaker": "Kingmaker",
    "ironfang_invasion": "Ironfang Inv.",
}

SHADOW_TIERS: List[Tuple[str, str, str]] = [
    ("shadow_conjuration", "Shadow Conj. (20%)", "var(--chart-1)"),
    ("shadow_conjuration_solid", "+Solid Shadows (40%)", "var(--chart-2)"),
    ("greater_shadow_conjuration", "Greater SC (60%)", "var(--chart-3)"),
    ("shades", "Shades (80%)", "var(--chart-4)"),
]


def _load_json(path: Path) -> Dict[str, Any]:
    """Load and parse a UTF-8 JSON file from disk."""
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _count_lean_theorems_and_sorries() -> Tuple[int, int]:
    """Count Lean 4 theorem declarations and tactic sorry occurrences."""
    theorems = 0
    sorries = 0
    for lean_file in sorted(glob.glob(str(FORMAL_DIR / "**" / "*.lean"), recursive=True)):
        text = Path(lean_file).read_text(encoding="utf-8")
        theorems += len(re.findall(r"^\s*theorem\s+", text, re.MULTILINE))
        for line in text.splitlines():
            stripped = line.strip()
            if stripped == "sorry" or stripped.startswith("sorry ") or ":= sorry" in stripped:
                sorries += 1
    return theorems, sorries


def _count_z3_axioms() -> int:
    """Count registered Z3 axioms in pf1_sys/z3_legality_prover.py."""
    text = Z3_PROVER_PATH.read_text(encoding="utf-8")
    match = re.search(r"AXIOM_REGISTRY\s*:\s*Dict\[.*?\]\s*=\s*\{(.*?)\n\}", text, re.DOTALL)
    if not match:
        raise RuntimeError("Could not locate AXIOM_REGISTRY in z3_legality_prover.py")
    return len(re.findall(r'^\s+"(A_[A-Z0-9_]+)"\s*:', match.group(1), re.MULTILINE))


def _heat_style(val: float, base_val: float, col_max: float) -> str:
    """Return subtle theme-safe rgba background style for a trigger prevalence cell."""
    if val == 0.0:
        return "background: rgba(16, 185, 129, 0.14);"
    if col_max <= 0.0:
        return ""
    if val >= base_val:
        span = max(col_max - base_val, 1e-6)
        t = min(1.0, (val - base_val) / span)
        alpha = 0.09 + 0.25 * t
        return f"background: rgba(239, 68, 68, {alpha:.3f});"
    ratio = val / max(base_val, 1e-6)
    alpha = 0.04 + 0.08 * (1.0 - ratio)
    return f"background: rgba(59, 130, 246, {alpha:.3f});"


def _mode_chip(role: str, mode: str, flipped: bool) -> str:
    """Render a compact acquisition-mode pill for Wizard or Sorcerer."""
    label_map = {
        "wizard_prepared_slot": "Prp",
        "sorcerer_spell_known": "Knw",
        "scroll_carry": "Scr",
        "skip_negative_ev": "Skp",
    }
    cls_map = {
        "wizard_prepared_slot": "chip-prep",
        "sorcerer_spell_known": "chip-known",
        "scroll_carry": "chip-scroll",
        "skip_negative_ev": "chip-skip",
    }
    label = label_map.get(mode, mode)
    cls = cls_map.get(mode, "chip-scroll")
    flip_cls = " chip-flip" if flipped else ""
    return f'<span class="chip {cls}{flip_cls}">{role}:{html.escape(label)}</span>'


def _build_kpi_strip(
    report: Dict[str, Any],
    proof: Dict[str, Any],
    eidolon: Dict[str, Any],
    racial: Dict[str, Any],
    drawback: Dict[str, Any],
) -> str:
    """Build the 4-card top KPI summary strip from verified on-disk sources."""
    lean_theorems, sorry_count = _count_lean_theorems_and_sorries()
    z3_axioms = _count_z3_axioms()
    legal_pass = proof["legal_passed_z3_and_lean"]
    legal_tot = proof["legal_total"]
    trap_pass = proof["traps_caught_with_exact_axiom"]
    trap_tot = proof["traps_total"]

    base_n = report["baseline_bestiaries_1_6"]["statblock_count"]
    aps = report["adventure_paths"]
    ap_n = sum(ap["statblock_count"] for ap in aps.values())
    total_n = base_n + ap_n

    flips = report["campaign_acquisition_mode_flips"]
    total_flips = flips["total_flip_events"]
    wiz_flips = len(flips["wizard_vs_scroll_flips"])
    sor_flips = len(flips["sorcerer_vs_scroll_flips"])
    ev_cross = len(flips["positive_ev_sign_crossings"])

    eid_nodes = eidolon["summary"]["total_evolutions"]
    rac_total = racial["summary"]["total_racial_traits"]
    rac_alt = racial["summary"]["alternate_traits_with_replacements"]
    drw_total = drawback["summary"]["total_drawbacks"]
    fcb_total = drawback["summary"]["total_racial_fcb_options"]

    cards = [
        (
            "Formal Proofs",
            f"{lean_theorems} + {z3_axioms}",
            f"{lean_theorems} Lean 4 theorems ({sorry_count} sorryAx) · {z3_axioms} Z3 axioms ({legal_pass}/{legal_tot} legal, {trap_pass}/{trap_tot} traps)",
        ),
        (
            "Campaign Corpus",
            f"{total_n:,}",
            f"{base_n:,} Bestiaries 1–6 + {ap_n:,} across {len(aps)} Paizo APs",
        ),
        (
            "Acquisition Flips",
            f"{total_flips}",
            f"{wiz_flips} Wizard · {sor_flips} Sorcerer · {ev_cross} EV sign crossings",
        ),
        (
            "Tier 3 Catalogs",
            f"{eid_nodes} / {rac_total:,}",
            f"{eid_nodes} Eidolon DAG · {rac_total:,} racial ({rac_alt} alt) · {drw_total} drawbacks · {fcb_total} FCBs",
        ),
    ]
    items = []
    for title, value, detail in cards:
        items.append(
            '<div class="kpi-card">'
            f'<div class="kpi-label">{html.escape(title)}</div>'
            f'<div class="kpi-val">{html.escape(value)}</div>'
            f'<div class="kpi-sub">{html.escape(detail)}</div>'
            "</div>"
        )
    return '<div class="kpi-grid">' + "".join(items) + "</div>"


def _build_prevalence_section(report: Dict[str, Any]) -> str:
    """Build Section 1: Adventure Path trigger prevalence heatmap table."""
    base = report["baseline_bestiaries_1_6"]
    rows: List[Tuple[str, Dict[str, Any], bool]] = [("bestiaries_1_6", base, True)]
    for ap_key, ap_obj in report["adventure_paths"].items():
        rows.append((ap_key, ap_obj, False))

    col_max: Dict[str, float] = {}
    for trig_key, _ in TRIGGER_COLS:
        col_max[trig_key] = max(obj["trigger_prevalences"][trig_key] for _, obj, is_base in rows if not is_base)

    headers = (
        '<th class="col-ap">Campaign Corpus</th>'
        '<th class="num col-n">N</th>'
        '<th class="num col-will">Will</th>'
        + "".join(f'<th class="num col-trig">{html.escape(lbl)}</th>' for _, lbl in TRIGGER_COLS)
    )

    body_rows = []
    for key, obj, is_base in rows:
        name = AP_SHORT_LABELS.get(key, obj["name"])
        n_val = obj["statblock_count"]
        will_mean = obj["will_stats"]["mean"]
        cells = [
            f'<td class="lbl">{html.escape(name)}</td>',
            f'<td class="num">{n_val:,}</td>',
            f'<td class="num">+{will_mean:.1f}</td>',
        ]
        prev = obj["trigger_prevalences"]
        base_prev = base["trigger_prevalences"]
        for trig_key, _ in TRIGGER_COLS:
            val = prev[trig_key]
            style = "" if is_base else _heat_style(val, base_prev[trig_key], col_max[trig_key])
            is_peak = (not is_base) and (abs(val - col_max[trig_key]) < 1e-9)
            is_zero = (not is_base) and (val == 0.0)
            cls = "num heat"
            if is_peak:
                cls += " peak"
            elif is_zero:
                cls += " zero-cell"
            cells.append(f'<td class="{cls}" style="{style}">{val * 100:.1f}%</td>')
        row_cls = "base-row" if is_base else ""
        body_rows.append(f'<tr class="{row_cls}">{"".join(cells)}</tr>')

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">1. Adventure Path Trigger Prevalence Heatmap (12 Paizo APs vs. Bestiaries 1–6)</h2>'
        '<p class="card-sub">Empirical statblock share (%) · Peak cell per trigger outlined in red · 0.0% drop highlighted in green</p>'
        "</div>"
        '<div class="tbl-wrap">'
        '<table class="heat-tbl">'
        f"<thead><tr>{headers}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
        "</div>"
        "</div>"
    )


def _build_flips_section(report: Dict[str, Any]) -> str:
    """Build Section 2: Conditional spell optimal mode flips matrix across all APs."""
    base = report["baseline_bestiaries_1_6"]
    base_by_spell = {c["short_name"]: c for c in base["conditional_spells"]}

    flips = report["campaign_acquisition_mode_flips"]
    ev_cross_set = {(x["ap_key"], x["short_name"]) for x in flips["positive_ev_sign_crossings"]}
    overall_4_set = {(x["ap_key"], x["short_name"]) for x in flips["overall_4_mode_flips"]}

    rows: List[Tuple[str, Dict[str, Any], bool]] = [("bestiaries_1_6", base, True)]
    for ap_key, ap_obj in report["adventure_paths"].items():
        rows.append((ap_key, ap_obj, False))

    headers = '<th class="col-ap-sm">Campaign</th>' + "".join(
        f'<th class="col-spell">{html.escape(hdr)}</th>' for _, hdr in SPELL_COLS
    )

    body_rows = []
    for ap_key, obj, is_base in rows:
        by_spell = {c["short_name"]: c for c in obj["conditional_spells"]}
        cells = [f'<td class="lbl">{html.escape(AP_SHORT_LABELS.get(ap_key, obj["name"]))}</td>']
        for spell_key, _ in SPELL_COLS:
            cur = by_spell[spell_key]
            ref = base_by_spell[spell_key]
            wiz_mode = cur["class_optimal_modes"]["wizard"]
            sor_mode = cur["class_optimal_modes"]["sorcerer"]
            wiz_flip = (not is_base) and (wiz_mode != ref["class_optimal_modes"]["wizard"])
            sor_flip = (not is_base) and (sor_mode != ref["class_optimal_modes"]["sorcerer"])
            has_ev_cross = (not is_base) and ((ap_key, spell_key) in ev_cross_set)
            has_4m_flip = (not is_base) and ((ap_key, spell_key) in overall_4_set)

            badges = ""
            if has_4m_flip and has_ev_cross:
                badges = '<span class="ev-tag ev-4m" title="Overall 4-mode flip to Scroll and net EV sign crossing">4M±</span>'
            elif has_4m_flip:
                badges = '<span class="ev-tag ev-4m" title="Overall 4-mode flip to Scroll">4M</span>'
            elif has_ev_cross:
                badges = '<span class="ev-tag" title="Net EV sign crossing">±EV</span>'

            cell_cls = "spell-cell"
            if wiz_flip or sor_flip or has_4m_flip:
                cell_cls += " flipped-cell"
            chips = _mode_chip("W", wiz_mode, wiz_flip) + _mode_chip("S", sor_mode, sor_flip)
            cells.append(f'<td class="{cell_cls}"><div class="chip-row">{chips}{badges}</div></td>')
        row_cls = "base-row" if is_base else ""
        body_rows.append(f'<tr class="{row_cls}">{"".join(cells)}</tr>')

    legend = (
        '<div class="legend">'
        '<span class="leg-item"><span class="chip chip-prep">W:Prp</span>Prepared slot</span>'
        '<span class="leg-item"><span class="chip chip-known">S:Knw</span>Spell known</span>'
        '<span class="leg-item"><span class="chip chip-scroll">Scr</span>Carry scroll</span>'
        '<span class="leg-item"><span class="chip chip-skip">Skp</span>Negative EV</span>'
        '<span class="leg-item"><span class="chip chip-prep chip-flip">Box</span>Flips vs. Bestiary</span>'
        '<span class="leg-item"><span class="ev-tag">±EV</span>Sign crossing</span>'
        '<span class="leg-item"><span class="ev-tag ev-4m">4M</span>Arcanist→Scroll</span>'
        "</div>"
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">2. Conditional Spell Optimal Mode Flips Across Adventure Paths</h2>'
        '<p class="card-sub">Wizard (W) &amp; Sorcerer (S) optimal acquisition modes across 6 situational spells · Outlined chips flip vs. Bestiaries 1–6</p>'
        "</div>"
        f"{legend}"
        '<div class="tbl-wrap">'
        '<table class="flip-tbl">'
        f"<thead><tr>{headers}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
        "</div>"
        "</div>"
    )


def _build_shadow_section(report: Dict[str, Any]) -> str:
    """Build Section 3: Shadow Magic E[M] & break-even versatility SVG chart."""
    base = report["baseline_bestiaries_1_6"]
    aps = report["adventure_paths"]
    profiles: List[Tuple[str, str, Dict[str, Any]]] = [
        ("skull_shackles", "Skull & Shackles", aps["skull_shackles"]),
        ("carrion_crown", "Carrion Crown", aps["carrion_crown"]),
        ("bestiaries_1_6", "Bestiaries 1–6", base),
        ("strange_aeons", "Strange Aeons", aps["strange_aeons"]),
    ]

    tg = aps["tyrants_grasp"]
    tg_will = tg["will_stats"]["mean"]
    tg_sc = tg["shadow_magic_evaluation"]["shadow_specialist_focus2"]["shadow_conjuration"]

    svg_w = 676
    svg_h = 230
    plot_x0 = 154
    plot_x1 = 564
    plot_w = plot_x1 - plot_x0
    axis_y = 198

    svg_parts: List[str] = []
    for tick in (0.0, 0.25, 0.50, 0.75, 1.0):
        tx = plot_x0 + tick * plot_w
        svg_parts.append(
            f'<line x1="{tx:.1f}" y1="6" x2="{tx:.1f}" y2="{axis_y}" '
            'stroke="var(--border)" stroke-dasharray="2,3" stroke-width="1"/>'
        )
        svg_parts.append(
            f'<text x="{tx:.1f}" y="{axis_y + 14}" text-anchor="middle" font-size="10" '
            f'font-family="var(--font-mono)" fill="var(--muted-foreground)">{int(tick * 100)}%</text>'
        )

    svg_parts.append(
        f'<text x="{plot_x0 + plot_w / 2:.1f}" y="{axis_y + 27}" text-anchor="middle" '
        'font-size="10" fill="var(--muted-foreground)">'
        'Expected Reality Multiplier E[M] &amp; Break-Even Toolbox Versatility (×)</text>'
    )

    group_step = 47
    start_y = 8
    bar_h = 9.5
    bar_gap = 2.0

    for g_idx, (prof_key, prof_label, prof_obj) in enumerate(profiles):
        gy = start_y + g_idx * group_step
        will_mean = prof_obj["will_stats"]["mean"]
        shadow_eval = prof_obj["shadow_magic_evaluation"]["shadow_specialist_focus2"]

        svg_parts.append(
            f'<text x="{plot_x0 - 10}" y="{gy + 19:.1f}" text-anchor="end" '
            f'font-size="11" font-weight="600" fill="var(--foreground)">{html.escape(prof_label)}</text>'
        )
        will_note = f"Mean Will +{will_mean:.1f}"
        if prof_key == "skull_shackles":
            will_note += " (Low)"
        elif prof_key == "strange_aeons":
            will_note += " (Peak)"
        svg_parts.append(
            f'<text x="{plot_x0 - 10}" y="{gy + 32:.1f}" text-anchor="end" '
            f'font-size="9.5" font-family="var(--font-mono)" fill="var(--muted-foreground)">{html.escape(will_note)}</text>'
        )

        for b_idx, (tier_key, _, color_var) in enumerate(SHADOW_TIERS):
            by = gy + b_idx * (bar_h + bar_gap)
            metrics = shadow_eval[tier_key]
            em = metrics["mean_effective_reality_multiplier"]
            be = metrics["break_even_toolbox_versatility_factor"]
            bw = max(2.0, em * plot_w)

            svg_parts.append(
                f'<rect x="{plot_x0}" y="{by:.1f}" width="{plot_w}" height="{bar_h}" '
                'rx="2" fill="var(--muted)" opacity="0.28"/>'
            )
            svg_parts.append(
                f'<rect x="{plot_x0}" y="{by:.1f}" width="{bw:.1f}" height="{bar_h}" '
                f'rx="2" fill="{color_var}"/>'
            )
            lbl_x = plot_x0 + bw + 6
            svg_parts.append(
                f'<text x="{lbl_x:.1f}" y="{by + 8.0:.1f}" font-size="9.5" '
                f'font-family="var(--font-mono)" fill="var(--foreground)">'
                f'{em * 100:.1f}% ({be:.2f}×)</text>'
            )

    legend = (
        '<div class="legend">'
        + "".join(
            f'<span class="leg-item"><span class="sw" style="background:{c}"></span>{html.escape(lbl)}</span>'
            for _, lbl, c in SHADOW_TIERS
        )
        + "</div>"
    )

    footnote = (
        f'<p class="chart-note">Shadow specialist (stat +6, Spell Focus +2; DC = 18 + level). '
        f'Tyrant\'s Grasp (Mean Will +{tg_will:.1f}) mirrors Strange Aeons at '
        f'{tg_sc["mean_effective_reality_multiplier"] * 100:.1f}% E[M] '
        f'({tg_sc["break_even_toolbox_versatility_factor"]:.2f}× break-even vs. '
        f'{profiles[0][2]["shadow_magic_evaluation"]["shadow_specialist_focus2"]["shadow_conjuration"]["break_even_toolbox_versatility_factor"]:.2f}× '
        f'in Skull &amp; Shackles).</p>'
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">3. Shadow Magic Disbelief Reality Multiplier E[M] by Campaign Will-Save Profile</h2>'
        '<p class="card-sub">Expected multiplier E[M] and break-even toolbox versatility factor (1 / E[M]) across Will strata</p>'
        "</div>"
        f"{legend}"
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="{svg_h}" '
        'style="display:block;">'
        + "".join(svg_parts)
        + "</svg>"
        f"{footnote}"
        "</div>"
    )


def render_atlas() -> str:
    """Build and return the complete self-contained HTML string."""
    report = _load_json(REPORT_PATH)
    proof = _load_json(PROOF_PATH)
    eidolon = _load_json(EIDOLON_PATH)
    racial = _load_json(RACIAL_PATH)
    drawback = _load_json(DRAWBACK_PATH)

    kpi_html = _build_kpi_strip(report, proof, eidolon, racial, drawback)
    sec1_html = _build_prevalence_section(report)
    sec2_html = _build_flips_section(report)
    sec3_html = _build_shadow_section(report)

    css = """
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    color: var(--foreground);
    font-family: var(--font-sans);
    font-size: 12.5px;
    line-height: 1.35;
  }
  .stack {
    display: flex;
    flex-direction: column;
    gap: 12px;
    width: 100%;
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
    background: var(--card);
    color: var(--card-foreground);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 10px 12px;
    min-width: 0;
  }
  .kpi-label {
    font-size: 10.5px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted-foreground);
  }
  .kpi-val {
    font-size: 18px;
    font-weight: 700;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    margin: 2px 0 3px;
    color: var(--foreground);
  }
  .kpi-sub {
    font-size: 10px;
    line-height: 1.3;
    color: var(--muted-foreground);
  }
  .card {
    background: var(--card);
    color: var(--card-foreground);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 14px 16px;
  }
  .card-head {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin-bottom: 10px;
  }
  .card-title {
    font-size: 13.5px;
    font-weight: 600;
    margin: 0;
  }
  .card-sub {
    font-size: 11px;
    color: var(--muted-foreground);
    margin: 0;
  }
  .legend {
    display: flex;
    flex-wrap: wrap;
    gap: 5px 9px;
    align-items: center;
    font-size: 10px;
    color: var(--muted-foreground);
    margin-bottom: 8px;
  }
  .leg-item {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    white-space: nowrap;
  }
  .sw {
    width: 10px;
    height: 10px;
    border-radius: 2px;
    display: inline-block;
  }
  .tbl-wrap {
    width: 100%;
    overflow-x: auto;
  }
  table {
    width: 100%;
    border-collapse: collapse;
    table-layout: fixed;
    font-size: 11px;
    font-variant-numeric: tabular-nums;
  }
  th {
    text-align: left;
    font-weight: 600;
    color: var(--muted-foreground);
    border-bottom: 1px solid var(--border);
    padding: 4px 4px;
    white-space: nowrap;
  }
  th.num, td.num {
    text-align: right;
    font-family: var(--font-mono);
    white-space: nowrap;
  }
  td {
    border-bottom: 1px solid var(--border);
    padding: 4px 4px;
    vertical-align: middle;
  }
  tr:last-child td { border-bottom: none; }
  tr.base-row td {
    font-weight: 600;
    border-bottom: 2px solid var(--border);
    background: rgba(128, 128, 128, 0.08);
  }
  td.lbl {
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .col-ap { width: 118px; }
  .col-n { width: 42px; }
  .col-will { width: 44px; }
  .col-trig { width: 52px; }
  td.heat { border-radius: 2px; }
  td.peak {
    font-weight: 700;
    box-shadow: inset 0 0 0 1px rgba(239, 68, 68, 0.72);
  }
  td.zero-cell {
    font-weight: 600;
    color: var(--success);
  }
  .col-ap-sm { width: 96px; }
  .col-spell { width: 95px; }
  .flip-tbl th.col-spell {
    text-align: center;
    font-size: 10.5px;
  }
  .spell-cell {
    padding: 3px 2px;
    text-align: center;
  }
  .flipped-cell {
    background: rgba(245, 158, 11, 0.07);
  }
  .chip-row {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 2px;
    white-space: nowrap;
  }
  .chip {
    display: inline-block;
    font-family: var(--font-mono);
    font-size: 8.5px;
    line-height: 1.2;
    padding: 1px 2.5px;
    border-radius: 3px;
    border: 1px solid transparent;
    white-space: nowrap;
  }
  .chip-prep {
    background: rgba(59, 130, 246, 0.16);
    color: var(--info);
  }
  .chip-known {
    background: rgba(16, 185, 129, 0.18);
    color: var(--success);
  }
  .chip-scroll {
    background: rgba(128, 128, 128, 0.12);
    color: var(--muted-foreground);
  }
  .chip-skip {
    background: rgba(239, 68, 68, 0.16);
    color: var(--destructive);
  }
  .chip-flip {
    border-color: var(--warning);
    font-weight: 700;
  }
  .ev-tag {
    display: inline-block;
    font-family: var(--font-mono);
    font-size: 8.5px;
    line-height: 1.1;
    padding: 1px 2px;
    border-radius: 2px;
    background: rgba(245, 158, 11, 0.22);
    color: var(--warning);
    font-weight: 700;
  }
  .ev-tag.ev-4m {
    background: rgba(168, 85, 247, 0.22);
    color: var(--accent);
  }
  .chart-note {
    margin: 6px 0 0;
    font-size: 10.5px;
    color: var(--muted-foreground);
  }
"""

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8" />\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        f"<style>{css}</style>\n"
        "</head>\n"
        "<body>\n"
        '<div class="stack">\n'
        f"  {kpi_html}\n"
        f"  {sec1_html}\n"
        f"  {sec2_html}\n"
        f"  {sec3_html}\n"
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )


def main() -> None:
    """Generate out/pf1_tier3_campaign_atlas.html."""
    rendered = render_atlas()
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUT_HTML_PATH} ({len(rendered):,} bytes)")


if __name__ == "__main__":
    main()
