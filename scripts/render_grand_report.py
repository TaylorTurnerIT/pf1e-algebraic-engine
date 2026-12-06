#!/usr/bin/env python3
"""Render unified interactive HTML dashboard for the Grand Showdown + Exp 4 Empirical CR Calibration."""
import json
from pathlib import Path

MODEL_COLORS = {
    "CMA-Minimax": "var(--chart-2)",
    "Squad-HTN": "var(--chart-1)",
    "Minimax-2Ply": "var(--chart-3)",
    "CMA-Lore-Utility": "var(--chart-6)",
    "Role-MAP-Elites": "var(--chart-4)",
    "Squad-Utility": "var(--primary)",
    "Hand-Utility": "var(--chart-5)",
    "Greedy-DPR": "var(--muted-foreground)",
}

SHORT = {
    "CMA-Minimax": "CMA-MM",
    "Squad-HTN": "Sq-HTN",
    "Minimax-2Ply": "Minimax",
    "CMA-Lore-Utility": "CMA-Util",
    "Role-MAP-Elites": "Role-ME",
    "Squad-Utility": "Squad",
    "Hand-Utility": "Hand",
    "Greedy-DPR": "Greedy",
}

ARCH_COLORS = [
    "var(--chart-1)", "var(--chart-2)", "var(--chart-3)",
    "var(--chart-4)", "var(--chart-5)", "var(--chart-6)",
]

def main():
    gs = json.loads(Path("out/grand_showdown.json").read_text())
    e4 = json.loads(Path("out/exp4_empirical_cr.json").read_text())

    # Prepare Exp 4 scatter points (total_stat_idx vs minimax cr_discrepancy)
    cr_pts = []
    for c in e4["creatures"]:
        cr_pts.append({
            "n": c["name"],
            "cr": c["printed_cr"],
            "emp": c["minimax"]["empirical_cr"],
            "disc": c["minimax"]["cr_discrepancy"],
            "tpk": c["minimax"]["tpk_rate"],
            "sidx": c["total_stat_idx"],
            "a": c["dom_arch"],
            "an": c["arch_name"],
        })

    gainers = e4["top_tactical_gainers_minimax"][:10]
    corr_r = e4["correlations_inverse_calibrated"]["minimax"]["total_stat_idx"]["pearson_r"]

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
  .grid-2 {{ display: grid; grid-template-columns: 1.15fr 0.85fr; gap: 14px; }}
  @media (max-width: 580px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  .pareto-box {{ position: relative; width: 100%; height: 245px; }}
  .cr-box {{ position: relative; width: 100%; height: 255px; }}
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
  .hm-wrap {{ overflow-x: auto; }}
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
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  table.hm th.row-hdr {{
    text-align: right;
    padding-right: 6px;
    color: var(--foreground);
    width: 106px;
    font-size: 10.5px;
  }}
  table.hm td {{
    text-align: center;
    padding: 5px 2px;
    border-radius: 4px;
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
  }}
  table.hm td.diag {{ background: var(--secondary); color: var(--muted-foreground); opacity: 0.4; }}
  table.hm td.avg-col {{ font-weight: 600; background: var(--secondary); }}
  .gainer-list {{ display: flex; flex-direction: column; gap: 6px; }}
  .gainer-row {{
    display: grid;
    grid-template-columns: 114px 1fr 48px;
    align-items: center;
    gap: 6px;
    font-size: 11px;
  }}
  .g-name {{
    text-align: right;
    color: var(--foreground);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 10.5px;
  }}
  .g-track {{
    position: relative;
    height: 12px;
    background: var(--secondary);
    border-radius: 3px;
    overflow: hidden;
  }}
  .g-fill {{
    position: absolute;
    left: 0; top: 1px; bottom: 1px;
    border-radius: 2px;
    background: var(--chart-3);
  }}
  .g-val {{
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
    text-align: right;
    color: var(--foreground);
  }}
</style>
</head>
<body>
<div class="stack">
  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">Grand Showdown: Win Rate vs. Lore Fidelity (2,016 Held-Out Unseen Bestiary Battles)</div>
      <div class="panel-sub">Dot size = ms/turn latency · CMA-Minimax (100% Nash LP) and Squad-HTN dethrone Minimax-2Ply on all axes</div>
    </div>
    <div class="pareto-box">
      <svg id="pareto" viewBox="0 0 680 245" preserveAspectRatio="xMidYMid meet"></svg>
      <div class="tooltip" id="tipPareto"></div>
    </div>
  </div>

  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">8×8 Grand Showdown Win Matrix (Row Win % vs. Column, 72 Mirrored Games / Pair)</div>
      <div class="panel-sub">Exact LP Nash Equilibrium = 100% CMA-Minimax · Hover cells for HP margin</div>
    </div>
    <div class="hm-wrap"><table class="hm" id="hmTable"></table></div>
  </div>

  <div class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">Empirical CR vs. Appendix 1 Stat Residuals (n = 264)</div>
        <div class="panel-sub">9,504 fights vs Lv 6 Party · Minimax r = +{corr_r:.2f}</div>
      </div>
      <div class="cr-box">
        <svg id="crScatter" viewBox="0 0 385 255" preserveAspectRatio="xMidYMid meet"></svg>
        <div class="tooltip" id="tipCr"></div>
      </div>
    </div>
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">Biggest Tactical-AI Lethality Spikes</div>
        <div class="panel-sub">Minimax − Greedy lethality vs Lv 6 Party</div>
      </div>
      <div class="gainer-list" id="gainers"></div>
    </div>
  </div>
</div>

<script>
const GS_STATS = {json.dumps(gs["model_stats"])};
const GS_MODELS = {json.dumps(gs["models"])};
const GS_WIN = {json.dumps(gs["win_matrix"])};
const GS_HP = {json.dumps(gs["hp_matrix"])};
const COLORS = {json.dumps(MODEL_COLORS)};
const SHORT = {json.dumps(SHORT)};
const CR_PTS = {json.dumps(cr_pts)};
const ARCH_COLORS = {json.dumps(ARCH_COLORS)};
const GAINERS = {json.dumps(gainers)};

function elSvg(tag, attrs, text) {{
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {{}})) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}}

