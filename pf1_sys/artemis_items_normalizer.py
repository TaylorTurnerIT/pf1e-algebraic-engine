"""Artemis Delta Items & Equipment Normalizer.

Reads data/artemis_api/items.json and reuses the exact name canonicalization and
combined local IR + Foundry pf1-content corpus comparison logic from
pf1_sys/artemis_ingest_and_diff.py to isolate the 2,783 delta items.

Exports:
- dataset/pf1_ir_v1/shards/artemis_delta_items.jsonl (compact Rules-IR JSONL)
- out/pf1_artemis_delta_items_summary.json (counts, breakdowns, spotlights)
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from pf1_sys.artemis_ingest_and_diff import (
    ARTEMIS_DIR,
    DATASET_DIR,
    PF1_REPOS_DIR,
    ROOT,
    build_index,
    diff_corpora,
    extract_pfs_status,
    load_jsonl,
    load_yaml_names,
    make_slug,
)

DELTA_ITEMS_PATH = DATASET_DIR / "shards" / "artemis_delta_items.jsonl"
OUT_SUMMARY_PATH = ROOT / "out" / "pf1_artemis_delta_items_summary.json"
MAX_SUMMARY_CHARS = 260

SLOT_SYNONYMS: dict[str, str] = {
    "rings": "ring",
    "belts": "belt",
    "waist": "belt",
    "wrist": "wrists",
    "eye": "eyes",
    "goggles": "eyes",
    "hand": "hands",
    "gloves": "hands",
    "gauntlet": "hands",
    "boots": "feet",
    "amulet": "neck",
    "necklace": "neck",
    "mantle": "shoulders",
    "back": "shoulders",
    "helmet": "head",
    "mask": "head",
    "torso": "chest",
}

AURA_RE = re.compile(r"\*\*Aura\*\*[ \t]*([^\n*]+?)(?=[ \t]*\*\*CL\*\*|;|\n|$)")
CL_RE = re.compile(r"\*\*CL\*\*[ \t]*([^\n;*]+)")
CL_INT_RE = re.compile(r"^(\d+)(?:st|nd|rd|th)?\b", re.IGNORECASE)
SLOT_RE = re.compile(r"\*\*Slot\*\*[ \t]*(.+?)(?=[ \t]*\*\*(?:Price|Weight|CL|Aura)\*\*|;|\n|$)")
PRICE_RE = re.compile(r"\*\*(?:Price|Cost)\*\*[ \t]*([^\n;]+)")
SINGLE_GP_RE = re.compile(r"^\+?\s*([\d,]+(?:\.\d+)?)\s*(gp|sp|cp)(?:\s*/\s*\w+)?$", re.IGNORECASE)
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def load_combined_local_items() -> list[dict[str, Any]]:
    """Load combined local IR item JSONL files and Foundry pf1-content YAML packs."""
    ir_files = [
        DATASET_DIR / "items_standalone.jsonl",
        DATASET_DIR / "items_dependent.jsonl",
        DATASET_DIR / "weapons.jsonl",
        DATASET_DIR / "armors_shields.jsonl",
    ]
    ir_records = [
        {"name": row.get("name", "")}
        for path in ir_files
        for row in load_jsonl(path)
    ]

    content_root = PF1_REPOS_DIR / "pf1-content" / "src"
    foundry_records = load_yaml_names([
        content_root / "pf-wondrous",
        content_root / "pf-magic-items",
        content_root / "pf-items",
    ])
    return ir_records + foundry_records


def resolve_md(item: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> tuple[str, bool]:
    """Resolve an item's markdown text, following single-hop `$pz_*` references."""
    raw_md = item.get("md") or ""
    if not isinstance(raw_md, str):
        return "", False
    stripped = raw_md.strip()
    if stripped.startswith("$pz_"):
        target = by_id.get(stripped[1:], {})
        target_md = target.get("md") or ""
        return (target_md if isinstance(target_md, str) else ""), True
    return raw_md, False


def clean_markdown(text: str) -> str:
    """Convert markdown snippet into normalized single-line plain text."""
    s = text.replace("\\[", "[").replace("\\]", "]").replace("\\_", "_").replace("\\*", "*").replace("\\&", "&")
    s = MD_LINK_RE.sub(r"\1", s)
    s = re.sub(r"```.*?```", " ", s, flags=re.DOTALL)
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.MULTILINE)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", s)
    s = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", s)
    s = s.replace("`", "").replace("|", " ")
    return re.sub(r"\s+", " ", s).strip()


