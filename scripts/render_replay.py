#!/usr/bin/env python3
"""Render interactive 10x10 Turn-by-Turn Tactical Grid Replay for 2x Young Brine Dragon vs Lv 6 Party."""
import json
from pathlib import Path

def main():
    d = json.loads(Path("out/brine_dragon_walkthrough.json").read_text())
    replay = d["replay"]
    mat = d["matrix_2x2"]
    pillars = [[3, 3], [3, 6], [6, 3], [6, 6]]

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
  .stack {{ display: flex; flex-direction: column; gap: 12px; }}
  .panel {{
    background: var(--card);
    color: var(--card-foreground);
    border: 1px solid var(--border);
    border-radius: var(--radius, 10px);
    padding: 14px 16px;
  }}
  .head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
  }}
  .title {{ font-size: 13px; font-weight: 600; }}
  .sub {{ font-size: 11px; color: var(--muted-foreground); }}
  .arena-layout {{
    display: grid;
    grid-template-columns: 324px 1fr;
    gap: 14px;
    align-items: start;
  }}
  @media (max-width: 620px) {{
    .arena-layout {{ grid-template-columns: 1fr; }}
  }}
  .grid-box {{
    width: 100%;
    max-width: 324px;
    height: 324px;
    margin: 0 auto;
  }}
  svg {{ width: 100%; height: 100%; display: block; }}
  .controls {{
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    margin-bottom: 10px;
  }}
  button.btn {{
    border: 1px solid var(--border);
    background: var(--secondary);
    color: var(--foreground);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
  }}
  button.btn.primary {{
    background: var(--primary);
    color: var(--primary-foreground, var(--background));
    border-color: var(--primary);
  }}
  button.btn:disabled {{ opacity: 0.4; cursor: default; }}
  .step-badge {{
    margin-left: auto;
    font-family: var(--font-mono, monospace);
    font-size: 11px;
    color: var(--muted-foreground);
  }}
  .turn-card {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 9px 11px;
    margin-bottom: 10px;
    min-height: 74px;
  }}
  .turn-meta {{
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    align-items: center;
    margin-bottom: 4px;
  }}
  .tag {{
    font-family: var(--font-mono, monospace);
    font-size: 10px;
    padding: 1px 6px;
    border-radius: 4px;
    background: var(--card);
    border: 1px solid var(--border);
    color: var(--muted-foreground);
  }}
  .tag.party {{ color: var(--chart-1); border-color: var(--chart-1); }}
  .tag.dragon {{ color: var(--chart-5); border-color: var(--chart-5); }}
  .turn-text {{ font-size: 11.5px; color: var(--foreground); }}
  .roster {{ display: flex; flex-direction: column; gap: 6px; }}
  .u-row {{
    display: grid;
    grid-template-columns: 112px 1fr 48px;
    align-items: center;
    gap: 8px;
    font-size: 11px;
  }}
  .u-row.dead {{ opacity: 0.38; text-decoration: line-through; }}
  .u-name {{ font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .hp-track {{
    height: 10px;
    background: var(--secondary);
    border-radius: 3px;
    overflow: hidden;
    position: relative;
  }}
  .hp-fill {{ height: 100%; border-radius: 3px; transition: width 0.2s ease; }}
  .u-stat {{
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
    text-align: right;
    color: var(--muted-foreground);
  }}
  .pill-mini {{
    font-size: 9px;
    padding: 0 4px;
    border-radius: 3px;
    margin-left: 3px;
    font-weight: 600;
  }}
  .pill-aloft {{ background: var(--chart-3); color: var(--background); }}
  .pill-deb {{ background: var(--chart-4); color: var(--background); }}
  .mat-grid {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 8px;
  }}
  @media (max-width: 560px) {{
    .mat-grid {{ grid-template-columns: repeat(2, 1fr); }}
  }}
  .kpi {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 10px;
  }}
  .kpi-lbl {{ font-size: 10px; color: var(--muted-foreground); margin-bottom: 2px; }}
  .kpi-val {{ font-family: var(--font-mono, monospace); font-size: 12px; font-weight: 600; white-space: nowrap; }}
  .kpi-sub {{ font-size: 10px; color: var(--muted-foreground); margin-top: 2px; }}