// 1. Grand Showdown Pareto
(function() {{
  const svg = document.getElementById("pareto");
  const tip = document.getElementById("tipPareto");
  const W = 680, H = 245, pL = 48, pR = 26, pT = 20, pB = 34;
  const xMin = 44, xMax = 99, yMin = 43.5, yMax = 57.5;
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

  // Compute speed-vs-strength frontier line connecting CMA-Lore-Utility -> Squad-HTN -> CMA-Minimax
  const byNm = Object.fromEntries(GS_STATS.map(s => [s.name, s]));
  const chain = ["CMA-Lore-Utility", "Squad-HTN", "CMA-Minimax"].map(k => byNm[k]);
  svg.appendChild(elSvg("path", {{
    d: chain.map((s, i) => `${{i===0?'M':'L'}}${{sx(s.lore.total).toFixed(1)}},${{sy(s.avg_win_rate*100).toFixed(1)}}`).join(" "),
    fill: "none", stroke: "var(--chart-2)", "stroke-width": 1.6, "stroke-dasharray": "4 3", opacity: 0.75
  }}));

  const OFF = {{
    "CMA-Minimax": [-14, -4, "end"],
    "Squad-HTN": [-12, -3, "end"],
    "Minimax-2Ply": [-14, -3, "end"],
    "CMA-Lore-Utility": [10, 4, "start"],
    "Role-MAP-Elites": [-10, 14, "end"],
    "Squad-Utility": [10, 3, "start"],
    "Hand-Utility": [-10, 4, "end"],
    "Greedy-DPR": [10, 4, "start"],
  }};

  GS_STATS.forEach(s => {{
    const cx = sx(s.lore.total);
    const cy = sy(s.avg_win_rate * 100);
    const r = 5.2 + Math.sqrt(s.ms_per_turn) * 8.0;
    const isTop = s.name === "CMA-Minimax" || s.name === "Squad-HTN";
    const circ = elSvg("circle", {{
      cx, cy, r,
      fill: COLORS[s.name], opacity: 0.9,
      stroke: isTop ? "var(--foreground)" : "var(--card)",
      "stroke-width": isTop ? 1.8 : 1.0
    }});
    circ.style.cursor = "pointer";
    circ.addEventListener("mouseenter", ev => {{
      tip.innerHTML = `<strong>${{s.name}}</strong><br>Avg Win: <strong>${{(s.avg_win_rate*100).toFixed(1)}}%</strong> · vs Minimax ${{(s.vs_minimax*100).toFixed(1)}}%<br>Lore: <strong>${{s.lore.total}}/100</strong> · Latency: ${{s.ms_per_turn.toFixed(3)}} ms<br>Nash LP: ${{(s.nash_prob*100).toFixed(0)}}%`;
      const rect = svg.parentElement.getBoundingClientRect();
      tip.style.left = Math.min(rect.width - 220, Math.max(8, ev.clientX - rect.left + 10)) + "px";
      tip.style.top = Math.min(rect.height - 82, Math.max(8, ev.clientY - rect.top - 10)) + "px";
      tip.style.opacity = "1";
    }});
    circ.addEventListener("mouseleave", () => {{ tip.style.opacity = "0"; }});
    svg.appendChild(circ);

    const [dx, dy, anc] = OFF[s.name] || [10, 4, "start"];
    svg.appendChild(elSvg("text", {{
      x: cx + dx, y: cy + dy, "text-anchor": anc,
      fill: "var(--foreground)", stroke: "var(--card)", "stroke-width": 3, "paint-order": "stroke",
      "font-size": 10.5, "font-weight": isTop ? 600 : 500
    }}, `${{s.name}} (${{s.ms_per_turn.toFixed(2)}}ms)`));
  }});
}})();

