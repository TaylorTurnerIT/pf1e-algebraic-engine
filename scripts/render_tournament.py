#!/usr/bin/env python3
"""Generate theme-aware interactive HTML visualization from out/tournament_results.json."""
import json
from pathlib import Path

MODEL_COLORS = {
    "Greedy-DPR": "var(--muted-foreground)",
    "Hand-Utility": "var(--chart-4)",
    "CMA-Utility": "var(--chart-2)",
    "MAP-Elites-Utility": "var(--chart-5)",
    "Squad-Utility": "var(--chart-1)",
    "GOAP-2Step": "var(--chart-6)",
    "Cognitive-Hybrid": "var(--chart-3)",
    "Minimax-2Ply": "var(--primary)",
}

SHORT_NAMES = {
    "Greedy-DPR": "Greedy",
    "Hand-Utility": "Hand",
    "CMA-Utility": "CMA-ES",
    "MAP-Elites-Utility": "MAP-El",
    "Squad-Utility": "Squad",
    "GOAP-2Step": "GOAP",
    "Cognitive-Hybrid": "Hybrid",
    "Minimax-2Ply": "Minimax",
}

def main():
    d = json.loads(Path("out/tournament_results.json").read_text())
    stats = d["model_stats"]
    win_mat = d["win_matrix"]
    hp_mat = d["hp_matrix"]
    models = d["models"]
    shifts = sorted(d["cma_dial_shifts"], key=lambda x: x["shift"])
    cma_hist = d["cma_history"]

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
  .chart-box {{ position: relative; width: 100%; height: 245px; }}
  .curve-box {{ position: relative; width: 100%; height: 215px; }}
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
    max-width: 230px;
    box-shadow: 0 6px 20px rgba(0,0,0,0.28);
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
    font-size: 10.5px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  table.hm th.row-hdr {{
    text-align: right;
    padding-right: 6px;
    color: var(--foreground);
    width: 108px;
  }}
  table.hm td {{
    text-align: center;
    padding: 5px 2px;
    border-radius: 4px;
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
    cursor: default;
  }}
  table.hm td.diag {{
    background: var(--secondary);
    color: var(--muted-foreground);
    opacity: 0.45;
  }}
  table.hm td.avg-col {{
    font-weight: 600;
    background: var(--secondary);
    color: var(--foreground);
  }}
  .bar-list {{ display: flex; flex-direction: column; gap: 5px; }}
  .bar-row {{
    display: grid;
    grid-template-columns: 84px 1fr 44px;
    align-items: center;
    gap: 7px;
    font-size: 11px;
  }}
  .bar-label {{ text-align: right; color: var(--muted-foreground); font-family: var(--font-mono, monospace); font-size: 10.5px; }}
  .bar-track {{ position: relative; height: 11px; background: var(--secondary); border-radius: 3px; overflow: hidden; }}
  .bar-zero {{ position: absolute; top: 0; bottom: 0; width: 1px; background: var(--border); }}
  .bar-fill {{ position: absolute; top: 1px; bottom: 1px; border-radius: 2px; }}
  .bar-val {{ font-family: var(--font-mono, monospace); font-size: 10.5px; text-align: right; }}
</style>
</head>
<body>
<div class="stack">
  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">Win Rate vs. Lore Fidelity Pareto Frontier (1,680 Held-Out Unseen Bestiary Battles)</div>
      <div class="panel-sub">Dot size reflects ms/turn latency · Top-right = strong combat AND faithful archetype play</div>
    </div>
    <div class="chart-box">
      <svg id="pareto" viewBox="0 0 680 245" preserveAspectRatio="xMidYMid meet"></svg>
      <div class="tooltip" id="tipPareto"></div>
    </div>
  </div>

  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">8×8 Mirrored Round-Robin Win Matrix (Row Win % vs. Column)</div>
      <div class="panel-sub">60 mirrored games per pair on 133 unseen CR 4–7 monsters · Exact LP Nash equilibrium = 100% Minimax-2Ply</div>
    </div>
    <div class="hm-wrap"><table class="hm" id="hmTable"></table></div>
  </div>

  <div class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">What CMA-ES Learned (Dial Shift vs. Hand)</div>
        <div class="panel-sub">36-param Utility AI evolved on 131 train monsters</div>
      </div>
      <div class="bar-list" id="shiftBars"></div>
    </div>
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">CMA-ES Training Trajectory (30 Gens)</div>
        <div class="panel-sub">Training fitness vs. Greedy + Hand + Squad</div>
      </div>
      <div class="curve-box">
        <svg id="cmaCurve" viewBox="0 0 320 215" preserveAspectRatio="xMidYMid meet"></svg>
      </div>
    </div>
  </div>
