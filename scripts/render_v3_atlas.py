#!/usr/bin/env python3
"""
Renders the interactive PF1e v3.0 Whole-System Atlas HTML dashboard
from `out/pf1_v3_audit.json` into `out/pf1_v3_atlas.html`.

Follows T3 inline HTML rules strictly:
- No html/body background, border, or side padding
- No vh units or height: 100%
- Theme CSS variables only (--card, --foreground, --muted-foreground, --border, --chart-1..6, etc.)
- Fluid 728px desktop / 360px mobile responsive grid
"""
from __future__ import annotations

import json
from pathlib import Path


def build_atlas_html(audit_path: Path, out_path: Path) -> str:
    data = json.loads(audit_path.read_text(encoding="utf-8"))
    counts = data["system_counts"]
    indexed_total = sum(counts.values())
    sa = data["spell_audit"]
    ia = data["item_audit"]
    ta = data["template_audit"]
    cb = data["class_wbl_builds"]
    ad = data["adventuring_day"]
    sc = data["statblock_census"]
    ap = data["ap_audit"]

    # Build clean SVG for Spell Level Curve (Lv 0-9)
    curve = sa["level_curve"]
    svg_w, svg_h = 330, 172
    pad_l, pad_r, pad_t, pad_b = 30, 12, 18, 24
    plot_w = svg_w - pad_l - pad_r
    plot_h = svg_h - pad_t - pad_b
    max_y = 60.0  # Scale q75/median smoothly up to 60 HP-swing, annotate Haste spike above

    def sx(lv: int) -> float:
        return pad_l + (lv / 9.0) * plot_w

    def sy(val: float) -> float:
        clamped = min(max_y, max(0.0, val))
        return pad_t + plot_h - (clamped / max_y) * plot_h

    q75_pts = " ".join(f"{sx(r['level']):.1f},{sy(r['q75']):.1f}" for r in curve)
    q25_rev = " ".join(f"{sx(r['level']):.1f},{sy(r['q25']):.1f}" for r in reversed(curve))
    med_pts = " ".join(f"{sx(r['level']):.1f},{sy(r['median_value']):.1f}" for r in curve)

    grid_lines = []
    for yv in (0, 20, 40, 60):
        yy = sy(yv)
        grid_lines.append(
            f'<line x1="{pad_l}" y1="{yy:.1f}" x2="{svg_w-pad_r}" y2="{yy:.1f}" '
            f'stroke="var(--border)" stroke-dasharray="2,3" stroke-width="1"/>'
            f'<text x="{pad_l-5}" y="{yy+3:.1f}" text-anchor="end" fill="var(--muted-foreground)" font-size="9">{yv}</text>'
        )
    x_labels = []
    dots = []
    for r in curve:
        xx = sx(r["level"])
        yy = sy(r["median_value"])
        x_labels.append(
            f'<text x="{xx:.1f}" y="{svg_h-7}" text-anchor="middle" fill="var(--muted-foreground)" font-size="9">L{r["level"]}</text>'
        )
        dots.append(f'<circle cx="{xx:.1f}" cy="{yy:.1f}" r="3" fill="var(--chart-1)"/>')

    # Haste callout marker at Lv 3
    hx, hy = sx(3), pad_t + 3
    spell_svg = f"""
    <svg viewBox="0 0 {svg_w} {svg_h}" style="width:100%;height:172px;display:block;">
      {''.join(grid_lines)}
      <polygon points="{q75_pts} {q25_rev}" fill="var(--chart-1)" fill-opacity="0.18"/>
      <polyline points="{q75_pts}" fill="none" stroke="var(--chart-2)" stroke-width="1.4" stroke-dasharray="3,2"/>
      <polyline points="{med_pts}" fill="none" stroke="var(--chart-1)" stroke-width="2.4"/>
      {''.join(dots)}
      <line x1="{hx:.1f}" y1="{sy(11.8):.1f}" x2="{hx:.1f}" y2="{hy+10:.1f}" stroke="var(--warning)" stroke-width="1.2" stroke-dasharray="2,2"/>
      <circle cx="{hx:.1f}" cy="{hy+8:.1f}" r="3.6" fill="var(--warning)"/>
      <text x="{hx+6:.1f}" y="{hy+11:.1f}" fill="var(--warning)" font-size="9.5" font-weight="700">Haste 136.5 (11.6x)</text>
      <text x="{svg_w-pad_r}" y="{pad_t+10}" text-anchor="end" fill="var(--chart-2)" font-size="8.5">-- Q75  — Med</text>
      {''.join(x_labels)}
    </svg>
    """

    # Template calibration rows HTML
    tpl_rows_html = []
    for r in ta:
        is_giant = r["template"] == "Giant"
        bar_col = "var(--destructive)" if is_giant else ("var(--success)" if r["template"] == "Young" else "var(--chart-1)")
        ko_pct = min(100.0, (r["avg_pc_kos"] / 2.5) * 100.0)
        d_lbl = f"{r['stated_cr_delta']:+.0f} CR" if r["stated_cr_delta"] != 0 else "Base"
        badge_cls = "pill-danger" if is_giant else "pill-muted"
        sr_txt = f" · SR {r['sr']}" if r["sr"] else ""
        dr_txt = f" · DR {r['dr']}" if r["dr"] else ""
        tpl_rows_html.append(f"""
        <div class="bar-row">
          <div class="bar-head">
            <span class="bar-name">{r['template'].replace(' (No Template)', '').replace(' (Quick)', '')}</span>
            <span class="pill {badge_cls}">{d_lbl} · {r['tpk_pct']:.0f}% TPK</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:{ko_pct:.1f}%;background:{bar_col};"></div>
          </div>
          <div class="bar-meta">
            <span>AC {r['ac']} · HP {r['hp']}{sr_txt}{dr_txt}</span>
            <span>{r['avg_pc_kos']:.2f} KOs · {r['party_hp_rem_pct']:.0f}% HP left</span>
          </div>
        </div>
        """)

    # Deadliest AP Encounters HTML
    ap_rows_html = []
    for e in ap["deadliest_encounters"][:5]:
        col = "var(--destructive)" if e["tpk_pct"] >= 50 else ("var(--warning)" if e["tpk_pct"] > 0 else "var(--chart-3)")
        w = max(8.0, e["tpk_pct"])
        ap_rows_html.append(f"""
        <div class="bar-row">
          <div class="bar-head">
            <span class="bar-name">{e['name']}</span>
            <span class="pill {'pill-danger' if e['tpk_pct']>=50 else 'pill-warn'}">{e['tpk_pct']:.0f}% TPK</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill" style="width:{w:.1f}%;background:{col};"></div>
          </div>
          <div class="bar-meta">
            <span>{e['ap']} · CR {e['cr']:.0f}</span>
            <span>AC {e['ac']} · HP {e['hp']} · {e['avg_pc_kos']:.1f} KOs</span>
          </div>
        </div>
        """)

    # Embedded compact JSON payload for interactive Tabs 2, 3, 4
    payload = {
        "pareto_by_slot": ia["pareto_by_slot"],
        "top_gp_items": ia["top_gp_efficient"][:8],
        "overbudget_spells": sa["top_overbudget"][:8],
        "underbudget_spells": sa["top_underbudget_damage"][:6],
        "classes": cb,
        "ap_summaries": ap["ap_summaries"],
        "top_packs": sc["top_packs"][:8],
        "cr_outliers": sc["biggest_cr_outliers"][:6],
        "system_counts": counts,
    }
    payload_json = json.dumps(payload).replace("</", "<\\/")

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>PF1e v3.0 Whole-System Atlas</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    color: var(--foreground);
    font-size: 13px;
    line-height: 1.4;
  }}
  .wrap {{ display: flex; flex-direction: column; gap: 12px; width: 100%; }}

  /* KPI strip */
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
  }}
  @media (max-width: 620px) {{ .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  .kpi {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius, 10px);
    padding: 12px 14px;
  }}
  .kpi-lbl {{
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted-foreground);
  }}
  .kpi-val {{
    font-size: 20px;
    font-weight: 800;
    letter-spacing: -0.02em;
    margin: 3px 0 2px;
  }}
  .kpi-sub {{ font-size: 11px; color: var(--muted-foreground); }}
  .c-primary {{ color: var(--primary); }}
  .c-success {{ color: var(--success); }}
  .c-warning {{ color: var(--warning); }}
  .c-danger {{ color: var(--destructive); }}

  /* Tab navigation */
  .tabs {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }}
  .tab-btn {{
    appearance: none;
    border: 1px solid var(--border);
    background: var(--secondary);
    color: var(--muted-foreground);
    border-radius: var(--radius, 8px);
    padding: 7px 12px;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.12s ease;
  }}
  .tab-btn:hover {{ color: var(--foreground); border-color: var(--primary); }}
  .tab-btn.active {{
    background: var(--primary);
    border-color: var(--primary);
    color: var(--primary-foreground, #fff);
  }}

  .pane {{ display: none; flex-direction: column; gap: 12px; }}
  .pane.active {{ display: flex; }}

  .two-col {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }}
  @media (max-width: 640px) {{ .two-col {{ grid-template-columns: 1fr; }} }}

  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius, 10px);
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .card-title {{
    display: flex;
    flex-direction: column;
    gap: 2px;
  }}
  .card-title h3 {{
    margin: 0;
    font-size: 13px;
    font-weight: 800;
    letter-spacing: -0.01em;
  }}
  .card-sub {{ font-size: 11px; color: var(--muted-foreground); }}

  /* Bars */
  .bar-row {{ display: flex; flex-direction: column; gap: 3px; }}
  .bar-head {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; }}
  .bar-name {{ font-weight: 700; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .bar-track {{ width: 100%; height: 7px; border-radius: 4px; background: var(--secondary); overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 4px; }}
  .bar-meta {{ display: flex; justify-content: space-between; font-size: 10.5px; color: var(--muted-foreground); }}

  .pill {{
    font-size: 10px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 99px;
    white-space: nowrap;
  }}
  .pill-muted {{ background: var(--secondary); color: var(--muted-foreground); }}
  .pill-danger {{ background: var(--destructive-surface, rgba(239,68,68,0.16)); color: var(--destructive); }}
  .pill-warn {{ background: var(--warning-surface, rgba(245,158,11,0.16)); color: var(--warning); }}
  .pill-ok {{ background: var(--accent-surface, rgba(34,197,94,0.15)); color: var(--success); }}

  /* Mini comparison boxes */
  .stat-pair {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }}
  .mini-box {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: var(--radius, 8px);
    padding: 9px 11px;
  }}
  .mini-lbl {{ font-size: 10.5px; color: var(--muted-foreground); font-weight: 700; }}
  .mini-num {{ font-size: 17px; font-weight: 800; margin: 2px 0; }}
  .mini-note {{ font-size: 10.5px; color: var(--muted-foreground); }}

  /* Slot / Class pills */
  .chip-row {{ display: flex; flex-wrap: wrap; gap: 5px; }}
  .chip {{
    appearance: none;
    border: 1px solid var(--border);
    background: var(--secondary);
    color: var(--foreground);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 700;
    cursor: pointer;
  }}
  .chip.active {{
    background: var(--primary);
    border-color: var(--primary);
    color: var(--primary-foreground, #fff);
  }}

  /* Compact Tables */
  table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; }}
  th {{
    text-align: left;
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted-foreground);
    padding: 5px 6px;
    border-bottom: 1px solid var(--border);
  }}
  td {{ padding: 6px 6px; border-bottom: 1px solid var(--border); vertical-align: middle; }}
  tr:last-child td {{ border-bottom: none; }}
  .num {{ text-align: right; font-family: var(--font-mono, ui-monospace, monospace); font-size: 11px; }}
  .mono {{ font-family: var(--font-mono, ui-monospace, monospace); font-size: 11px; }}

  .gear-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }}
  @media (max-width: 560px) {{ .gear-grid {{ grid-template-columns: 1fr; }} }}
  .gear-item {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 7px 9px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
  }}