// 2. 8x8 Heatmap
(function() {{
  const tbl = document.getElementById("hmTable");
  const order = GS_STATS.map((s, i) => [s.avg_win_rate, i]).sort((a,b) => b[0]-a[0]).map(x => x[1]);
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  hr.innerHTML = `<th class="row-hdr">Row vs. Col</th>` + order.map(j => `<th>${{SHORT[GS_MODELS[j]]}}</th>`).join("") + `<th>Avg</th>`;
  thead.appendChild(hr);
  tbl.appendChild(thead);

  const tbody = document.createElement("tbody");
  order.forEach(i => {{
    const tr = document.createElement("tr");
    let rowHtml = `<th class="row-hdr">${{GS_MODELS[i]}}</th>`;
    order.forEach(j => {{
      if (i === j) {{
        rowHtml += `<td class="diag">—</td>`;
      }} else {{
        const w = GS_WIN[i][j], hp = GS_HP[i][j];
        const diff = (w - 0.5) * 100;
        const intensity = Math.min(0.45, Math.abs(diff) / 22.0);
        const bg = diff >= 0
          ? `color-mix(in srgb, var(--chart-2) ${{Math.round(intensity*100)}}%, var(--secondary))`
          : `color-mix(in srgb, var(--chart-5) ${{Math.round(intensity*100)}}%, var(--secondary))`;
        rowHtml += `<td style="background:${{bg}}" title="${{GS_MODELS[i]}} vs ${{GS_MODELS[j]}}: ${{(w*100).toFixed(1)}}% (HP ${{hp>=0?'+':''}}${{(hp*100).toFixed(1)}}%)">${{(w*100).toFixed(1)}}</td>`;
      }}
    }});
    rowHtml += `<td class="avg-col">${{(GS_STATS[i].avg_win_rate*100).toFixed(1)}}%</td>`;
    tr.innerHTML = rowHtml;
    tbody.appendChild(tr);
  }});
  tbl.appendChild(tbody);
}})();

