"""Canonical PF1e Verified Build Inventory manager.

Stores player-viable and legal-RAW-extreme builds in a consistent machine-verifiable
JSON schema under `builds/entries/<build_id>.json`, verifies every build live through
both Z3 (`67` axioms) and Lean 4 `v1.3.0` (`by decide`), and renders synchronized
Markdown character sheets (`builds/sheets/<build_id>.md`), `builds/INDEX.md`, and
`builds/registry.json`.

Usage:
  PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all --render
  PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --list
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import pathlib
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from pf1_sys.build_value_function import (
    evaluate_build_value,
    profile_from_inventory_entry,
)
from pf1_sys.z3_legality_prover import (
    AlchemistBombClaim,
    BuildSpec,
    CombatRoutineClaim,
    CompanionClaim,
    EquipmentClaim,
    InheritedRuleClaim,
    MetamagicClaim,
    PF1Catalog,
    WBL_TABLE,
    verify_build_z3,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILDS_DIR = ROOT / "builds"
ENTRIES_DIR = BUILDS_DIR / "entries"
SHEETS_DIR = BUILDS_DIR / "sheets"
INDEX_PATH = BUILDS_DIR / "INDEX.md"
REGISTRY_PATH = BUILDS_DIR / "registry.json"

SCHEMA_VERSION = "1.0.0"
VALID_CATEGORIES = ("player_viable", "legal_raw_extreme")
DEFAULT_RULESET = "paizo_1pp"
RULESET_LABELS: Dict[str, str] = {
    "paizo_1pp": "1PP",
    "elephant_in_the_room_2021": "EitR 2021 (3PP)",
}

# Standard PF1e ability point-buy cost table (CRB p. 15)
PF1_POINT_BUY_COSTS: Dict[int, int] = {
    7: -4,
    8: -2,
    9: -1,
    10: 0,
    11: 1,
    12: 2,
    13: 3,
    14: 5,
    15: 7,
    16: 10,
    17: 13,
    18: 17,
}

REQUIRED_ENTRY_FIELDS: Tuple[str, ...] = (
    "schema_version",
    "build_id",
    "name",
    "category",
    "role",
    "tags",
    "level",
    "race",
    "alignment",
    "class_levels",
    "base_abilities",
    "level_up_bumps",
    "gear_ability_bonuses",
    "traits",
    "feats_by_level",
    "skill_ranks",
    "items",
    "combat_summary",
    "tactics",
    "raw_notes",
    "original_book_verified",
)


def _ensure_lean_path() -> None:
    elan_bin = os.path.expanduser("~/.elan/bin")
    cur = os.environ.get("PATH", "")
    if elan_bin not in cur.split(":"):
        os.environ["PATH"] = f"{elan_bin}:{cur}"


def _git_head_short() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return out.strip()
    except Exception:
        return "unknown"


def _entry_ruleset(entry: Dict[str, Any]) -> str:
    return str(entry.get("ruleset") or DEFAULT_RULESET)


def _ruleset_label(ruleset: str) -> str:
    return RULESET_LABELS.get(ruleset, ruleset)


def validate_entry_schema(entry: Dict[str, Any]) -> None:
    """Validate a canonical build inventory JSON dictionary."""
    missing = [k for k in REQUIRED_ENTRY_FIELDS if k not in entry]
    if missing:
        raise ValueError(f"Build entry missing required fields: {missing}")
    if entry["category"] not in VALID_CATEGORIES:
        raise ValueError(f"Invalid category {entry['category']!r}; expected {VALID_CATEGORIES}")
    ruleset = _entry_ruleset(entry)
    if ruleset not in RULESET_LABELS:
        raise ValueError(f"Invalid ruleset {ruleset!r}; expected {tuple(RULESET_LABELS.keys())}")
    if entry.get("original_book_verified") is not False:
        raise ValueError("original_book_verified must be boolean false")
    if not isinstance(entry["class_levels"], dict) or not entry["class_levels"]:
        raise ValueError("class_levels must be a non-empty dict")
    if sum(int(v) for v in entry["class_levels"].values()) != int(entry["level"]):
        raise ValueError(
            f"{entry['build_id']}: sum(class_levels) != level ({entry['level']})"
        )
    if not isinstance(entry["feats_by_level"], list):
        raise ValueError("feats_by_level must be a list")
    if not isinstance(entry["items"], list):
        raise ValueError("items must be a list")


def compute_point_buy(
    base_abilities: Dict[str, int],
    racial_bonuses: Optional[Dict[str, int]] = None,
) -> Optional[int]:
    """Compute exact PF1e point-buy cost before racial modifiers, or None if out of 7..18 range."""
    rbon = racial_bonuses or {}
    total = 0
    for ab in ("str", "dex", "con", "int", "wis", "cha"):
        raw = int(base_abilities.get(ab, 10)) - int(rbon.get(ab, 0))
        if raw not in PF1_POINT_BUY_COSTS:
            return None
        total += PF1_POINT_BUY_COSTS[raw]
    return total


def entry_to_build_spec(
    entry: Dict[str, Any],
    *,
    strip_gear_for_amf: bool = False,
) -> BuildSpec:
    """Convert a canonical inventory entry dict into a live Z3/Lean `BuildSpec`."""
    feats: List[str] = []
    pinned: Dict[str, int] = {}
    for row in entry.get("feats_by_level", []):
        fn = str(row["feat"])
        lv = int(row["level"])
        feats.append(fn)
        pinned[fn] = lv

    items: List[EquipmentClaim] = []
    if not strip_gear_for_amf:
        for it in entry.get("items", []):
            items.append(
                EquipmentClaim(
                    name=str(it["name"]),
                    slot=str(it.get("slot", "slotless")),
                    cost_gp=int(it.get("cost_gp", 0)),
                    ability_bonuses={k: int(v) for k, v in (it.get("ability_bonuses") or {}).items()},
                    base_enhancement=int(it.get("base_enhancement", 0)),
                    special_equiv=int(it.get("special_equiv", 0)),
                    special_abilities=list(it.get("special_abilities") or []),
                    armor_weight=it.get("armor_weight"),
                    is_mithral=bool(it.get("is_mithral", False)),
                )
            )

    combat_routine = None
    cr_raw = entry.get("combat_routine")
    if cr_raw and not strip_gear_for_amf:
        combat_routine = CombatRoutineClaim(**cr_raw)

    metamagic_claims = [
        MetamagicClaim(**mc) for mc in (entry.get("metamagic_claims") or [])
    ]

    bomb_claim = None
    if entry.get("alchemist_bomb_claim"):
        bomb_claim = AlchemistBombClaim(**entry["alchemist_bomb_claim"])

    companion_claim = None
    if entry.get("companion"):
        companion_claim = CompanionClaim(**entry["companion"])

    inherited_claim = None
    if entry.get("inherited_rule_claim") and not strip_gear_for_amf:
        inherited_claim = InheritedRuleClaim(**entry["inherited_rule_claim"])

    return BuildSpec(
        name=str(entry["name"]),
        level=int(entry["level"]),
        class_levels={k: int(v) for k, v in entry["class_levels"].items()},
        class_progression=list(entry["class_progression"]) if entry.get("class_progression") else None,
        alignment=str(entry["alignment"]),
        race=str(entry["race"]),
        alternate_racial_traits=list(entry.get("alternate_racial_traits") or []),
        archetypes=list(entry.get("archetypes") or []),
        base_abilities={k: int(v) for k, v in entry["base_abilities"].items()},
        gear_ability_bonuses={} if strip_gear_for_amf else {k: int(v) for k, v in (entry.get("gear_ability_bonuses") or {}).items()},
        inherent_bonuses={} if strip_gear_for_amf else {k: int(v) for k, v in (entry.get("inherent_bonuses") or {}).items()},
        feats=feats,
        pinned_feat_levels=pinned,
        traits=list(entry.get("traits") or []),
        drawbacks=list(entry.get("drawbacks") or []),
        skill_ranks={k: int(v) for k, v in (entry.get("skill_ranks") or {}).items()},
        items=items,
        companion=companion_claim,
        combat_routine=combat_routine,
        metamagic_claims=metamagic_claims,
        alchemist_bomb_claim=bomb_claim,
        inherited_rule_claim=inherited_claim,
        use_fractional_bonuses=bool(entry.get("use_fractional_bonuses", False)),
        single_item_half_wbl_cap=bool(entry.get("single_item_half_wbl_cap", False)),
        use_elephant_in_the_room=(_entry_ruleset(entry) == "elephant_in_the_room_2021"),
    )


def verify_entry(entry: Dict[str, Any], cat: PF1Catalog, *, check_lean: bool = True) -> Dict[str, Any]:
    """Run live Z3 + Lean 4 v1.3.0 + AMF no-gear verification on one inventory entry."""
    _ensure_lean_path()
    validate_entry_schema(entry)
    spec = entry_to_build_spec(entry, strip_gear_for_amf=False)
    res = verify_build_z3(spec, cat, check_lean=check_lean)

    amf_ok: Optional[bool] = None
    if entry.get("check_amf_no_gear", False):
        amf_spec = entry_to_build_spec(entry, strip_gear_for_amf=True)
        amf_res = verify_build_z3(amf_spec, cat, check_lean=check_lean)
        amf_ok = (amf_res.get("status") == "PROVEN_LEGAL") and (
            (not check_lean) or bool(amf_res.get("lean_kernel_verified"))
        )

    wbl_cap = WBL_TABLE.get(int(entry["level"]), 108000)
    total_cost = int(res.get("total_cost_gp", sum(int(i.get("cost_gp", 0)) for i in entry["items"])))
    max_item_cost = max((int(i.get("cost_gp", 0)) for i in entry["items"]), default=0)
    pb = compute_point_buy(entry["base_abilities"], entry.get("racial_ability_bonuses"))

    ver = {
        "ruleset": _entry_ruleset(entry),
        "z3_status": res.get("status"),
        "lean_kernel_verified": bool(res.get("lean_kernel_verified")),
        "lean_error": res.get("lean_error"),
        "amf_no_gear_legal": amf_ok,
        "computed_bab": res.get("computed_bab"),
        "computed_saves": res.get("computed_saves"),
        "total_cost_gp": total_cost,
        "wbl_cap_gp": wbl_cap,
        "max_single_item_gp": max_item_cost,
        "single_item_half_wbl_ok": max_item_cost <= (wbl_cap // 2),
        "point_buy_verified": pb,
        "unsat_axioms": res.get("unsat_axioms") or [],
        "verified_at_commit": _git_head_short(),
        "verified_at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "original_book_verified": False,
    }
    entry["verification"] = ver
    evaluate_entry_value(entry)
    return ver


def evaluate_entry_value(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate a build entry with the 6-axis value function + 3-regime adventuring day audit."""
    profile = profile_from_inventory_entry(entry)
    report = evaluate_build_value(profile)
    audit = report.regime_audit or {}

    def _compact_regime(rk: str) -> Dict[str, Any]:
        r = audit.get(rk) or {}
        return {
            "power_index": r.get("power_index"),
            "balance_band": r.get("balance_band"),
            "effective_dpr": r.get("effective_dpr"),
            "effective_ac": r.get("effective_ac"),
            "effective_miss_chance": r.get("effective_miss_chance"),
            "encounters_dry_of_primary": r.get("encounters_dry_of_primary"),
            "consumable_gp_burned": r.get("consumable_gp_burned"),
            "gp_burn_pct_of_loot": r.get("gp_burn_pct_of_loot"),
        }

    summary = {
        "overall_power_index": report.overall_power_index,
        "balance_band": report.balance_band,
        "short_day_power_index": report.short_day_power_index,
        "normal_day_power_index": report.normal_day_power_index,
        "grueling_crawl_power_index": report.grueling_crawl_power_index,
        "regime_volatility": report.regime_volatility,
        "endurance_archetype": report.endurance_archetype,
        "gm_pacing_diagnosis": audit.get("gm_pacing_diagnosis", ""),
        "regimes": {
            "short_day": _compact_regime("short_day"),
            "normal_day": _compact_regime("normal_day"),
            "grueling_crawl": _compact_regime("grueling_crawl"),
        },
        "axis_scores": {
            "offense": report.offense_axis.score,
            "defense": report.defense_axis.score,
            "saves": report.save_axis.score,
            "action_sustainability": report.action_sustainability_axis.score,
            "economy_leverage": report.economy_leverage_axis.score,
            "versatility_resilience": report.versatility_resilience_axis.score,
        },
        "floor_failures": list(report.floor_failures),
        "ceiling_breakouts": list(report.ceiling_breakouts),
        "benchmark_cr": report.cr_benchmark.level,
        "original_book_verified": False,
    }
    entry["value_evaluation"] = summary
    return summary


