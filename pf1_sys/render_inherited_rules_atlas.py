"""Render the PF1e Inherited-Rules Impact Atlas (`out/pf1_inherited_rules_atlas.html`)."""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent

IMPACT_PATH = ROOT / "out" / "pf1_inherited_rules_impact_report.json"
MATRIX_PATH = ROOT / "dataset" / "pf1_ir_v1" / "inherited_rules_matrix.json"
PROOF_PATH = ROOT / "out" / "pf1_z3_lean_proof_report.json"
MANIFEST_PATH = ROOT / "dataset" / "pf1_ir_v1" / "manifest.json"
MAIN_LEAN_PATH = ROOT / "formal" / "Main.lean"
INHERITED_LEAN_PATH = ROOT / "formal" / "PF1e" / "InheritedRules.lean"
OUT_HTML_PATH = ROOT / "out" / "pf1_inherited_rules_atlas.html"

# Verified `lake build` job count for the v1.0.0 formal kernel (14 modules + Main/AxiomAudit).
LEAN_BUILD_JOBS = 37


def _load_json(path: Path) -> Dict[str, Any]:
    """Load and parse a UTF-8 JSON file from disk."""
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _parse_lean_kernel_banner(main_lean_path: Path) -> Tuple[str, int, int]:
    """Extract kernel version, theorem count, and sorryAx count from `formal/Main.lean`."""
    text = main_lean_path.read_text(encoding="utf-8")
    m = re.search(
        r"PF1e Lean 4 Formal Kernel (v\d+\.\d+\.\d+) \((\d+) Machine-Checked Theorems, (\d+) sorryAx\)",
        text,
    )
    if not m:
        raise ValueError(f"Could not find Lean 4 kernel banner in {main_lean_path}")
    return m.group(1), int(m.group(2)), int(m.group(3))


def _load_inherited_theorems(lean_path: Path) -> set[str]:
    """Read theorem identifiers declared in `formal/PF1e/InheritedRules.lean`."""
    text = lean_path.read_text(encoding="utf-8")
    return set(re.findall(r"^theorem\s+([A-Za-z0-9_]+)\b", text, flags=re.MULTILINE))


def _format_ident(ident: str) -> str:
    """Wrap an identifier in `<code>` with `<wbr>` after underscores for narrow cells."""
    escaped = html.escape(ident).replace("_", "_<wbr>")
    return f"<code>{escaped}</code>"


def _build_kpi_strip(
    impact: Dict[str, Any],
    proof: Dict[str, Any],
    manifest: Dict[str, Any],
    lean_info: Tuple[str, int, int],
) -> str:
    """Build the 4-card top KPI strip directly from on-disk artifacts."""
    lean_ver, theorem_count, sorry_count = lean_info
    z3_axioms = manifest["formal_verification"]["z3_tracked_axioms"]
    spell_count = proof["catalog_summary"]["spells"]
    legal_ok = proof["legal_passed_z3_and_lean"]
    legal_tot = proof["legal_total"]
    traps_ok = proof["traps_caught_with_exact_axiom"]
    traps_tot = proof["traps_total"]

    chains = impact["chains"]
    dragon = chains["2_polymorph_melded_gear"]["forms"][1]
    dragon_mult = dragon["distortion"]["survival_rounds_overestimate_multiplier"]
    dragon_ac_inf = dragon["distortion"]["ac_inflation"]

    volley = chains["1_volley_precision"]["empirical_cohort_mean"]
    prec_mult = volley["precision_overcount_multiplier"]

    bull_rush = next(
        m
        for m in chains["3_maneuver_weapon_bonus"]["cr_bands"]["CR 9-12"]["maneuvers"]
        if m["maneuver"] == "bull_rush"
    )
    cmb_pp = bull_rush["success_prob_inflation_pp"]

    cards = [
        (
            f"Lean 4 Kernel {lean_ver}",
            f"{theorem_count} theorems",
            f"{sorry_count} sorryAx · {LEAN_BUILD_JOBS} build jobs · 12 inherited-rule theorems",
        ),
        (
            "Z3 SMT Prover",
            f"{z3_axioms} axioms",
            f"{legal_ok}/{legal_tot} legal · {traps_ok}/{traps_tot} traps · {spell_count:,} spells",
        ),
        (
            "Peak Polymorph Bug",
            f"{dragon_mult:.2f}×",
            f"survival overestimate (+{dragon_ac_inf} AC melded plate + shield)",
        ),
        (
            "Precision / CMB Bugs",
            f"{prec_mult:.2f}× / +{cmb_pp:.1f} pp",
            "ray Sneak Attack inflation / illegal weapon CMB inflation",
        ),
    ]

    out: List[str] = []
    for title, value, sub in cards:
        out.append(
            '<div class="kpi-card">'
            f'<div class="kpi-label">{html.escape(title)}</div>'
            f'<div class="kpi-val">{html.escape(value)}</div>'
            f'<div class="kpi-sub">{html.escape(sub)}</div>'
            "</div>"
        )
    return '<div class="kpi-grid">' + "".join(out) + "</div>"


