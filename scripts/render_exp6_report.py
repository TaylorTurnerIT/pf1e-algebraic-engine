#!/usr/bin/env python3
"""Render unified interactive HTML dashboard for Exp 6A (Exact AoE), 6B (Propagator Knowledge + TMS), and 6C (Rogue Flanking)."""
import json
from pathlib import Path

def main():
    e6 = json.loads(Path("out/exp6_knowledge_and_aoe.json").read_text())
    e6c = json.loads(Path("out/exp6c_flanking.json").read_text())

    aoe_rows = []
    for k, v in e6["exp6a_aoe_geometry"].items():
        short = k.replace("2x ", "").replace("Young ", "Y. ")
        aoe_rows.append({
            "lbl": short,
            "old_m": v["legacy_3x3"]["party_multi_pct"],
            "new_m": v["exact_grid"]["party_multi_pct"],
            "old_ff": v["legacy_3x3"]["party_ff_rate_pct"],
            "new_ff": v["exact_grid"]["party_ff_rate_pct"],
            "emp": v["exact_grid"]["party_empty_sq_pct"],
        })

    flank_rows = []
    for k, v in e6c["cases"].items():
        if "Brain Ooze" in k:
            continue
        short = k.replace("2x ", "").replace("Young ", "Y. ")
        flank_rows.append({
            "lbl": short,
            "old_f": v["old_flank"]["flank_pct_of_melee"],
            "new_f": v["true_pf1_flank"]["flank_pct_of_melee"],
            "old_s": v["old_flank"]["avg_sneak_dmg_per_fight"],
            "new_s": v["true_pf1_flank"]["avg_sneak_dmg_per_fight"],
            "old_w": v["old_flank"]["party_win_pct"],
            "new_w": v["true_pf1_flank"]["party_win_pct"],
        })

    know_rows = []
    for k in ("Brain Ooze", "Will-o'-Wisp", "Young Brine Dragon", "40-Monster CR 5-7 Pool"):
        v = e6["exp6b_value_of_knowledge"][k]
        short = k.replace("Young ", "Y. ").replace("40-Monster CR 5-7 Pool", "40-Mon Pool")
        know_rows.append({
            "lbl": short,
            "blind": v["blind"]["tpk_pct"],
            "roll": v["pf1_roll"]["tpk_pct"],
            "lore": v["full_lore"]["tpk_pct"],
            "omni": v["omniscient"]["tpk_pct"],
            "retr": v["blind"]["avg_tms_retractions"],
        })

    # Curate the sharpest 6 TMS events from the real Brain Ooze seed=12001 trace
    tms_steps = [
        ("R1", "CONTRA", "AC", "Fighter misses on 14 -> contradicts soft prior 'ooze_stereotype' [5, 14] -> TMS RETRACTS prior -> AC ∈ [15, 40]"),
        ("R2", "NARROW", "MaxHP", "Brain Ooze visibly bloodied at 38 cumulative dmg -> MaxHP narrows [65, 130] ⇒ [65, 76]"),
        ("R3", "NARROW", "AC", "Attack hits on 31 -> upper bound locks -> AC narrows [15, 40] ⇒ [15, 31]"),
        ("R4", "CONTRA", "TouchAC", "Wizard ray misses on 14 -> contradicts soft prior 'ooze_stereotype' [5, 12] -> TMS RETRACTS prior -> TouchAC ∈ [15, 40]"),
        ("R4", "NARROW", "MaxHP", "Brain Ooze visibly critical at 70 dmg -> MaxHP snaps [65, 76] ⇒ [71, 76] (true MaxHP = 75)"),
        ("R5", "NARROW", "AC", "Attack misses on 22 -> AC snaps [18, 31] ⇒ [23, 31] (true AC = 23)"),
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
  .grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
  @media (max-width: 580px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  .svg-box {{ width: 100%; height: 185px; }}
  .svg-tall {{ width: 100%; height: 205px; }}
  svg {{ width: 100%; height: 100%; display: block; overflow: visible; }}
  .legend {{
    display: flex;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 6px;
    font-size: 10.5px;
    color: var(--muted-foreground);
  }}
  .leg {{ display: inline-flex; align-items: center; gap: 5px; }}
  .sw {{ width: 9px; height: 9px; border-radius: 2px; display: inline-block; }}
  .tms-list {{ display: flex; flex-direction: column; gap: 6px; }}
  .tms-row {{
    display: grid;
    grid-template-columns: 30px 62px 58px 1fr;
    align-items: baseline;
    gap: 7px;
    padding: 6px 9px;
    border-radius: 6px;
    background: var(--secondary);
    border-left: 3px solid var(--chart-1);
    font-size: 11px;
  }}
  .tms-row.contra {{ border-left-color: var(--chart-5); }}
  .tms-rnd {{ font-family: var(--font-mono, monospace); font-weight: 600; color: var(--muted-foreground); }}
  .tms-badge {{
    font-family: var(--font-mono, monospace);
    font-size: 9.5px;
    font-weight: 600;
    padding: 1px 5px;
    border-radius: 4px;
    text-align: center;
    background: var(--card);
    color: var(--chart-1);
    border: 1px solid var(--border);
  }}
  .tms-row.contra .tms-badge {{ color: var(--chart-5); border-color: var(--chart-5); }}
  .tms-cell {{ font-family: var(--font-mono, monospace); font-weight: 600; font-size: 10.5px; }}
  .tms-txt {{ color: var(--foreground); }}
  .stat-strip {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 8px;
    font-size: 10.5px;
    color: var(--muted-foreground);
  }}
  .chip {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 2px 7px;
  }}
  .chip strong {{ color: var(--foreground); }}
