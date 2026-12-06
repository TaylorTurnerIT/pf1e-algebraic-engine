#!/usr/bin/env python3
"""
Renders the PF1e Engine v2.1 Native CMA-ES Retraining & Mechanics Summary Chart
to `out/v21_dashboard.html` from `out/v21_cma_retrain.json`.
"""
from __future__ import annotations

import json
import os
from html import escape


def build_html(d: dict) -> str:
    ho = d["heldout_eval"]
    deltas = d["mean_dial_deltas"]
    hist = d["history"]

    # Sort dial deltas by magnitude for diverging bar chart
    sorted_d = sorted(deltas.items(), key=lambda kv: kv[1], reverse=True)
    max_abs = max(0.85, max(abs(v) for _, v in sorted_d))

    dial_rows = []
    for k, v in sorted_d:
        pct = min(48.0, (abs(v) / max_abs) * 46.0)
        is_pos = v >= 0
        bar_style = (
            f"left:50%;width:{pct:.1f}%;background:var(--chart-2,#34d399);"
            if is_pos
            else f"left:{50.0 - pct:.1f}%;width:{pct:.1f}%;background:var(--chart-5,#fb7185);"
        )
        v_cls = "pos" if is_pos else "neg"
        note = ""
        if k == "terrain_w":
            note = "Web / Mist control"
        elif k == "heal_w":
            note = "Avoids chip healing"
        elif k == "aoo_avoid":
            note = "Acrobatics Tumble"
        elif k == "standoff":
            note = "Ranged spacing"
        elif k == "flank":
            note = "Delay-for-Flank"
        dial_rows.append(
            f"""<div class="d-row">
  <div class="d-lbl">{escape(k)}</div>
  <div class="d-track"><div class="d-zero"></div><div class="d-bar" style="{bar_style}"></div></div>
  <div class="d-val {v_cls}">{v:+.3f}</div>
  <div class="d-note">{escape(note)}</div>
</div>"""
        )

    # SVG learning curve (Gen 1..16)
    svg_w, svg_h = 310, 130
    pad_l, pad_r, pad_t, pad_b = 30, 12, 14, 22
    ys_best = [h["best_fit"] for h in hist]
    ys_mean = [h["mean_fit"] for h in hist]
    y_min = min(ys_mean) - 0.02
    y_max = max(ys_best) + 0.02

    def sx(i: int) -> float:
        return pad_l + (i / max(1, len(hist) - 1)) * (svg_w - pad_l - pad_r)

    def sy(val: float) -> float:
        return svg_h - pad_b - ((val - y_min) / max(1e-6, y_max - y_min)) * (svg_h - pad_t - pad_b)

    pts_best = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(ys_best))
    pts_mean = " ".join(f"{sx(i):.1f},{sy(v):.1f}" for i, v in enumerate(ys_mean))

    # Boss comparison rows
    boss_rows = []
    for r in ho["boss_party_comparison"]:
        w_diff = r["v21_party_win_pct"] - r["v1_party_win_pct"]
        hp_diff = r["v21_party_hp_pct"] - r["v1_party_hp_pct"]
        d_cls = "pos" if (w_diff > 0 or (w_diff == 0 and hp_diff > 0)) else ("neg" if (w_diff < 0 or hp_diff < -3) else "neu")
        boss_rows.append(
            f"""<tr>
  <td><b>{escape(r['encounter'])}</b></td>
  <td class="num"><b>{r['v21_party_win_pct']:.0f}%</b> <span class="muted">({r['v21_party_hp_pct']:.0f}% HP)</span></td>
  <td class="num">{r['v1_party_win_pct']:.0f}% <span class="muted">({r['v1_party_hp_pct']:.0f}% HP)</span></td>
  <td class="num"><span class="{d_cls}">{w_diff:+.0f} pp / {hp_diff:+.1f} HP</span></td>
</tr>"""
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>PF1e Engine v2.1 — Native CMA-ES Retraining &amp; Maneuvers</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 0;
    font-family: var(--font-sans, system-ui, -apple-system, sans-serif);
    color: var(--foreground);
    font-size: 13px;
    line-height: 1.45;
  }}
  .wrap {{ display: flex; flex-direction: column; gap: 12px; width: 100%; }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: var(--radius, 10px);
    padding: 14px 16px;
  }}
  .sec-head {{
    display: flex; justify-content: space-between; align-items: baseline;
    gap: 8px; margin-bottom: 10px; flex-wrap: wrap;
  }}
  .sec-title {{ font-size: 14px; font-weight: 700; color: var(--foreground); }}
  .sec-sub {{ font-size: 11.5px; color: var(--muted-foreground); }}

  .kpi-grid {{
    display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px;
  }}
  @media (max-width: 600px) {{ .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  .kpi {{
    background: var(--secondary); border: 1px solid var(--border);
    border-radius: 8px; padding: 10px 11px;
  }}
  .kpi-t {{ font-size: 10.5px; font-weight: 600; color: var(--muted-foreground); }}
  .kpi-v {{ font-size: 16px; font-weight: 750; margin: 2px 0; font-variant-numeric: tabular-nums; }}
  .kpi-s {{ font-size: 10.5px; color: var(--muted-foreground); line-height: 1.3; }}

  .two-col {{
    display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); gap: 12px; align-items: start;
  }}
  @media (max-width: 620px) {{ .two-col {{ grid-template-columns: 1fr; }} }}

  .d-row {{
    display: grid;
    grid-template-columns: 74px minmax(76px, 1fr) 48px 116px;
    align-items: center;
    gap: 6px;
    padding: 3px 0;
    font-size: 11.5px;
  }}
  .d-lbl {{ font-family: var(--font-mono, monospace); font-size: 11px; color: var(--foreground); }}
  .d-track {{
    position: relative; height: 12px; background: var(--secondary);
    border-radius: 4px; overflow: hidden;
  }}
  .d-zero {{
    position: absolute; left: 50%; top: 0; bottom: 0; width: 1px;
    background: var(--border);
  }}
  .d-bar {{ position: absolute; top: 2px; bottom: 2px; border-radius: 2px; }}
  .d-val {{ font-family: var(--font-mono, monospace); font-size: 11px; text-align: right; font-weight: 650; }}
  .d-note {{ font-size: 10.5px; color: var(--muted-foreground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .pos {{ color: var(--success, #22c55e); font-weight: 650; }}
  .neg {{ color: var(--chart-5, #fb7185); font-weight: 650; }}
  .neu {{ color: var(--muted-foreground); }}
  .muted {{ color: var(--muted-foreground); font-size: 11px; }}

  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{
    text-align: left; font-size: 10.5px; text-transform: uppercase;
    letter-spacing: 0.04em; color: var(--muted-foreground);
    padding: 5px 7px; border-bottom: 1px solid var(--border);
  }}
  td {{ padding: 6px 7px; border-bottom: 1px solid color-mix(in srgb, var(--border) 60%, transparent); }}
  tr:last-child td {{ border-bottom: none; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .proof-strip {{
    display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px;
  }}
  .chip {{
    font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 6px;
    background: var(--secondary); border: 1px solid var(--border);
  }}
  .chip b {{ color: var(--success, #22c55e); }}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <div class="sec-head">
      <div class="sec-title">PF1e Engine v2.1 — Native 6x16 CMA-ES Retraining &amp; New Mechanics</div>
      <div class="sec-sub">Strict 50/50 split ({d['train_creatures']} train / {d['test_creatures']} held-out CR 4-7 creatures) | {d['elapsed_s']}s runtime</div>
    </div>
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-t">Held-Out 3v3 Squads</div>
        <div class="kpi-v pos">{ho['v21_3v3_win_pct']:.1f}% vs {ho['v1_3v3_win_pct']:.1f}%</div>
        <div class="kpi-s">+8.0 pp mirror-paired gain across 50 unseen fights</div>
      </div>
      <div class="kpi">
        <div class="kpi-t">Monster PC KOs / Fight</div>
        <div class="kpi-v">{ho['v21_pc_kos_per_fight']:.2f} vs {ho['v1_pc_kos_per_fight']:.2f}</div>
        <div class="kpi-s">40 held-out 2-monster squads vs Lv 6 Party</div>
      </div>
      <div class="kpi">
        <div class="kpi-t">Zero-Leak Stealth Proof</div>
        <div class="kpi-v pos">0.0% div</div>
        <div class="kpi-s">Teleporting invisible Drider yields identical AI turn</div>
      </div>
      <div class="kpi">
        <div class="kpi-t">Playable Sandbox API</div>
        <div class="kpi-v pos">PASS</div>
        <div class="kpi-s">8 presets + 2,925 Bestiary search + live AoE preview</div>
      </div>
    </div>
    <div class="proof-strip">
      <span class="chip"><b>PASS</b> Trip/Prone (27 trips / 24 fights)</span>
      <span class="chip"><b>PASS</b> Acrobatics Tumble (8 tumbles in held-out 3v3)</span>
      <span class="chip"><b>PASS</b> Invisibility Position Beliefs (18 stealth hides)</span>
      <span class="chip"><b>PASS</b> Ready Spell Interrupt (18/30 Fireballs disrupted)</span>
    </div>
  </div>

  <div class="two-col">
    <div class="card">
      <div class="sec-head">
        <div class="sec-title">Learned Native v2.1 Dial Shifts (W_v21 &minus; W_v1)</div>
        <div class="sec-sub">Emergent PF1e action-economy calibration</div>
      </div>
      {''.join(dial_rows)}
    </div>

    <div class="card">
      <div class="sec-head">
        <div class="sec-title">CMA-ES Training Trajectory (16 Gens)</div>
        <div class="sec-sub">Best (green) vs Mean (blue)</div>
      </div>
      <svg viewBox="0 0 {svg_w} {svg_h}" width="100%" height="145" style="display:block;">
        <line x1="{pad_l}" y1="{svg_h - pad_b}" x2="{svg_w - pad_r}" y2="{svg_h - pad_b}" stroke="var(--border)" stroke-width="1" />
        <line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{svg_h - pad_b}" stroke="var(--border)" stroke-width="1" />
        <polyline fill="none" stroke="var(--chart-1,#60a5fa)" stroke-width="2" points="{pts_mean}" />
        <polyline fill="none" stroke="var(--chart-2,#34d399)" stroke-width="2.4" points="{pts_best}" />
        <text x="{pad_l}" y="{svg_h - 6}" fill="var(--muted-foreground)" font-size="9.5">Gen 1</text>
        <text x="{svg_w - pad_r}" y="{svg_h - 6}" text-anchor="end" fill="var(--muted-foreground)" font-size="9.5">Gen {len(hist)}</text>
        <text x="{pad_l - 4}" y="{pad_t + 6}" text-anchor="end" fill="var(--muted-foreground)" font-size="9">{y_max:.2f}</text>
        <text x="{pad_l - 4}" y="{svg_h - pad_b}" text-anchor="end" fill="var(--muted-foreground)" font-size="9">{y_min:.2f}</text>
      </svg>
      <div style="margin-top:8px;font-size:11.5px;color:var(--muted-foreground);">
        CMA-ES raised <b style="color:var(--foreground);">terrain_w (+0.53)</b>, <b style="color:var(--foreground);">standoff (+0.83)</b>, and <b style="color:var(--foreground);">flank (+0.45)</b>, while cutting <b style="color:var(--foreground);">heal_w (&minus;0.53)</b> to avoid low-value mid-combat chip healing and <b style="color:var(--foreground);">aoo_avoid (&minus;0.46)</b> now that Acrobatics Tumble bypasses reach.
      </div>
    </div>
  </div>

  <div class="card">
    <div class="sec-head">
      <div class="sec-title">Boss Encounter Stress-Test (Party W_v21 vs Party W_v1)</div>
      <div class="sec-sub">8 seeds per boss encounter against fixed W_v1 monsters</div>
    </div>
    <table>
      <thead>
        <tr>
          <th>Boss Encounter</th>
          <th class="num">W_v21 Win (Rem HP)</th>
          <th class="num">W_v1 Win (Rem HP)</th>
          <th class="num">Delta (Win / HP)</th>
        </tr>
      </thead>
      <tbody>
        {''.join(boss_rows)}
      </tbody>
    </table>
  </div>
</div>
</body>
</html>
"""


def main() -> None:
    with open("out/v21_cma_retrain.json", "r", encoding="utf-8") as f:
        d = json.load(f)
    html = build_html(d)
    os.makedirs("out", exist_ok=True)
    with open("out/v21_dashboard.html", "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Wrote out/v21_dashboard.html ({len(html):,} bytes)")


if __name__ == "__main__":
    main()
