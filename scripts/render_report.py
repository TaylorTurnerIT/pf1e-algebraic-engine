#!/usr/bin/env python3
"""Generate a self-contained, theme-aware interactive HTML visualization from out/analysis_summary.json."""
import json
from pathlib import Path

ARCH_META = [
    ("Control / SLA Specialist", "var(--chart-1)"),
    ("Reach / Grapple Bruiser", "var(--chart-2)"),
    ("Apex Flying Boss", "var(--chart-3)"),
    ("Ranged Skirmisher", "var(--chart-4)"),
    ("Agile Low-HP Ambusher", "var(--chart-5)"),
    ("Mindless Tank / Hazard", "var(--chart-6)"),
]

FAMOUS = [
    "Adult Red Dragon",
    "Balor",
    "Aboleth",
    "Pixie",
    "Shadow",
    "Erinyes Devil",
    "Purple Worm",
    "Gelatinous Cube",
]

CALLOUTS = {
    "Ancient White Dragon": (-8, -7, "end"),
    "Kostchtchie": (-8, 12, "end"),
    "Worm That Walks": (8, -5, "start"),
    "Carnivorous Blob": (8, -6, "start"),
    "Shadow": (8, 4, "start"),
    "Gelatinous Cube": (-8, 4, "end"),
    "Pixie": (-8, 3, "end"),
}

