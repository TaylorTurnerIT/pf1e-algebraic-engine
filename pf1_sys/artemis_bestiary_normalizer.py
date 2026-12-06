#!/usr/bin/env python3
"""Artemis 3,658-Creature Structured Bestiary Normalizer & Full-Corpus Priors Engine.

Reads the cached Artemis Tabletop bestiary dump (`data/artemis_api/bestiary.json`)
using pure Python stdlib (no PyYAML):
  1. Inspects top-level and nested `stats` schema structure across all 3,658 entries.
  2. Normalizes all 3,658 creatures into compact Rules-IR JSONL records at
     `dataset/pf1_ir_v1/shards/artemis_bestiary_structured.jsonl`.
  3. Computes empirical combat priors across 7 CR bands (`CR <1`, `CR 1-4`,
     `CR 5-8`, `CR 9-12`, `CR 13-16`, `CR 17-20`, `CR 21+`) plus `overall`,
     and builds a direct side-by-side comparison (`vs_bestiaries_1_6_1750`) against
     `out/pf1_tier4_mechanics_report.json` and
     `out/pf1_tier3_campaign_priors_and_shadow_report.json`.

Outputs (`original_book_verified: false` on all outputs):
  - `dataset/pf1_ir_v1/shards/artemis_bestiary_structured.jsonl`
  - `out/pf1_artemis_3658_bestiary_priors.json`
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import statistics
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
BESTIARY_PATH = ROOT / "data" / "artemis_api" / "bestiary.json"
JSONL_OUT_PATH = ROOT / "dataset" / "pf1_ir_v1" / "shards" / "artemis_bestiary_structured.jsonl"
PRIORS_OUT_PATH = ROOT / "out" / "pf1_artemis_3658_bestiary_priors.json"
TIER4_REPORT_PATH = ROOT / "out" / "pf1_tier4_mechanics_report.json"
TIER3_REPORT_PATH = ROOT / "out" / "pf1_tier3_campaign_priors_and_shadow_report.json"

CR_BAND_SPECS: Tuple[Tuple[str, float, float], ...] = (
    ("CR <1", 0.0, 0.9999),
    ("CR 1-4", 1.0, 4.0),
    ("CR 5-8", 5.0, 8.0),
    ("CR 9-12", 9.0, 12.0),
    ("CR 13-16", 13.0, 16.0),
    ("CR 17-20", 17.0, 20.0),
    ("CR 21+", 21.0, 999.0),
)

# Mechanical statblock fields used for trigger detection (excluding lore prose).
MECHANICAL_TEXT_KEYS: Tuple[str, ...] = (
    "name",
    "type",
    "size",
    "alignment",
    "senses",
    "auras",
    "immunities",
    "resistances",
    "weaknesses",
    "defensiveAbilities",
    "healthAbilities",
    "movementAbilities",
    "meleeAttacks",
    "rangedAttacks",
    "specialAttacks",
    "specialAbilities",
    "specialQualities",
    "castingSections",
    "magicDetailLines",
    "psychicMagic",
    "feats",
    "statNotes",
    "tactics",
    "gear",
)

# Regex patterns aligned apples-to-apples with pf1_sys/campaign_priors_engine.py.
TRIGGER_TEXT_PATTERNS: Dict[str, re.Pattern[str]] = {
    "compulsion_or_summon": re.compile(
        r"\b(?:dominate\s+person|dominate\s+monster|charm\s+person|charm\s+monster|"
        r"suggestion|confusion|summon\s+monster|summon\s+nature|summon\s+\(level)\b",
        re.I,
    ),
    "grab_paralyze": re.compile(
        r"\b(?:grab|constrict|swallow whole|paralysis|paralyz|web\b|entangle)",
        re.I,
    ),
    "energy_drain_death": re.compile(
        r"\b(?:energy drain|negative level|death effect|finger of death|"
        r"slay living|channel negative|enervation)",
        re.I,
    ),
    "invisibility": re.compile(
        r"\b(?:invisibility|invisible|ethereal|blur\b|displacement|blink\b)",
        re.I,
    ),
    "incorporeal": re.compile(r"\bincorporeal\b", re.I),
    "swarm": re.compile(
        r"\bswarm\s+traits|\bimmune\b[^.]{0,80}\bweapon\s+damage|"
        r"\b(?:Tiny|Diminutive|Fine)\s+[a-z]+\s+\([^)]*swarm[^)]*\)",
        re.I,
    ),
    "fear": re.compile(
        r"\b(?:frightful presence|fear\s+aura|cause fear|panicked|frightened|shaken)",
        re.I,
    ),
    "fire": re.compile(
        r"\bfire\s+damage|\bbreath weapon\b[^.]{0,60}fire|\bfireball\b|\bburn\s+\(",
        re.I,
    ),
}

TRIGGER_KEYS: Tuple[str, ...] = (
    "evil_aligned",
    "compulsion_or_summon",
    "grab_paralyze",
    "energy_drain_death",
    "invisibility",
    "incorporeal",
    "swarm",
    "fear",
    "fire",
    "sr",
)

EVIL_ALIGN_RE = re.compile(r"\b(?:LE|NE|CE)\b")


def make_base_slug(name: str) -> str:
    """Build a deterministic lowercase snake_case slug from a creature name."""
    s = name.strip().lower()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"['\"`]", "", s)
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def parse_cr_value(cr_raw: Any) -> float:
    """Parse an Artemis CR string (integer, fraction like '1/2', or '-') into float."""
    if isinstance(cr_raw, (int, float)):
        return float(cr_raw)
    tok = str(cr_raw or "").strip()
    if not tok or tok == "-":
        return 0.0
    if "/" in tok:
        num, den = tok.split("/", 1)
        d = float(den)
        return float(num) / d if d != 0.0 else 0.0
    return float(tok)


def parse_type_and_subtypes(raw_type: str) -> Tuple[str, List[str]]:
    """Split a PF1e creature type string such as 'outsider (evil, demon)'."""
    s = (raw_type or "").strip()
    if "(" in s and s.endswith(")"):
        base, sub_part = s.split("(", 1)
        subtypes = [part.strip() for part in sub_part[:-1].split(",") if part.strip()]
        return base.strip(), subtypes
    return s, []


def format_dr_entry(entry: Dict[str, Any]) -> str:
    """Format a structured DR object into a compact PF1e string (e.g. '10/adamantine')."""
    mag = entry.get("magnitude")
    overcome = entry.get("overcome", "-")
    base = f"{mag}/{overcome}"
    notes = (entry.get("notes") or "").strip()
    return f"{base} {notes}" if notes else base


def format_resistance_entry(entry: Dict[str, Any]) -> str:
    """Format a structured resistance object into a compact PF1e string."""
    name = (entry.get("name") or "").strip()
    mag = entry.get("magnitude")
    base = f"{name} {mag}" if mag is not None else name
    notes = (entry.get("notes") or "").strip()
    return f"{base} {notes}" if notes else base


def count_attack_entries(groups: Optional[Sequence[Sequence[str]]]) -> int:
    """Count total individual attack entries across attack routine groups."""
    if not groups:
        return 0
    return sum(len(grp) for grp in groups if isinstance(grp, list))


def has_prepared_or_known_spells(casting_sections: Optional[Sequence[Dict[str, Any]]]) -> bool:
    """Return True if the creature has non-SLA spellcasting (prepared/known/extracts)."""
    if not casting_sections:
        return False
    return any(
        "spell-like" not in (sec.get("name") or "").lower()
        for sec in casting_sections
    )


def flatten_values(obj: Any) -> str:
    """Flatten structured values into plain text, keeping dict 'name' before 'notes'."""
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, (int, float, bool)):
        return str(obj)
    if isinstance(obj, list):
        return " ".join(p for p in (flatten_values(x) for x in obj) if p)
    if isinstance(obj, dict):
        parts: List[str] = []
        if "name" in obj:
            parts.append(flatten_values(obj["name"]))
        for k, v in obj.items():
            if k != "name":
                parts.append(flatten_values(v))
        return " ".join(p for p in parts if p)
    return str(obj)


def detect_triggers(creature: Dict[str, Any], subtypes: Sequence[str]) -> Dict[str, bool]:
    """Evaluate all 10 combat/utility triggers on one Artemis bestiary entry."""
    mech_text = " ".join(flatten_values(creature.get(k)) for k in MECHANICAL_TEXT_KEYS)
    stats = creature.get("stats") or {}
    sr_val = int(stats.get("sr") or 0)
    alignment = creature.get("alignment") or ""

    flags: Dict[str, bool] = {
        "evil_aligned": bool(EVIL_ALIGN_RE.search(alignment)),
        "sr": sr_val > 0,
    }
    is_swarm_subtype = any(s.lower() == "swarm" for s in subtypes)
    for key, pattern in TRIGGER_TEXT_PATTERNS.items():
        if key == "swarm" and is_swarm_subtype:
            flags[key] = True
        else:
            flags[key] = bool(pattern.search(mech_text))
    return flags


def inspect_schema(creatures: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Inspect top-level keys, nested stats keys, and key formatting across the corpus."""
    top_key_counts: Counter[str] = Counter()
    stats_key_counts: Counter[str] = Counter()
    cr_raw_counts: Counter[str] = Counter()

    for c in creatures:
        for k in c:
            top_key_counts[k] += 1
        st = c.get("stats") or {}
        for k in st:
            stats_key_counts[k] += 1
        cr_raw_counts[str(c.get("cr"))] += 1

    return {
        "source_file": str(BESTIARY_PATH.relative_to(ROOT)),
        "total_records": len(creatures),
        "top_level_key_presence": dict(sorted(top_key_counts.items())),
        "stats_key_presence": dict(sorted(stats_key_counts.items())),
        "distinct_cr_raw_values": len(cr_raw_counts),
        "cr_raw_distribution": dict(cr_raw_counts.most_common()),
        "field_format_notes": {
            "cr": "String integer or fraction ('1/2', '1/3', '1/4', '1/6', '1/8'), plus '-' (2 zero-XP vermin)",
            "stats": "Dict with integer ac, ac_touch, ac_flat, hp, fort, ref, will, bab, init; optional int sr/cmb/cmd",
            "dr": "Optional list of {magnitude: int, overcome: str, notes?: str}",
            "immunities": "Optional list of strings",
            "resistances": "Optional list of {name: str, magnitude?: int, notes?: str}",
            "specialAttacks": "Optional list of {name: str, notes?: str}",
            "defensiveAbilities": "Optional list of {name: str, notes?: str}",
            "castingSections": "Optional list of {name: str, notes?: str, entries: dict[str, list[str]]}",
            "psychicMagic": "Optional dict {cl: int, concentration: int, psychicEnergy: int, entries: list[str]}",
        },
    }