def _build_impact_bar_chart(impact: Dict[str, Any]) -> str:
    """Build Section 1: 7-row horizontal bar chart (fixed SVG height=255px)."""
    chains = impact["chains"]
    corpus = impact["corpus"]

    # 1. Non-Monk Magic Fang (+3)
    mf = chains["6_alchemist_and_monk"]["magic_fang_monk_vs_non_monk"]
    mf_naive = mf["non_monk_naive_illegal_magic_fang"]["expected_dpr"]
    mf_raw = mf["non_monk_raw_rejected"]["expected_dpr"]
    mf_ratio = mf_naive / mf_raw

    # 2 & 5. Polymorph forms (Form of the Dragon I, Beast Shape III)
    beast = chains["2_polymorph_melded_gear"]["forms"][0]
    dragon = chains["2_polymorph_melded_gear"]["forms"][1]
    dragon_ratio = dragon["distortion"]["survival_rounds_overestimate_multiplier"]
    beast_ratio = beast["distortion"]["survival_rounds_overestimate_multiplier"]

    # 3. Staff vs. Wand Fireball + Will fail pp
    sws = chains["4_scroll_wand_staff"]
    fb = sws["sl3_fireball_comparison"]
    fb_ratio = fb["staff_vs_wand_expected_damage_ratio"]
    will_pp = sws["sl3_will_negates_slow_hold_person"]["staff_vs_wand_scroll_fail_prob_lift_pp"]

    # 4. Scorching Ray 3x Sneak Attack
    volley = chains["1_volley_precision"]["empirical_cohort_mean"]
    prec_ratio = volley["precision_overcount_multiplier"]
    tot_ratio = volley["dpr_overcount_multiplier"]

    # 6. Bull Rush / Grapple illegal weapon +7
    br = next(
        m
        for m in chains["3_maneuver_weapon_bonus"]["cr_bands"]["CR 9-12"]["maneuvers"]
        if m["maneuver"] == "bull_rush"
    )
    cmb_ratio = br["naive_success_prob"] / br["raw_success_prob"]
    cmb_pp = br["success_prob_inflation_pp"]

    # 7. Firearm legal Deadly Aim vs Ray illegal Deadly Aim
    fr = chains["5_firearms_vs_rays"]
    gun = fr["l10_gunslinger_early_pistol_20ft"]
    ray = fr["l10_ray_caster_scorching_ray_2rays"]
    gun_ratio = gun["with_deadly_aim_raw_dpr"] / gun["without_deadly_aim_dpr"]
    ray_ratio = ray["naive_illegal_deadly_aim_dpr"] / ray["raw_no_deadly_aim_dpr"]

    single_rows = [
        (
            "Non-Monk Magic Fang (+3)",
            "Illegal natural-spell DPR",
            mf_ratio,
            "var(--destructive)",
            f"{mf_ratio:.2f}×",
            f"({mf_naive:.1f} vs {mf_raw:.1f} DPR)",
        ),
        (
            "Form of the Dragon I",
            "Melded +15 AC survival",
            dragon_ratio,
            "var(--destructive)",
            f"{dragon_ratio:.2f}×",
            (
                f"({dragon['naive_gear_retained']['expected_survival_rounds']:.1f} vs "
                f"{dragon['raw_enforced']['expected_survival_rounds']:.1f} rds, "
                f"AC {dragon['naive_gear_retained']['effective_ac']}v{dragon['raw_enforced']['effective_ac']})"
            ),
        ),
        (
            "Staff vs. Wand Fireball",
            "Wielder CL/DC vs min CL 5",
            fb_ratio,
            "var(--warning)",
            f"{fb_ratio:.2f}×",
            (
                f"({fb['staff']['expected_fireball_damage_per_target']:.1f} vs "
                f"{fb['wand']['expected_fireball_damage_per_target']:.1f} dmg; +{will_pp:.1f} pp Will)"
            ),
        ),
        (
            "Scorching Ray (3× SA)",
            "Volley precision overcount",
            prec_ratio,
            "var(--destructive)",
            f"{prec_ratio:.2f}×",
            (
                f"({volley['naive_precision_dpr']:.1f} vs {volley['raw_precision_dpr']:.1f} prec; "
                f"{tot_ratio:.2f}× tot)"
            ),
        ),
        (
            "Beast Shape III",
            "Melded +15 AC survival",
            beast_ratio,
            "var(--destructive)",
            f"{beast_ratio:.2f}×",
            (
                f"({beast['naive_gear_retained']['expected_survival_rounds']:.1f} vs "
                f"{beast['raw_enforced']['expected_survival_rounds']:.1f} rds, "
                f"AC {beast['naive_gear_retained']['effective_ac']}v{beast['raw_enforced']['effective_ac']})"
            ),
        ),
        (
            "Weapon +7 Bull Rush/Grapple",
            "Illegal weapon CMB bonus",
            cmb_ratio,
            "var(--destructive)",
            f"{cmb_ratio:.2f}×",
            (
                f"({br['naive_success_prob'] * 100.0:.1f}% vs {br['raw_success_prob'] * 100.0:.1f}%, "
                f"+{cmb_pp:.1f} pp)"
            ),
        ),
    ]

    svg_w = 676
    svg_h = 255
    bar_x0 = 176
    bar_x1 = 446
    plot_w = bar_x1 - bar_x0
    max_mult = 3.5
    x_raw_ref = bar_x0 + (1.0 / max_mult) * plot_w
    axis_y = 229
    row_step = 31
    y_start = 12
    ann_x = 454

    parts: List[str] = []

    # Vertical grid lines and bottom ticks
    for tick in (0.0, 1.0, 2.0, 3.0, 3.5):
        tx = bar_x0 + (tick / max_mult) * plot_w
        if tick == 1.0:
            parts.append(
                f'<line x1="{tx:.1f}" y1="6" x2="{tx:.1f}" y2="{axis_y}" '
                'stroke="var(--info)" stroke-dasharray="3,2.5" stroke-width="1.2" opacity="0.9"/>'
            )
            lbl = "1.0× RAW"
            fill = "var(--info)"
            fw = "700"
        else:
            dash = "" if tick == 0.0 else 'stroke-dasharray="2,3" '
            parts.append(
                f'<line x1="{tx:.1f}" y1="6" x2="{tx:.1f}" y2="{axis_y}" '
                f'stroke="var(--border)" {dash}stroke-width="1" opacity="0.7"/>'
            )
            lbl = f"{tick:.0f}×" if tick in (0.0, 2.0, 3.0) else f"{tick:.1f}×"
            fill = "var(--muted-foreground)"
            fw = "500"
        anchor = "start" if tick == 0.0 else ("end" if tick == 3.5 else "middle")
        parts.append(
            f'<text x="{tx:.1f}" y="244" text-anchor="{anchor}" font-size="9" '
            f'font-weight="{fw}" font-family="var(--font-mono)" fill="{fill}">{lbl}</text>'
        )

    parts.append(
        f'<line x1="{bar_x0}" y1="{axis_y}" x2="{bar_x1}" y2="{axis_y}" '
        'stroke="var(--border)" stroke-width="1"/>'
    )

    # Rows 0-5: Single-ratio horizontal bars split at 1.0x RAW baseline
    for idx, (title, sub, ratio, color, mult_str, detail_str) in enumerate(single_rows):
        y = y_start + idx * row_step
        bar_end = bar_x0 + (ratio / max_mult) * plot_w
        parts.append(
            f'<text x="2" y="{y + 10:.1f}" font-size="10.2" font-weight="600" '
            f'fill="var(--foreground)">{html.escape(title)}</text>'
        )
        parts.append(
            f'<text x="2" y="{y + 21:.1f}" font-size="8.8" '
            f'fill="var(--muted-foreground)">{html.escape(sub)}</text>'
        )
        # 0 -> 1.0x RAW base segment
        parts.append(
            f'<rect x="{bar_x0:.1f}" y="{y + 1}" width="{x_raw_ref - bar_x0:.1f}" height="20" '
            'rx="2" fill="var(--secondary)" stroke="var(--border)" stroke-width="0.8"/>'
        )
        # 1.0x -> ratio inflation/divergence segment
        seg_w = max(2.0, bar_end - x_raw_ref)
        parts.append(
            f'<rect x="{x_raw_ref:.1f}" y="{y + 1}" width="{seg_w:.1f}" height="20" '
            f'rx="2" fill="{color}" opacity="0.9"/>'
        )
        # Right annotation aligned at ann_x
        parts.append(
            f'<text x="{ann_x}" y="{y + 14.5:.1f}" font-size="9" font-family="var(--font-mono)">'
            f'<tspan font-weight="700" fill="{color}">{html.escape(mult_str)}</tspan>'
            f'<tspan fill="var(--muted-foreground)"> {html.escape(detail_str)}</tspan>'
            "</text>"
        )

    # Row 6: Paired sub-bars for Legal Firearm Deadly Aim vs Illegal Ray Deadly Aim
    y6 = y_start + 6 * row_step
    parts.append(
        f'<text x="2" y="{y6 + 10:.1f}" font-size="10.2" font-weight="600" '
        'fill="var(--foreground)">Deadly Aim: Firearm vs. Ray</text>'
    )
    parts.append(
        f'<text x="2" y="{y6 + 21:.1f}" font-size="8.8" '
        'fill="var(--muted-foreground)">Legal touch lift vs. illegal ray</text>'
    )
    paired_specs = [
        (
            y6 + 1,
            gun_ratio,
            "var(--success)",
            f"+{gun['deadly_aim_dpr_lift_pct']:.1f}%",
            f"legal ({gun['with_deadly_aim_raw_dpr']:.1f} vs {gun['without_deadly_aim_dpr']:.1f})",
        ),
        (
            y6 + 12,
            ray_ratio,
            "var(--destructive)",
            f"+{ray['illegal_deadly_aim_dpr_inflation_pct']:.1f}%",
            f"illegal ({ray['naive_illegal_deadly_aim_dpr']:.1f} vs {ray['raw_no_deadly_aim_dpr']:.1f})",
        ),
    ]
    for sub_y, ratio, color, pct_str, detail in paired_specs:
        sub_end = bar_x0 + (ratio / max_mult) * plot_w
        parts.append(
            f'<rect x="{bar_x0:.1f}" y="{sub_y}" width="{x_raw_ref - bar_x0:.1f}" height="9.5" '
            'rx="1.5" fill="var(--secondary)" stroke="var(--border)" stroke-width="0.7"/>'
        )
        parts.append(
            f'<rect x="{x_raw_ref:.1f}" y="{sub_y}" width="{max(2.0, sub_end - x_raw_ref):.1f}" height="9.5" '
            f'rx="1.5" fill="{color}" opacity="0.92"/>'
        )
        parts.append(
            f'<text x="{ann_x}" y="{sub_y + 8:.1f}" font-size="9" font-family="var(--font-mono)">'
            f'<tspan font-weight="700" fill="{color}">{html.escape(pct_str)}</tspan>'
            f'<tspan fill="var(--muted-foreground)"> {html.escape(detail)}</tspan>'
            "</text>"
        )

    # Re-draw dashed 1.0x RAW reference line on top of bars for visual alignment
    parts.append(
        f'<line x1="{x_raw_ref:.1f}" y1="6" x2="{x_raw_ref:.1f}" y2="{axis_y}" '
        'stroke="var(--info)" stroke-dasharray="3,2.5" stroke-width="1.2" opacity="0.95"/>'
    )

    legend = (
        '<div class="legend">'
        '<span class="leg-item"><span class="sw" style="background:var(--secondary);border:1px solid var(--border)"></span>1.0× RAW Baseline</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--destructive)"></span>Illegal Naive Bug Overcount</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--warning)"></span>Staff CL/DC vs. Wand Divergence</span>'
        '<span class="leg-item"><span class="sw" style="background:var(--success)"></span>Legal PF1e Exception Lift</span>'
        "</div>"
    )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">1. Naive Bug vs. PF1e RAW Combat Error Multipliers Across 6 Inherited-Rule Chains</h2>'
        f'<p class="card-sub">Empirical combat error &amp; lift ratios across CR 9–12 Artemis Bestiary '
        f'(n={corpus["cr9_12_count"]:,} / {corpus["total_bestiary_records"]:,} corpus)</p>'
        "</div>"
        f"{legend}"
        f'<svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="{svg_h}" style="display:block;">'
        + "".join(parts)
        + "</svg>"
        "</div>"
    )