</div>

<script>
const STATS = {json.dumps(stats)};
const MODELS = {json.dumps(models)};
const SHORT = {json.dumps(SHORT_NAMES)};
const COLORS = {json.dumps(MODEL_COLORS)};
const WIN_MAT = {json.dumps(win_mat)};
const HP_MAT = {json.dumps(hp_mat)};
const SHIFTS = {json.dumps(shifts)};
const CMA_HIST = {json.dumps(cma_hist)};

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
  const W = 680, H = 245, pL = 50, pR = 24, pT = 18, pB = 34;
  const xMin = 44, xMax = 92, yMin = 43.0, yMax = 57.5;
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

  // Pareto frontier curve between Minimax-2Ply and CMA-Utility
  const mm = STATS.find(s => s.name === "Minimax-2Ply");
  const cma = STATS.find(s => s.name === "CMA-Utility");
  if (mm && cma) {{
    svg.appendChild(elSvg("line", {{
      x1: sx(mm.lore.total), y1: sy(mm.avg_win_rate * 100),
      x2: sx(cma.lore.total), y2: sy(cma.avg_win_rate * 100),
      stroke: "var(--chart-2)", "stroke-width": 1.6, "stroke-dasharray": "4 3", opacity: 0.75
    }}));
  }}

  // Custom label offsets to guarantee zero overlap
  const OFF = {{
    "Greedy-DPR": [10, 4, "start"],
    "MAP-Elites-Utility": [10, 4, "start"],
    "Hand-Utility": [-10, 14, "end"],
    "Cognitive-Hybrid": [-10, 3, "end"],
    "Squad-Utility": [-10, -5, "end"],
    "GOAP-2Step": [12, 5, "start"],
    "CMA-Utility": [2, -13, "middle"],
    "Minimax-2Ply": [-14, 4, "end"],
  }};

  STATS.forEach(s => {{
    const cx = sx(s.lore.total);
    const cy = sy(s.avg_win_rate * 100);
    const r = 5.5 + Math.sqrt(s.ms_per_turn) * 8.5;
    const isPareto = s.name === "CMA-Utility" || s.name === "Minimax-2Ply";
    const circ = elSvg("circle", {{
      cx, cy, r,
      fill: COLORS[s.name],
      opacity: 0.88,
      stroke: isPareto ? "var(--foreground)" : "var(--card)",
      "stroke-width": isPareto ? 1.8 : 1.0
    }});
    circ.style.cursor = "pointer";
    circ.addEventListener("mouseenter", ev => {{
      tip.innerHTML = `<strong>${{s.name}}</strong><br>Avg Win: <strong>${{(s.avg_win_rate*100).toFixed(1)}}%</strong> (vs Greedy ${{(s.vs_greedy*100).toFixed(1)}}%)<br>Lore Fidelity: <strong>${{s.lore.total}}/100</strong><br>Latency: ${{s.ms_per_turn.toFixed(3)}} ms/turn · Nash LP: ${{(s.nash_prob*100).toFixed(0)}}%`;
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
      "font-size": 10.5, "font-weight": isPareto ? 600 : 500
    }}, `${{s.name}} (${{s.ms_per_turn.toFixed(2)}}ms)`));
  }});
}})();

// 2. Heatmap Table
(function() {{
  const tbl = document.getElementById("hmTable");
  // Order by avg win rate descending
  const order = STATS.map((s, i) => [s.avg_win_rate, i]).sort((a,b) => b[0]-a[0]).map(x => x[1]);
  const thead = document.createElement("thead");
  const hr = document.createElement("tr");
  hr.innerHTML = `<th class="row-hdr">Row vs. Col</th>` + order.map(j => `<th>${{SHORT[MODELS[j]]}}</th>`).join("") + `<th>Avg</th>`;
  thead.appendChild(hr);
  tbl.appendChild(thead);

  const tbody = document.createElement("tbody");
  order.forEach(i => {{
    const tr = document.createElement("tr");
    let rowHtml = `<th class="row-hdr">${{MODELS[i]}}</th>`;
    order.forEach(j => {{
      if (i === j) {{
        rowHtml += `<td class="diag">—</td>`;
      }} else {{
        const w = WIN_MAT[i][j];
        const hp = HP_MAT[i][j];
        const diff = (w - 0.5) * 100; // roughly -10 to +10
        const intensity = Math.min(0.42, Math.abs(diff) / 22.0);
        const bg = diff >= 0
          ? `color-mix(in srgb, var(--chart-2) ${{Math.round(intensity*100)}}%, var(--secondary))`
          : `color-mix(in srgb, var(--chart-5) ${{Math.round(intensity*100)}}%, var(--secondary))`;
        rowHtml += `<td style="background:${{bg}}" title="${{MODELS[i]}} vs ${{MODELS[j]}}: ${{(w*100).toFixed(1)}}% (HP diff ${{hp>=0?'+':''}}${{(hp*100).toFixed(1)}}%)">${{(w*100).toFixed(1)}}</td>`;
      }}
    }});
    const avg = STATS[i].avg_win_rate * 100;
    rowHtml += `<td class="avg-col">${{avg.toFixed(1)}}%</td>`;
    tr.innerHTML = rowHtml;
    tbody.appendChild(tr);
  }});
  tbl.appendChild(tbody);
}})();