def build_unique_slugs(creatures: Sequence[Dict[str, Any]]) -> List[str]:
    """Assign collision-free slugs, appending `_<artemis_id>` on base-slug collisions."""
    base_slugs = [make_base_slug(c["name"]) for c in creatures]
    counts = Counter(base_slugs)
    unique: List[str] = []
    for c, base in zip(creatures, base_slugs):
        if counts[base] > 1:
            unique.append(f"{base}_{c['id'].strip().lower()}")
        else:
            unique.append(base)
    return unique


def normalize_creature(creature: Dict[str, Any], slug: str) -> Dict[str, Any]:
    """Normalize one raw Artemis bestiary dict into the compact Rules-IR schema."""
    stats = creature.get("stats") or {}
    ac = int(stats["ac"])
    ac_touch = int(stats["ac_touch"])
    ac_flat = int(stats["ac_flat"])
    base_type, subtypes = parse_type_and_subtypes(creature.get("type") or "")
    cr_raw = str(creature.get("cr") or "")
    sr_val = int(stats["sr"]) if stats.get("sr") is not None else 0

    dr_raw = creature.get("dr") or []
    dr_list = [format_dr_entry(d) for d in dr_raw]

    immunities = [str(x).strip() for x in (creature.get("immunities") or []) if str(x).strip()]
    res_raw = creature.get("resistances") or []
    resistances = [format_resistance_entry(r) for r in res_raw]

    casting_sections = creature.get("castingSections") or []
    psychic_magic = creature.get("psychicMagic")

    return {
        "id": f"creature:artemis:{slug}",
        "artemis_id": creature["id"],
        "name": creature["name"],
        "slug": slug,
        "cr": parse_cr_value(cr_raw),
        "cr_raw": cr_raw,
        "xp": int(creature.get("xp") or 0),
        "type": base_type,
        "subtypes": subtypes,
        "size": creature.get("size") or "",
        "alignment": creature.get("alignment") or "",
        "ac": ac,
        "ac_touch": ac_touch,
        "ac_flat": ac_flat,
        "ac_touch_gap": ac - ac_touch,
        "hp": int(stats["hp"]),
        "fort": int(stats["fort"]),
        "ref": int(stats["ref"]),
        "will": int(stats["will"]),
        "bab": int(stats["bab"]),
        "cmb": stats.get("cmb"),
        "cmd": stats.get("cmd"),
        "init": int(stats["init"]),
        "sr": sr_val,
        "dr_list": dr_list,
        "immunities": immunities,
        "resistances": resistances,
        "has_spellcasting": bool(casting_sections),
        "has_psychic_magic": bool(psychic_magic),
        "melee_attacks_count": count_attack_entries(creature.get("meleeAttacks")),
        "ranged_attacks_count": count_attack_entries(creature.get("rangedAttacks")),
        "environment": creature.get("environment"),
        "aon_url": (creature.get("links") or {}).get("aon"),
        "source_origin": "artemis_tabletop_api",
        "original_book_verified": False,
    }


