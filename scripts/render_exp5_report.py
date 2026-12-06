#!/usr/bin/env python3
"""Render interactive HTML comparison report for Experiment 5 (Squad-HTN + CMA-Minimax Synergy)."""
import json
from pathlib import Path

MODEL_COLORS = {
    "HTN-Minimax-Synergy": "var(--chart-2)",
    "CMA-Minimax": "var(--chart-1)",
    "HTN-Minimax-Firm": "var(--chart-3)",
    "HTN-Minimax-Split": "var(--chart-4)",
    "CMA-Lore-Utility": "var(--chart-6)",
    "HTN-CMA-Fast": "var(--primary)",
    "Squad-HTN": "var(--info, var(--chart-1))",
    "Minimax-2Ply": "var(--chart-5)",
    "Greedy-DPR": "var(--muted-foreground)",
    "Role-MAP-Elites": "var(--warning, var(--chart-3))",
}

def main():
    d = json.loads(Path("out/exp5_squad_htn_minimax.json").read_text())
    e4 = json.loads(Path("out/exp4_empirical_cr.json").read_text())

    stats = d["model_stats"]
    models = d["models"]
    wm = d["win_matrix"]
    hm = d["hp_matrix"]

    # Top-5 submatrix
    top5 = ["HTN-Minimax-Synergy", "CMA-Minimax", "HTN-Minimax-Firm", "Squad-HTN", "Minimax-2Ply"]
    top5_short = ["Synergy", "CMA-MM", "Firm", "Sq-HTN", "Minimax"]
    top5_idx = [models.index(nm) for nm in top5]
    sub_w = [[wm[i][j] for j in top5_idx] for i in top5_idx]
    sub_hp = [[hm[i][j] for j in top5_idx] for i in top5_idx]

    # High-INT ranking (all 10 models)
    hi_int = sorted(
        [{"name": s["name"], "hi": s["hi_int_win_rate"] * 100, "avg": s["avg_win_rate"] * 100, "nash": s["nash_prob"] * 100} for s in stats],
        key=lambda x: -x["hi"],
    )

    # Lv6 Party comparison across CR 4-7 + PC mortality
    g_cr = {str(r["printed_cr"]): r for r in e4["by_printed_cr"]["greedy"]}
    m_cr = {str(r["printed_cr"]): r for r in e4["by_printed_cr"]["minimax"]}
    s_cr = d["lv6_party_benchmark"]["by_cr"]
    cr_comp = [
        {
            "cr": f"CR {c}",
            "greedy": g_cr[c]["tpk_rate"] * 100,
            "minimax": m_cr[c]["tpk_rate"] * 100,
            "synergy": s_cr[c]["tpk"] * 100,
        }
        for c in ("4", "5", "6", "7")
    ]
    pc_names = ["Wizard 6", "Rogue 6", "Cleric 6", "Fighter 6"]
    pc_comp = [
        {
            "pc": p.replace(" 6", ""),
            "greedy": e4["ai_runtime_meta"]["greedy"]["pc_mortality_rates"][p] * 100,
            "minimax": e4["ai_runtime_meta"]["minimax"]["pc_mortality_rates"][p] * 100,
            "synergy": d["lv6_party_benchmark"]["pc_mortality"][p] * 100,
        }
        for p in pc_names
    ]

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    color: var(--foreground);
    font-size: 12.5px;
    line-height: 1.4;
  }}
  .stack {{ display: flex; flex-direction: column; gap: 14px; }}
  .panel {{
    background: var(--card);
    color: var(--card-foreground);
    border: 1px solid var(--border);
    border-radius: var(--radius, 10px);
    padding: 16px;
  }}
  .panel-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
  }}
  .panel-title {{ font-size: 13px; font-weight: 600; }}
  .panel-sub {{ font-size: 11px; color: var(--muted-foreground); }}
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
  @media (max-width: 580px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  .pareto-box {{ position: relative; width: 100%; height: 245px; }}
  .bar-svg-box {{ position: relative; width: 100%; height: 175px; }}
  svg {{ width: 100%; height: 100%; display: block; overflow: visible; }}
  .tooltip {{
    position: absolute;
    pointer-events: none;
    background: var(--popover, var(--card));
    color: var(--popover-foreground, var(--foreground));
    border: 1px solid var(--border);
    border-radius: var(--radius, 8px);
    padding: 7px 9px;
    font-size: 11px;
    max-width: 240px;
    box-shadow: 0 6px 20px rgba(0,0,0,0.3);
    opacity: 0;
    transition: opacity 0.1s ease;
    z-index: 10;
  }}
  .bar-list {{ display: flex; flex-direction: column; gap: 5px; }}
  .bar-row {{
    display: grid;
    grid-template-columns: 126px 1fr 44px;
    align-items: center;
    gap: 7px;
    font-size: 11px;
  }}
  .bar-label {{ text-align: right; color: var(--muted-foreground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 10.5px; }}
  .bar-label.hi {{ color: var(--foreground); font-weight: 600; }}
  .bar-track {{ position: relative; height: 11px; background: var(--secondary); border-radius: 3px; overflow: hidden; }}
  .bar-fill {{ position: absolute; left: 0; top: 1px; bottom: 1px; border-radius: 2px; }}
  .bar-val {{ font-family: var(--font-mono, monospace); font-size: 10.5px; text-align: right; }}
  table.hm {{
    width: 100%;
    border-collapse: separate;
    border-spacing: 3px;
    font-size: 11px;
    table-layout: fixed;
  }}
  table.hm th {{
    font-weight: 500;
    color: var(--muted-foreground);
    padding: 3px 2px;
    text-align: center;
    font-size: 10px;
  }}
  table.hm th.row-hdr {{
    text-align: right;
    padding-right: 6px;
    color: var(--foreground);
    width: 72px;
    font-size: 10.5px;
  }}
  table.hm td {{
    text-align: center;
    padding: 6px 2px;
    border-radius: 4px;
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
  }}
  table.hm td.diag {{ background: var(--secondary); color: var(--muted-foreground); opacity: 0.4; }}
  .nash-note {{
    margin-top: 10px;
    padding: 8px 10px;
    border-radius: 6px;
    background: var(--secondary);
    font-size: 11px;
    color: var(--muted-foreground);
  }}
  .nash-note strong {{ color: var(--foreground); }}
  .legend-row {{
    display: flex;
    gap: 14px;
    flex-wrap: wrap;
    margin-bottom: 6px;
    font-size: 11px;
    color: var(--muted-foreground);
  }}
  .leg-item {{ display: inline-flex; align-items: center; gap: 5px; }}
  .leg-sw {{ width: 9px; height: 9px; border-radius: 2px; display: inline-block; }}
</style>
</head>
<body>
<div class="stack">
  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">10-Model Ablation Showdown: Win Rate vs. Lore Fidelity (3,960 Unseen Battles)</div>
      <div class="panel-sub">Dot size = ms/turn · Dashed line tracks clean progression from Squad-HTN → HTN-Minimax-Synergy (#1 Win &amp; #1 Lore)</div>
    </div>
    <div class="pareto-box">
      <svg id="pareto" viewBox="0 0 680 245" preserveAspectRatio="xMidYMid meet"></svg>
      <div class="tooltip" id="tipPareto"></div>
    </div>
  </div>

  <div class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">High-INT Tactical Squad Win Rate</div>
        <div class="panel-sub">mean_int_tier ≥ 3 (where bipartite LSA coordinates packs)</div>
      </div>
      <div class="bar-list" id="hiBars"></div>
    </div>
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">Top-5 Head-to-Head &amp; Exact Nash Cycle</div>
        <div class="panel-sub">88 mirrored games / pair · Hover for HP diff</div>
      </div>
      <table class="hm" id="subHm"></table>
      <div class="nash-note">
        <strong>10×10 Nash LP Mixture:</strong> CMA-Minimax <strong>42.9%</strong> · HTN-Minimax-Synergy <strong>28.6%</strong> · HTN-Minimax-Firm <strong>28.6%</strong> (3-way cycle: Synergy &gt; CMA-MM &gt; Firm &gt; Synergy).
      </div>
    </div>
  </div>

  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">Level 6 Adventuring Party Stress Test (All 264 CR 4–7 Monsters, 3,168 Battles Each)</div>
      <div class="panel-sub">HTN-Minimax-Synergy beats Minimax-2Ply on TPK rate across every CR tier at 1.7× speed (13.3s vs 22.6s)</div>
    </div>
    <div class="legend-row">
      <span class="leg-item"><span class="leg-sw" style="background:var(--muted-foreground)"></span>Greedy-DPR</span>
      <span class="leg-item"><span class="leg-sw" style="background:var(--chart-3)"></span>Minimax-2Ply</span>
      <span class="leg-item"><span class="leg-sw" style="background:var(--chart-2)"></span>HTN-Minimax-Synergy</span>
    </div>
    <div class="grid-2">
      <div class="bar-svg-box"><svg id="crChart" viewBox="0 0 320 175" preserveAspectRatio="xMidYMid meet"></svg></div>
      <div class="bar-svg-box"><svg id="pcChart" viewBox="0 0 320 175" preserveAspectRatio="xMidYMid meet"></svg></div>
    </div>
  </div>
</div>

<script>
const STATS = {json.dumps(stats)};
const COLORS = {json.dumps(MODEL_COLORS)};
const HI_INT = {json.dumps(hi_int)};
const TOP5 = {json.dumps(top5)};
const TOP5_SHORT = {json.dumps(top5_short)};
const SUB_W = {json.dumps(sub_w)};
const SUB_HP = {json.dumps(sub_hp)};
const CR_COMP = {json.dumps(cr_comp)};
const PC_COMP = {json.dumps(pc_comp)};

function elSvg(tag, attrs, text) {{
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {{}})) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}}

// 1. Pareto Scatter
(function() {{
  const svg = document.getElementById("pareto");
  const tip = document.getElementById("tipPareto");
  const W = 680, H = 245, pL = 48, pR = 26, pT = 18, pB = 34;
  const xMin = 44, xMax = 98, yMin = 44.0, yMax = 57.0;
  const sx = v => pL + ((v - xMin) / (xMax - xMin)) * (W - pL - pR);
  const sy = v => pT + (1 - (v - yMin) / (yMax - yMin)) * (H - pT - pB);

  [50, 60, 70, 80, 90].forEach(gx => {{
    const x = sx(gx);
    svg.appendChild(elSvg("line", {{ x1: x, y1: pT, x2: x, y2: H - pB, stroke: "var(--border)", "stroke-width": 0.7, opacity: 0.45 }}));
    svg.appendChild(elSvg("text", {{ x, y: H - pB + 14, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10 }}, `${{gx}}`));
  }});
  [45, 50, 55].forEach(gy => {{
    const y = sy(gy);
    svg.appendChild(elSvg("line", {{
      x1: pL, y1: y, x2: W - pR, y2: y,
      stroke: "var(--border)", "stroke-width": gy === 50 ? 1.3 : 0.7,
      "stroke-dasharray": gy === 50 ? "4 3" : "none", opacity: gy === 50 ? 0.9 : 0.45
    }}));
    svg.appendChild(elSvg("text", {{ x: pL - 8, y: y + 3, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 10 }}, `${{gy}}%`));
  }});

  svg.appendChild(elSvg("text", {{ x: (pL + W - pR)/2, y: H - 2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10.5 }}, "Archetype & Intelligence Lore Fidelity Score (0–100)"));
  svg.appendChild(elSvg("text", {{
    x: 12, y: (pT + H - pB)/2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10.5,
    transform: `rotate(-90 12 ${{(pT + H - pB)/2}})`
  }}, "Held-Out Avg Win Rate"));

  const byNm = Object.fromEntries(STATS.map(s => [s.name, s]));
  const prog = ["Squad-HTN", "HTN-Minimax-Split", "HTN-Minimax-Firm", "HTN-Minimax-Synergy"].map(k => byNm[k]);
  svg.appendChild(elSvg("path", {{
    d: prog.map((s, i) => `${{i===0?'M':'L'}}${{sx(s.lore.total).toFixed(1)}},${{sy(s.avg_win_rate*100).toFixed(1)}}`).join(" "),
    fill: "none", stroke: "var(--chart-2)", "stroke-width": 1.6, "stroke-dasharray": "4 3", opacity: 0.75
  }}));

  const OFF = {{
    "HTN-Minimax-Synergy": [-14, -4, "end"],
    "CMA-Minimax": [12, 3, "start"],
    "HTN-Minimax-Firm": [-13, 3, "end"],
    "HTN-Minimax-Split": [11, -3, "start"],
    "HTN-CMA-Fast": [10, 11, "start"],
    "CMA-Lore-Utility": [-10, -5, "end"],
    "Squad-HTN": [-10, 13, "end"],
    "Minimax-2Ply": [-14, 3, "end"],
    "Role-MAP-Elites": [9, 6, "start"],
    "Greedy-DPR": [10, 4, "start"],
  }};

  STATS.forEach(s => {{
    const cx = sx(s.lore.total);
    const cy = sy(s.avg_win_rate * 100);
    const r = 5.0 + Math.sqrt(s.ms_per_turn) * 7.5;
    const isChamp = s.name === "HTN-Minimax-Synergy";
    const isNash = s.nash_prob > 0;
    const circ = elSvg("circle", {{
      cx, cy, r,
      fill: COLORS[s.name] || "var(--primary)", opacity: 0.9,
      stroke: isChamp ? "var(--foreground)" : (isNash ? "var(--foreground)" : "var(--card)"),
      "stroke-width": isChamp ? 2.2 : (isNash ? 1.3 : 0.9)
    }});
    circ.style.cursor = "pointer";
    circ.addEventListener("mouseenter", ev => {{
      tip.innerHTML = `<strong>${{s.name}}</strong><br>Avg Win: <strong>${{(s.avg_win_rate*100).toFixed(1)}}%</strong> · Hi-INT: <strong>${{(s.hi_int_win_rate*100).toFixed(1)}}%</strong><br>Lore: <strong>${{s.lore.total}}/100</strong> · Latency: ${{s.ms_per_turn.toFixed(3)}} ms<br>Nash LP: ${{(s.nash_prob*100).toFixed(1)}}%`;
      const rect = svg.parentElement.getBoundingClientRect();
      tip.style.left = Math.min(rect.width - 220, Math.max(8, ev.clientX - rect.left + 10)) + "px";
      tip.style.top = Math.min(rect.height - 82, Math.max(8, ev.clientY - rect.top - 10)) + "px";
      tip.style.opacity = "1";
    }});
    circ.addEventListener("mouseleave", () => {{ tip.style.opacity = "0"; }});
    svg.appendChild(circ);

    const [dx, dy, anc] = OFF[s.name] || [10, 4, "start"];
    const lbl = s.name === "HTN-Minimax-Synergy" ? `HTN-Minimax-Synergy (${{s.ms_per_turn.toFixed(2)}}ms)` : s.name;
    svg.appendChild(elSvg("text", {{
      x: cx + dx, y: cy + dy, "text-anchor": anc,
      fill: "var(--foreground)", stroke: "var(--card)", "stroke-width": 3, "paint-order": "stroke",
      "font-size": isChamp ? 10.5 : 9.8, "font-weight": isChamp ? 600 : 500
    }}, lbl));
  }});
}})();

// 2. High-INT Horizontal Bars
(function() {{
  const root = document.getElementById("hiBars");
  HI_INT.forEach(r => {{
    const pct = Math.min(100, (r.hi / 46.0) * 100);
    const isTop = r.name === "HTN-Minimax-Synergy" || r.name === "HTN-Minimax-Firm";
    const row = document.createElement("div");
    row.className = "bar-row";
    row.innerHTML = `
      <div class="bar-label ${{isTop?'hi':''}}" title="${{r.name}}">${{r.name}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{pct.toFixed(1)}}%;background:${{COLORS[r.name] || 'var(--chart-1)'}}"></div></div>
      <div class="bar-val">${{r.hi.toFixed(1)}}%</div>
    `;
    root.appendChild(row);
  }});
}})();

// 3. Top-5 Submatrix
(function() {{
  const tbl = document.getElementById("subHm");
  const thead = document.createElement("thead");
  thead.innerHTML = `<tr><th class="row-hdr">Row vs Col</th>` + TOP5_SHORT.map(s => `<th>${{s}}</th>`).join("") + `</tr>`;
  tbl.appendChild(thead);
  const tbody = document.createElement("tbody");
  for (let i = 0; i < 5; i++) {{
    const tr = document.createElement("tr");
    let html = `<th class="row-hdr">${{TOP5_SHORT[i]}}</th>`;
    for (let j = 0; j < 5; j++) {{
      if (i === j) {{
        html += `<td class="diag">—</td>`;
      }} else {{
        const w = SUB_W[i][j], hp = SUB_HP[i][j];
        const diff = (w - 0.5) * 100;
        const inten = Math.min(0.45, Math.abs(diff) / 14.0);
        const bg = diff >= 0
          ? `color-mix(in srgb, var(--chart-2) ${{Math.round(inten*100)}}%, var(--secondary))`
          : `color-mix(in srgb, var(--chart-5) ${{Math.round(inten*100)}}%, var(--secondary))`;
        html += `<td style="background:${{bg}}" title="${{TOP5[i]}} vs ${{TOP5[j]}}: ${{(w*100).toFixed(1)}}% (HP ${{hp>=0?'+':''}}${{(hp*100).toFixed(1)}}%)">${{(w*100).toFixed(1)}}</td>`;
      }}
    }}
    tr.innerHTML = html;
    tbody.appendChild(tr);
  }}
  tbl.appendChild(tbody);
}})();

// 4. Grouped Bar Helper for Lv 6 Party Benchmark
function renderGrouped(svgId, rows, labelKey, yMax, titleTxt) {{
  const svg = document.getElementById(svgId);
  const W = 320, H = 175, pL = 34, pR = 8, pT = 20, pB = 26;
  const sy = v => pT + (1 - v / yMax) * (H - pT - pB);
  svg.appendChild(elSvg("text", {{ x: pL, y: 12, fill: "var(--muted-foreground)", "font-size": 10.5, "font-weight": 500 }}, titleTxt));
  const step = yMax <= 50 ? 10 : 20;
  for (let gy = 0; gy <= yMax; gy += step) {{
    const y = sy(gy);
    svg.appendChild(elSvg("line", {{ x1: pL, y1: y, x2: W - pR, y2: y, stroke: "var(--border)", "stroke-width": 0.6, opacity: 0.45 }}));
    svg.appendChild(elSvg("text", {{ x: pL - 5, y: y + 3, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 9 }}, `${{gy}}%`));
  }}
  const grpW = (W - pL - pR) / rows.length;
  const barW = Math.min(16, (grpW - 14) / 3);
  const cols = [["greedy", "var(--muted-foreground)"], ["minimax", "var(--chart-3)"], ["synergy", "var(--chart-2)"]];
  rows.forEach((r, idx) => {{
    const gx = pL + idx * grpW + (grpW - 3 * barW - 4) / 2;
    cols.forEach(([k, col], ci) => {{
      const v = r[k];
      const bx = gx + ci * (barW + 2);
      const by = sy(v);
      const bh = Math.max(1.5, sy(0) - by);
      svg.appendChild(elSvg("rect", {{ x: bx, y: by, width: barW, height: bh, rx: 2, fill: col, opacity: ci===0?0.7:0.92 }}));
      if (ci === 2 && v >= 2.0) {{
        svg.appendChild(elSvg("text", {{ x: bx + barW/2, y: by - 3, "text-anchor": "middle", fill: "var(--foreground)", "font-size": 8.5, "font-weight": 600 }}, `${{v.toFixed(v<10?1:0)}}%`));
      }}
    }});
    svg.appendChild(elSvg("text", {{ x: pL + idx * grpW + grpW/2, y: H - 8, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10 }}, r[labelKey]));
  }});
}}

renderGrouped("crChart", CR_COMP, "cr", 65, "Party TPK Rate by Monster CR");
renderGrouped("pcChart", PC_COMP, "pc", 55, "PC Knockout Rate (All 3,168 Fights)");
</script>
</body>
</html>
"""
    Path("out/exp5_report.html").write_text(html)
    print("Wrote out/exp5_report.html")

if __name__ == "__main__":
    main()