</style>
</head>
<body>
<div class="stack">
  <div class="grid-2">
    <div class="panel">
      <div class="head">
        <div class="title">Exp 6A: Multi-Target AoE Rate</div>
        <div class="sub">Enemy-only 3×3 vs Full-grid zero-FF template</div>
      </div>
      <div class="legend">
        <span class="leg"><span class="sw" style="background:var(--muted-foreground)"></span>Legacy 3×3</span>
        <span class="leg"><span class="sw" style="background:var(--chart-2)"></span>Exact Full-Grid (0.0% FF)</span>
      </div>
      <div class="svg-box"><svg id="aoeChart" viewBox="0 0 320 185" preserveAspectRatio="xMidYMid meet"></svg></div>
      <div class="stat-strip">
        <span class="chip">Friendly Fire: <strong>0.0%</strong> across all 4 cases</span>
        <span class="chip">Empty-Square Casts: <strong>83–99%</strong></span>
      </div>
    </div>

    <div class="panel">
      <div class="head">
        <div class="title">Exp 6C: Rogue Flanking Rate</div>
        <div class="sub">Old 1-hit 2d6 vs True PF1e 3d6 + Delay-for-Flank</div>
      </div>
      <div class="legend">
        <span class="leg"><span class="sw" style="background:var(--muted-foreground)"></span>Old Flanking</span>
        <span class="leg"><span class="sw" style="background:var(--chart-1)"></span>True PF1e + Delay-for-Flank</span>
      </div>
      <div class="svg-box"><svg id="flankChart" viewBox="0 0 320 185" preserveAspectRatio="xMidYMid meet"></svg></div>
      <div class="stat-strip">
        <span class="chip">Brine Dragon Win: <strong>35.7% → 44.3%</strong></span>
        <span class="chip">Sneak Dmg: <strong>2.3×–3.0×</strong></span>
      </div>
    </div>
  </div>

  <div class="panel">
    <div class="head">
      <div class="title">Exp 6B: Value of Knowledge — Party TPK Rate by Knowledge Regime (Lower = Better)</div>
      <div class="sub">Passing Knowledge (DC 10+CR) cuts TPK by 10–13 pp on deceptive monsters; roll propagators recover non-deceptive stats</div>
    </div>
    <div class="legend">
      <span class="leg"><span class="sw" style="background:var(--chart-5)"></span>Blind (Visual Prior Only)</span>
      <span class="leg"><span class="sw" style="background:var(--chart-3)"></span>PF1e Roll (d20+11)</span>
      <span class="leg"><span class="sw" style="background:var(--chart-2)"></span>Full Lore (DC+10)</span>
      <span class="leg"><span class="sw" style="background:var(--chart-1)"></span>Omniscient</span>
    </div>
    <div class="svg-tall"><svg id="knowChart" viewBox="0 0 680 205" preserveAspectRatio="xMidYMid meet"></svg></div>
  </div>

  <div class="panel">
    <div class="head">
      <div class="title">Live Propagator TMS Trace: Blind Party vs. 2× Brain Ooze (Seed 12001)</div>
      <div class="sub">Deceptive visual prior ('ooze_stereotype' AC [5,14], Touch [5,12]) hits contradiction (⊤) and self-corrects</div>
    </div>
    <div class="tms-list" id="tmsList"></div>
  </div>