def cr_band_label(cr: float) -> str:
    """Map a numeric CR value into its stratified CR band label."""
    for label, lo, hi in CR_BAND_SPECS:
        if lo <= cr <= hi:
            return label
    return "CR 21+"


def percentile(sorted_vals: Sequence[float], q: float) -> float:
    """Compute linear-interpolated quantile q in [0, 1] on pre-sorted values."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def summarize_numeric(vals: Sequence[float]) -> Dict[str, float]:
    """Return mean, median, p25, p75, p90, min, max for a numeric sequence."""
    if not vals:
        return {"mean": 0.0, "median": 0.0, "p25": 0.0, "p75": 0.0, "p90": 0.0, "min": 0.0, "max": 0.0}
    s = sorted(float(v) for v in vals)
    return {
        "mean": round(statistics.mean(s), 2),
        "median": round(statistics.median(s), 2),
        "p25": round(percentile(s, 0.25), 2),
        "p75": round(percentile(s, 0.75), 2),
        "p90": round(percentile(s, 0.90), 2),
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
    }


def summarize_group(label: str, items: Sequence[Tuple[Dict[str, Any], Dict[str, bool], bool]]) -> Dict[str, Any]:
    """Compute all combat priors and trigger prevalences for one CR band or overall."""
    n = len(items)
    records = [r for r, _, _ in items]
    triggers_list = [t for _, t, _ in items]
    prep_known_list = [pk for _, _, pk in items]

    srs = [r["sr"] for r in records if r["sr"] > 0]
    dr_count = sum(1 for r in records if r["dr_list"])
    spell_count = sum(1 for r in records if r["has_spellcasting"])
    prep_known_count = sum(1 for pk in prep_known_list if pk)
    psychic_count = sum(1 for r in records if r["has_psychic_magic"])

    trigger_counts = {
        k: sum(1 for t in triggers_list if t[k])
        for k in TRIGGER_KEYS
    }
    trigger_prevalences = {
        k: round(trigger_counts[k] / max(1, n), 4)
        for k in TRIGGER_KEYS
    }

    wills = [r["will"] for r in records]
    will_summary = summarize_numeric(wills)
    will_summary["std_dev"] = round(statistics.pstdev(wills), 2) if wills else 0.0

    return {
        "cr_band": label,
        "count": n,
        "ac": summarize_numeric([r["ac"] for r in records]),
        "ac_touch": summarize_numeric([r["ac_touch"] for r in records]),
        "ac_flat": summarize_numeric([r["ac_flat"] for r in records]),
        "ac_touch_gap": summarize_numeric([r["ac_touch_gap"] for r in records]),
        "hp": summarize_numeric([r["hp"] for r in records]),
        "fort": summarize_numeric([r["fort"] for r in records]),
        "ref": summarize_numeric([r["ref"] for r in records]),
        "will": will_summary,
        "sr_count": len(srs),
        "sr_prevalence": round(len(srs) / max(1, n), 4),
        "sr_mean_when_present": round(statistics.mean(srs), 2) if srs else 0.0,
        "dr_count": dr_count,
        "dr_prevalence": round(dr_count / max(1, n), 4),
        "spellcasting_count": spell_count,
        "spellcasting_prevalence": round(spell_count / max(1, n), 4),
        "prepared_or_known_spellcasting_count": prep_known_count,
        "prepared_or_known_spellcasting_prevalence": round(prep_known_count / max(1, n), 4),
        "psychic_magic_count": psychic_count,
        "psychic_magic_prevalence": round(psychic_count / max(1, n), 4),
        "trigger_counts": trigger_counts,
        "trigger_prevalences": trigger_prevalences,
    }


def build_bestiaries_comparison(
    artemis_overall: Dict[str, Any],
    artemis_bands: Dict[str, Dict[str, Any]],
    artemis_17_plus: Dict[str, Any],
) -> Dict[str, Any]:
    """Compare Artemis 3,658 priors side-by-side against Bestiaries 1-6 (n=1,750)."""
    tier4 = json.loads(TIER4_REPORT_PATH.read_text(encoding="utf-8"))
    tier3 = json.loads(TIER3_REPORT_PATH.read_text(encoding="utf-8"))

    t4_gap = tier4["bestiary_empirical_ac_gap"]
    t4_bands_by_name = {b["cr_band"]: b for b in t4_gap["cr_bands"]}
    t3_base = tier3["baseline_bestiaries_1_6"]

    overall_ac_sr_will = {
        "artemis_n": artemis_overall["count"],
        "bestiaries_1_6_n": t4_gap["total_parsed"],
        "full_ac_mean": {
            "artemis_3658": artemis_overall["ac"]["mean"],
            "bestiaries_1_6_1750": t4_gap["overall_mean_full_ac"],
            "delta": round(artemis_overall["ac"]["mean"] - t4_gap["overall_mean_full_ac"], 2),
        },
        "touch_ac_mean": {
            "artemis_3658": artemis_overall["ac_touch"]["mean"],
            "bestiaries_1_6_1750": t4_gap["overall_mean_touch_ac"],
            "delta": round(artemis_overall["ac_touch"]["mean"] - t4_gap["overall_mean_touch_ac"], 2),
        },
        "ac_touch_gap_mean": {
            "artemis_3658": artemis_overall["ac_touch_gap"]["mean"],
            "bestiaries_1_6_1750": t4_gap["overall_mean_ac_touch_gap"],
            "delta": round(artemis_overall["ac_touch_gap"]["mean"] - t4_gap["overall_mean_ac_touch_gap"], 2),
        },
        "sr_prevalence": {
            "artemis_3658": artemis_overall["sr_prevalence"],
            "bestiaries_1_6_1750": t4_gap["overall_sr_prevalence"],
            "delta_percentage_points": round((artemis_overall["sr_prevalence"] - t4_gap["overall_sr_prevalence"]) * 100.0, 2),
        },
        "will_save": {
            "artemis_3658_mean": artemis_overall["will"]["mean"],
            "bestiaries_1_6_1750_mean": t3_base["will_stats"]["mean"],
            "mean_delta": round(artemis_overall["will"]["mean"] - t3_base["will_stats"]["mean"], 2),
            "artemis_3658_median": artemis_overall["will"]["median"],
            "bestiaries_1_6_1750_median": t3_base["will_stats"]["median"],
            "median_delta": round(artemis_overall["will"]["median"] - t3_base["will_stats"]["median"], 2),
            "artemis_3658_p90": artemis_overall["will"]["p90"],
            "bestiaries_1_6_1750_p90": t3_base["will_stats"]["p90"],
        },
    }

    band_pairs: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    for label in ("CR <1", "CR 1-4", "CR 5-8", "CR 9-12", "CR 13-16"):
        band_pairs.append((label, artemis_bands[label], t4_bands_by_name[label]))
    band_pairs.append(("CR 17+ (combined 17-20 & 21+)", artemis_17_plus, t4_bands_by_name["CR 17+"]))

    cr_band_deltas: List[Dict[str, Any]] = []
    for label, a_band, b_band in band_pairs:
        cr_band_deltas.append(
            {
                "cr_band": label,
                "artemis_count": a_band["count"],
                "bestiaries_1_6_count": b_band["statblock_count"],
                "full_ac_mean_artemis": a_band["ac"]["mean"],
                "full_ac_mean_b16": b_band["full_ac"]["mean"],
                "full_ac_mean_delta": round(a_band["ac"]["mean"] - b_band["full_ac"]["mean"], 2),
                "touch_ac_mean_artemis": a_band["ac_touch"]["mean"],
                "touch_ac_mean_b16": b_band["touch_ac"]["mean"],
                "touch_ac_mean_delta": round(a_band["ac_touch"]["mean"] - b_band["touch_ac"]["mean"], 2),
                "ac_touch_gap_mean_artemis": a_band["ac_touch_gap"]["mean"],
                "ac_touch_gap_mean_b16": b_band["ac_touch_gap"]["mean"],
                "ac_touch_gap_mean_delta": round(a_band["ac_touch_gap"]["mean"] - b_band["ac_touch_gap"]["mean"], 2),
                "sr_prevalence_artemis": a_band["sr_prevalence"],
                "sr_prevalence_b16": b_band["sr_prevalence"],
                "sr_prevalence_delta_pp": round((a_band["sr_prevalence"] - b_band["sr_prevalence"]) * 100.0, 2),
                "sr_mean_when_present_artemis": a_band["sr_mean_when_present"],
                "sr_mean_when_present_b16": b_band["sr_mean_when_present"],
            }
        )

    trigger_deltas: Dict[str, Any] = {}
    for k in TRIGGER_KEYS:
        a_prev = artemis_overall["trigger_prevalences"][k]
        b_prev = t3_base["trigger_prevalences"][k]
        trigger_deltas[k] = {
            "artemis_3658_count": artemis_overall["trigger_counts"][k],
            "artemis_3658_prevalence": a_prev,
            "bestiaries_1_6_1750_count": t3_base["trigger_counts"][k],
            "bestiaries_1_6_1750_prevalence": b_prev,
            "delta_percentage_points": round((a_prev - b_prev) * 100.0, 2),
            "ratio": round(a_prev / b_prev, 3) if b_prev > 0.0 else None,
        }

    return {
        "reference_reports": [
            str(TIER4_REPORT_PATH.relative_to(ROOT)),
            str(TIER3_REPORT_PATH.relative_to(ROOT)),
        ],
        "overall_shifts": overall_ac_sr_will,
        "cr_band_ac_and_sr_shifts": cr_band_deltas,
        "trigger_prevalence_shifts": trigger_deltas,
    }


def run_pipeline() -> Dict[str, Any]:
    """Execute full normalization and empirical priors computation."""
    raw_creatures: List[Dict[str, Any]] = json.loads(BESTIARY_PATH.read_text(encoding="utf-8"))
    schema_info = inspect_schema(raw_creatures)
    slugs = build_unique_slugs(raw_creatures)

    JSONL_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    PRIORS_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    normalized_records: List[Dict[str, Any]] = []
    grouped: Dict[str, List[Tuple[Dict[str, Any], Dict[str, bool], bool]]] = {
        label: [] for label, _, _ in CR_BAND_SPECS
    }
    all_items: List[Tuple[Dict[str, Any], Dict[str, bool], bool]] = []

    with JSONL_OUT_PATH.open("w", encoding="utf-8") as fh:
        for raw, slug in zip(raw_creatures, slugs):
            rec = normalize_creature(raw, slug)
            normalized_records.append(rec)
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")

            triggers = detect_triggers(raw, rec["subtypes"])
            prep_known = has_prepared_or_known_spells(raw.get("castingSections"))
            item = (rec, triggers, prep_known)
            all_items.append(item)
            grouped[cr_band_label(rec["cr"])].append(item)

    cr_bands_map: Dict[str, Dict[str, Any]] = {}
    for label, _, _ in CR_BAND_SPECS:
        cr_bands_map[label] = summarize_group(label, grouped[label])

    overall_summary = summarize_group("overall", all_items)
    combined_17_plus = summarize_group(
        "CR 17+",
        grouped["CR 17-20"] + grouped["CR 21+"],
    )

    comparison = build_bestiaries_comparison(
        overall_summary,
        cr_bands_map,
        combined_17_plus,
    )

    jsonl_bytes = JSONL_OUT_PATH.stat().st_size
    report = {
        "schema_version": "pf1_artemis_3658_bestiary_priors_v1",
        "source_origin": "artemis_tabletop_api",
        "original_book_verified": False,
        "schema_inspection": schema_info,
        "normalized_jsonl": {
            "path": str(JSONL_OUT_PATH.relative_to(ROOT)),
            "record_count": len(normalized_records),
            "unique_ids": len({r["id"] for r in normalized_records}),
            "size_bytes": jsonl_bytes,
            "size_mb": round(jsonl_bytes / (1024.0 * 1024.0), 3),
        },
        "cr_bands": cr_bands_map,
        "overall": overall_summary,
        "vs_bestiaries_1_6_1750": comparison,
    }

    PRIORS_OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    report = run_pipeline()
    jsonl_info = report["normalized_jsonl"]
    overall = report["overall"]
    comp = report["vs_bestiaries_1_6_1750"]
    print(
        f"Normalized {jsonl_info['record_count']} creatures "
        f"(unique_ids={jsonl_info['unique_ids']}, size={jsonl_info['size_bytes']} bytes / {jsonl_info['size_mb']} MB)"
    )
    print(
        f"Overall: AC={overall['ac']['mean']} (med {overall['ac']['median']}), "
        f"Touch={overall['ac_touch']['mean']}, Gap={overall['ac_touch_gap']['mean']}, "
        f"HP={overall['hp']['mean']}, Will={overall['will']['mean']}, "
        f"SR={overall['sr_prevalence']*100:.2f}% (mean {overall['sr_mean_when_present']}), "
        f"DR={overall['dr_prevalence']*100:.2f}%, "
        f"Spellcasting={overall['spellcasting_prevalence']*100:.2f}%, "
        f"PsychicMagic={overall['psychic_magic_prevalence']*100:.2f}%"
    )
    print("CR-band AC/Touch/SR shifts vs Bestiaries 1-6 (n=1,750):")
    for row in comp["cr_band_ac_and_sr_shifts"]:
        print(
            f"  {row['cr_band']:30s} n={row['artemis_count']:4d} vs {row['bestiaries_1_6_count']:4d} | "
            f"AC {row['full_ac_mean_artemis']:5.2f} ({row['full_ac_mean_delta']:+5.2f}) | "
            f"Touch {row['touch_ac_mean_artemis']:5.2f} ({row['touch_ac_mean_delta']:+5.2f}) | "
            f"Gap {row['ac_touch_gap_mean_artemis']:5.2f} ({row['ac_touch_gap_mean_delta']:+5.2f}) | "
            f"SR {row['sr_prevalence_artemis']*100:5.2f}% ({row['sr_prevalence_delta_pp']:+6.2f} pp)"
        )


if __name__ == "__main__":
    main()