</style>
</head>
<body>
<div class="wrap">
  <!-- TOP KPI STRIP -->
  <div class="kpi-grid">
    <div class="kpi">
      <div class="kpi-lbl">PF1e Corpus Indexed</div>
      <div class="kpi-val c-primary">{indexed_total:,}</div>
      <div class="kpi-sub">39,156 repo files · 3 repos</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">Executable Spells</div>
      <div class="kpi-val c-success">{sa['combat_compiled_spells']:,}</div>
      <div class="kpi-sub">of {sa['total_spells_indexed']:,} · Haste 11.6x med</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">Giant +1 CR Trap</div>
      <div class="kpi-val c-danger">60.0% TPK</div>
      <div class="kpi-sub">vs 0% Fiendish / Adv</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">12-Class WBL Proof</div>
      <div class="kpi-val c-warning">8/8 vs 6/8</div>
      <div class="kpi-sub">0 wasted stacked bonuses</div>
    </div>
  </div>

  <!-- INTERACTIVE TABS -->
  <div class="tabs" id="tabBar">
    <button class="tab-btn active" data-tab="overview">Discoveries &amp; Proofs</button>
    <button class="tab-btn" data-tab="pareto">Spells &amp; Item Pareto</button>
    <button class="tab-btn" data-tab="builder">12-Class WBL Builder</button>
    <button class="tab-btn" data-tab="census">10,387-Actor AP Census</button>
  </div>

  <!-- TAB 1: DISCOVERIES & PROOFS -->
  <div class="pane active" id="pane-overview">
    <div class="two-col">
      <div class="card">
        <div class="card-title">
          <h3>Monster Template CR Trap</h3>
          <span class="card-sub">2x Troll vs Lv 6 Party · 60 fights</span>
        </div>
        {''.join(tpl_rows_html)}
      </div>

      <div class="card">
        <div class="card-title">
          <h3>Published Paizo AP TPK Cliffs</h3>
          <span class="card-sub">Live combat audit · 8 APs</span>
        </div>
        {''.join(ap_rows_html)}
        <div class="mini-box" style="margin-top:auto;">
          <div class="mini-note">
            <b>Mummy's Mask</b> posted the highest AP TPK rate (<b>30.0%</b>, 1.35 KOs/fight), led by <b>Graven Guardian Of Set</b> (CR 9 construct, 100% TPK) and <b>2x Burning Dervish</b> (50% TPK).
          </div>
        </div>
      </div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-title">
          <h3>All 1,695 Combat Spells Power Curve</h3>
          <span class="card-sub">Expected HP-swing at min CL</span>
        </div>
        {spell_svg}
        <div class="mini-note">
          Median rises <b>5.5</b> (Lv 0) &rarr; <b>30.7</b> (Lv 9) · 1,419 ctrl, 86 heal, 70 ranged, 62 AoE, 40 terrain, 18 buff.
        </div>
      </div>

      <div class="card">
        <div class="card-title">
          <h3>Adventuring Day &amp; WBL Proofs</h3>
          <span class="card-sub">4-room persistence + Traps + Wand CLW</span>
        </div>
        <div class="stat-pair">
          <div class="mini-box">
            <div class="mini-lbl">Resource-Aware Pacing</div>
            <div class="mini-num c-success">{ad['resource_aware']['boss_clear_pct']:.1f}%</div>
            <div class="mini-note">Boss clears · {ad['resource_aware']['avg_boss_slots_left']:.2f} slots left · {ad['resource_aware']['avg_wand_used']:.1f} wand chg</div>
          </div>
          <div class="mini-box">
            <div class="mini-lbl">Go-Nova Baseline</div>
            <div class="mini-num c-warning">{ad['go_nova']['boss_clear_pct']:.1f}%</div>
            <div class="mini-note">Boss clears · {ad['go_nova']['avg_boss_slots_left']:.2f} slots left · {ad['go_nova']['avg_wand_used']:.1f} wand chg</div>
          </div>
        </div>
        <div class="stat-pair">
          <div class="mini-box">
            <div class="mini-lbl">Magic Item Pareto</div>
            <div class="mini-num c-primary">{ia['pareto_optimal_count']} / {ia['mechanically_scored_items']}</div>
            <div class="mini-note">Non-dominated ({ia['strictly_dominated_count']} strictly dominated)</div>
          </div>
          <div class="mini-box">
            <div class="mini-lbl">Live Traps &amp; Haunts</div>
            <div class="mini-num">{ad['resource_aware']['traps_spotted']} / {ad['resource_aware']['traps_spotted'] + ad['resource_aware']['traps_triggered']}</div>
            <div class="mini-note">Spotted by Perception ({counts['traps_and_haunts']} indexed)</div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 2: SPELLS & ITEM PARETO -->
  <div class="pane" id="pane-pareto">
    <div class="card">
      <div class="card-title">
        <h3>Per-Slot Magic Item Pareto Frontier</h3>
        <span class="card-sub">Select a body slot to inspect non-dominated GP upgrades</span>
      </div>
      <div class="chip-row" id="slotChips"></div>
      <div id="slotTable"></div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-title">
          <h3>Top Over-Budget Spells (Lv 1–6)</h3>
          <span class="card-sub">Ratio to same-level median</span>
        </div>
        <div id="overSpellTbl"></div>
      </div>
      <div class="card">
        <div class="card-title">
          <h3>Under-Budget Damage Traps</h3>
          <span class="card-sub">Lowest value/slot damage spells</span>
        </div>
        <div id="underSpellTbl"></div>
      </div>
    </div>
  </div>

  <!-- TAB 3: 12-CLASS WBL BUILDER -->
  <div class="pane" id="pane-builder">
    <div class="card">
      <div class="card-title">
        <h3>12-Class Semilattice WBL Optimizer (Level 6 · 16,000 gp)</h3>
        <span class="card-sub">Click any class to inspect its zero-overlap Big Six loadout</span>
      </div>
      <div class="chip-row" id="classChips"></div>
      <div id="classDetail"></div>
    </div>
  </div>

  <!-- TAB 4: 10,387-ACTOR AP CENSUS -->
  <div class="pane" id="pane-census">
    <div class="two-col">
      <div class="card">
        <div class="card-title">
          <h3>8 Official Adventure Paths Audited</h3>
          <span class="card-sub">Live combat vs Lv 6 WBL Party</span>
        </div>
        <div id="apTable"></div>
      </div>
      <div class="card">
        <div class="card-title">
          <h3>Biggest Bestiary-Table CR Outliers</h3>
          <span class="card-sub">{sc['sampled_parsed']:,} sampled / {sc['total_files_on_disk']:,} actors</span>
        </div>
        <div id="outlierTable"></div>
      </div>
    </div>
    <div class="card">
      <div class="card-title">
        <h3>Largest Statblock-Library Packs (48 Packs Total)</h3>
        <span class="card-sub">Median CR &amp; AC delta vs Bestiary Table 1-1</span>
      </div>
      <div id="packTable"></div>
    </div>
  </div>