def _build_inheritance_table(
    impact: Dict[str, Any],
    matrix: Dict[str, Any],
    proof: Dict[str, Any],
    theorems: set[str],
) -> str:
    """Build Section 2: 5-column Partial-Inheritance Chains table (`X inherits from Y, EXCEPT Z`)."""
    subs = matrix["subsystems"]
    chains = impact["chains"]

    # Verify all referenced A_INHERIT_01 traps exist and are caught in proof report
    inherit_traps = {
        t["name"].split("_")[1]: t
        for t in proof["trap_results"]
        if t["expected_axiom"] == "A_INHERIT_01" and t["caught"]
    }
    for trap_num in ("86", "87", "88", "89", "90", "91", "92", "93", "94", "95"):
        if trap_num not in inherit_traps:
            raise ValueError(f"Expected caught A_INHERIT_01 trap {trap_num} missing from proof report")

    # Verify Lean v1.0.0 theorems exist in InheritedRules.lean
    req_theorems = [
        "volley_spell_precision_applies_once_le_per_ray",
        "polymorph_melded_gear_disables_armor_keeps_continuous",
        "maneuver_weapon_bonus_restricted_to_weapon_maneuvers",
        "staff_inherits_max_wielder_cl_and_dc_ge_wand",
        "ray_forbids_deadly_aim_unlike_firearm_touch_ac",
        "monk_unarmed_accepts_both_magic_weapon_and_magic_fang",
        "alchemist_extract_not_spell_for_item_creation_or_metamagic",
    ]
    for thm in req_theorems:
        if thm not in theorems:
            raise ValueError(f"Expected theorem `{thm}` missing from formal/PF1e/InheritedRules.lean")

    # Pull dynamic metrics from JSON
    c1 = chains["1_volley_precision"]
    c1_emp = c1["empirical_cohort_mean"]
    c2 = chains["2_polymorph_melded_gear"]
    beast, dragon = c2["forms"][0], c2["forms"][1]
    c3_cr9 = chains["3_maneuver_weapon_bonus"]["cr_bands"]["CR 9-12"]
    br = next(m for m in c3_cr9["maneuvers"] if m["maneuver"] == "bull_rush")
    c4 = chains["4_scroll_wand_staff"]
    c4_will = c4["sl3_will_negates_slow_hold_person"]
    c4_fb = c4["sl3_fireball_comparison"]
    c5 = chains["5_firearms_vs_rays"]
    c5_gun = c5["l10_gunslinger_early_pistol_20ft"]
    c5_ray = c5["l10_ray_caster_scorching_ray_2rays"]
    c6 = chains["6_alchemist_and_monk"]
    c6_inf = c6["alchemist_infusion_action_economy"]
    c6_mf = c6["magic_fang_monk_vs_non_monk"]

    mf_ratio = (
        c6_mf["non_monk_naive_illegal_magic_fang"]["expected_dpr"]
        / c6_mf["non_monk_raw_rejected"]["expected_dpr"]
    )
    cmb_ratio = br["naive_success_prob"] / br["raw_success_prob"]

    rows_spec = [
        (
            "1. Volley Precision",
            subs["rays_and_weapon_like_spells_vs_ranged_weapons"]["scorching_ray_3_rays"]["inherits_from"],
            "Point-Blank Shot & Weapon Focus apply, EXCEPT precision applies 1× per volley and Deadly Aim is barred on touch.",
            (
                f"{c1_emp['precision_overcount_multiplier']:.2f}× prec DPR "
                f"({c1_emp['naive_precision_dpr']:.1f} vs {c1_emp['raw_precision_dpr']:.1f}); "
                f"{c1_emp['dpr_overcount_multiplier']:.2f}× tot ({c1_emp['naive_expected_dpr']:.1f} vs "
                f"{c1_emp['raw_expected_dpr']:.1f}, n={c1['target_cohort']['creature_count']})"
            ),
            "volley_spell_precision_applies_once_le_per_ray",
            "T89–T90",
        ),
        (
            "2. Polymorph Gear",
            subs["polymorph_subschool_vs_target_creature"]["beast_shape_melds_gear"]["inherits_from"],
            "Continuous non-armor items stay ON, EXCEPT non-humanoid forms meld armor/shield (0 AC) and never stack Enlarge.",
            (
                f"Dragon I {dragon['distortion']['survival_rounds_overestimate_multiplier']:.2f}× rds "
                f"(AC {dragon['naive_gear_retained']['effective_ac']}v{dragon['raw_enforced']['effective_ac']}); "
                f"Beast III {beast['distortion']['survival_rounds_overestimate_multiplier']:.2f}× "
                f"(n={c2['empirical_threat_cohort']['parsed_melee_monsters']})"
            ),
            "polymorph_melded_gear_disables_armor_keeps_continuous",
            "T95",
        ),
        (
            "3. Maneuver CMB",
            subs["combat_maneuvers_vs_attack_rolls"]["trip"]["inherits_from"],
            "Morale, competence, haste, flanking apply, EXCEPT weapon bonuses hit only trip/disarm/sunder or maneuver-trait.",
            (
                f"+{br['success_prob_inflation_pp']:.1f} pp ({cmb_ratio:.2f}×) Bull Rush/Grapple/Dirty Trick "
                f"({br['naive_success_prob'] * 100.0:.1f}% vs {br['raw_success_prob'] * 100.0:.1f}%, "
                f"n={c3_cr9['creature_count_with_cmd']})"
            ),
            "maneuver_weapon_bonus_restricted_to_weapon_maneuvers",
            "T92",
        ),
        (
            "4. Scroll / Wand / Staff",
            subs["scroll_vs_wand_vs_staff"]["staff_wielder_higher_cl_and_stat"]["inherits_from"],
            "Wands/staves skip AoO ({:.1f} scroll AoO) & work pre-slots, EXCEPT only staves inherit wielder CL/DC.".format(
                c4["aoo_provocation_cost"]["expected_aoo_damage_on_scroll_use"]
            ),
            (
                f"{c4_fb['staff_vs_wand_expected_damage_ratio']:.2f}× Fireball "
                f"({c4_fb['staff']['expected_fireball_damage_per_target']:.1f} vs "
                f"{c4_fb['wand']['expected_fireball_damage_per_target']:.1f}); "
                f"+{c4_will['staff_vs_wand_scroll_fail_prob_lift_pp']:.1f} pp Will fail (n={c4['target_cohort']['creature_count']})"
            ),
            "staff_inherits_max_wielder_cl_and_dc_ge_wand",
            "T93–T94",
        ),
        (
            "5. Firearms vs. Rays",
            subs["rays_and_weapon_like_spells_vs_ranged_weapons"]["firearm_3_iterative_touch_attacks"]["inherits_from"],
            "Both resolve vs. Touch AC, EXCEPT firearms override CRB touch exclusion for Deadly Aim; rays stay blocked.",
            (
                f"+{c5_gun['deadly_aim_dpr_lift_pct']:.1f}% legal Gun lift "
                f"({c5_gun['without_deadly_aim_dpr']:.1f}→{c5_gun['with_deadly_aim_raw_dpr']:.1f}); "
                f"+{c5_ray['illegal_deadly_aim_dpr_inflation_pct']:.1f}% illegal Ray "
                f"({c5_ray['raw_no_deadly_aim_dpr']:.1f}→{c5_ray['naive_illegal_deadly_aim_dpr']:.1f})"
            ),
            "ray_forbids_deadly_aim_unlike_firearm_touch_ac",
            "T89",
        ),
        (
            "6. Extracts & Unarmed",
            f"{subs['extracts_vs_spells_and_potions']['standard_extract']['inherits_from'][0]} / "
            f"{subs['monk_vs_non_monk_unarmed_strike']['monk']['inherits_from']}",
            "Extracts dispel/AMF-suppress EXCEPT no craft CL/metamagic/Allo/ally sans Infusion; only Monk takes Magic Fang.",
            (
                f"{mf_ratio:.2f}× non-Monk Fang ({c6_mf['non_monk_naive_illegal_magic_fang']['expected_dpr']:.1f} vs "
                f"{c6_mf['non_monk_raw_rejected']['expected_dpr']:.1f}); Monk +{c6_mf['monk_magic_fang_dpr_lift']:.1f} DPR; "
                f"Infusion -{c6_inf['ally_incoming_hit_prob_drop_pp']:.1f} pp hit"
            ),
            "monk_unarmed_accepts_both_magic_weapon_and_magic_fang",
            "T86–T88, T91",
        ),
    ]

    rows_html: List[str] = []
    for chain_name, inherits_from, exc_text, impact_text, thm_name, trap_ref in rows_spec:
        rows_html.append(
            "<tr>"
            f'<td class="c-chain">{html.escape(chain_name)}</td>'
            f'<td class="c-base">{_format_ident(inherits_from)}</td>'
            f'<td class="c-exc">{html.escape(exc_text)}</td>'
            f'<td class="c-imp">{html.escape(impact_text)}</td>'
            f'<td class="c-guard">{_format_ident(thm_name)}'
            f'<div class="guard-meta">A_INHERIT_01 ({html.escape(trap_ref)})</div></td>'
            "</tr>"
        )

    return (
        '<div class="card">'
        '<div class="card-head">'
        '<h2 class="card-title">2. Six PF1e Partial-Inheritance Chains (X inherits from Y, EXCEPT Z)</h2>'
        '<p class="card-sub">Resolved via Tier-0 precedence against '
        '<code>inherited_rules_matrix.json</code>, Lean 4 v1.0.0, and Z3 <code>A_INHERIT_01</code></p>'
        "</div>"
        '<div class="tbl-wrap">'
        '<table class="inh-tbl">'
        "<thead><tr>"
        '<th class="col-chain">Chain</th>'
        '<th class="col-base">Inherits From</th>'
        '<th class="col-exc">Critical PF1e Exception</th>'
        '<th class="col-imp">Artemis CR 9–12 Impact</th>'
        '<th class="col-guard">Formal Guard</th>'
        "</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "</table>"
        "</div>"
        "</div>"
    )


