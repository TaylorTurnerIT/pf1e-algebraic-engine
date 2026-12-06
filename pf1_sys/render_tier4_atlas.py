"""Render the Tier 4 Mechanics & Artemis Tabletop Coverage Diff HTML Atlas."""

from __future__ import annotations

import glob
import html
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

TIER4_REPORT_PATH = ROOT / "out" / "pf1_tier4_mechanics_report.json"
ARTEMIS_DIFF_PATH = ROOT / "out" / "pf1_artemis_vs_foundry_coverage_diff.json"
PROOF_PATH = ROOT / "out" / "pf1_z3_lean_proof_report.json"
MYTHIC_CATALOG_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "mythic_adventures_catalog.json"
OCCULT_CATALOG_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "occult_and_kineticist_catalog.json"
FIREARMS_CATALOG_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "class_pools_and_firearms_catalog.json"
Z3_PROVER_PATH = ROOT / "pf1_sys" / "z3_legality_prover.py"
FORMAL_DIR = ROOT / "formal"
OUT_HTML_PATH = ROOT / "out" / "pf1_tier4_and_artemis_atlas.html"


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


def _build_kpi_strip(
    tier4: Dict[str, Any],
    artemis: Dict[str, Any],
    proof: Dict[str, Any],
    mythic: Dict[str, Any],
    occult: Dict[str, Any],
    firearms: Dict[str, Any],
) -> str:
    """Build the 4-card top KPI summary strip from verified on-disk sources."""
    lean_theorems, sorry_count = _count_lean_theorems_and_sorries()
    z3_axioms = _count_z3_axioms()
    legal_pass = proof["legal_passed_z3_and_lean"]
    legal_tot = proof["legal_total"]
    trap_pass = proof["traps_caught_with_exact_axiom"]
    trap_tot = proof["traps_total"]

    cr17_band = tier4["bestiary_empirical_ac_gap"]["cr_bands"][-1]
    cr17_gap = cr17_band["ac_touch_gap"]["mean"]
    cr17_sr = cr17_band["sr_prevalence"] * 100.0
    cr17_pistol_lift = tier4["firearms_and_resource_pools_benchmark"]["cr_band_firearm_performance"][-1][
        "full_attack_routine"
    ]["early_20ft_routine_lift_ratio"]

    sp_only = artemis["spells_coverage"]["vs_spells_catalog_jsonl"]["only_in_artemis_count"]
    be_only = artemis["bestiary_coverage"]["vs_sbl_all_48_packs"]["only_in_artemis_count"]
    it_only = artemis["items_coverage"]["vs_combined_local"]["only_in_artemis_count"]

    m_sum = mythic["summary"]
    o_sum = occult["summary"]
    f_sum = firearms["summary"]

    cards = [
        (
            "Formal Proofs",
            f"{lean_theorems} + {z3_axioms}",
            f"{lean_theorems} Lean 4 theorems ({sorry_count} sorryAx) · {z3_axioms} Z3 axioms ({legal_pass}/{legal_tot} legal, {trap_pass}/{trap_tot} traps)",
        ),
        (
            "Bestiary Touch Gap",
            f"+{cr17_gap:.2f} AC",
            f"CR 17+ Full vs Touch AC · {cr17_pistol_lift:.2f}× Pistol DPR lift · {cr17_sr:.1f}% SR",
        ),
        (
            "Artemis API Delta",
            f"+{sp_only} / +{be_only:,}",
            f"+{sp_only} spells vs catalog · +{be_only:,} vs 48 SBL · +{it_only:,} items vs combined",
        ),
        (
            "Tier 4 Catalogs",
            f"{m_sum['total_mythic_paths']} / {o_sum['total_occult_classes']} / {f_sum['total_firearms']}",
            f"{m_sum['total_mythic_paths']} Mythic paths ({m_sum['total_mythic_feats']} feats, {m_sum['total_mythic_spell_entries']} spells) · {o_sum['total_occult_classes']} Occult classes ({o_sum['total_occult_rituals']} rituals) · {f_sum['total_firearms']} firearms",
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


def _build_bestiary_ac_section(tier4: Dict[str, Any]) -> str:
    """Build Section 1: Empirical Bestiaries 1-6 Full vs Touch AC Gap, SR %, and Pistol DPR Lift SVG."""
    ac_gap = tier4["bestiary_empirical_ac_gap"]
    bands = ac_gap["cr_bands"]
    firearm_by_band = {
        row["cr_band"]: row["full_attack_routine"]["early_20ft_routine_lift_ratio"]
        for row in tier4["firearms_and_resource_pools_benchmark"]["cr_band_firearm_performance"]
    }

    svg_w = 676
    svg_h = 235
    x0 = 48
    x1 = 668
    plot_w = x1 - x0
    group_w = plot_w / len(bands)

    y_top = 34
    y_axis = 160
    plot_h = y_axis - y_top
    max_ac = 44.0

    svg_parts: List[str] = []

    svg_parts.append(
        f'<text x="{x0 - 8}" y="{y_top - 10}" text-anchor="end" font-size="9.5" '
        'font-family="var(--font-mono)" fill="var(--muted-foreground)">AC</text>'
    )

    for tick in (0, 10, 20, 30, 40):
        ty = y_axis - (tick / max_ac) * plot_h
        stroke_w = "1.2" if tick == 0 else "1"
        dash = "" if tick == 0 else 'stroke-dasharray="2,3" '
        svg_parts.append(
            f'<line x1="{x0}" y1="{ty:.1f}" x2="{x1}" y2="{ty:.1f}" '
            f'stroke="var(--border)" {dash}stroke-width="{stroke_w}"/>'
        )
        svg_parts.append(
            f'<text x="{x0 - 8}" y="{ty + 3.5:.1f}" text-anchor="end" font-size="9.5" '
            f'font-family="var(--font-mono)" fill="var(--muted-foreground)">{tick}</text>'
        )

    bar_w = 22.0
    bar_gap = 6.0

    for idx, band in enumerate(bands):
        cx = x0 + (idx + 0.5) * group_w
        full_mean = band["full_ac"]["mean"]
        touch_mean = band["touch_ac"]["mean"]
        gap_mean = band["ac_touch_gap"]["mean"]
        sr_pct = band["sr_prevalence"] * 100.0
        n_count = band["statblock_count"]
        cr_label = band["cr_band"].replace("-", "–")
        pistol_lift = firearm_by_band.get(band["cr_band"])
        pistol_txt = f"{pistol_lift:.2f}×" if pistol_lift is not None else "—"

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

        svg_parts.append(
            f'<text x="{cx_full:.1f}" y="{full_y - 4:.1f}" text-anchor="middle" font-size="9.5" '
            f'font-family="var(--font-mono)" font-weight="600" fill="var(--foreground)">{full_mean:.1f}</text>'
        )
        svg_parts.append(
            f'<text x="{cx_touch:.1f}" y="{touch_y - 4:.1f}" text-anchor="middle" font-size="9.5" '
            f'font-family="var(--font-mono)" font-weight="600" fill="var(--muted-foreground)">{touch_mean:.1f}</text>'
        )

        # Explicit +gap badge positioned cleanly above the taller bar
        top_label_y = min(full_y, touch_y) - 16.0
        badge_w = 44.0
        badge_h = 14.0
        badge_y = max(4.0, top_label_y - badge_h)
        svg_parts.append(
            f'<rect x="{cx - badge_w / 2.0:.1f}" y="{badge_y:.1f}" width="{badge_w:.1f}" height="{badge_h:.1f}" '
            'rx="3" fill="var(--warning-surface, rgba(245, 158, 11, 0.16))" '
            'stroke="var(--warning)" stroke-width="0.75" stroke-opacity="0.65"/>'
        )
        svg_parts.append(
            f'<text x="{cx:.1f}" y="{badge_y + 10.3:.1f}" text-anchor="middle" font-size="9" '
            f'font-family="var(--font-mono)" font-weight="700" fill="var(--warning)">+{gap_mean:.2f}</text>'
        )

        # Bottom metric strip aligned beneath each CR band
        svg_parts.append(
            f'<text x="{cx:.1f}" y="175" text-anchor="middle" font-size="10.5" '
            f'font-weight="600" fill="var(--foreground)">{html.escape(cr_label)}</text>'
        )
        svg_parts.append(
            f'<text x="{cx:.1f}" y="191" text-anchor="middle" font-size="9.5" '
            f'font-family="var(--font-mono)" fill="var(--info)">{sr_pct:.1f}%</text>'
        )
        svg_parts.append(
            f'<text x="{cx:.1f}" y="206" text-anchor="middle" font-size="9.5" '
            f'font-family="var(--font-mono)" font-weight="600" fill="var(--success)">{html.escape(pistol_txt)}</text>'
        )
        svg_parts.append(
            f'<text x="{cx:.1f}" y="221" text-anchor="middle" font-size="8.5" '
            f'font-family="var(--font-mono)" fill="var(--muted-foreground)">n={n_count}</text>'
        )

    # Row stubs on the left for the bottom metric strip
    for stub_y, stub_lbl, stub_color in (
        (191, "SR %", "var(--info)"),
        (206, "Pistol", "var(--success)"),
        (221, "Sample", "var(--muted-foreground)"),
    ):
        svg_parts.append(
            f'<text x="{x0 - 6}" y="{stub_y}" text-anchor="end" font-size="9" '
            f'font-weight="600" fill="{stub_color}">{stub_lbl}</text>'
        )

    # Subtle separator line between CR labels and metric strip
    svg_parts.append(
        f'<line x1="6" y1="180" x2="{x1}" y2="180" stroke="var(--border)" stroke-width="0.75" opacity="0.6"/>'
    )

    legend = (
        '<div class="legend">'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-1)"></span>Mean Full AC</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--chart-2)"></span>Mean Touch AC</span>'
        '<span class="leg-item"><span class="gap-swatch">+Δ</span>Mean AC–Touch Gap</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--info)"></span>SR %</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--success)"></span>Early Pistol 20ft Full-Attack DPR Lift</span>'
        "</div>"
    )

    min_touch = min(b["touch_ac"]["mean"] for b in bands)
    max_touch = max(b["touch_ac"]["mean"] for b in bands)
    max_full = max(b["full_ac"]["mean"] for b in bands)
    lifts = [v for v in firearm_by_band.values() if v is not None]
    min_lift, max_lift = min(lifts), max(lifts)

    footnote = (
        f'<p class="chart-note">Empirical corpus: {ac_gap["total_parsed"]:,} Bestiaries 1–6 statblocks '
        f'(overall mean Full AC {ac_gap["overall_mean_full_ac"]:.2f} vs. Touch AC {ac_gap["overall_mean_touch_ac"]:.2f}, '
        f'gap +{ac_gap["overall_mean_ac_touch_gap"]:.2f}, SR {ac_gap["overall_sr_prevalence"] * 100:.1f}%). '
        f'CR &lt;1 Pistol routine N/A (single-shot hit lift +{bands[0]["empirical_touch_advantage"]["firearm_hit_prob_lift_pp"]:.1f} pp).</p>'
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">1. Bestiaries 1–6 Full AC vs. Touch AC Gap, SR %, &amp; Early Pistol DPR Lift by CR Band</h2>'
        f'<p class="card-sub">Touch AC stays flat ({min_touch:.1f}–{max_touch:.1f}) while Full AC scales to {max_full:.1f}, driving {min_lift:.2f}×–{max_lift:.2f}× Early Pistol full-attack DPR lift</p>'
        "</div>"
        f"{legend}"
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="{svg_h}" style="display:block;">'
        + "".join(svg_parts)
        + "</svg>"
        f"{footnote}"
        "</div>"
    )


def _prob_badge(prob: float, blocked_reason: str | None) -> str:
    """Format a casting success probability pill with semantic color styling."""
    pct_str = f"{prob * 100:.0f}%"
    if blocked_reason is not None or prob == 0.0:
        cls = "prob-zero"
    elif prob < 1.0:
        cls = "prob-mid"
    else:
        cls = "prob-full"
    return f'<span class="prob-pill {cls}">{pct_str}</span>'


def _build_section_two(tier4: Dict[str, Any]) -> str:
    """Build Section 2: 2-column grid with Kineticist burn tradeoff & Psychic vs Arcane reliability."""
    kin_levels = tier4["kineticist_burn_and_blast_benchmark"]["level_comparisons"]
    kin_rows = []
    burn_pts: List[str] = []
    base_hps: List[str] = []
    l20_energy_ov = None
    l20_phys_ov = None
    cr17_sr = tier4["bestiary_empirical_ac_gap"]["cr_bands"][-1]["sr_prevalence"] * 100.0

    for lc in kin_levels:
        by_cfg = {m["config"]: m for m in lc["blast_matrix"]}
        m0 = by_cfg["simple_physical_0burn"]
        mov = by_cfg["simple_physical_overflow"]
        mcomp = by_cfg["composite_physical_move_gp"]

        burn_pts.append(str(mcomp["total_burn_after"]))
        hp_val = m0["remaining_effective_hp"]
        base_hps.append(f"{hp_val:g}")

        if lc["level"] == 20:
            l20_energy_ov = by_cfg["simple_energy_overflow"]["expected_dpr"]
            l20_phys_ov = mov["expected_dpr"]

        cr_short = lc["cr_band"].replace("CR ", "").replace("-", "–")
        kin_rows.append(
            "<tr>"
            f'<td class="lbl">L{lc["level"]} <span class="cr-tag">{html.escape(cr_short)}</span></td>'
            f'<td class="num">{m0["expected_dpr"]:.1f}</td>'
            f'<td class="num">{mov["expected_dpr"]:.1f}</td>'
            f'<td class="num hi-val">{mcomp["expected_dpr"]:.1f}</td>'
            f'<td class="num hp-cell">{mcomp["remaining_effective_hp"]:.1f} <span class="nl-tag">(-{mcomp["unhealable_nonlethal_damage"]})</span></td>'
            "</tr>"
        )

    kin_card = (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">2a. Kineticist Burn Tradeoff (L5–L20)</h2>'
        '<p class="card-sub">Expected physical DPR vs. effective HP after unhealable burn NL</p>'
        "</div>"
        '<div class="tbl-wrap">'
        '<table class="kin-tbl">'
        "<thead><tr>"
        '<th class="k-lvl">Lvl</th>'
        '<th class="num k-dpr">0-Burn</th>'
        '<th class="num k-dpr">Ovrflw</th>'
        '<th class="num k-dpr">Comp+Mv</th>'
        '<th class="num k-hp">Eff HP (Burn NL)</th>'
        "</tr></thead>"
        f"<tbody>{''.join(kin_rows)}</tbody>"
        "</table>"
        "</div>"
        f'<p class="chart-note">Comp+Mv burn totals {"/".join(burn_pts)} pts vs. 0-Burn HP {"/".join(base_hps)}. At L20, {cr17_sr:.1f}% SR cuts Energy Overflow DPR to {l20_energy_ov:.1f} vs. {l20_phys_ov:.1f} Phys.</p>'
        "</div>"
    )

    psy_ref = tier4["psychic_vs_arcane_reliability_matrix"]["reference_l7_sl3"]
    psy_rows = []
    short_states = {
        "Normal": "Normal",
        "Cast Defensively": "Cast Def.",
        "Grappled": "Grappled",
        "Silenced": "Silenced",
        "Shaken": "Shaken",
        "Heavy Armor (35% ASF)": "35% ASF",
    }
    for row in psy_ref["matrix"]:
        st_lbl = short_states.get(row["state"], row["state"])
        arc = row["arcane"]
        unc = row["psychic_uncentered"]
        cen = row["psychic_centered"]
        psy_rows.append(
            "<tr>"
            f'<td class="lbl">{html.escape(st_lbl)}</td>'
            f'<td class="num">{_prob_badge(arc["success_prob"], arc["blocked_reason"])}</td>'
            f'<td class="num">{_prob_badge(unc["success_prob"], unc["blocked_reason"])}</td>'
            f'<td class="num">{_prob_badge(cen["success_prob"], cen["blocked_reason"])}</td>'
            "</tr>"
        )

    psy_card = (
        '<div class="card">'
        '<div class="card-head">'
        f'<h2 class="card-title">2b. Psychic vs. Arcane Reliability (L{psy_ref["caster_level"]}, SL{psy_ref["spell_level"]})</h2>'
        '<p class="card-sub">Success % across defensive, silenced, emotion &amp; ASF conditions</p>'
        "</div>"
        '<div class="tbl-wrap">'
        '<table class="psy-tbl">'
        "<thead><tr>"
        '<th class="p-cond">Condition</th>'
        '<th class="num p-col">Arcane</th>'
        '<th class="num p-col">Psy Unc.</th>'
        '<th class="num p-col">Psy Cen.</th>'
        "</tr></thead>"
        f"<tbody>{''.join(psy_rows)}</tbody>"
        "</table>"
        "</div>"
        '<p class="chart-note">Silenced blocks Arcane (verbal); Shaken blocks Psychic (emotion); Uncentered adds +10 DC; Centered spends move action.</p>'
        "</div>"
    )

    return '<div class="two-col">' + kin_card + psy_card + "</div>"


def _fmt_sources(sources: List[List[Any]], limit: int = 3) -> str:
    """Format top source/type gap counts into a concise comma-separated phrase."""
    parts = [f"{name} ({cnt})" for name, cnt in sources[:limit]]
    return ", ".join(parts)


def _build_artemis_section(artemis: Dict[str, Any], tier4: Dict[str, Any]) -> str:
    """Build Section 3: Artemis Tabletop API vs Local Foundry / PSRD / SBL Coverage Diff Table."""
    sp = artemis["spells_coverage"]
    be = artemis["bestiary_coverage"]
    it = artemis["items_coverage"]

    sp_cat = sp["vs_spells_catalog_jsonl"]
    sp_core = sp["vs_pf1_core_packs_spells"]
    be_b16 = be["vs_sbl_bestiaries_1_6"]
    be_all = be["vs_sbl_all_48_packs"]
    it_ir = it["vs_ir_items"]
    it_comb = it["vs_combined_local"]

    top_cats = ", ".join(
        f"{c['missing_from_combined_local']} {c['itemCategory']}"
        for c in sorted(it["by_item_category"], key=lambda x: x["missing_from_combined_local"], reverse=True)[:3]
    )

    rows_data: List[Tuple[str, int, int, int, int, str]] = [
        (
            "Spells vs. Catalog (JSONL)",
            sp["counts"]["artemis_api_spells"],
            sp["counts"]["spells_catalog_jsonl"],
            sp_cat["canonicalized_comma"]["left_records_matched"],
            sp_cat["only_in_artemis_count"],
            f"{sp_cat['only_in_artemis_by_pfs_status']['legal']} PFS-legal; {_fmt_sources(sp_cat['only_in_artemis_by_source_top30'])}",
        ),
        (
            "Spells vs. pf1-core Packs",
            sp["counts"]["artemis_api_spells"],
            sp["counts"]["pf1_core_packs_spells"],
            sp_core["canonicalized_comma"]["left_records_matched"],
            sp_core["only_in_artemis_count"],
            _fmt_sources(sp_core["only_in_artemis_by_source_top20"]),
        ),
        (
            "Bestiary vs. Bestiaries 1–6",
            be["counts"]["artemis_api_bestiary"],
            be["counts"]["sbl_bestiaries_1_6"],
            be_b16["canonicalized_comma"]["left_records_matched"],
            be_b16["only_in_artemis_count"],
            _fmt_sources(be_b16["only_in_artemis_by_base_type_top15"]),
        ),
        (
            f"Bestiary vs. All {be['counts']['sbl_pack_count']} SBL Packs",
            be["counts"]["artemis_api_bestiary"],
            be["counts"]["sbl_all_48_packs"],
            be_all["canonicalized_comma"]["left_records_matched"],
            be_all["only_in_artemis_count"],
            f"{_fmt_sources(be_all['only_in_artemis_by_base_type'])}; {be_all['only_in_sbl_all_count']:,} SBL-only",
        ),
        (
            "Items vs. IR Catalog",
            it["counts"]["artemis_api_items"],
            it["counts"]["ir_items_total"],
            it_ir["canonicalized_comma"]["left_records_matched"],
            it_ir["only_in_artemis_count"],
            f"{it_ir['canonicalized_comma']['comma_rescued_count']} comma-rescued; {it_ir['only_in_ir_count']} IR-only",
        ),
        (
            "Items vs. Combined Foundry+IR",
            it["counts"]["artemis_api_items"],
            it["counts"]["combined_local_total"],
            it_comb["canonicalized_comma"]["left_records_matched"],
            it_comb["only_in_artemis_count"],
            f"{top_cats}; {it_comb['canonicalized_comma']['comma_rescued_count']} comma-rescued",
        ),
    ]

    body_rows = []
    for label, art_n, loc_n, matched_n, only_art_n, gaps_txt in rows_data:
        body_rows.append(
            "<tr>"
            f'<td class="lbl">{html.escape(label)}</td>'
            f'<td class="num">{art_n:,}</td>'
            f'<td class="num">{loc_n:,}</td>'
            f'<td class="num">{matched_n:,}</td>'
            f'<td class="num delta-col">+{only_art_n:,}</td>'
            f'<td class="gaps-col">{html.escape(gaps_txt)}</td>'
            "</tr>"
        )

    art_be_total = be["counts"]["artemis_api_bestiary"]
    nested_fields = be["artemis_structured_combat_fields"]["nested_stats_fields"]
    full_100_count = sum(1 for v in nested_fields.values() if v["pct"] == 100.0)

    mythic_tiers = tier4["mythic_tiers_1_to_10_benchmark"]["tiers_1_to_10"]
    t1_surge_pp = mythic_tiers[0]["surge_hit_lifts"]["need_13"]["hit_rate_lift"] * 100.0
    t10_surge_pp = mythic_tiers[-1]["surge_hit_lifts"]["need_13"]["hit_rate_lift"] * 100.0

    note = (
        f'<p class="chart-note"><strong>Coverage &amp; Mythic Note:</strong> All <strong>{art_be_total:,}</strong> Artemis creature statblocks '
        f"have 100.0% structured core fields ({full_100_count} nested combat stats incl. AC, Touch, FF, HP, Fort/Ref/Will, Init, BAB, Speeds); "
        f"Mythic reactive Surge delivers <strong>+{t1_surge_pp:.1f} to +{t10_surge_pp:.1f} pp</strong> hit-rate lift across Tiers 1–10 (need 13+ on d20).</p>"
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">3. Artemis Tabletop API vs. Local Foundry / PSRD / SBL Coverage Diff</h2>'
        '<p class="card-sub">Canonicalized comma-insensitive name matching across spells, bestiary statblocks, and equipment</p>'
        "</div>"
        '<div class="tbl-wrap">'
        '<table class="cov-tbl">'
        "<thead><tr>"
        '<th class="c-dom">Comparison Domain</th>'
        '<th class="num c-num">Artemis</th>'
        '<th class="num c-num">Local</th>'
        '<th class="num c-num">Matched</th>'
        '<th class="num c-only">Only Art.</th>'
        '<th class="c-gaps">Key Gaps</th>'
        "</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        "</table>"
        "</div>"
        f"{note}"
        "</div>"
    )


def render_atlas() -> str:
    """Build and return the complete self-contained Tier 4 + Artemis HTML atlas."""
    tier4 = _load_json(TIER4_REPORT_PATH)
    artemis = _load_json(ARTEMIS_DIFF_PATH)
    proof = _load_json(PROOF_PATH)
    mythic = _load_json(MYTHIC_CATALOG_PATH)
    occult = _load_json(OCCULT_CATALOG_PATH)
    firearms = _load_json(FIREARMS_CATALOG_PATH)

    kpi_html = _build_kpi_strip(tier4, artemis, proof, mythic, occult, firearms)
    sec1_html = _build_bestiary_ac_section(tier4)
    sec2_html = _build_section_two(tier4)
    sec3_html = _build_artemis_section(artemis, tier4)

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
  .two-col {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  @media (max-width: 600px) {
    .two-col { grid-template-columns: minmax(0, 1fr); }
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
    padding: 4.5px 4px;
    vertical-align: middle;
  }
  tr:last-child td { border-bottom: none; }
  td.lbl {
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .k-lvl { width: 20%; }
  .k-dpr { width: 15.5%; }
  .k-hp { width: 33.5%; }
  .kin-tbl th { font-size: 10px; }
  .cr-tag {
    font-size: 8.5px;
    font-family: var(--font-mono);
    color: var(--muted-foreground);
    font-weight: 400;
  }
  .hi-val {
    font-weight: 700;
    color: var(--primary);
  }
  .hp-cell {
    font-size: 10.5px;
  }
  .nl-tag {
    font-size: 9px;
    color: var(--destructive);
  }
  .p-cond { width: 34%; }
  .p-col { width: 22%; }
  .prob-pill {
    display: inline-block;
    font-family: var(--font-mono);
    font-size: 10px;
    font-weight: 600;
    padding: 1px 5px;
    border-radius: 3px;
    min-width: 38px;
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
  .c-dom { width: 25%; }
  .c-num { width: 8.5%; }
  .c-only { width: 10%; padding-right: 10px; }
  .c-gaps { width: 38%; }
  .delta-col {
    font-weight: 700;
    color: var(--info);
    padding-right: 10px;
  }
  .gaps-col {
    font-size: 10px;
    color: var(--muted-foreground);
    line-height: 1.25;
  }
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
    """Generate out/pf1_tier4_and_artemis_atlas.html."""
    rendered = render_atlas()
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUT_HTML_PATH} ({len(rendered):,} bytes)")


if __name__ == "__main__":
    main()