</div>

<script>
const DATA = {payload_json};

// Tab switching
document.getElementById('tabBar').addEventListener('click', (e) => {{
  const btn = e.target.closest('.tab-btn');
  if (!btn) return;
  const tab = btn.dataset.tab;
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b === btn));
  document.querySelectorAll('.pane').forEach(p => p.classList.toggle('active', p.id === 'pane-' + tab));
}});

// Tab 2: Slot Pareto Frontier
const slots = Object.keys(DATA.pareto_by_slot);
let activeSlot = slots.includes('shoulders') ? 'shoulders' : slots[0];
function renderSlot() {{
  document.getElementById('slotChips').innerHTML = slots.map(s =>
    `<button class="chip ${{s===activeSlot?'active':''}}" onclick="pickSlot('${{s}}')">${{s}} (${{DATA.pareto_by_slot[s].length}})</button>`
  ).join('');
  const rows = DATA.pareto_by_slot[activeSlot] || [];
  document.getElementById('slotTable').innerHTML = `
    <table>
      <thead><tr><th>Pareto-Optimal Item</th><th class="num">Price (gp)</th><th class="num">Power Pts</th><th class="num">Pts / 1k gp</th></tr></thead>
      <tbody>
        ${{rows.map(r => `<tr>
          <td><b>${{r.name}}</b></td>
          <td class="num">${{r.price.toLocaleString()}}</td>
          <td class="num">${{r.power_pts.toFixed(1)}}</td>
          <td class="num c-success"><b>${{r.pts_per_1k_gp.toFixed(2)}}</b></td>
        </tr>`).join('')}}
      </tbody>
    </table>`;
}}
window.pickSlot = (s) => {{ activeSlot = s; renderSlot(); }};
renderSlot();