</style>
</head>
<body>
<div class="stack">
  <div class="panel">
    <div class="head">
      <div class="title">Perfect-Play Replay: 2× Young Brine Dragon (CR 7) vs. Level 6 Party</div>
      <div class="sub">Both sides run HTN-Minimax-Synergy · Seed {replay['seed']} · Step through all {len(replay['frames']) - 1} turns</div>
    </div>

    <div class="controls">
      <button class="btn" id="btnPrev">◀ Prev</button>
      <button class="btn primary" id="btnPlay">Play</button>
      <button class="btn" id="btnNext">Next ▶</button>
      <button class="btn" id="btnReset">R0</button>
      <button class="btn" data-jump="1">R1</button>
      <button class="btn" data-jump="7">R2</button>
      <button class="btn" data-jump="12">R3</button>
      <button class="btn" data-jump="16">R4</button>
      <button class="btn" data-jump="20">R5</button>
      <span class="step-badge" id="stepLbl">Turn 0 / {len(replay['frames']) - 1}</span>
    </div>

    <div class="arena-layout">
      <div class="grid-box">
        <svg id="board" viewBox="0 0 320 320"></svg>
      </div>
      <div>
        <div class="turn-card">
          <div class="turn-meta" id="turnMeta"></div>
          <div class="turn-text" id="turnText"></div>
        </div>
        <div class="roster" id="roster"></div>
      </div>
    </div>
  </div>

  <div class="panel">
    <div class="head">
      <div class="title">2×2 Skill Matrix (100 Trials / Cell, 400 Battles)</div>
      <div class="sub">How optimal play shifts win rates and stretches average fight length from 4.3 to 6.9 rounds</div>
    </div>
    <div class="mat-grid" id="matGrid"></div>
  </div>
</div>

<script>
const FRAMES = {json.dumps(replay["frames"])};
const PILLARS = {json.dumps(pillars)};
const MAT = {json.dumps(mat)};

let cur = 0;
let timer = null;

const svg = document.getElementById("board");
const stepLbl = document.getElementById("stepLbl");
const turnMeta = document.getElementById("turnMeta");
const turnText = document.getElementById("turnText");
const rosterEl = document.getElementById("roster");
const btnPrev = document.getElementById("btnPrev");
const btnNext = document.getElementById("btnNext");
const btnPlay = document.getElementById("btnPlay");
const btnReset = document.getElementById("btnReset");

function elSvg(tag, attrs, text) {{
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {{}})) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}}