def _fmt_class_levels(class_levels: Dict[str, int]) -> str:
    parts = []
    for cid, lvl in class_levels.items():
        clean = cid.replace("class:", "").replace("_", " ").title()
        parts.append(f"{clean} {lvl}")
    return " / ".join(parts)


def _final_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = {k: int(v) for k, v in entry["base_abilities"].items()}
    bumps: Dict[str, int] = {}
    for _, ab in (entry.get("level_up_bumps") or {}).items():
        k = str(ab).lower()
        bumps[k] = bumps.get(k, 0) + 1
    gear = {k: int(v) for k, v in (entry.get("gear_ability_bonuses") or {}).items()}
    inh = {k: int(v) for k, v in (entry.get("inherent_bonuses") or {}).items()}
    return {
        ab: base.get(ab, 10) + bumps.get(ab, 0) + gear.get(ab, 0) + inh.get(ab, 0)
        for ab in ("str", "dex", "con", "int", "wis", "cha")
    }


def render_sheet_markdown(entry: Dict[str, Any]) -> str:
    """Render a consistent human-readable character sheet Markdown file from canonical JSON."""
    ver = entry.get("verification") or {}
    final_ab = _final_abilities(entry)
    cls_str = _fmt_class_levels(entry["class_levels"])
    pb = ver.get("point_buy_verified")
    pb_str = f"{pb}-point buy" if pb is not None else "custom/extreme array"
    cost = ver.get("total_cost_gp", sum(int(i.get("cost_gp", 0)) for i in entry["items"]))
    cap = ver.get("wbl_cap_gp", WBL_TABLE.get(int(entry["level"]), 108000))
    ruleset = _entry_ruleset(entry)
    ruleset_lbl = _ruleset_label(ruleset)

    lines: List[str] = [
        f"# {entry['name']}",
        "",
        f"- **Build ID:** `{entry['build_id']}`",
        f"- **Category:** `{entry['category']}` | **Ruleset:** `{ruleset_lbl}` (`{ruleset}`) | **Role:** {entry['role']}",
        f"- **Chassis:** {entry['race']} {cls_str} ({entry['alignment']}, Level {entry['level']}, {pb_str})",
        f"- **Verification:** Z3 `{ver.get('z3_status', 'UNVERIFIED')}` | Lean 4 `v1.3.0` `{ver.get('lean_kernel_verified', False)}` | AMF No-Gear `{ver.get('amf_no_gear_legal')}` | `original_book_verified: false`",
        f"- **Wealth:** `{cost:,} gp` / `{cap:,} gp` WBL (max single item `{ver.get('max_single_item_gp', 0):,} gp`)",
        f"- **Tags:** {', '.join(f'`{t}`' for t in entry.get('tags', []))}",
        "",
        "## Concept",
        "",
        entry.get("summary", ""),
        "",
        "## Ability Scores",
        "",
        "| Stat | Base (with Race) | Level Bumps | Gear | Final | Mod |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    bump_counts: Dict[str, int] = {}
    for _, ab in (entry.get("level_up_bumps") or {}).items():
        k = str(ab).lower()
        bump_counts[k] = bump_counts.get(k, 0) + 1
    for ab in ("str", "dex", "con", "int", "wis", "cha"):
        bval = int(entry["base_abilities"].get(ab, 10))
        bup = bump_counts.get(ab, 0)
        gval = int((entry.get("gear_ability_bonuses") or {}).get(ab, 0))
        fval = final_ab[ab]
        mod = (fval - 10) // 2
        mod_s = f"+{mod}" if mod >= 0 else str(mod)
        lines.append(f"| **{ab.upper()}** | {bval} | +{bup} | +{gval} | **{fval}** | `{mod_s}` |")

    if entry.get("level_up_bumps"):
        bump_desc = ", ".join(f"{k}: {str(v).upper()}" for k, v in entry["level_up_bumps"].items())
        lines.append("")
        lines.append(f"Level-up bumps: {bump_desc}.")

    if entry.get("traits"):
        lines.extend(["", "## Traits", ""])
        for tr in entry["traits"]:
            lines.append(f"- {tr}")

    if entry.get("feats_by_level"):
        lines.extend(["", "## Feat Progression", "", "| Level | Feat | Purpose |", "|---:|---|---|"])
        for frow in entry["feats_by_level"]:
            lines.append(f"| {frow['level']} | `{frow['feat']}` | {frow.get('purpose', '')} |")

    if entry.get("skill_ranks"):
        lines.extend(["", "## Skill Ranks", ""])
        sk_parts = [f"{k} `{v}`" for k, v in entry["skill_ranks"].items()]
        lines.append(", ".join(sk_parts) + f" (total `{sum(int(v) for v in entry['skill_ranks'].values())}` ranks).")

    lines.extend(["", "## Gear Loadout", "", "| Slot | Item | Cost (gp) | Notes |", "|---|---|---:|---|"])
    for it in entry["items"]:
        lines.append(f"| `{it.get('slot', 'slotless')}` | {it['name']} | {int(it.get('cost_gp', 0)):,} | {it.get('notes', '')} |")

    lines.extend(["", "## Combat Summary", ""])
    for k, v in entry["combat_summary"].items():
        label = k.replace("_", " ").title()
        lines.append(f"- **{label}:** {v}")

    val = entry.get("value_evaluation") or evaluate_entry_value(entry)
    axes = val.get("axis_scores") or {}
    regimes = val.get("regimes") or {}
    lines.extend([
        "",
        "## Build Value & Balance Band",
        "",
        f"- **Overall Power Index (Normal Day):** `{float(val.get('overall_power_index', 0.0)):.1f}` / 100 (CR {val.get('benchmark_cr', entry['level'])} benchmark, `original_book_verified: false`)",
        f"- **Balance Band (Normal Day):** `{val.get('balance_band', 'UNSCORED')}` | **Endurance Archetype:** `{val.get('endurance_archetype', 'ALL_DAY_WORKHORSE')}`",
        f"- **3-Regime Curve (Short / Normal / Grueling):** `{float(val.get('short_day_power_index', 0.0)):.1f}` / `{float(val.get('normal_day_power_index', 0.0)):.1f}` / `{float(val.get('grueling_crawl_power_index', 0.0)):.1f}` (volatility `{float(val.get('regime_volatility', 0.0)):+.1f}` pts)",
    ])
    if val.get("gm_pacing_diagnosis"):
        lines.append(f"- **GM Pacing Diagnosis:** {val['gm_pacing_diagnosis']}")
    lines.extend([
        "",
        "| Offense | Defense | Saves | Action/Sustain | Economy | Versatility |",
        "|---:|---:|---:|---:|---:|---:|",
        (
            f"| {float(axes.get('offense', 0.0)):.1f} "
            f"| {float(axes.get('defense', 0.0)):.1f} "
            f"| {float(axes.get('saves', 0.0)):.1f} "
            f"| {float(axes.get('action_sustainability', 0.0)):.1f} "
            f"| {float(axes.get('economy_leverage', 0.0)):.1f} "
            f"| {float(axes.get('versatility_resilience', 0.0)):.1f} |"
        ),
        "",
    ])
    if regimes:
        lines.extend([
            "### 3-Regime Adventuring Day Stress Profile",
            "",
            "| Regime | Power Index | Band | Eff. DPR | Eff. AC | Miss% | Dry Enc. | GP Burn (% Loot) |",
            "|---|---:|---|---:|---:|---:|---:|---:|",
        ])
        for rk, lbl in (
            ("short_day", "Short Day (2 enc / 6 rds)"),
            ("normal_day", "Normal Day (4 enc / 16 rds)"),
            ("grueling_crawl", "Grueling Crawl (8 enc / 32 rds)"),
        ):
            rr = regimes.get(rk) or {}
            lines.append(
                f"| {lbl} | `{float(rr.get('power_index') or 0.0):.1f}` | `{rr.get('balance_band', 'N/A')}` "
                f"| {float(rr.get('effective_dpr') or 0.0):.1f} | {int(rr.get('effective_ac') or 0)} "
                f"| {int(round(float(rr.get('effective_miss_chance') or 0.0) * 100))}% "
                f"| {float(rr.get('encounters_dry_of_primary') or 0.0):.1f} "
                f"| `{float(rr.get('consumable_gp_burned') or 0.0):,.0f} gp` ({float(rr.get('gp_burn_pct_of_loot') or 0.0):.1f}%) |"
            )
        lines.append("")
    floor_failures = val.get("floor_failures") or []
    ceiling_breakouts = val.get("ceiling_breakouts") or []
    if floor_failures:
        lines.append("- **Floor Failures:**")
        for item in floor_failures:
            lines.append(f"  - {item}")
    else:
        lines.append("- **Floor Failures:** None")
    if ceiling_breakouts:
        lines.append("- **Ceiling Breakouts:**")
        for item in ceiling_breakouts:
            lines.append(f"  - {item}")
    else:
        lines.append("- **Ceiling Breakouts:** None")

    lines.extend(["", "## Tactics", ""])
    for step in entry["tactics"]:
        lines.append(f"- {step}")

    if entry.get("raw_notes"):
        lines.extend(["", "## Strict-RAW Notes", ""])
        for note in entry["raw_notes"]:
            lines.append(f"- {note}")

    lines.append("")
    return "\n".join(lines)


def render_index_markdown(entries: List[Dict[str, Any]]) -> str:
    """Render `builds/INDEX.md` summarizing every build in the inventory."""
    lines = [
        "# PF1e Verified Build Inventory",
        "",
        "Every build in this directory is stored as canonical JSON under `builds/entries/`, verified live against Z3 (`67` axioms) and Lean 4 `v1.3.0` (`215` theorems, `0 sorryAx`), and rendered to a synchronized character sheet under `builds/sheets/`.",
        "",
        "Regenerate and verify the full inventory at any time:",
        "",
        "```bash",
        "PYTHONPATH=. .venv/bin/python pf1_sys/build_inventory.py --verify-all --render",
        "```",
        "",
        "| Build | Category | Ruleset | Chassis | Point Buy | WBL Spent | Headline Metric | Short / Norm / Crawl | Band & Endurance | Z3 + Lean | Sheet |",
        "|---|---|---|---|---:|---:|---|---|---|---|---|",
    ]
    for e in entries:
        ver = e.get("verification") or {}
        val = e.get("value_evaluation") or evaluate_entry_value(e)
        s_idx = val.get("short_day_power_index")
        n_idx = val.get("normal_day_power_index", val.get("overall_power_index"))
        g_idx = val.get("grueling_crawl_power_index")
        band = val.get("balance_band")
        arch = val.get("endurance_archetype", "")
        curve_s = f"`{float(s_idx):.1f} / {float(n_idx):.1f} / {float(g_idx):.1f}`" if s_idx is not None and g_idx is not None else f"`{float(n_idx or 0.0):.1f}`"
        band_s = f"`{band}` / `{arch}`" if band else "`N/A`"
        pb = ver.get("point_buy_verified")
        pb_s = f"{pb} pt" if pb is not None else "Extreme"
        cost = ver.get("total_cost_gp", 0)
        cap = ver.get("wbl_cap_gp", 108000)
        cls_s = _fmt_class_levels(e["class_levels"])
        if len(cls_s) > 36:
            cls_s = f"{len(e['class_levels'])}-Class Multiclass (L{e['level']})"
        badge = "PASS" if (ver.get("z3_status") == "PROVEN_LEGAL" and ver.get("lean_kernel_verified")) else "FAIL"
        headline = e["combat_summary"].get("headline_metric", "")
        bid = e["build_id"]
        ruleset_lbl = _ruleset_label(_entry_ruleset(e))
        lines.append(
            f"| **{e['name']}** | `{e['category']}` | {ruleset_lbl} | {e['race']} {cls_s} | {pb_s} | `{cost:,} / {cap:,} gp` | {headline} | {curve_s} | {band_s} | `{badge}` | [{bid}.md](sheets/{bid}.md) |"
        )
    lines.extend([
        "",
        "> `original_book_verified: false` across all entries because printed Paizo rulebook PDFs are not on disk. All legality checks use the local Rules-IR `v3.4.0` catalog, PSRD SQLite databases, and Paizo FAQ rules modeled in this repository.",
        "",
    ])
    return "\n".join(lines)


def load_all_entries() -> List[Tuple[pathlib.Path, Dict[str, Any]]]:
    """Load all canonical build JSON entries sorted by category and build_id."""
    ENTRIES_DIR.mkdir(parents=True, exist_ok=True)
    loaded: List[Tuple[pathlib.Path, Dict[str, Any]]] = []
    for path in sorted(ENTRIES_DIR.glob("*.json")):
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        validate_entry_schema(data)
        loaded.append((path, data))
    loaded.sort(key=lambda pair: (0 if pair[1]["category"] == "player_viable" else 1, pair[1]["build_id"]))
    return loaded


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PF1e Verified Build Inventory manager")
    parser.add_argument("--verify-all", action="store_true", help="Verify all builds live in Z3 + Lean 4 v1.3.0")
    parser.add_argument("--skip-lean", action="store_true", help="Skip Lean 4 kernel check during verification")
    parser.add_argument("--render", action="store_true", help="Render builds/sheets/*.md, builds/INDEX.md, and builds/registry.json")
    parser.add_argument("--list", action="store_true", help="Print build inventory summary table")
    args = parser.parse_args(argv)

    if not any([args.verify_all, args.render, args.list]):
        parser.print_help()
        return 1

    entries_with_paths = load_all_entries()
    failures: List[str] = []

    if args.verify_all:
        cat = PF1Catalog()
        for path, entry in entries_with_paths:
            ver = verify_entry(entry, cat, check_lean=not args.skip_lean)
            with path.open("w", encoding="utf-8") as fh:
                json.dump(entry, fh, indent=2)
                fh.write("\n")
            ok = ver["z3_status"] == "PROVEN_LEGAL" and (args.skip_lean or ver["lean_kernel_verified"])
            if entry.get("check_amf_no_gear") and not ver.get("amf_no_gear_legal"):
                ok = False
            status_tag = "PASS" if ok else "FAIL"
            val = entry.get("value_evaluation") or {}
            print(
                f"[{status_tag}] {entry['build_id']}: Z3={ver['z3_status']} "
                f"Lean={ver['lean_kernel_verified']} AMF={ver['amf_no_gear_legal']} "
                f"WBL={ver['total_cost_gp']:,}/{ver['wbl_cap_gp']:,}gp PB={ver['point_buy_verified']} "
                f"Value={val.get('overall_power_index', 0.0):.1f} ({val.get('balance_band', 'UNSCORED')})"
            )
            if not ok:
                failures.append(f"{entry['build_id']}: {ver}")

    entries = [e for _, e in entries_with_paths]

    if args.render:
        SHEETS_DIR.mkdir(parents=True, exist_ok=True)
        for path, entry in entries_with_paths:
            if not entry.get("value_evaluation"):
                evaluate_entry_value(entry)
                with path.open("w", encoding="utf-8") as fh:
                    json.dump(entry, fh, indent=2)
                    fh.write("\n")
            sheet_path = SHEETS_DIR / f"{entry['build_id']}.md"
            sheet_path.write_text(render_sheet_markdown(entry), encoding="utf-8")
        INDEX_PATH.write_text(render_index_markdown(entries), encoding="utf-8")
        registry_payload = {
            "schema_version": SCHEMA_VERSION,
            "original_book_verified": False,
            "build_count": len(entries),
            "builds": [
                {
                    "build_id": e["build_id"],
                    "name": e["name"],
                    "category": e["category"],
                    "ruleset": _entry_ruleset(e),
                    "role": e["role"],
                    "level": e["level"],
                    "race": e["race"],
                    "alignment": e["alignment"],
                    "class_levels": e["class_levels"],
                    "tags": e["tags"],
                    "headline_metric": e["combat_summary"].get("headline_metric"),
                    "entry_path": f"builds/entries/{e['build_id']}.json",
                    "sheet_path": f"builds/sheets/{e['build_id']}.md",
                    "verification": e.get("verification"),
                    "value_evaluation": e.get("value_evaluation"),
                }
                for e in entries
            ],
        }
        with REGISTRY_PATH.open("w", encoding="utf-8") as fh:
            json.dump(registry_payload, fh, indent=2)
            fh.write("\n")
        print(f"Rendered {len(entries)} character sheets, builds/INDEX.md, and builds/registry.json.")

    if args.list:
        for e in entries:
            ver = e.get("verification") or {}
            print(
                f"- {e['build_id']} ({e['category']}): {e['name']} | "
                f"{e['combat_summary'].get('headline_metric')} | "
                f"Z3={ver.get('z3_status')} Lean={ver.get('lean_kernel_verified')}"
            )

    if failures:
        print("VERIFICATION FAILURES:", file=sys.stderr)
        for msg in failures:
            print("  " + msg, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