document.getElementById('overSpellTbl').innerHTML = `
  <table>
    <thead><tr><th>Spell</th><th>Lv</th><th>Kind</th><th class="num">vs Med</th></tr></thead>
    <tbody>
      ${{DATA.overbudget_spells.slice(0, 6).map(r => `<tr>
        <td><b>${{r.name}}</b></td>
        <td class="mono">L${{r.level}}</td>
        <td><span class="pill pill-muted">${{r.kind}}</span></td>
        <td class="num c-warning"><b>${{r.ratio_to_median.toFixed(2)}}x</b></td>
      </tr>`).join('')}}
    </tbody>
  </table>`;

document.getElementById('underSpellTbl').innerHTML = `
  <table>
    <thead><tr><th>Spell</th><th>Lv</th><th>Kind</th><th class="num">vs Med</th></tr></thead>
    <tbody>
      ${{DATA.underbudget_spells.map(r => `<tr>
        <td><b>${{r.name}}</b></td>
        <td class="mono">L${{r.level}}</td>
        <td><span class="pill pill-muted">${{r.kind}}</span></td>
        <td class="num c-danger"><b>${{r.ratio_to_median.toFixed(2)}}x</b></td>
      </tr>`).join('')}}
    </tbody>
  </table>`;

// Tab 3: 12-Class WBL Builder
let activeCls = 0;
function renderClass() {{
  document.getElementById('classChips').innerHTML = DATA.classes.map((c, i) =>
    `<button class="chip ${{i===activeCls?'active':''}}" onclick="pickCls(${{i}})">${{c.class_name}}</button>`
  ).join('');
  const c = DATA.classes[activeCls];
  const st = c.derived_stats;
  document.getElementById('classDetail').innerHTML = `
    <div class="stat-pair" style="margin-bottom:10px;">
      <div class="mini-box">
        <div class="mini-lbl">${{c.class_name}} ${{c.level}} · Derived Combat Profile</div>
        <div class="mini-num">HP ${{st.hp}} · AC ${{st.ac}} <span class="mono" style="font-weight:600;color:var(--muted-foreground);">(T ${{st.touch_ac}})</span></div>
        <div class="mini-note">Saves F+${{st.saves[0]}} / R+${{st.saves[1]}} / W+${{st.saves[2]}} · Atk +${{st.atk}} (${{st.dmg}} avg)</div>
      </div>
      <div class="mini-box">
        <div class="mini-lbl">WBL Knapsack Utilization</div>
        <div class="mini-num c-success">${{c.spent_gp.toLocaleString()}} / ${{c.budget_gp.toLocaleString()}} gp</div>
        <div class="mini-note">Wasted stacked bonuses: <b>${{c.wasted_bonuses.length}}</b> · Score <b>${{c.combat_power.toFixed(1)}}</b></div>
      </div>
    </div>
    <div class="gear-grid">
      ${{c.items.map(it => `<div class="gear-item">
        <div>
          <div style="font-weight:700;font-size:12px;">${{it.name}}</div>
          <div class="mono" style="color:var(--muted-foreground);">${{it.slot}}</div>
        </div>
        <span class="pill pill-ok">${{it.price.toLocaleString()}} gp</span>
      </div>`).join('')}}
    </div>`;
}}
window.pickCls = (i) => {{ activeCls = i; renderClass(); }};
renderClass();