function render() {{
  const fr = FRAMES[cur];
  stepLbl.textContent = `R${{fr.round}} · Step ${{cur}} / ${{FRAMES.length - 1}}`;
  btnPrev.disabled = cur === 0;
  btnNext.disabled = cur === FRAMES.length - 1;

  // Turn card
  const teamCls = fr.team === 0 ? "party" : (fr.team === 1 ? "dragon" : "");
  turnMeta.innerHTML = `
    <span class="tag ${{teamCls}}">${{fr.actor_name}}</span>
    <span class="tag">${{fr.doctrine}}</span>
    <span class="tag">${{fr.role}}</span>
  `;
  turnText.textContent = fr.summary;

  // Board SVG
  svg.innerHTML = "";
  const pad = 16, cell = 28.8;
  // Grid cells
  for (let x = 0; x < 10; x++) {{
    for (let y = 0; y < 10; y++) {{
      const isP = PILLARS.some(p => p[0] === x && p[1] === y);
      svg.appendChild(elSvg("rect", {{
        x: pad + x * cell, y: pad + y * cell, width: cell, height: cell,
        fill: isP ? "var(--border)" : "var(--secondary)",
        stroke: "var(--border)", "stroke-width": 0.8, "stroke-opacity": 0.45,
        rx: isP ? 4 : 2, opacity: isP ? 0.95 : 0.72
      }}));
      if (isP) {{
        svg.appendChild(elSvg("text", {{
          x: pad + (x + 0.5) * cell, y: pad + (y + 0.62) * cell,
          "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 8
        }}, "COV"));
      }}
    }}
  }}
  // Axis coords
  for (let i = 0; i < 10; i++) {{
    svg.appendChild(elSvg("text", {{ x: pad + (i + 0.5) * cell, y: 11, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 8.5 }}, `${{i}}`));
    svg.appendChild(elSvg("text", {{ x: 7, y: pad + (i + 0.62) * cell, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 8.5 }}, `${{i}}`));
  }}

  // AoE blast overlay (3x3)
  if (fr.aoe_center) {{
    const [ax, ay] = fr.aoe_center;
    const x0 = Math.max(0, ax - 1), y0 = Math.max(0, ay - 1);
    const x1 = Math.min(9, ax + 1), y1 = Math.min(9, ay + 1);
    svg.appendChild(elSvg("rect", {{
      x: pad + x0 * cell, y: pad + y0 * cell,
      width: (x1 - x0 + 1) * cell, height: (y1 - y0 + 1) * cell,
      fill: fr.team === 1 ? "var(--chart-5)" : "var(--chart-3)",
      opacity: 0.24, stroke: fr.team === 1 ? "var(--chart-5)" : "var(--chart-3)",
      "stroke-width": 1.6, "stroke-dasharray": "3 2", rx: 4
    }}));
  }}

  // Movement arrow
  if (fr.from_pos && fr.to_pos && (fr.from_pos[0] !== fr.to_pos[0] || fr.from_pos[1] !== fr.to_pos[1])) {{
    const x1 = pad + (fr.from_pos[0] + 0.5) * cell;
    const y1 = pad + (fr.from_pos[1] + 0.5) * cell;
    const x2 = pad + (fr.to_pos[0] + 0.5) * cell;
    const y2 = pad + (fr.to_pos[1] + 0.5) * cell;
    svg.appendChild(elSvg("line", {{
      x1, y1, x2, y2,
      stroke: fr.team === 0 ? "var(--chart-1)" : "var(--chart-5)",
      "stroke-width": 2, "stroke-dasharray": "4 3", opacity: 0.85
    }}));
  }}

  // Attack line to target
  if (fr.target_uid !== -1 && fr.to_pos) {{
    const tgt = fr.units.find(u => u.uid === fr.target_uid);
    if (tgt) {{
      const x1 = pad + (fr.to_pos[0] + 0.5) * cell;
      const y1 = pad + (fr.to_pos[1] + 0.5) * cell;
      const x2 = pad + (tgt.x + 0.5) * cell;
      const y2 = pad + (tgt.y + 0.5) * cell;
      if (Math.hypot(x2 - x1, y2 - y1) > 4) {{
        svg.appendChild(elSvg("line", {{
          x1, y1, x2, y2,
          stroke: fr.action_kind === "control" ? "var(--chart-4)" : "var(--foreground)",
          "stroke-width": 1.6, opacity: 0.75
        }}));
      }}
    }}
  }}

  // Units (stack slight offset if two share aloft tile)
  const tileCount = {{}};
  fr.units.forEach(u => {{
    if (u.hp <= 0) return;
    const key = `${{u.x}},${{u.y}}`;
    const idx = tileCount[key] || 0;
    tileCount[key] = idx + 1;
    const off = idx === 0 ? 0 : (idx === 1 ? 6 : -6);
    const cx = pad + (u.x + 0.5) * cell + off;
    const cy = pad + (u.y + 0.5) * cell - off * 0.5;
    const isAct = u.uid === fr.actor_uid;
    const col = u.team === 0 ? "var(--chart-1)" : "var(--chart-5)";

    if (u.aloft) {{
      svg.appendChild(elSvg("circle", {{
        cx, cy, r: 12.2, fill: "none",
        stroke: "var(--chart-3)", "stroke-width": 1.8, "stroke-dasharray": "3 2"
      }}));
    }}
    if (u.debuff > 0) {{
      svg.appendChild(elSvg("circle", {{
        cx, cy, r: 13.5, fill: "none",
        stroke: "var(--chart-4)", "stroke-width": 1.4
      }}));
    }}
    svg.appendChild(elSvg("circle", {{
      cx, cy, r: 10.2, fill: col,
      stroke: isAct ? "var(--foreground)" : "var(--card)",
      "stroke-width": isAct ? 2.2 : 1.2
    }}));
    svg.appendChild(elSvg("text", {{
      x: cx, y: cy + 3.2, "text-anchor": "middle",
      fill: "var(--background)", "font-size": 8, "font-weight": 700
    }}, u.short));
  }});

  // Roster bars
  rosterEl.innerHTML = "";
  fr.units.forEach(u => {{
    const pct = Math.max(0, (u.hp / u.max_hp) * 100);
    const col = u.team === 0 ? "var(--chart-1)" : "var(--chart-5)";
    const badges = (u.aloft ? `<span class="pill-mini pill-aloft">FLY</span>` : "") + (u.debuff > 0 ? `<span class="pill-mini pill-deb">DEB</span>` : "");
    const row = document.createElement("div");
    row.className = "u-row" + (u.hp <= 0 ? " dead" : "");
    row.innerHTML = `
      <div class="u-name">${{u.name}}${{badges}}</div>
      <div class="hp-track"><div class="hp-fill" style="width:${{pct.toFixed(1)}}%;background:${{col}}"></div></div>
      <div class="u-stat">${{u.hp}}/${{u.max_hp}}</div>
    `;
    rosterEl.appendChild(row);
  }});
}}

