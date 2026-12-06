"""Render the Unified v8.0 Master PF1e HTML Atlas."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import html
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

SHAPLEY_PATH = ROOT / "out" / "pf1_tier4_spatial_shapley_report.json"
ALL23_AP_PATH = ROOT / "out" / "pf1_all23_ap_campaign_priors_report.json"
ARTEMIS_BESTIARY_PATH = ROOT / "out" / "pf1_artemis_3658_bestiary_priors.json"
ARTEMIS_ITEMS_PATH = ROOT / "out" / "pf1_artemis_delta_items_summary.json"
MANIFEST_PATH = ROOT / "dataset" / "pf1_ir_v1" / "manifest.json"
PROOF_PATH = ROOT / "out" / "pf1_z3_lean_proof_report.json"
OUT_HTML_PATH = ROOT / "out" / "pf1_v8_unified_atlas.html"


def _load_json(path: Path) -> Dict[str, Any]:
    """Load and parse a UTF-8 JSON file from disk."""
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _fmt_sci(val: float) -> str:
    """Format very small floating-point errors cleanly (e.g. 2.2e-16)."""
    if val == 0.0:
        return "0"
    return f"{val:.1e}".replace("e-0", "e-")


def _fmt_1dp(val: float) -> str:
    """Round half-up to 1 decimal place so exact .x5 values (e.g. 43.15 -> 43.2) stay consistent."""
    return str(Decimal(str(val)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _build_kpi_strip(
    manifest: Dict[str, Any],
    proof: Dict[str, Any],
    all23: Dict[str, Any],
    shapley: Dict[str, Any],
) -> str:
    """Build the 4-card top KPI strip strictly from on-disk JSON values."""
    fv = manifest["formal_verification"]
    counts = manifest["counts"]
    totals = all23["summary_totals"]

    spec = shapley["parties"]["tier4_specialist_4pc"]["overall"]
    mythic = shapley["parties"]["tier4_mythic_t3_4pc"]["overall"]
    spec_win_pct = spec["full_party_win_rate"] * 100.0
    mythic_win_pct = mythic["full_party_win_rate"] * 100.0
    lift_pp = mythic_win_pct - spec_win_pct
    tel_m = mythic["full_party_telemetry_totals"]

    cards = [
        (
            "Formal Core",
            f"{fv['lean4_theorems']} + {fv['z3_tracked_axioms']}",
            (
                f"{fv['lean4_theorems']} Lean 4 theorems ({fv['lean4_sorry_axioms']} sorryAx) · "
                f"{fv['z3_tracked_axioms']} Z3 axioms · {fv['z3_catalog_spells']:,} spells · "
                f"{proof['legal_passed_z3_and_lean']}/{proof['legal_total']} legal, "
                f"{proof['traps_caught_with_exact_axiom']}/{proof['traps_total']} traps"
            ),
        ),
        (
            "Rules-IR v3.0",
            f"{counts['total_active_ir_records']:,}",
            (
                f"active records · {counts['artemis_bestiary_creatures']:,} Artemis creatures · "
                f"{counts['artemis_delta_items']:,} delta items · {counts['artemis_delta_spells']:,} delta spells · "
                f"{counts['rejected_records']} rejected"
            ),
        ),
        (
            "Full AP Corpus",
            f"{totals['official_ap_folders_scanned']} + 1",
            (
                f"{totals['official_plus_emerald_spire_statblocks']:,} statblocks across all "
                f"{totals['official_ap_folders_scanned']} PF1e APs + Emerald Spire · "
                f"{totals['total_official_ap_flip_events']} official AP flips"
            ),
        ),
        (
            "Live Mythic Lift",
            f"+{lift_pp:.1f} pp",
            (
                f"{spec_win_pct:.1f}% → {mythic_win_pct:.1f}% win across "
                f"{shapley['total_coalition_fights_executed']:,} live spatial fights · "
                f"{tel_m['mythic_surges_converted']}/{tel_m['mythic_surges_used']} Surge conversions · "
                f"{_fmt_sci(shapley['max_efficiency_error'])} Shapley err"
            ),
        ),
    ]

    html_cards: List[str] = []
    for title, value, sub in cards:
        html_cards.append(
            '<div class="kpi-card">'
            f'<div class="kpi-label">{html.escape(title)}</div>'
            f'<div class="kpi-val">{html.escape(value)}</div>'
            f'<div class="kpi-sub">{html.escape(sub)}</div>'
            "</div>"
        )
    return '<div class="kpi-grid">' + "".join(html_cards) + "</div>"


def _win_pill(win_rate: float) -> str:
    """Format a stratum win-rate badge using semantic success/warning/destructive tones."""
    pct = win_rate * 100.0
    if pct >= 99.5:
        cls = "prob-full"
    elif pct > 0.5:
        cls = "prob-mid"
    else:
        cls = "prob-zero"
    return f'<span class="prob-pill {cls}">{pct:.1f}%</span>'


def _build_shapley_section(shapley: Dict[str, Any]) -> str:
    """Build Section 1: Stacked horizontal Shapley bars (height=175px) + 4-stratum win strip."""
    parties = shapley["parties"]
    party_specs: List[Tuple[str, str, List[Tuple[str, str, str]]]] = [
        (
            "core_baseline_4pc",
            "Core Baseline 4-PC",
            [
                ("Fighter_12", "Fighter", "var(--chart-1)"),
                ("Cleric_12", "Cleric", "var(--chart-4)"),
                ("Rogue_12", "Rogue", "var(--chart-3)"),
                ("Wizard_12", "Wizard", "var(--chart-2)"),
            ],
        ),
        (
            "tier4_specialist_4pc",
            "Tier 4 Specialist 4-PC",
            [
                ("Kineticist_12", "Kineticist", "var(--chart-1)"),
                ("ShadowWizard_12", "ShadowWiz", "var(--chart-2)"),
                ("Gunslinger_12", "Gunslinger", "var(--chart-3)"),
                ("Psychic_12", "Psychic", "var(--chart-4)"),
            ],
        ),
        (
            "tier4_mythic_t3_4pc",
            "Tier 4 Mythic T3 4-PC",
            [
                ("Kineticist_12", "Kineticist", "var(--chart-1)"),
                ("ShadowWizard_12", "ShadowWiz", "var(--chart-2)"),
                ("Gunslinger_12", "Gunslinger", "var(--chart-3)"),
                ("Psychic_12", "Psychic", "var(--chart-4)"),
            ],
        ),
    ]

    svg_w = 676
    svg_h = 175
    bar_x0 = 158
    bar_x1 = 668
    bar_total_w = bar_x1 - bar_x0
    row_ys = [10, 58, 106]
    bar_h = 36

    svg_parts: List[str] = []

    # Subtle vertical percentage grid lines behind bars
    axis_y = 150
    for pct_tick in (0, 25, 50, 75, 100):
        tx = bar_x0 + (pct_tick / 100.0) * bar_total_w
        dash = "" if pct_tick in (0, 100) else 'stroke-dasharray="2,3" '
        svg_parts.append(
            f'<line x1="{tx:.1f}" y1="6" x2="{tx:.1f}" y2="{axis_y}" '
            f'stroke="var(--border)" {dash}stroke-width="1" opacity="0.7"/>'
        )
        anchor = "start" if pct_tick == 0 else ("end" if pct_tick == 100 else "middle")
        svg_parts.append(
            f'<text x="{tx:.1f}" y="164" text-anchor="{anchor}" font-size="9" '
            f'font-family="var(--font-mono)" fill="var(--muted-foreground)">{pct_tick}%</text>'
        )
    svg_parts.append(
        f'<line x1="{bar_x0}" y1="{axis_y}" x2="{bar_x1}" y2="{axis_y}" stroke="var(--border)" stroke-width="1"/>'
    )

    for row_idx, (party_key, label, members) in enumerate(party_specs):
        p_data = parties[party_key]["overall"]
        y = row_ys[row_idx]
        v_val = p_data["full_party_v"]
        win_pct = p_data["full_party_win_rate"] * 100.0

        svg_parts.append(
            f'<text x="4" y="{y + 15}" font-size="11" font-weight="600" fill="var(--foreground)">'
            f"{html.escape(label)}</text>"
        )
        svg_parts.append(
            f'<text x="4" y="{y + 29}" font-size="9.5" font-family="var(--font-mono)" '
            f'fill="var(--muted-foreground)">v={v_val:.3f} · {win_pct:.1f}% win</text>'
        )

        # Clip container look with crisp segment borders
        cur_x = float(bar_x0)
        for idx, (slot_key, short_name, color_var) in enumerate(members):
            share_pct = p_data["shapley"][slot_key]["share_pct"]
            seg_w = (bar_x1 - cur_x) if idx == len(members) - 1 else (share_pct / 100.0) * bar_total_w
            rx_attr = ' rx="3"' if idx in (0, len(members) - 1) else ""
            svg_parts.append(
                f'<rect x="{cur_x:.2f}" y="{y}" width="{seg_w:.2f}" height="{bar_h}"{rx_attr} '
                f'fill="{color_var}" stroke="var(--card)" stroke-width="1.2"/>'
            )

            # High-contrast translucent dark pill behind segment label so any chart palette stays legible
            cx = cur_x + seg_w / 2.0
            pill_w = min(seg_w - 6.0, max(54.0, len(short_name) * 6.0 + 10.0))
            pill_h = 25.0
            pill_y = y + (bar_h - pill_h) / 2.0
            svg_parts.append(
                f'<rect x="{cx - pill_w / 2.0:.1f}" y="{pill_y:.1f}" width="{pill_w:.1f}" '
                f'height="{pill_h:.1f}" rx="3" fill="rgba(15, 23, 42, 0.68)"/>'
            )
            svg_parts.append(
                f'<text x="{cx:.1f}" y="{y + 15.5:.1f}" text-anchor="middle" font-size="9.5" '
                f'font-weight="600" fill="#f8fafc">{html.escape(short_name)}</text>'
            )
            svg_parts.append(
                f'<text x="{cx:.1f}" y="{y + 26.5:.1f}" text-anchor="middle" font-size="9" '
                f'font-family="var(--font-mono)" font-weight="700" fill="#e2e8f0">{share_pct:.1f}%</text>'
            )
            cur_x += seg_w

    legend = (
        '<div class="legend">'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-1)"></span>Primary Striker (Fighter / Kineticist)</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-2)"></span>Arcane / Shadow (Wizard / ShadowWiz)</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-3)"></span>Precision / Touch (Rogue / Gunslinger)</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-4)"></span>Support / Control (Cleric / Psychic)</span>'
        "</div>"
    )

    # Compact 4-stratum win matrix
    strata_labels = [
        ("high_ac_juggernaut", "High-AC Juggernaut"),
        ("high_sr_demon", "High-SR Demon"),
        ("fear_aura_undead", "Fear-Aura Undead"),
        ("high_will_archmage", "High-Will Archmage"),
    ]
    strata_cards: List[str] = []
    for st_key, st_title in strata_labels:
        core_w = parties["core_baseline_4pc"]["per_stratum"][st_key]["full_party_win_rate"]
        spec_w = parties["tier4_specialist_4pc"]["per_stratum"][st_key]["full_party_win_rate"]
        myth_w = parties["tier4_mythic_t3_4pc"]["per_stratum"][st_key]["full_party_win_rate"]
        strata_cards.append(
            '<div class="stratum-card">'
            f'<div class="stratum-title">{html.escape(st_title)}</div>'
            '<div class="stratum-rows">'
            f'<div class="st-row"><span>Core</span>{_win_pill(core_w)}</div>'
            f'<div class="st-row"><span>Spec</span>{_win_pill(spec_w)}</div>'
            f'<div class="st-row"><span>Mythic</span>{_win_pill(myth_w)}</div>'
            "</div>"
            "</div>"
        )

    spec_tel = parties["tier4_specialist_4pc"]["overall"]["full_party_telemetry_totals"]
    myth_tel = parties["tier4_mythic_t3_4pc"]["overall"]["full_party_telemetry_totals"]
    footnote = (
        '<p class="chart-note">'
        f"<strong>Specialist telemetry:</strong> {spec_tel['shadow_disbelief_rolls']} Shadow disbelief rolls "
        f"({spec_tel['shadow_disbelieved']} disbelieved), {spec_tel['psychic_emotion_blocks']} Psychic emotion blocks, "
        f"{spec_tel['kinetic_burn_taken']} Kinetic burn, {spec_tel['firearm_misfires']} misfires / "
        f"{spec_tel['firearm_explosions']} explosions. "
        f"<strong>Mythic T3 telemetry:</strong> {myth_tel['mythic_surges_used']} surges "
        f"({myth_tel['mythic_surges_converted']} converted), {myth_tel['amazing_initiative_uses']} Amazing Initiative uses, "
        f"{myth_tel['shadow_disbelief_rolls']} disbelief rolls ({myth_tel['shadow_disbelieved']} disbelieved), "
        f"{myth_tel['firearm_misfires']} misfires / {myth_tel['firearm_explosions']} explosion."
        "</p>"
    )

    core_v = parties["core_baseline_4pc"]["overall"]["full_party_v"]
    spec_v = parties["tier4_specialist_4pc"]["overall"]["full_party_v"]
    myth_v = parties["tier4_mythic_t3_4pc"]["overall"]["full_party_v"]

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">1. Live Tier 4 4-PC Spatial Party Shapley &amp; Boss-Stratum Win Rates</h2>'
        f'<p class="card-sub">{shapley["total_coalition_fights_executed"]:,} live {html.escape(shapley["simulator"])} fights · '
        f'Composite v(S): Core {core_v:.3f}, Specialist {spec_v:.3f}, Mythic T3 {myth_v:.3f} '
        f'(max Shapley err {_fmt_sci(shapley["max_efficiency_error"])})</p>'
        "</div>"
        f"{legend}"
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="{svg_h}" style="display:block;">'
        + "".join(svg_parts)
        + "</svg>"
        '<div class="strata-grid">'
        + "".join(strata_cards)
        + "</div>"
        f"{footnote}"
        "</div>"
    )


def _build_ap_spectrum_section(
    all23: Dict[str, Any],
    artemis_bestiary: Dict[str, Any],
) -> str:
    """Build Section 2: 10 contrasting PF1e APs + Artemis 3,658 & Bestiaries 1-6 comparison table."""
    ap_keys = [
        "wrath_righteous",
        "return_of_runelords",
        "tyrants_grasp",
        "strange_aeons",
        "giantslayer",
        "carrion_crown",
        "hells_rebels",
        "war_for_the_crown",
        "council_of_thieves",
        "skull_shackles",
    ]
    aps = all23["adventure_paths"]
    by_ap_flips = all23["campaign_acquisition_mode_flips"]["by_ap"]

    rows_html: List[str] = []
    for k in ap_keys:
        ap_data = aps[k]
        cds = ap_data["combat_defense_summary"]
        n_sb = ap_data["statblock_count"]
        cr_m = cds["cr_mean"]
        ac_m = cds["full_ac_mean"]
        tch_m = cds["touch_ac_mean"]
        gap_m = cds["ac_touch_gap_mean"]
        will_m = cds["will_mean"]
        sr_pct = cds["sr_prevalence"] * 100.0
        drain_pct = ap_data["trigger_prevalences"]["energy_drain_death"] * 100.0
        sc20 = ap_data["shadow_magic_evaluation"]["shadow_specialist_focus2"]["shadow_conjuration"][
            "mean_expected_value"
        ]
        flips = len(by_ap_flips.get(k, []))

        ac_str = f"{ac_m:.1f}/{tch_m:.1f}/+{gap_m:.1f}"
        sr_cls = ' class="num hi-warn"' if sr_pct >= 35.0 else ' class="num"'
        drain_cls = ' class="num hi-destr"' if drain_pct >= 23.0 else ' class="num"'
        sc_cls = ' class="num hi-good"' if sc20 >= 0.79 else (' class="num hi-destr"' if sc20 <= 0.60 else ' class="num"')
        flips_cls = ' class="num hi-val"' if flips >= 6 else ' class="num"'

        rows_html.append(
            "<tr>"
            f'<td class="lbl">{html.escape(ap_data["name"])}</td>'
            f'<td class="num">{n_sb:,}</td>'
            f'<td class="num">{cr_m:.2f}</td>'
            f'<td class="num">{ac_str}</td>'
            f'<td class="num">{will_m:.1f}</td>'
            f"<td{sr_cls}>{sr_pct:.1f}%</td>"
            f"<td{drain_cls}>{drain_pct:.1f}%</td>"
            f"<td{sc_cls}>{sc20:.3f}</td>"
            f"<td{flips_cls}>{flips}</td>"
            "</tr>"
        )

    # Artemis 3,658 Bestiary comparison row
    art_cross = all23["artemis_bestiary_crosscheck"]
    art_overall = artemis_bestiary["overall"]
    art_cr = art_cross["summary"]["cr_mean"]
    art_ac = art_overall["ac"]["mean"]
    art_tch = art_overall["ac_touch"]["mean"]
    art_gap = art_overall["ac_touch_gap"]["mean"]
    art_will = art_overall["will"]["mean"]
    art_sr = art_overall["sr_prevalence"] * 100.0
    art_drain = art_overall["trigger_prevalences"]["energy_drain_death"] * 100.0

    rows_html.append(
        '<tr class="ref-row">'
        '<td class="lbl">Artemis 3,658 Bestiary</td>'
        f'<td class="num">{art_overall["count"]:,}</td>'
        f'<td class="num">{art_cr:.2f}</td>'
        f'<td class="num">{art_ac:.1f}/{art_tch:.1f}/+{art_gap:.1f}</td>'
        f'<td class="num">{art_will:.1f}</td>'
        f'<td class="num">{art_sr:.1f}%</td>'
        f'<td class="num">{art_drain:.1f}%</td>'
        '<td class="num muted">—</td>'
        '<td class="num muted">—</td>'
        "</tr>"
    )

    # Bestiaries 1-6 (1,750) baseline row
    b16 = all23["baseline_bestiaries_1_6"]
    b16_cds = b16["combat_defense_summary"]
    b16_drain = b16["trigger_prevalences"]["energy_drain_death"] * 100.0
    b16_sc20 = b16["shadow_magic_evaluation"]["shadow_specialist_focus2"]["shadow_conjuration"][
        "mean_expected_value"
    ]
    rows_html.append(
        '<tr class="ref-row-plain">'
        '<td class="lbl">Bestiaries 1–6 (1,750)</td>'
        f'<td class="num">{b16["statblock_count"]:,}</td>'
        f'<td class="num">{b16_cds["cr_mean"]:.2f}</td>'
        f'<td class="num">{b16_cds["full_ac_mean"]:.1f}/{b16_cds["touch_ac_mean"]:.1f}/+{b16_cds["ac_touch_gap_mean"]:.1f}</td>'
        f'<td class="num">{b16_cds["will_mean"]:.1f}</td>'
        f'<td class="num">{b16_cds["sr_prevalence"] * 100.0:.1f}%</td>'
        f'<td class="num">{b16_drain:.1f}%</td>'
        f'<td class="num">{b16_sc20:.3f}</td>'
        '<td class="num muted">ref</td>'
        "</tr>"
    )

    totals = all23["summary_totals"]
    note = (
        '<p class="chart-note">'
        f"Full corpus spans {totals['official_ap_folders_scanned']} official APs ({totals['official_ap_total_statblocks']:,} statblocks, "
        f"{totals['total_official_ap_flip_events']} flips vs. Bestiaries 1–6) plus Emerald Spire ({totals['emerald_spire_statblocks']} statblocks, "
        f"{totals['emerald_spire_flip_events']} flips). SC 20% E[M] uses Shadow Specialist (+2 Focus, DC 22 Shadow Conjuration). "
        "Artemis 3,658 E[M] &amp; flips omitted (no shadow-magic sweep run on raw API dump)."
        "</p>"
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">2. All-22 Paizo Adventure Paths Extreme Spectrum &amp; Bestiary Comparison</h2>'
        '<p class="card-sub">10 most contrasting official PF1e APs vs. Artemis 3,658 &amp; Bestiaries 1–6 (unique printed statblocks)</p>'
        "</div>"
        '<div class="tbl-wrap">'
        '<table class="ap-tbl">'
        "<thead><tr>"
        '<th class="c-ap">Corpus</th>'
        '<th class="num c-n">n</th>'
        '<th class="num c-cr">CR</th>'
        '<th class="num c-ac">AC / Tch / Gap</th>'
        '<th class="num c-will">Will</th>'
        '<th class="num c-sr">SR %</th>'
        '<th class="num c-dr">Drain %</th>'
        '<th class="num c-sc">SC 20% E[M]</th>'
        '<th class="num c-fl">Flips</th>'
        "</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "</table>"
        "</div>"
        f"{note}"
        "</div>"
    )


def _build_artemis_cr_section(
    artemis_bestiary: Dict[str, Any],
    artemis_items: Dict[str, Any],
) -> str:
    """Build Section 3: Artemis 3,658 CR-band AC/Touch/Gap + SR % chart (height=195px)."""
    band_order = ["CR <1", "CR 1-4", "CR 5-8", "CR 9-12", "CR 13-16", "CR 17-20", "CR 21+"]
    bands = [artemis_bestiary["cr_bands"][k] for k in band_order]

    svg_w = 676
    svg_h = 195
    x0 = 46
    x1 = 622
    plot_w = x1 - x0
    group_w = plot_w / len(bands)

    y_top = 34
    y_axis = 140
    plot_h = y_axis - y_top
    max_ac = 48.0

    svg_parts: List[str] = []

    # Axis headers
    svg_parts.append(
        f'<text x="{x0 - 6}" y="{y_top - 16}" text-anchor="end" font-size="9" '
        'font-family="var(--font-mono)" fill="var(--muted-foreground)">AC</text>'
    )
    svg_parts.append(
        f'<text x="{x1 + 6}" y="{y_top - 16}" text-anchor="start" font-size="9" '
        'font-family="var(--font-mono)" fill="var(--info)">SR %</text>'
    )

    # Horizontal gridlines (left AC axis)
    for tick in (0, 12, 24, 36, 48):
        ty = y_axis - (tick / max_ac) * plot_h
        stroke_w = "1.2" if tick == 0 else "1"
        dash = "" if tick == 0 else 'stroke-dasharray="2,3" '
        svg_parts.append(
            f'<line x1="{x0}" y1="{ty:.1f}" x2="{x1}" y2="{ty:.1f}" '
            f'stroke="var(--border)" {dash}stroke-width="{stroke_w}"/>'
        )
        svg_parts.append(
            f'<text x="{x0 - 6}" y="{ty + 3.2:.1f}" text-anchor="end" font-size="9" '
            f'font-family="var(--font-mono)" fill="var(--muted-foreground)">{tick}</text>'
        )

    # Right SR % axis ticks (0%, 50%, 100%)
    for sr_tick in (0, 50, 100):
        sy = y_axis - (sr_tick / 100.0) * plot_h
        svg_parts.append(
            f'<text x="{x1 + 6}" y="{sy + 3.2:.1f}" text-anchor="start" font-size="9" '
            f'font-family="var(--font-mono)" fill="var(--info)">{sr_tick}%</text>'
        )

    bar_w = 21.0
    bar_gap = 5.0
    sr_points: List[Tuple[float, float, float]] = []
    label_parts: List[str] = []

    for idx, band in enumerate(bands):
        cx = x0 + (idx + 0.5) * group_w
        full_mean = band["ac"]["mean"]
        touch_mean = band["ac_touch"]["mean"]
        gap_mean = band["ac_touch_gap"]["mean"]
        sr_pct = band["sr_prevalence"] * 100.0
        n_count = band["count"]
        cr_label = band["cr_band"].replace("-", "–")

        full_h = max(2.0, (full_mean / max_ac) * plot_h)
        touch_h = max(2.0, (touch_mean / max_ac) * plot_h)
        full_y = y_axis - full_h
        touch_y = y_axis - touch_h

        x_full = cx - bar_w - bar_gap / 2.0
        x_touch = cx + bar_gap / 2.0
        cx_full = x_full + bar_w / 2.0
        cx_touch = x_touch + bar_w / 2.0

        svg_parts.append(
            f'<rect x="{x_full:.1f}" y="{full_y:.1f}" width="{bar_w:.1f}" height="{full_h:.1f}" '
            'rx="2" fill="var(--chart-1)"/>'
        )
        svg_parts.append(
            f'<rect x="{x_touch:.1f}" y="{touch_y:.1f}" width="{bar_w:.1f}" height="{touch_h:.1f}" '
            'rx="2" fill="var(--chart-2)"/>'
        )

        # Defer bar labels + gap badges until after the SR % polyline so text never gets obscured
        label_parts.append(
            f'<text x="{cx_full:.1f}" y="{full_y - 3.5:.1f}" text-anchor="middle" font-size="9" '
            'font-family="var(--font-mono)" font-weight="600" fill="var(--foreground)" '
            'paint-order="stroke" stroke="var(--card)" stroke-width="3" stroke-linejoin="round">'
            f"{_fmt_1dp(full_mean)}</text>"
        )
        label_parts.append(
            f'<text x="{cx_touch:.1f}" y="{touch_y - 3.5:.1f}" text-anchor="middle" font-size="9" '
            'font-family="var(--font-mono)" font-weight="600" fill="var(--muted-foreground)" '
            'paint-order="stroke" stroke="var(--card)" stroke-width="3" stroke-linejoin="round">'
            f"{_fmt_1dp(touch_mean)}</text>"
        )

        # +Gap badge above taller bar
        top_label_y = min(full_y, touch_y) - 14.0
        badge_w = 40.0
        badge_h = 13.0
        badge_y = max(3.0, top_label_y - badge_h)
        label_parts.append(
            f'<rect x="{cx - badge_w / 2.0:.1f}" y="{badge_y:.1f}" width="{badge_w:.1f}" height="{badge_h:.1f}" '
            'rx="3" fill="var(--warning-surface, rgba(245, 158, 11, 0.16))" '
            'stroke="var(--warning)" stroke-width="0.75" stroke-opacity="0.7"/>'
        )
        label_parts.append(
            f'<text x="{cx:.1f}" y="{badge_y + 9.6:.1f}" text-anchor="middle" font-size="8.5" '
            f'font-family="var(--font-mono)" font-weight="700" fill="var(--warning)">+{_fmt_1dp(gap_mean)}</text>'
        )

        sr_y = y_axis - (sr_pct / 100.0) * plot_h
        sr_points.append((cx, sr_y, sr_pct))

        # Bottom metric strip aligned under each CR band
        label_parts.append(
            f'<text x="{cx:.1f}" y="155" text-anchor="middle" font-size="10" '
            f'font-weight="600" fill="var(--foreground)">{html.escape(cr_label)}</text>'
        )
        sr_weight = "700" if idx == len(bands) - 1 else "500"
        label_parts.append(
            f'<text x="{cx:.1f}" y="173" text-anchor="middle" font-size="9.5" '
            f'font-family="var(--font-mono)" font-weight="{sr_weight}" fill="var(--info)">{sr_pct:.1f}%</text>'
        )
        label_parts.append(
            f'<text x="{cx:.1f}" y="188" text-anchor="middle" font-size="8.5" '
            f'font-family="var(--font-mono)" fill="var(--muted-foreground)">n={n_count}</text>'
        )

    # Overlay SR % polyline + clean circular markers (rendered below numeric text halos)
    pts_str = " ".join(f"{px:.1f},{py:.1f}" for px, py, _ in sr_points)
    svg_parts.append(
        f'<polyline fill="none" stroke="var(--card)" stroke-width="4" stroke-linejoin="round" points="{pts_str}"/>'
    )
    svg_parts.append(
        f'<polyline fill="none" stroke="var(--info)" stroke-width="2" stroke-linejoin="round" points="{pts_str}"/>'
    )
    for px, py, _ in sr_points:
        svg_parts.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.4" fill="var(--info)" stroke="var(--card)" stroke-width="1.3"/>'
        )
    svg_parts.extend(label_parts)

    # Left stubs + separator for bottom metric strip
    svg_parts.append(
        f'<line x1="6" y1="160" x2="{x1}" y2="160" stroke="var(--border)" stroke-width="0.75" opacity="0.65"/>'
    )
    for stub_y, stub_lbl, stub_color in (
        (173, "SR %", "var(--info)"),
        (188, "Sample", "var(--muted-foreground)"),
    ):
        svg_parts.append(
            f'<text x="{x0 - 6}" y="{stub_y}" text-anchor="end" font-size="9" '
            f'font-weight="600" fill="{stub_color}">{stub_lbl}</text>'
        )

    legend = (
        '<div class="legend">'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-1)"></span>Mean Full AC</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-2)"></span>Mean Touch AC</span>'
        '<span class="leg-item"><span class="gap-swatch">+Δ</span>Mean AC–Touch Gap</span>'
        '<span class="leg-item"><span class="line-swatch"></span>SR % (Right Axis)</span>'
        "</div>"
    )

    cats = artemis_items["breakdown_by_item_category"]
    item_counts = artemis_items["counts"]
    weapon_qual_total = cats["Melee Weapon Qualities"] + cats["Ranged Weapon Qualities"]
    cr21 = artemis_bestiary["cr_bands"]["CR 21+"]
    footnote = (
        '<p class="chart-note">'
        f"<strong>CR 21+ peak (n={cr21['count']}):</strong> {_fmt_1dp(cr21['ac']['mean'])} Full AC vs. {_fmt_1dp(cr21['ac_touch']['mean'])} Touch AC "
        f"(+{_fmt_1dp(cr21['ac_touch_gap']['mean'])} gap), {cr21['sr_prevalence'] * 100.0:.1f}% SR, {_fmt_1dp(cr21['will']['mean'])} Will. "
        f"<strong>Artemis item delta:</strong> {item_counts['total_delta_items_exported']:,} newly captured items "
        f"({cats['Wondrous Items']:,} Wondrous, {cats['Rods']:,} Metamagic Rods, {cats['Ioun Stones']:,} Ioun Stones, "
        f"{weapon_qual_total:,} Weapon Qualities [{cats['Melee Weapon Qualities']} Melee + {cats['Ranged Weapon Qualities']} Ranged])."
        "</p>"
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">3. Artemis 3,658 Bestiary CR-Band Defense Scaling (CR &lt;1 to CR 21+)</h2>'
        f'<p class="card-sub">Full AC climbs from {_fmt_1dp(bands[0]["ac"]["mean"])} to {_fmt_1dp(cr21["ac"]["mean"])} and SR hits '
        f'{cr21["sr_prevalence"] * 100.0:.1f}% at CR 21+ (n={cr21["count"]})</p>'
        "</div>"
        f"{legend}"
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="{svg_h}" style="display:block;">'
        + "".join(svg_parts)
        + "</svg>"
        f"{footnote}"
        "</div>"
    )


def render_atlas() -> str:
    """Build and return the complete self-contained Unified v8.0 HTML atlas."""
    shapley = _load_json(SHAPLEY_PATH)
    all23 = _load_json(ALL23_AP_PATH)
    artemis_bestiary = _load_json(ARTEMIS_BESTIARY_PATH)
    artemis_items = _load_json(ARTEMIS_ITEMS_PATH)
    manifest = _load_json(MANIFEST_PATH)
    proof = _load_json(PROOF_PATH)

    kpi_html = _build_kpi_strip(manifest, proof, all23, shapley)
    sec1_html = _build_shapley_section(shapley)
    sec2_html = _build_ap_spectrum_section(all23, artemis_bestiary)
    sec3_html = _build_artemis_cr_section(artemis_bestiary, artemis_items)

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
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: var(--muted-foreground);
  }
  .kpi-val {
    font-size: 17px;
    font-weight: 700;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    margin: 2px 0 3px;
    color: var(--foreground);
    white-space: nowrap;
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
    min-width: 0;
  }
  .card-head {
    display: flex;
    flex-direction: column;
    gap: 2px;
    margin-bottom: 8px;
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
    gap: 5px 10px;
    align-items: center;
    font-size: 10px;
    color: var(--muted-foreground);
    margin-bottom: 6px;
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
  .line-swatch {
    width: 14px;
    height: 2.5px;
    border-radius: 2px;
    background: var(--info);
    display: inline-block;
  }
  .gap-swatch {
    display: inline-block;
    font-family: var(--font-mono);
    font-size: 8.5px;
    font-weight: 700;
    line-height: 1.1;
    padding: 1px 3px;
    border-radius: 3px;
    color: var(--warning);
    background: var(--warning-surface, rgba(245, 158, 11, 0.16));
    border: 1px solid var(--warning);
  }
  .strata-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px solid var(--border);
  }
  @media (max-width: 560px) {
    .strata-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .stratum-card {
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: calc(var(--radius) - 2px);
    padding: 7px 9px;
    min-width: 0;
  }
  .stratum-title {
    font-size: 10.5px;
    font-weight: 600;
    color: var(--foreground);
    margin-bottom: 5px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .stratum-rows {
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .st-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 10px;
    color: var(--muted-foreground);
  }
  .prob-pill {
    display: inline-block;
    font-family: var(--font-mono);
    font-size: 9.5px;
    font-weight: 600;
    padding: 1px 5px;
    border-radius: 3px;
    min-width: 44px;
    text-align: center;
  }
  .prob-full {
    background: rgba(16, 185, 129, 0.16);
    color: var(--success);
  }
  .prob-mid {
    background: rgba(245, 158, 11, 0.16);
    color: var(--warning);
  }
  .prob-zero {
    background: rgba(239, 68, 68, 0.16);
    color: var(--destructive);
  }
  .tbl-wrap {
    width: 100%;
    overflow-x: auto;
  }
  table.ap-tbl {
    width: 100%;
    min-width: 620px;
    border-collapse: collapse;
    table-layout: fixed;
    font-size: 10.5px;
    font-variant-numeric: tabular-nums;
  }
  table.ap-tbl th {
    text-align: left;
    font-weight: 600;
    font-size: 10px;
    color: var(--muted-foreground);
    border-bottom: 1px solid var(--border);
    padding: 4px 3px;
    white-space: nowrap;
  }
  table.ap-tbl th.num, table.ap-tbl td.num {
    text-align: right;
    font-family: var(--font-mono);
    white-space: nowrap;
  }
  table.ap-tbl td {
    border-bottom: 1px solid var(--border);
    padding: 4.5px 3px;
    vertical-align: middle;
  }
  table.ap-tbl tr:last-child td { border-bottom: none; }
  table.ap-tbl td.lbl {
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  table.ap-tbl tr.ref-row td {
    border-top: 1.5px solid var(--border);
    background: var(--secondary);
    font-weight: 600;
  }
  table.ap-tbl tr.ref-row-plain td {
    background: var(--secondary);
    font-weight: 500;
  }
  .c-ap { width: 24%; }
  .c-n { width: 6.5%; }
  .c-cr { width: 7.5%; }
  .c-ac { width: 17.5%; }
  .c-will { width: 7%; }
  .c-sr { width: 8.5%; }
  .c-dr { width: 9%; }
  .c-sc { width: 12%; }
  .c-fl { width: 8%; }
  .hi-val { font-weight: 700; color: var(--primary); }
  .hi-warn { font-weight: 700; color: var(--warning); }
  .hi-destr { font-weight: 700; color: var(--destructive); }
  .hi-good { font-weight: 700; color: var(--success); }
  .muted { color: var(--muted-foreground); }
  .chart-note {
    margin: 7px 0 0;
    font-size: 10.5px;
    line-height: 1.35;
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
    """Generate out/pf1_v8_unified_atlas.html."""
    rendered = render_atlas()
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUT_HTML_PATH} ({len(rendered):,} bytes)")


if __name__ == "__main__":
    main()