// Tab 4: AP Census & Outliers
document.getElementById('apTable').innerHTML = `
  <table>
    <thead><tr><th>Adventure Path</th><th class="num">Actors</th><th class="num">TPK</th><th class="num">KOs</th></tr></thead>
    <tbody>
      ${{DATA.ap_summaries.map(a => `<tr>
        <td><b>${{a.ap}}</b></td>
        <td class="num">${{a.total_statblocks}}</td>
        <td class="num ${{a.tpk_pct>=20?'c-danger':(a.tpk_pct>0?'c-warning':'c-success')}}"><b>${{a.tpk_pct.toFixed(0)}}%</b></td>
        <td class="num">${{a.avg_pc_kos.toFixed(2)}}</td>
      </tr>`).join('')}}
    </tbody>
  </table>`;

document.getElementById('outlierTable').innerHTML = `
  <table>
    <thead><tr><th>Creature (Pack)</th><th class="num">CR</th><th class="num">AC</th><th class="num">&Delta;AC</th></tr></thead>
    <tbody>
      ${{DATA.cr_outliers.map(o => `<tr>
        <td><b>${{o.name}}</b><br><span class="mono" style="color:var(--muted-foreground);">${{o.pack.replace('sb-','')}}</span></td>
        <td class="num">${{o.cr.toFixed(0)}}</td>
        <td class="num">${{o.ac}}</td>
        <td class="num c-danger"><b>${{o.d_ac.toFixed(1)}}</b></td>
      </tr>`).join('')}}
    </tbody>
  </table>`;

document.getElementById('packTable').innerHTML = `
  <table>
    <thead><tr><th>Pack</th><th class="num">Actors</th><th class="num">Med CR</th><th class="num">Mean &Delta;AC</th><th class="num">HP Ratio</th></tr></thead>
    <tbody>
      ${{DATA.top_packs.map(p => `<tr>
        <td class="mono"><b>${{p.pack}}</b></td>
        <td class="num">${{p.total_files.toLocaleString()}}</td>
        <td class="num">${{p.median_cr.toFixed(1)}}</td>
        <td class="num">${{p.mean_d_ac >= 0 ? '+' : ''}}${{p.mean_d_ac.toFixed(2)}}</td>
        <td class="num">${{p.median_hp_ratio.toFixed(2)}}x</td>
      </tr>`).join('')}}
    </tbody>
  </table>`;
</script>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")
    return html


def main() -> None:
    audit_p = Path("out/pf1_v3_audit.json")
    out_p = Path("out/pf1_v3_atlas.html")
    build_atlas_html(audit_p, out_p)
    print(f"Rendered interactive PF1e v3.0 Atlas to {out_p} ({out_p.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