// 3. Exp 4 Empirical CR Discrepancy vs Stat Residual Scatter
(function() {{
  const svg = document.getElementById("crScatter");
  const tip = document.getElementById("tipCr");
  const W = 385, H = 255, pL = 38, pR = 14, pT = 14, pB = 30;
  const xMin = -2.0, xMax = 1.15, yMin = -3.4, yMax = 3.7;
  const sx = v => pL + ((Math.max(xMin, Math.min(xMax, v)) - xMin) / (xMax - xMin)) * (W - pL - pR);
  const sy = v => pT + (1 - (Math.max(yMin, Math.min(yMax, v)) - yMin) / (yMax - yMin)) * (H - pT - pB);

  [-2, -1, 0, 1].forEach(gx => {{
    const x = sx(gx);
    svg.appendChild(elSvg("line", {{ x1: x, y1: pT, x2: x, y2: H - pB, stroke: "var(--border)", "stroke-width": gx===0?1.2:0.6, "stroke-dasharray": gx===0?"3 3":"none", opacity: gx===0?0.85:0.4 }}));
    svg.appendChild(elSvg("text", {{ x, y: H - pB + 13, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 9.5 }}, gx>0?`+${{gx}}`:`${{gx}}`));
  }});
  [-3, -2, -1, 0, 1, 2, 3].forEach(gy => {{
    const y = sy(gy);
    svg.appendChild(elSvg("line", {{ x1: pL, y1: y, x2: W - pR, y2: y, stroke: "var(--border)", "stroke-width": gy===0?1.2:0.6, "stroke-dasharray": gy===0?"3 3":"none", opacity: gy===0?0.85:0.4 }}));
    svg.appendChild(elSvg("text", {{ x: pL - 6, y: y + 3, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 9.5 }}, gy>0?`+${{gy}}`:`${{gy}}`));
  }});
  svg.appendChild(elSvg("text", {{ x: (pL + W - pR)/2, y: H - 2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 9.5 }}, "Appendix 1 Stat Residual Index"));
  svg.appendChild(elSvg("text", {{
    x: 10, y: (pT + H - pB)/2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 9.5,
    transform: `rotate(-90 10 ${{(pT + H - pB)/2}})`
  }}, "Empirical CR − Printed CR"));

  const CALL = {{
    "Large Air Elemental": [-6, 4, "end"],
    "Bralani Azata": [-6, 2, "end"],
    "Ankylosaurus": [-6, 12, "end"],
    "Spectre": [6, 2, "start"],
    "Medusa": [6, -6, "start"],
    "Rot Grub Swarm": [6, 4, "start"],
  }};

  CR_PTS.forEach(p => {{
    const isC = Boolean(CALL[p.n]);
    const c = elSvg("circle", {{
      cx: sx(p.sidx), cy: sy(p.disc),
      r: isC ? 4.0 : 2.5,
      fill: ARCH_COLORS[p.a],
      stroke: isC ? "var(--foreground)" : "none",
      "stroke-width": isC ? 1.1 : 0,
      opacity: isC ? 1.0 : 0.72
    }});
    c.style.cursor = "pointer";
    c.addEventListener("mouseenter", ev => {{
      tip.innerHTML = `<strong>${{p.n}}</strong> (CR ${{p.cr}} → Emp <strong>${{p.emp.toFixed(1)}}</strong>)<br>Discrepancy: ${{p.disc>=0?'+':''}}${{p.disc.toFixed(2)}} · TPK: ${{(p.tpk*100).toFixed(0)}}%<br>Stat Index: ${{p.sidx>=0?'+':''}}${{p.sidx.toFixed(2)}} · ${{p.an}}`;
      const rect = svg.parentElement.getBoundingClientRect();
      tip.style.left = Math.min(rect.width - 210, Math.max(6, ev.clientX - rect.left + 8)) + "px";
      tip.style.top = Math.min(rect.height - 70, Math.max(6, ev.clientY - rect.top - 8)) + "px";
      tip.style.opacity = "1";
    }});
    c.addEventListener("mouseleave", () => {{ tip.style.opacity = "0"; }});
    svg.appendChild(c);
  }});

  CR_PTS.forEach(p => {{
    if (!CALL[p.n]) return;
    const [dx, dy, anc] = CALL[p.n];
    svg.appendChild(elSvg("text", {{
      x: sx(p.sidx) + dx, y: sy(p.disc) + dy, "text-anchor": anc,
      fill: "var(--foreground)", stroke: "var(--card)", "stroke-width": 2.8, "paint-order": "stroke",
      "font-size": 9.5, "font-weight": 500
    }}, p.n));
  }});
}})();

// 4. Tactical-AI Lethality Spikes
(function() {{
  const root = document.getElementById("gainers");
  const maxD = 0.28;
  GAINERS.forEach(g => {{
    const pct = Math.min(100, (g.tactical_delta_minimax / maxD) * 100);
    const row = document.createElement("div");
    row.className = "gainer-row";
    row.title = `${{g.name}} (CR ${{g.printed_cr}}, ${{g.arch_name}}): Greedy TPK ${{(g.greedy_tpk*100).toFixed(0)}}% -> Minimax TPK ${{(g.minimax_tpk*100).toFixed(0)}}%`;
    row.innerHTML = `
      <div class="g-name">${{g.name}}</div>
      <div class="g-track"><div class="g-fill" style="width:${{pct.toFixed(1)}}%"></div></div>
      <div class="g-val">+${{g.tactical_delta_minimax.toFixed(2)}}</div>
    `;
    root.appendChild(row);
  }});
}})();
</script>
</body>
</html>
"""
    Path("out/final_grand_report.html").write_text(html)
    print("Wrote out/final_grand_report.html")

if __name__ == "__main__":
    main()