def truncate_summary(text: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    """Truncate text at a word boundary so its length is at most `limit`."""
    if len(text) <= limit:
        return text
    clipped = text[: limit - 3]
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    clipped = clipped.rstrip(" ,;:-")
    return f"{clipped}..."


def normalize_slot(item: dict[str, Any], resolved_md: str) -> str | None:
    """Extract and canonicalize an item's equipment slot."""
    raw_slot = item.get("itemSlot")
    if not raw_slot and resolved_md:
        match = SLOT_RE.search(resolved_md)
        if match:
            raw_slot = match.group(1)
    if not raw_slot:
        return None

    s = clean_markdown(str(raw_slot)).lower()
    s = re.sub(r"\s*\(_?nethys:[^)]*\)", "", s).strip()
    if not s or s in {"-", "—", "n/a"}:
        return None
    return SLOT_SYNONYMS.get(s, s)


def parse_cl(item: dict[str, Any], resolved_md: str) -> int | None:
    """Extract integer caster level from structured field or markdown header."""
    raw_cl = item.get("casterLevel")
    if isinstance(raw_cl, int) and not isinstance(raw_cl, bool):
        return raw_cl
    if resolved_md:
        match = CL_RE.search(resolved_md)
        if match:
            num_match = CL_INT_RE.match(match.group(1).strip())
            if num_match:
                return int(num_match.group(1))
    return None


def parse_aura(resolved_md: str) -> str | None:
    """Extract cleaned aura string from markdown header."""
    if not resolved_md:
        return None
    match = AURA_RE.search(resolved_md)
    if not match:
        return None
    val = clean_markdown(match.group(1)).rstrip(";., ").strip()
    if not val or val.lower() in {"-", "—", "none", "n/a", "(no school)"}:
        return None
    return val


def _parse_currency_to_gp(raw: str) -> float | None:
    """Convert a single gp/sp/cp price string to float gp, or return None."""
    match = SINGLE_GP_RE.match(raw.strip())
    if not match:
        return None
    amount = float(match.group(1).replace(",", ""))
    unit = match.group(2).lower()
    if unit == "gp":
        return amount
    if unit == "sp":
        return round(amount / 10.0, 4)
    if unit == "cp":
        return round(amount / 100.0, 4)
    return None


def parse_price(item: dict[str, Any], resolved_md: str, is_md_ref: bool) -> tuple[float | None, str | None]:
    """Extract `(price_gp, price_raw)` preferring structured cost/modifier over markdown."""
    cost = item.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        val = float(cost)
        display = int(val) if val.is_integer() else val
        return val, f"{display:,} gp"

    if isinstance(cost, str) and cost.strip():
        raw = cost.strip()
        return _parse_currency_to_gp(raw), raw

    mpm = item.get("magicPriceModifier")
    if mpm is not None and str(mpm).strip():
        raw = str(mpm).strip()
        return _parse_currency_to_gp(raw), raw

    if not is_md_ref and resolved_md:
        match = PRICE_RE.search(resolved_md)
        if match:
            raw = clean_markdown(match.group(1)).strip()
            if raw and raw.lower() not in {"-", "—", "none", "n/a", "varies", "special"}:
                return _parse_currency_to_gp(raw), raw
            if raw.lower() in {"varies", "special"}:
                return None, raw

    return None, None


def build_short_summary(item: dict[str, Any], resolved_md: str, is_md_ref: bool) -> str:
    """Build a plain-text summary <= 260 characters for an Artemis item."""
    parts: list[str] = []
    strength = str(item.get("strength") or "").strip()
    shape = str(item.get("shape") or "").strip()
    effect = str(item.get("effect") or "").strip()

    if effect and effect.lower() != "none":
        prefix = " ".join(p for p in (strength, shape) if p)
        parts.append(f"{prefix}: {effect}" if prefix else effect)
    elif strength or shape:
        prefix = " ".join(p for p in (strength, shape) if p)
        if prefix:
            parts.append(f"{prefix}.")

    if not (effect and effect.lower() != "none" and is_md_ref):
        desc_text = ""
        if resolved_md:
            if "### Description" in resolved_md:
                after_desc = resolved_md.split("### Description", 1)[1]
                after_desc = re.split(r"\n###\s+(?:Construction|Destruction|History)\b", after_desc, maxsplit=1)[0]
                desc_text = clean_markdown(after_desc)
            else:
                lines = [ln.strip() for ln in resolved_md.splitlines() if ln.strip()]
                body_lines = [
                    ln for ln in lines
                    if not ln.startswith(("**Source**", "**Aura**", "**Slot**", "**Price**", "**Cost**", "**Introduced In**"))
                ]
                desc_text = clean_markdown(" ".join(body_lines))
        if desc_text:
            parts.append(desc_text)

    combined = " ".join(parts).strip()
    if not combined:
        cat = str(item.get("itemCategory") or "Item").strip()
        combined = f"{item.get('name', 'Unnamed item')} ({cat})."
    return truncate_summary(combined, MAX_SUMMARY_CHARS)


def price_tier_label(price_gp: float | None) -> str:
    """Assign an item to one of the five standard summary price tiers."""
    if price_gp is None:
        return "unpriced/artifact"
    if price_gp <= 1000.0:
        return "<= 1,000 gp"
    if price_gp <= 10000.0:
        return "1,001-10,000 gp"
    if price_gp <= 50000.0:
        return "10,001-50,000 gp"
    return "> 50,000 gp"


def normalize_delta_items(art_items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter Artemis items against local corpora and normalize every delta item."""
    by_id = {str(it["id"]): it for it in art_items if it.get("id")}
    combined_local = load_combined_local_items()

    art_idx = build_index(art_items)
    comb_idx = build_index(combined_local)
    diff_comb = diff_corpora(art_idx, comb_idx)

    delta_raw = [art_items[i] for i in diff_comb["only_left_indices"]]
    slug_counts = Counter(make_slug(str(it.get("name") or "")) for it in delta_raw)

    normalized_rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for it in delta_raw:
        artemis_id = str(it.get("id") or "").strip()
        name = str(it.get("name") or "").strip()
        slug = make_slug(name)
        item_id = f"item:artemis:{slug}_{artemis_id}" if slug_counts[slug] > 1 else f"item:artemis:{slug}"
        if item_id in seen_ids:
            item_id = f"item:artemis:{slug}_{artemis_id}"
        seen_ids.add(item_id)

        resolved_md, is_md_ref = resolve_md(it, by_id)
        price_gp, price_raw = parse_price(it, resolved_md, is_md_ref)
        pfs_bool, pfs_status = extract_pfs_status(it)

        entry = {
            "id": item_id,
            "artemis_id": artemis_id,
            "entity_type": "item_catalog_delta",
            "name": name,
            "slug": slug,
            "item_category": str(it.get("itemCategory") or "Unknown").strip(),
            "slot": normalize_slot(it, resolved_md),
            "price_gp": price_gp,
            "price_raw": price_raw,
            "cl": parse_cl(it, resolved_md),
            "aura": parse_aura(resolved_md),
            "pfs_legal": pfs_bool,
            "pfs_status": pfs_status,
            "sources": [str(s).strip() for s in (it.get("sources") or []) if str(s).strip()],
            "aon_url": it.get("url"),
            "short_summary": build_short_summary(it, resolved_md, is_md_ref),
            "source_origin": "artemis_tabletop_api",
            "original_book_verified": False,
        }
        normalized_rows.append(entry)

    summary = build_summary_report(
        total_artemis=len(art_items),
        combined_local_count=len(combined_local),
        normalized_rows=normalized_rows,
        duplicate_slug_count=sum(1 for c in slug_counts.values() if c > 1),
    )
    return normalized_rows, summary


def select_spotlight_items(
    rows: list[dict[str, Any]],
    categories: set[str],
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Select high-impact representative items from the given category set."""
    candidates = [r for r in rows if r["item_category"] in categories]
    # Prefer PFS-legal items, higher CL / higher price or enhancement modifier, and non-empty summaries
    def sort_key(r: dict[str, Any]) -> tuple[int, int, float, str]:
        pfs_rank = 2 if r["pfs_status"] == "legal" else (1 if r["pfs_status"] == "conditional" else 0)
        cl_rank = r["cl"] or 0
        price_rank = r["price_gp"] if r["price_gp"] is not None else 0.0
        return (pfs_rank, cl_rank, price_rank, r["name"])

    ordered = sorted(candidates, key=sort_key, reverse=True)
    # Deduplicate spotlight names so distinct items are showcased
    seen_names: set[str] = set()
    picked: list[dict[str, Any]] = []
    for r in ordered:
        if r["name"] in seen_names:
            continue
        seen_names.add(r["name"])
        picked.append({
            "id": r["id"],
            "artemis_id": r["artemis_id"],
            "name": r["name"],
            "item_category": r["item_category"],
            "slot": r["slot"],
            "price_gp": r["price_gp"],
            "price_raw": r["price_raw"],
            "cl": r["cl"],
            "pfs_legal": r["pfs_legal"],
            "pfs_status": r["pfs_status"],
            "sources": r["sources"],
            "short_summary": r["short_summary"],
            "aon_url": r["aon_url"],
        })
        if len(picked) >= limit:
            break
    return picked


def build_summary_report(
    total_artemis: int,
    combined_local_count: int,
    normalized_rows: list[dict[str, Any]],
    duplicate_slug_count: int,
) -> dict[str, Any]:
    """Assemble counts, category/slot/price/PFS distributions, and category spotlights."""
    by_category: Counter[str] = Counter()
    by_slot: Counter[str] = Counter()
    by_price_tier: Counter[str] = Counter()
    by_pfs_status: Counter[str] = Counter()
    pfs_bool_counts: Counter[str] = Counter()

    for r in normalized_rows:
        by_category[r["item_category"]] += 1
        by_slot[r["slot"] or "unspecified"] += 1
        by_price_tier[price_tier_label(r["price_gp"])] += 1
        by_pfs_status[r["pfs_status"]] += 1
        pfs_bool_counts[str(r["pfs_legal"]).lower()] += 1

    tier_order = ["<= 1,000 gp", "1,001-10,000 gp", "10,001-50,000 gp", "> 50,000 gp", "unpriced/artifact"]
    price_tier_distribution = {tier: by_price_tier[tier] for tier in tier_order}

    spotlight_specs = [
        ("Ioun Stones", {"Ioun Stones"}),
        ("Rods", {"Rods"}),
        ("Melee/Ranged Weapon Qualities", {"Melee Weapon Qualities", "Ranged Weapon Qualities"}),
        ("Wondrous Items", {"Wondrous Items"}),
        ("Artifacts", {"Minor Artifact", "Major Artifact", "Metagame Artifact", "Transendent Artifact"}),
    ]
    spotlights = {
        label: {
            "total_in_delta": sum(by_category[c] for c in cats),
            "items": select_spotlight_items(normalized_rows, cats, limit=12),
        }
        for label, cats in spotlight_specs
    }

    return {
        "source_origin": "artemis_tabletop_api",
        "original_book_verified": False,
        "counts": {
            "total_artemis_items": total_artemis,
            "combined_local_corpus_records": combined_local_count,
            "total_delta_items_exported": len(normalized_rows),
            "unique_ids_exported": len({r["id"] for r in normalized_rows}),
            "duplicate_slug_groups_disambiguated": duplicate_slug_count,
        },
        "breakdown_by_item_category": dict(by_category.most_common()),
        "breakdown_by_slot": dict(by_slot.most_common()),
        "price_tier_distribution": price_tier_distribution,
        "pfs_legality_counts": {
            "by_boolean": dict(pfs_bool_counts),
            "by_status": dict(by_pfs_status),
        },
        "spotlights": spotlights,
    }


def write_outputs(normalized_rows: list[dict[str, Any]], summary: dict[str, Any]) -> int:
    """Write normalized delta JSONL and summary JSON to disk; return JSONL byte size."""
    DELTA_ITEMS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with DELTA_ITEMS_PATH.open("w", encoding="utf-8") as fh:
        for row in normalized_rows:
            fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

    jsonl_bytes = DELTA_ITEMS_PATH.stat().st_size
    summary["counts"]["jsonl_bytes"] = jsonl_bytes
    summary["counts"]["jsonl_mb"] = round(jsonl_bytes / (1024 * 1024), 3)

    OUT_SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_SUMMARY_PATH.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return jsonl_bytes


def main() -> None:
    """Run the Artemis delta items normalization pipeline and print verification summary."""
    art_items = json.loads((ARTEMIS_DIR / "items.json").read_text(encoding="utf-8"))
    normalized_rows, summary = normalize_delta_items(art_items)
    jsonl_bytes = write_outputs(normalized_rows, summary)

    print("=== ARTEMIS DELTA ITEMS NORMALIZER ===")
    print(f"Total Artemis items: {summary['counts']['total_artemis_items']}")
    print(f"Total delta items exported: {summary['counts']['total_delta_items_exported']}")
    print(f"Unique IDs exported: {summary['counts']['unique_ids_exported']}")
    print(f"JSONL written: {DELTA_ITEMS_PATH} ({jsonl_bytes:,} bytes / {summary['counts']['jsonl_mb']} MB)")
    print(f"Summary written: {OUT_SUMMARY_PATH}")
    print("Price tiers:", summary["price_tier_distribution"])
    print("PFS status counts:", summary["pfs_legality_counts"]["by_status"])


if __name__ == "__main__":
    main()