btnPrev.onclick = () => {{ if (cur > 0) {{ cur--; render(); }} }};
btnNext.onclick = () => {{ if (cur < FRAMES.length - 1) {{ cur++; render(); }} }};
btnReset.onclick = () => {{ stopPlay(); cur = 0; render(); }};
document.querySelectorAll("button[data-jump]").forEach(b => {{
  b.onclick = () => {{ stopPlay(); cur = Math.min(FRAMES.length - 1, parseInt(b.dataset.jump, 10)); render(); }};
}});
function stopPlay() {{ if (timer) {{ clearInterval(timer); timer = null; btnPlay.textContent = "Play"; }} }}
btnPlay.onclick = () => {{
  if (timer) {{ stopPlay(); return; }}
  if (cur >= FRAMES.length - 1) cur = 0;
  btnPlay.textContent = "Pause";
  timer = setInterval(() => {{
    if (cur < FRAMES.length - 1) {{ cur++; render(); }}
    else {{ stopPlay(); }}
  }}, 1100);
}};

// 2x2 Matrix KPI cards
const CARDS = [
  ["Greedy_Party_vs_Greedy_Dragons", "Greedy vs Greedy"],
  ["Perfect_Party_vs_Greedy_Dragons", "Perfect Party vs Greedy"],
  ["Greedy_Party_vs_Perfect_Dragons", "Greedy Party vs Perfect"],
  ["Perfect_Party_vs_Perfect_Dragons", "Perfect vs Perfect"],
];
const matEl = document.getElementById("matGrid");
CARDS.forEach(([k, lbl]) => {{
  const r = MAT[k];
  const div = document.createElement("div");
  div.className = "kpi";
  div.innerHTML = `
    <div class="kpi-lbl">${{lbl}}</div>
    <div class="kpi-val">${{r.party_win_pct}}% Win · ${{r.tpk_pct}}% TPK</div>
    <div class="kpi-sub">${{r.avg_rounds}} rnds · ${{r.avg_pc_deaths}} KOs</div>
  `;
  matEl.appendChild(div);
}});

// Start on Step 10 (Round 2 turning point: Dragon 1 Aloft + Debuffed breathing on Cleric!) so action overlays are immediately visible
cur = 10;
render();
</script>
</body>
</html>
"""
    Path("out/brine_dragon_replay.html").write_text(html)
    print("Wrote out/brine_dragon_replay.html")

if __name__ == "__main__":
    main()
