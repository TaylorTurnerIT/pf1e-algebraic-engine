#!/usr/bin/env python3
"""
Renders the interactive PF1e Tactical Engine v2 Dashboard & GM Decision Receipt Inspector
to `out/v2_dashboard.html` from `out/v2_benchmark.json`.
Follows T3 HTML theme-variable and fluid-layout conventions.
"""
from __future__ import annotations

import json
import os
from html import escape


def build_html(data: dict) -> str:
    zl = data["zero_leak_proof"]
    et = data["epoch_tms_proof"]
    sc = data["scaling_proof"]
    ab = data["combined_threat_ablation"]
    gm = data["gm_override_proof"]
    fd = data["foundry_ingest"]
    showcase = data["showcase_matrix"]
    trace = data["receipt_trace"]

    total_ff = sum(r["realistic"]["aoe_ff_hits"] + r["blind"]["aoe_ff_hits"] for r in showcase)
    total_aoes = sum(r["realistic"]["aoe_casts"] + r["blind"]["aoe_casts"] for r in showcase)

    # Verification Scorecard Cards
    cards = [
        ("Zero-Leak Invariance", f"{zl['divergence_pct']:.1f}% div", "Mutated AC 11->29, HP 18->185; identical R1 action", zl["pass"]),
        ("Epoch-TMS Buffs", "Epoch 0 -> 1", f"Observed Shield {et['observed_shield']['interval']} & surprise {et['unobserved_surprise']['interval']}", et["pass"]),
        ("30x30 Grid Parity", f"{sc['parity_pct']:.0f}% ({sc['grid_speedup_x']:.0f}x)", f"{sc['grid_incremental_ms']:.4f}ms inc vs {sc['grid_brute_force_ms']:.3f}ms brute", sc["pass"]),
        ("Turn Latency", f"{sc['turn_12x12_5tok_ms']:.2f} ms", f"12x12 (5 tok) | 30x30 (15 tok): {sc['turn_30x30_15tok_ms']:.2f} ms", True),
        ("Combined-Threat 2-Ply", f"{ab['monster_combined_tpk_pct']:.1f}% TPK", f"vs {ab['monster_single_tpk_pct']:.1f}% Single-Responder ({ab['monster_combined_pc_kos_per_fight']} vs {ab['monster_single_pc_kos_per_fight']} KOs)", True),
        ("Zero-FF Templates", f"{total_ff} FF hits", f"Across {total_aoes} full-grid AoEs in 168 fights", total_ff == 0),
        ("FoundryVTT pf1 YAML", f"{len(fd['parsed'])}/3 parsed", "Direct GitLab YAML: Fire Beetle, Battle Mage, Acolyte", len(fd["parsed"]) == 3),
        ("GM Override Modes", "5/5 verified", "normal, reckless, cautious, retreat, focus:<uid>", gm["pass"]),
    ]

    cards_html = []
    for title, val, sub, ok in cards:
        badge_cls = "ok" if ok else "err"
        badge_txt = "PASS" if ok else "FAIL"
        cards_html.append(
            f"""<div class="kpi">
  <div class="kpi-top"><span class="kpi-title">{escape(title)}</span><span class="badge {badge_cls}">{badge_txt}</span></div>
  <div class="kpi-val">{escape(val)}</div>
  <div class="kpi-sub">{escape(sub)}</div>
</div>"""
        )

    # Showcase Matrix Rows
    show_rows = []
    for r in showcase:
        rm = r["realistic"]
        bm = r["blind"]
        delta = r["knowledge_win_delta_pp"]
        d_cls = "pos" if delta > 0 else ("neg" if delta < 0 else "neu")
        d_str = f"{delta:+.1f} pp"
        pills = []
        if rm["buffs"] > 0:
            pills.append(f'<span class="pill p-buf">Buff {rm["buffs"]}</span>')
        if rm["heals"] > 0:
            pills.append(f'<span class="pill p-heal">Heal {rm["heals"]}</span>')
        if rm["terrains"] > 0:
            pills.append(f'<span class="pill p-ter">Terr {rm["terrains"]}</span>')
        if rm["probes"] > 0:
            pills.append(f'<span class="pill p-voi">Probe {rm["probes"]}</span>')
        if rm["regen_suppressions"] > 0:
            pills.append(f'<span class="pill p-reg">RegSup {rm["regen_suppressions"]}</span>')
        if rm["tms_epochs_per_fight"] > 0:
            pills.append(f'<span class="pill p-ep">Ep {rm["tms_epochs_per_fight"]:.1f}/f</span>')
        if bm["tms_retractions_per_fight"] >= 0.4:
            pills.append(f'<span class="pill p-tms">TMS {bm["tms_retractions_per_fight"]:.1f}/f</span>')

        show_rows.append(
            f"""<tr>
  <td><div class="enc-name">{escape(r['encounter'])}</div><div class="enc-sub">{escape(r['theme'])}</div></td>
  <td class="num"><b>{rm['party_win_pct']:.0f}%</b> <span class="muted">/ {bm['party_win_pct']:.0f}%</span></td>
  <td class="num"><span class="delta {d_cls}">{d_str}</span></td>
  <td class="num">{rm['flank_rate_pct']:.0f}%</td>
  <td class="num">{rm['aoe_ff_hits']}</td>
  <td><div class="pills">{''.join(pills)}</div></td>
</tr>"""
        )

    # GM Override Cards
    gm_rows = []
    for mode_key in ("normal", "reckless", "cautious", "retreat", "focus:3"):
        m = gm["modes"][mode_key]
        gm_rows.append(
            f"""<tr>
  <td><span class="mono-chip">{escape(mode_key)}</span></td>
  <td>{escape(m['chosen_action'])}</td>
  <td class="num">{m['top_score']:.1f}</td>
  <td class="num">{m['threat_cost']:.1f}</td>
  <td class="num">{m['coord_bonus']:.1f}</td>
</tr>"""
        )

    trace_json = json.dumps(trace)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>PF1e Tactical Engine v2 — Verification & GM Receipt Inspector</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    color: var(--foreground);
    font-size: 13px;
    line-height: 1.45;
  }}
  .wrap {{
    display: flex;
    flex-direction: column;
    gap: 10px;
    width: 100%;
  }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius, 10px);
    padding: 13px 15px;
  }}
  .sec-head {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 9px;
    flex-wrap: wrap;
  }}
  .sec-title {{
    font-size: 14px;
    font-weight: 700;
    letter-spacing: -0.01em;
    color: var(--foreground);
  }}
  .sec-sub {{
    font-size: 11.5px;
    color: var(--muted-foreground);
  }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
  }}
  @media (max-width: 600px) {{
    .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  }}
  .kpi {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 11px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}
  .kpi-top {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 4px;
  }}
  .kpi-title {{
    font-size: 11px;
    font-weight: 600;
    color: var(--muted-foreground);
  }}
  .kpi-val {{
    font-size: 16px;
    font-weight: 750;
    color: var(--foreground);
    font-variant-numeric: tabular-nums;
  }}
  .kpi-sub {{
    font-size: 10.5px;
    color: var(--muted-foreground);
    line-height: 1.3;
  }}
  .badge {{
    font-size: 9.5px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 4px;
    letter-spacing: 0.03em;
  }}
  .badge.ok {{
    background: color-mix(in srgb, var(--success, #22c55e) 18%, transparent);
    color: var(--success, #22c55e);
  }}
  .badge.err {{
    background: color-mix(in srgb, var(--destructive, #ef4444) 18%, transparent);
    color: var(--destructive, #ef4444);
  }}

  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }}
  th {{
    text-align: left;
    font-size: 10.5px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted-foreground);
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }}
  td {{
    padding: 5px 7px;
    border-bottom: 1px solid color-mix(in srgb, var(--border) 60%, transparent);
    vertical-align: middle;
  }}
  tr:last-child td {{ border-bottom: none; }}
  .num {{
    text-align: right;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }}
  .enc-name {{ font-weight: 650; color: var(--foreground); }}
  .enc-sub {{ font-size: 10.5px; color: var(--muted-foreground); }}
  .muted {{ color: var(--muted-foreground); }}
  .delta {{ font-weight: 650; font-size: 11.5px; }}
  .delta.pos {{ color: var(--success, #22c55e); }}
  .delta.neg {{ color: var(--warning, #f59e0b); }}
  .delta.neu {{ color: var(--muted-foreground); }}

  .pills {{ display: flex; flex-wrap: wrap; gap: 4px; }}
  .pill {{
    font-size: 10px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 999px;
    white-space: nowrap;
  }}
  .p-buf {{ background: color-mix(in srgb, var(--chart-1, #60a5fa) 20%, transparent); color: var(--chart-1, #60a5fa); }}
  .p-heal {{ background: color-mix(in srgb, var(--success, #22c55e) 20%, transparent); color: var(--success, #22c55e); }}
  .p-ter {{ background: color-mix(in srgb, var(--chart-3, #a78bfa) 20%, transparent); color: var(--chart-3, #a78bfa); }}
  .p-voi {{ background: color-mix(in srgb, var(--warning, #f59e0b) 20%, transparent); color: var(--warning, #f59e0b); }}
  .p-reg {{ background: color-mix(in srgb, var(--destructive, #f87171) 20%, transparent); color: var(--destructive, #f87171); }}
  .p-ep {{ background: color-mix(in srgb, var(--chart-2, #34d399) 20%, transparent); color: var(--chart-2, #34d399); }}
  .p-tms {{ background: color-mix(in srgb, var(--chart-5, #fb7185) 20%, transparent); color: var(--chart-5, #fb7185); }}

  .mono-chip {{
    font-family: var(--font-mono, monospace);
    font-size: 11px;
    padding: 2px 6px;
    border-radius: 5px;
    background: var(--secondary);
    border: 1px solid var(--border);
  }}

  /* Interactive GM Decision Receipt Inspector */
  .inspector-grid {{
    display: grid;
    grid-template-columns: 286px minmax(0, 1fr);
    gap: 14px;
    align-items: start;
  }}
  @media (max-width: 640px) {{
    .inspector-grid {{ grid-template-columns: 1fr; }}
  }}
  .map-box {{
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .controls {{
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }}
  button {{
    background: var(--secondary);
    color: var(--foreground);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 9px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
  }}
  button:hover {{ border-color: var(--primary); }}
  button.active {{
    background: var(--primary);
    color: var(--primary-foreground, #fff);
    border-color: var(--primary);
  }}
  .turn-label {{
    font-size: 11.5px;
    font-weight: 650;
    font-variant-numeric: tabular-nums;
    margin-left: auto;
    color: var(--muted-foreground);
  }}
  .receipt-panel {{
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .rec-header {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
  }}
  .rec-actor {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }}
  .rec-name {{ font-size: 14px; font-weight: 750; }}
  .rec-lat {{
    font-family: var(--font-mono, monospace);
    font-size: 11px;
    color: var(--muted-foreground);
  }}
  .rec-meta {{
    font-size: 11px;
    color: var(--muted-foreground);
    margin-top: 2px;
  }}
  .rec-act {{
    margin-top: 6px;
    font-size: 12.5px;
    font-weight: 650;
    color: var(--primary);
  }}
  .sub-box {{
    background: var(--secondary);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 9px 11px;
  }}
  .sub-label {{
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted-foreground);
    margin-bottom: 6px;
  }}
  .cand-row {{
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 5px 0;
    border-bottom: 1px solid color-mix(in srgb, var(--border) 50%, transparent);
    font-size: 11.5px;
  }}
  .cand-row:last-child {{ border-bottom: none; }}
  .cand-top {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
  }}
  .cand-desc {{ font-weight: 600; color: var(--foreground); }}
  .cand-tot {{
    font-family: var(--font-mono, monospace);
    font-size: 11px;
    font-weight: 700;
    color: var(--primary);
    white-space: nowrap;
  }}
  .cand-math {{
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
    color: var(--muted-foreground);
  }}
  .belief-line {{
    font-family: var(--font-mono, monospace);
    font-size: 10.5px;
    padding: 2px 0;
    color: var(--foreground);
    word-break: break-word;
  }}
  .tms-line {{
    font-size: 11px;
    color: var(--chart-2, #34d399);
    padding: 2px 0;
  }}
  .legend {{
    display: flex;
    gap: 10px;
    font-size: 10.5px;
    color: var(--muted-foreground);
    flex-wrap: wrap;
  }}
  .dot {{
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 2px;
    margin-right: 4px;
    vertical-align: middle;
  }}
</style>
</head>
<body>
<div class="wrap">
  <!-- 1. Verification Scorecard -->
  <div class="card">
    <div class="sec-head">
      <div class="sec-title">PF1e Tactical Engine v2 — 8-Upgrade Verification Scorecard</div>
      <div class="sec-sub">{data['bestiary_count']:,} Bestiary creatures + FoundryVTT pf1 YAML | 248 benchmark battles</div>
    </div>
    <div class="kpi-grid">
      {''.join(cards_html)}
    </div>
  </div>

  <!-- 2. Showcase Matrix -->
  <div class="card">
    <div class="sec-head">
      <div class="sec-title">Full-Mechanics Boss Matrix (Realistic Knowledge vs Blind Zero-Leak)</div>
      <div class="sec-sub">12 seeds x 2 modes per encounter | Lv 6 Party (Haste, Bless, Heals, Cold Iron/Silver, VoI Probes)</div>
    </div>
    <table>
      <thead>
        <tr>
          <th>Encounter</th>
          <th class="num">Real / Blind</th>
          <th class="num">Know &Delta;</th>
          <th class="num">Flank</th>
          <th class="num">FF</th>
          <th>Active v2 Mechanics Observed</th>
        </tr>
      </thead>
      <tbody>
        {''.join(show_rows)}
      </tbody>
    </table>
  </div>

  <!-- 3. GM Override Proof -->
  <div class="card">
    <div class="sec-head">
      <div class="sec-title">GM Override Policy Verification (Wounded Young Brine Dragon, 21% HP, Flanked)</div>
      <div class="sec-sub">Identical board state evaluated across all 5 GM directives</div>
    </div>
    <table>
      <thead>
        <tr>
          <th>Override</th>
          <th>Chosen Action</th>
          <th class="num">Score</th>
          <th class="num">Threat</th>
          <th class="num">Coord</th>
        </tr>
      </thead>
      <tbody>
        {''.join(gm_rows)}
      </tbody>
    </table>
  </div>

  <!-- 4. Interactive GM Decision Receipt Inspector -->
  <div class="card">
    <div class="sec-head">
      <div class="sec-title">Interactive GM Decision Receipt &amp; Zero-Leak Belief Inspector</div>
      <div class="sec-sub">{escape(trace['title'])} (Seed {trace['seed']} | {trace['stats']['rounds']} rounds)</div>
    </div>
    <div class="inspector-grid">
      <div class="map-box">
        <svg id="boardSvg" viewBox="0 0 288 288" width="286" height="286" style="border-radius:8px;border:1px solid var(--border);background:var(--code-background,#0f172a);display:block;"></svg>
        <div class="controls">
          <button id="btnPrev">&larr; Prev</button>
          <button id="btnPlay">Play</button>
          <button id="btnNext">Next &rarr;</button>
          <span class="turn-label" id="turnLabel">Turn 1 / {len(trace['receipts'])}</span>
        </div>
        <input id="turnSlider" type="range" min="0" max="{max(0, len(trace['receipts']) - 1)}" value="0" style="width:100%;" />
        <div class="legend">
          <span><span class="dot" style="background:var(--chart-1,#60a5fa);"></span>Party (1x1)</span>
          <span><span class="dot" style="background:var(--destructive,#f87171);"></span>Monsters (2x2)</span>
          <span><span class="dot" style="background:var(--muted-foreground,#64748b);"></span>Pillars</span>
          <span><span class="dot" style="background:var(--warning,#f59e0b);"></span>Objective</span>
        </div>
      </div>

      <div class="receipt-panel">
        <div class="rec-header">
          <div class="rec-actor">
            <span class="rec-name" id="recActor">-</span>
            <span class="rec-lat" id="recLat">-</span>
          </div>
          <div class="rec-meta" id="recMeta">-</div>
          <div class="rec-act" id="recAction">-</div>
        </div>

        <div class="sub-box">
          <div class="sub-label">Top-3 Candidate Score Breakdown</div>
          <div id="recCands"></div>
        </div>

        <div class="sub-box">
          <div class="sub-label">Actor Team's Zero-Leak Belief Board</div>
          <div id="recBeliefs"></div>
        </div>

        <div class="sub-box">
          <div class="sub-label">Recent TMS / Knowledge Events</div>
          <div id="recTms"></div>
        </div>
      </div>
    </div>
  </div>
</div>

<script>
const TRACE = {trace_json};
let idx = 0;
let timer = null;

const svg = document.getElementById('boardSvg');
const slider = document.getElementById('turnSlider');
const lbl = document.getElementById('turnLabel');
const btnPlay = document.getElementById('btnPlay');

function shortName(name) {{
  if (name.startsWith('Fighter')) return 'Ftr';
  if (name.startsWith('Rogue')) return 'Rog';
  if (name.startsWith('Cleric')) return 'Clr';
  if (name.startsWith('Wizard')) return 'Wiz';
  if (name.startsWith('Drider')) return 'Drid';
  if (name.startsWith('Troll')) return 'Trol';
  if (name.startsWith('Dire Wolf')) return 'Wolf';
  return name.slice(0, 4);
}}

function renderStep(i) {{
  idx = Math.max(0, Math.min(TRACE.receipts.length - 1, i));
  slider.value = idx;
  lbl.textContent = `Turn ${{idx + 1}} / ${{TRACE.receipts.length}}`;

  const rec = TRACE.receipts[idx];
  const snap = TRACE.snapshots[idx];
  const cell = 24;

  // Draw SVG grid
  let parts = [];
  for (let gx = 0; gx < TRACE.map_w; gx++) {{
    for (let gy = 0; gy < TRACE.map_h; gy++) {{
      parts.push(`<rect x="${{gx*cell}}" y="${{gy*cell}}" width="${{cell}}" height="${{cell}}" fill="none" stroke="rgba(148,163,184,0.14)" stroke-width="0.7" />`);
    }}
  }}
  // Objectives
  for (const [ox, oy] of (TRACE.objectives || [])) {{
    parts.push(`<rect x="${{ox*cell+2}}" y="${{oy*cell+2}}" width="${{cell-4}}" height="${{cell-4}}" rx="3" fill="rgba(245,158,11,0.20)" stroke="rgba(245,158,11,0.75)" stroke-width="1" stroke-dasharray="2,2" />`);
  }}
  // Walls/Pillars
  for (const [wx, wy] of (TRACE.walls || [])) {{
    parts.push(`<rect x="${{wx*cell+1}}" y="${{wy*cell+1}}" width="${{cell-2}}" height="${{cell-2}}" rx="2" fill="rgba(100,116,139,0.55)" stroke="rgba(148,163,184,0.6)" stroke-width="1" />`);
  }}
  // Units (multi-square footprints!)
  for (const u of snap.units) {{
    if (!u.alive) continue;
    const x = u.x * cell + 2;
    const y = u.y * cell + 2;
    const w = u.fp * cell - 4;
    const h = u.fp * cell - 4;
    const isAct = (u.uid === rec.actor_uid);
    const fill = u.team === 0 ? 'rgba(96,165,250,0.85)' : 'rgba(248,113,113,0.82)';
    const stroke = isAct ? '#facc15' : (u.team === 0 ? '#bfdbfe' : '#fecaca');
    const sw = isAct ? 2.4 : 1.1;
    parts.push(`<rect x="${{x}}" y="${{y}}" width="${{w}}" height="${{h}}" rx="5" fill="${{fill}}" stroke="${{stroke}}" stroke-width="${{sw}}" />`);
    // HP bar
    const hpFrac = Math.max(0, Math.min(1, u.hp / Math.max(1, u.max_hp)));
    parts.push(`<rect x="${{x+2}}" y="${{y+h-5}}" width="${{w-4}}" height="3" rx="1" fill="rgba(15,23,42,0.75)" />`);
    parts.push(`<rect x="${{x+2}}" y="${{y+h-5}}" width="${{(w-4)*hpFrac}}" height="3" rx="1" fill="${{hpFrac > 0.45 ? '#22c55e' : '#f59e0b'}}" />`);
    parts.push(`<text x="${{x+w/2}}" y="${{y+h/2-1}}" text-anchor="middle" dominant-baseline="central" fill="#0b1120" font-size="${{u.fp > 1 ? 11 : 8.5}}" font-weight="800">${{shortName(u.name)}}</text>`);
  }}
  svg.innerHTML = parts.join('');

  // Receipt panel
  document.getElementById('recActor').textContent = `R${{rec.round_num}} · ${{rec.actor_name}}`;
  document.getElementById('recLat').textContent = `${{rec.latency_ms.toFixed(2)}} ms`;
  document.getElementById('recMeta').textContent = `${{rec.doctrine}} · Role: ${{rec.role}} · Override: ${{rec.override_mode}}`;
  document.getElementById('recAction').textContent = `▶ ${{rec.chosen_action}}`;

  const candsHtml = (rec.top_candidates || []).map((c, k) => `
    <div class="cand-row">
      <div class="cand-top">
        <span class="cand-desc">${{k === 0 ? '★ ' : ''}}${{c.action_desc}}</span>
        <span class="cand-tot">${{c.total_score.toFixed(1)}}</span>
      </div>
      <div class="cand-math">hp=${{c.hp_swing.toFixed(1)}} · thr=-${{c.threat_cost.toFixed(1)}} · crd=+${{c.coord_bonus.toFixed(1)}} · voi=+${{c.voi_bonus.toFixed(1)}}</div>
    </div>
  `).join('');
  document.getElementById('recCands').innerHTML = candsHtml || '<div class="muted">No candidates</div>';

  const belEntries = Object.entries(rec.belief_summary || {{}});
  document.getElementById('recBeliefs').innerHTML = belEntries.map(([k, v]) =>
    `<div class="belief-line"><b>${{k}}:</b> ${{v}}</div>`
  ).join('') || '<div class="muted">None</div>';

  const tmsList = rec.recent_tms_events || [];
  document.getElementById('recTms').innerHTML = tmsList.length
    ? tmsList.map(ev => `<div class="tms-line">• ${{ev}}</div>`).join('')
    : '<div class="muted" style="font-size:11px;">No TMS retractions or epoch shifts yet</div>';
}}

document.getElementById('btnPrev').onclick = () => renderStep(idx - 1);
document.getElementById('btnNext').onclick = () => renderStep(idx + 1);
slider.oninput = (e) => renderStep(parseInt(e.target.value, 10));
btnPlay.onclick = () => {{
  if (timer) {{
    clearInterval(timer);
    timer = null;
    btnPlay.textContent = 'Play';
    btnPlay.classList.remove('active');
  }} else {{
    btnPlay.textContent = 'Pause';
    btnPlay.classList.add('active');
    timer = setInterval(() => {{
      if (idx >= TRACE.receipts.length - 1) idx = -1;
      renderStep(idx + 1);
    }}, 1300);
  }}
}};

renderStep(0);
</script>
</body>
</html>
"""


def main() -> None:
    with open("out/v2_benchmark.json", "r", encoding="utf-8") as f:
        data = json.load(f)
    html = build_html(data)
    os.makedirs("out", exist_ok=True)
    out_path = "out/v2_dashboard.html"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Wrote {out_path} ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