def main():
    data = json.loads(Path("out/analysis_summary.json").read_text())

    # Prepare compact creature payload for scatter
    pts = []
    by_name = {}
    for c in data["creatures"]:
        p = {
            "n": c["name"],
            "cr": c["cr"],
            "t": c["type"],
            "d": c["def_idx"],
            "o": c["off_idx"],
            "idx": c["total_stat_idx"],
            "hp": c["hp_ratio"],
            "ac": c["d_ac"],
            "atk": c["d_atk"],
            "dpr": c["best_dpr"],
            "a": c["dom_arch"],
            "w": c["arch_w"],
            "tags": c["tags"][:5],
        }
        pts.append(p)
        by_name[c["name"]] = p

    # Top negative & positive ability regression bars
    coefs = data["ability_regression"]["coefs"]
    neg_coefs = coefs[:7]
    pos_coefs = list(reversed(coefs[-5:]))
    reg_bars = neg_coefs + pos_coefs

    # Type residuals
    type_res = data["type_residuals"]

    # Famous hybrids
    hybrids = [by_name[nm] for nm in FAMOUS if nm in by_name]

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
    font-size: 13px;
    line-height: 1.4;
  }}
  .stack {{
    display: flex;
    flex-direction: column;
    gap: 14px;
  }}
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
  .panel-title {{
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.01em;
  }}
  .panel-sub {{
    font-size: 11px;
    color: var(--muted-foreground);
  }}
  .pills {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 10px;
  }}
  .pill {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--secondary);
    color: var(--secondary-foreground, var(--foreground));
    cursor: pointer;
    user-select: none;
    transition: opacity 0.15s ease;
  }}
  .pill.dim {{ opacity: 0.38; }}
  .dot {{
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
    flex-shrink: 0;
  }}
  .scatter-wrap {{
    position: relative;
    width: 100%;
    height: 310px;
  }}
  svg {{
    width: 100%;
    height: 100%;
    display: block;
    overflow: visible;
  }}
  .tooltip {{
    position: absolute;
    pointer-events: none;
    background: var(--popover, var(--card));
    color: var(--popover-foreground, var(--foreground));
    border: 1px solid var(--border);
    border-radius: var(--radius, 8px);
    padding: 8px 10px;
    font-size: 11px;
    max-width: 240px;
    box-shadow: 0 6px 20px rgba(0,0,0,0.28);
    opacity: 0;
    transition: opacity 0.1s ease;
    z-index: 10;
  }}
  .grid-2 {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
  }}
  @media (max-width: 560px) {{
    .grid-2 {{ grid-template-columns: 1fr; }}
  }}
  .bar-list {{
    display: flex;
    flex-direction: column;
    gap: 5px;
  }}
  .bar-row {{
    display: grid;
    grid-template-columns: 134px 1fr 42px;
    align-items: center;
    gap: 7px;
    font-size: 11px;
  }}
  .bar-label {{
    text-align: right;
    color: var(--muted-foreground);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .bar-track {{
    position: relative;
    height: 12px;
    background: var(--secondary);
    border-radius: 3px;
    overflow: hidden;
  }}
  .bar-zero {{
    position: absolute;
    top: 0;
    bottom: 0;
    width: 1px;
    background: var(--border);
  }}
  .bar-fill {{
    position: absolute;
    top: 1px;
    bottom: 1px;
    border-radius: 2px;
  }}
  .bar-val {{
    font-family: var(--font-mono, monospace);
    font-size: 11px;
    text-align: right;
  }}
  .hybrid-list {{
    display: flex;
    flex-direction: column;
    gap: 7px;
  }}
  .hybrid-row {{
    display: grid;
    grid-template-columns: 126px 1fr 174px;
    align-items: center;
    gap: 10px;
    font-size: 11px;
  }}
  @media (max-width: 520px) {{
    .hybrid-row {{ grid-template-columns: 105px 1fr; }}
    .hybrid-desc {{ display: none; }}
  }}
  .hybrid-name {{
    font-weight: 500;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .hybrid-cr {{
    color: var(--muted-foreground);
    font-weight: 400;
    font-size: 10px;
    margin-left: 3px;
  }}
  .stacked-bar {{
    display: flex;
    height: 14px;
    border-radius: 4px;
    overflow: hidden;
    background: var(--secondary);
  }}
  .stacked-seg {{
    height: 100%;
    min-width: 0;
  }}
  .hybrid-desc {{
    font-family: var(--font-mono, monospace);
    font-size: 10px;
    color: var(--muted-foreground);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
</style>
</head>
<body>
<div class="stack">
  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">Bestiary 1–4 CR Residual Map (n = {len(pts)})</div>
      <div class="panel-sub">Offense vs. Defense z-score against Appendix 1 CR Table · Click archetype to filter</div>
    </div>
    <div class="pills" id="pills"></div>
    <div class="scatter-wrap">
      <svg id="scatter" viewBox="0 0 680 310" preserveAspectRatio="xMidYMid meet"></svg>
      <div class="tooltip" id="tip"></div>
    </div>
  </div>

  <div class="grid-2">
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">Mean CR Stat Index by Creature Type</div>
        <div class="panel-sub">Positive = above CR table · Negative = ability-taxed</div>
      </div>
      <div class="bar-list" id="typeBars"></div>
    </div>
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">Implicit Ability CR-Budget Regression</div>
        <div class="panel-sub">Ridge coef on raw stat budget (R² = {data['ability_regression']['r2']:.2f})</div>
      </div>
      <div class="bar-list" id="regBars"></div>
    </div>
  </div>

  <div class="panel">
    <div class="panel-head">
      <div class="panel-title">Convex Archetype Blends (Σ α = 1 → Utility AI Dial Weights)</div>
      <div class="panel-sub">Cutler–Breiman Archetypal Analysis (k = 6, R² = {data['aa_r2']:.2f})</div>
    </div>
    <div class="hybrid-list" id="hybrids"></div>
  </div>
</div>

<script>
const ARCH = {json.dumps([{"name": m[0], "color": m[1], "count": data["archetypes"][i]["dominant_count"]} for i, m in enumerate(ARCH_META)])};
const PTS = {json.dumps(pts)};
const CALLOUTS = {json.dumps(CALLOUTS)};
const TYPE_RES = {json.dumps(type_res)};
const REG_BARS = {json.dumps(reg_bars)};
const HYBRIDS = {json.dumps(hybrids)};

let activeArch = null;

// Pills
const pillsEl = document.getElementById("pills");
ARCH.forEach((a, i) => {{
  const btn = document.createElement("button");
  btn.className = "pill";
  btn.innerHTML = `<span class="dot" style="background:${{a.color}}"></span>${{a.name}} (${{a.count}})`;
  btn.onclick = () => {{
    activeArch = activeArch === i ? null : i;
    renderScatter();
    Array.from(pillsEl.children).forEach((el, idx) => {{
      el.classList.toggle("dim", activeArch !== null && activeArch !== idx);
    }});
  }};
  pillsEl.appendChild(btn);
}});

// Scatter SVG
const svg = document.getElementById("scatter");
const tip = document.getElementById("tip");
const W = 680, H = 310, padL = 44, padR = 16, padT = 16, padB = 32;
const xMin = -3.8, xMax = 2.4, yMin = -3.15, yMax = 2.65;
const sx = v => padL + ((Math.max(xMin, Math.min(xMax, v)) - xMin) / (xMax - xMin)) * (W - padL - padR);
const sy = v => padT + (1 - (Math.max(yMin, Math.min(yMax, v)) - yMin) / (yMax - yMin)) * (H - padT - padB);

function elSvg(tag, attrs, text) {{
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {{}})) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}}

function renderScatter() {{
  svg.innerHTML = "";
  // Gridlines
  [-3, -2, -1, 0, 1, 2].forEach(gx => {{
    const x = sx(gx);
    svg.appendChild(elSvg("line", {{
      x1: x, y1: padT, x2: x, y2: H - padB,
      stroke: "var(--border)", "stroke-width": gx === 0 ? 1.4 : 0.7,
      "stroke-dasharray": gx === 0 ? "4 3" : "none", opacity: gx === 0 ? 0.9 : 0.45
    }}));
    svg.appendChild(elSvg("text", {{
      x, y: H - padB + 14, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10
    }}, gx > 0 ? `+${{gx}}` : `${{gx}}`));
  }});
  [-2, -1, 0, 1, 2].forEach(gy => {{
    const y = sy(gy);
    svg.appendChild(elSvg("line", {{
      x1: padL, y1: y, x2: W - padR, y2: y,
      stroke: "var(--border)", "stroke-width": gy === 0 ? 1.4 : 0.7,
      "stroke-dasharray": gy === 0 ? "4 3" : "none", opacity: gy === 0 ? 0.9 : 0.45
    }}));
    svg.appendChild(elSvg("text", {{
      x: padL - 7, y: y + 3, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 10
    }}, gy > 0 ? `+${{gy}}` : `${{gy}}`));
  }});

  // Quadrant hints
  svg.appendChild(elSvg("text", {{ x: W - padR - 4, y: padT + 11, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 10, opacity: 0.75 }}, "Over-statted (Dragons / Bosses)"));
  svg.appendChild(elSvg("text", {{ x: padL + 5, y: H - padB - 6, "text-anchor": "start", fill: "var(--muted-foreground)", "font-size": 10, opacity: 0.75 }}, "Ability-carried (Oozes / Incorporeal / Casters)"));

  // Axis titles
  svg.appendChild(elSvg("text", {{ x: (padL + W - padR) / 2, y: H - 2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10.5 }}, "Defense Residual Index (HP, AC, Saves vs. CR Table)"));
  svg.appendChild(elSvg("text", {{
    x: 11, y: (padT + H - padB) / 2, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 10.5,
    transform: `rotate(-90 11 ${{(padT + H - padB) / 2}})`
  }}, "Offense Residual Index"));

  // Points
  PTS.forEach(p => {{
    const isHit = activeArch === null || p.a === activeArch;
    const isCall = Boolean(CALLOUTS[p.n]);
    const c = elSvg("circle", {{
      cx: sx(p.d), cy: sy(p.o),
      r: isCall ? 4.4 : 2.9,
      fill: ARCH[p.a].color,
      stroke: isCall ? "var(--foreground)" : "none",
      "stroke-width": isCall ? 1.1 : 0,
      opacity: isHit ? (isCall ? 1 : 0.76) : 0.08
    }});
    c.style.cursor = "pointer";
    c.addEventListener("mouseenter", ev => {{
      const blend = p.w.map((v, k) => v >= 0.12 ? `${{ARCH[k].name.split(" ")[0]}} ${{(v*100).toFixed(0)}}%` : null).filter(Boolean).join(" · ");
      tip.innerHTML = `<strong>${{p.n}}</strong> (CR ${{p.cr}}, ${{p.t}})<br>HP ${{(p.hp>=0?'+':'')+(p.hp*100).toFixed(0)}}% · AC ${{p.ac>=0?'+':''}}${{p.ac}} · Atk ${{p.atk>=0?'+':''}}${{p.atk}} · DPR ${{p.dpr}}<br><span style="color:var(--muted-foreground)">${{blend}}</span>`;
      const rect = svg.parentElement.getBoundingClientRect();
      const left = Math.min(rect.width - 230, Math.max(8, ev.clientX - rect.left + 10));
      const top = Math.min(rect.height - 76, Math.max(8, ev.clientY - rect.top - 10));
      tip.style.left = left + "px";
      tip.style.top = top + "px";
      tip.style.opacity = "1";
    }});
    c.addEventListener("mouseleave", () => {{ tip.style.opacity = "0"; }});
    svg.appendChild(c);
  }});

  // Callout labels
  PTS.forEach(p => {{
    if (!CALLOUTS[p.n]) return;
    if (activeArch !== null && p.a !== activeArch) return;
    const [dx, dy, anchor] = CALLOUTS[p.n];
    svg.appendChild(elSvg("text", {{
      x: sx(p.d) + dx, y: sy(p.o) + dy,
      "text-anchor": anchor, fill: "var(--foreground)",
      stroke: "var(--card)", "stroke-width": 3.2, "paint-order": "stroke",
      "font-size": 10.5, "font-weight": 500
    }}, p.n));
  }});
}}
renderScatter();

// Diverging horizontal bar helper
function renderDiverging(containerId, rows, labelFn, valFn, maxAbs) {{
  const root = document.getElementById(containerId);
  const zeroPct = 50;
  rows.forEach(r => {{
    const val = valFn(r);
    const pct = Math.min(48, (Math.abs(val) / maxAbs) * 48);
    const left = val >= 0 ? zeroPct : zeroPct - pct;
    const color = val >= 0 ? "var(--chart-2)" : "var(--chart-5)";
    const row = document.createElement("div");
    row.className = "bar-row";
    row.innerHTML = `
      <div class="bar-label" title="${{labelFn(r)}}">${{labelFn(r)}}</div>
      <div class="bar-track">
        <div class="bar-zero" style="left:${{zeroPct}}%"></div>
        <div class="bar-fill" style="left:${{left}}%;width:${{pct}}%;background:${{color}}"></div>
      </div>
      <div class="bar-val" style="color:${{val >= 0 ? 'var(--foreground)' : 'var(--muted-foreground)'}}">${{val >= 0 ? '+' : ''}}${{val.toFixed(2)}}</div>
    `;
    root.appendChild(row);
  }});
}}

const TAG_LABELS = {{
  reach_gt_5: "reach > 5 ft",
  sla_heavy: "SLA heavy (3+)",
  drain_or_level: "ability/energy drain",
  poison_disease: "poison / disease",
  breath_or_aoe: "breath / AoE",
  swim_or_aquatic: "swim / aquatic",
}};
renderDiverging("typeBars", TYPE_RES, r => `${{r.type}} (${{r.n}})`, r => r.mean_total, 1.05);
renderDiverging("regBars", REG_BARS, r => TAG_LABELS[r.tag] || r.tag.replace(/_/g, " "), r => r.coef, 0.55);

// Hybrid stacked bars
const hybEl = document.getElementById("hybrids");
HYBRIDS.forEach(h => {{
  const row = document.createElement("div");
  row.className = "hybrid-row";
  const segs = h.w.map((v, k) => v > 0.01 ? `<div class="stacked-seg" style="width:${{(v*100).toFixed(1)}}%;background:${{ARCH[k].color}}" title="${{ARCH[k].name}}: ${{(v*100).toFixed(0)}}%"></div>` : "").join("");
  const top2 = h.w.map((v, k) => [v, k]).sort((a,b) => b[0]-a[0]).filter(x => x[0] >= 0.15).slice(0, 2)
    .map(([v, k]) => `${{ARCH[k].name.split(" ")[0]}} ${{(v*100).toFixed(0)}}%`).join(" + ");
  row.innerHTML = `
    <div class="hybrid-name">${{h.n}}<span class="hybrid-cr">CR ${{h.cr}}</span></div>
    <div class="stacked-bar">${{segs}}</div>
    <div class="hybrid-desc">${{top2}}</div>
  `;
  hybEl.appendChild(row);
}});
</script>
</body>
</html>
"""
    Path("out/bestiary_audit.html").write_text(html)
    print("Wrote out/bestiary_audit.html")

if __name__ == "__main__":
    main()