</div>

<script>
const AOE = {json.dumps(aoe_rows)};
const FLANK = {json.dumps(flank_rows)};
const KNOW = {json.dumps(know_rows)};
const TMS = {json.dumps(tms_steps)};

function elSvg(tag, attrs, text) {{
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {{}})) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}}

function drawPairedBars(svgId, rows, keys, cols, yMax, W, H) {{
  const svg = document.getElementById(svgId);
  const pL = 34, pR = 8, pT = 14, pB = 28;
  const sy = v => pT + (1 - v / yMax) * (H - pT - pB);
  const step = yMax <= 80 ? 20 : 25;
  for (let gy = 0; gy <= yMax; gy += step) {{
    const y = sy(gy);
    svg.appendChild(elSvg("line", {{ x1: pL, y1: y, x2: W - pR, y2: y, stroke: "var(--border)", "stroke-width": 0.6, opacity: 0.45 }}));
    svg.appendChild(elSvg("text", {{ x: pL - 5, y: y + 3, "text-anchor": "end", fill: "var(--muted-foreground)", "font-size": 9 }}, `${{gy}}%`));
  }}
  const nK = keys.length;
  const grpW = (W - pL - pR) / rows.length;
  const barW = Math.min(26, (grpW - 14 - (nK - 1) * 3) / nK);
  rows.forEach((r, idx) => {{
    const totalW = nK * barW + (nK - 1) * 3;
    const gx = pL + idx * grpW + (grpW - totalW) / 2;
    keys.forEach((k, ki) => {{
      const v = r[k];
      const bx = gx + ki * (barW + 3);
      const by = sy(v);
      const bh = Math.max(1.5, sy(0) - by);
      svg.appendChild(elSvg("rect", {{ x: bx, y: by, width: barW, height: bh, rx: 2.5, fill: cols[ki], opacity: ki === 0 && nK === 2 ? 0.65 : 0.92 }}));
      if (nK === 2 ? ki === 1 : (ki === 0 || ki === 2)) {{
        svg.appendChild(elSvg("text", {{ x: bx + barW/2, y: by - 3, "text-anchor": "middle", fill: "var(--foreground)", "font-size": 8.8, "font-weight": 600 }}, `${{Math.round(v)}}%`));
      }}
    }});
    svg.appendChild(elSvg("text", {{ x: pL + idx * grpW + grpW/2, y: H - 8, "text-anchor": "middle", fill: "var(--muted-foreground)", "font-size": 9.5 }}, r.lbl));
  }});
}}

drawPairedBars("aoeChart", AOE, ["old_m", "new_m"], ["var(--muted-foreground)", "var(--chart-2)"], 100, 320, 185);
drawPairedBars("flankChart", FLANK, ["old_f", "new_f"], ["var(--muted-foreground)", "var(--chart-1)"], 100, 320, 185);
drawPairedBars("knowChart", KNOW, ["blind", "roll", "lore", "omni"], ["var(--chart-5)", "var(--chart-3)", "var(--chart-2)", "var(--chart-1)"], 80, 680, 205);

const tmsEl = document.getElementById("tmsList");
TMS.forEach(([rnd, kind, cell, txt]) => {{
  const row = document.createElement("div");
  row.className = "tms-row" + (kind === "CONTRA" ? " contra" : "");
  row.innerHTML = `
    <span class="tms-rnd">${{rnd}}</span>
    <span class="tms-badge">${{kind === "CONTRA" ? "TMS ⊤" : "NARROW"}}</span>
    <span class="tms-cell">${{cell}}</span>
    <span class="tms-txt">${{txt}}</span>
  `;
  tmsEl.appendChild(row);
}});
</script>
</body>
</html>
"""
    Path("out/exp6_report.html").write_text(html)
    print("Wrote out/exp6_report.html")

if __name__ == "__main__":
    main()