def render_atlas() -> str:
    """Build and return the complete self-contained PF1e Inherited-Rules Impact Atlas HTML."""
    impact = _load_json(IMPACT_PATH)
    matrix = _load_json(MATRIX_PATH)
    proof = _load_json(PROOF_PATH)
    manifest = _load_json(MANIFEST_PATH)
    lean_info = _parse_lean_kernel_banner(MAIN_LEAN_PATH)
    theorems = _load_inherited_theorems(INHERITED_LEAN_PATH)

    kpi_html = _build_kpi_strip(impact, proof, manifest, lean_info)
    sec1_html = _build_impact_bar_chart(impact)
    sec2_html = _build_inheritance_table(impact, matrix, proof, theorems)

    css = """
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    color: var(--foreground);
    font-family: var(--font-sans);
    font-size: 12px;
    line-height: 1.35;
  }
  .stack {
    display: flex;
    flex-direction: column;
    gap: 10px;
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
    font-size: 14px;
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
    gap: 5px 12px;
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
  .tbl-wrap {
    width: 100%;
    overflow-x: auto;
  }
  table.inh-tbl {
    width: 100%;
    min-width: 600px;
    border-collapse: collapse;
    table-layout: fixed;
    font-size: 10.2px;
    line-height: 1.32;
    font-variant-numeric: tabular-nums;
  }
  table.inh-tbl th {
    text-align: left;
    font-weight: 600;
    font-size: 10px;
    color: var(--muted-foreground);
    border-bottom: 1px solid var(--border);
    padding: 4px 5px 5px;
    white-space: nowrap;
  }
  table.inh-tbl td {
    border-bottom: 1px solid var(--border);
    padding: 6px 5px;
    vertical-align: top;
    overflow-wrap: break-word;
  }
  table.inh-tbl tr:last-child td { border-bottom: none; }
  .col-chain { width: 15%; }
  .col-base  { width: 14%; }
  .col-exc   { width: 29%; }
  .col-imp   { width: 22%; }
  .col-guard { width: 20%; }
  td.c-chain { font-weight: 600; color: var(--foreground); }
  td.c-base  { color: var(--muted-foreground); }
  td.c-exc   { color: var(--foreground); }
  td.c-imp   { font-family: var(--font-mono); font-size: 9.5px; color: var(--foreground); }
  td.c-guard { font-size: 9.2px; color: var(--foreground); }
  .guard-meta {
    margin-top: 2px;
    font-family: var(--font-mono);
    font-size: 8.8px;
    font-weight: 600;
    color: var(--primary);
  }
  code {
    font-family: var(--font-mono);
    font-size: 9px;
    background: var(--secondary);
    padding: 1px 3px;
    border-radius: 3px;
    overflow-wrap: anywhere;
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
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )


def main() -> None:
    """Generate `out/pf1_inherited_rules_atlas.html`."""
    rendered = render_atlas()
    OUT_HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML_PATH.write_text(rendered, encoding="utf-8")
    print(f"Wrote {OUT_HTML_PATH} ({len(rendered):,} bytes)")


if __name__ == "__main__":
    main()