// 3. CMA Dial Shifts
(function() {{
  const root = document.getElementById("shiftBars");
  const maxAbs = 2.0;
  SHIFTS.forEach(r => {{
    const val = r.shift;
    const pct = Math.min(48, (Math.abs(val) / maxAbs) * 48);
    const left = val >= 0 ? 50 : 50 - pct;
    const color = val >= 0 ? "var(--chart-2)" : "var(--chart-5)";
    const row = document.createElement("div");
    row.className = "bar-row";
    row.innerHTML = `
      <div class="bar-label">${{r.dial}}</div>
      <div class="bar-track">
        <div class="bar-zero" style="left:50%"></div>
        <div class="bar-fill" style="left:${{left}}%;width:${{pct}}%;background:${{color}}"></div>
      </div>
      <div class="bar-val">${{val >= 0 ? '+' : ''}}${{val.toFixed(2)}}</div>
    `;
    root.appendChild(row);
  }});
}})();

// 4. CMA-ES Learning Curve
(function() {{
  const svg = document.getElementById("cmaCurve");
  const W = 320, H = 215, pL = 38, pR = 14, pT = 14, pB = 30;
  const xMin = 0, xMax = CMA_HIST.length - 1, yMin = 0.42, yMax = 0.80;
  const sx = v => pL + ((v - xMin) / (xMax - xMin)) * (W - pL - pR);
  const sy = v => pT + (1 - (v - yMin) / (yMax - yMin)) * (H - pT - pB);

  [0.5, 0.6, 0.7, 0.8].forEach(gy => {{
    const y = sy(gy);
    svg.appendChild(elSvg("line", {{ x1: pL, y1: y, x2: W - pR, y2: y, stroke: "var(--border)", "stroke-width": 0.7, opacity: 0.45 }}));
    svg.appendChild(elSvg("text", {{ x: pL - 6, y: y + 3, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 9.5 }}, gy.toFixed(1)));
  }});
  [0, 10, 20, 29].forEach(gx => {{
    const x = sx(gx);
    svg.appendChild(elSvg("text", {{ x, y: H - pB + 13, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 9.5 }}, `${{gx}}`));
  }});
  svg.appendChild(elSvg("text", {{ x: (pL + W - pR)/2, y: H - 2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10 }}, "CMA-ES Generation"));

  const pathMean = CMA_HIST.map((h, i) => `${{i===0?'M':'L'}}${{sx(i).toFixed(1)}},${{sy(h.mean_fit).toFixed(1)}}`).join(" ");
  const pathBest = CMA_HIST.map((h, i) => `${{i===0?'M':'L'}}${{sx(i).toFixed(1)}},${{sy(h.best_fit).toFixed(1)}}`).join(" ");
  svg.appendChild(elSvg("path", {{ d: pathMean, fill: "none", stroke: "var(--chart-4)", "stroke-width": 1.7, opacity: 0.8 }}));
  svg.appendChild(elSvg("path", {{ d: pathBest, fill: "none", stroke: "var(--chart-2)", "stroke-width": 2.2 }}));

  // Legend
  svg.appendChild(elSvg("line", {{ x1: pL + 6, y1: pT + 6, x2: pL + 22, y2: pT + 6, stroke: "var(--chart-2)", "stroke-width": 2.2 }}));
  svg.appendChild(elSvg("text", {{ x: pL + 26, y: pT + 9, fill: "var(--foreground)", "font-size": 9.5 }}, "Best cand."));
  svg.appendChild(elSvg("line", {{ x1: pL + 92, y1: pT + 6, x2: pL + 108, y2: pT + 6, stroke: "var(--chart-4)", "stroke-width": 1.7 }}));
  svg.appendChild(elSvg("text", {{ x: pL + 112, y: pT + 9, fill: "var(--muted-foreground)", "font-size": 9.5 }}, "Pop mean"));
}})();
</script>
</body>
</html>
"""
    Path("out/tournament_report.html").write_text(html)
    print("Wrote out/tournament_report.html")

if __name__ == "__main__":
    main()
