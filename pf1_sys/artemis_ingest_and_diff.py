"""Artemis Tabletop Public API Ingest and Foundry/Local Corpus Coverage Diff Auditor.

Fetches (once, caching locally in data/artemis_api/) public bulk JSON endpoints from
artemis-tabletop.com, inspects their schemas, normalizes names (exact normalized and
Paizo comma-inversion canonicalized), diffs spells, bestiary creatures, and items
against local IR datasets and FoundryVTT repos, exports missing Artemis spells to
dataset/pf1_ir_v1/shards/artemis_delta_spells.json, and writes the full audit
report to out/pf1_artemis_vs_foundry_coverage_diff.json.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

USER_AGENT = "PF1eAlgebraicEngine-CoverageAudit/1.0"

ROOT = Path(__file__).resolve().parent.parent
ARTEMIS_DIR = ROOT / "data" / "artemis_api"
DATASET_DIR = ROOT / "dataset" / "pf1_ir_v1"
PF1_REPOS_DIR = ROOT / "data" / "pf1_repos"
OUT_REPORT = ROOT / "out" / "pf1_artemis_vs_foundry_coverage_diff.json"
DELTA_SPELLS_PATH = DATASET_DIR / "shards" / "artemis_delta_spells.json"

ENDPOINTS = [
    ("spells", "https://www.artemis-tabletop.com/api/spells", ARTEMIS_DIR / "spells.json", False),
    ("bestiary", "https://www.artemis-tabletop.com/api/bestiary", ARTEMIS_DIR / "bestiary.json", False),
    ("items", "https://www.artemis-tabletop.com/api/items", ARTEMIS_DIR / "items.json", False),
    ("polymorph", "https://www.artemis-tabletop.com/api/bestiary/polymorph", ARTEMIS_DIR / "polymorph.json", True),
]

SBL_CR_SUFFIX_RE = re.compile(r"\s*\(CR\s*[^)]*\)\s*$", re.IGNORECASE)
SBL_CLASS_SUFFIX_RE = re.compile(r"\s*\((?:[^()]*|\([^()]*\))*\b\d+\)\s*$")


def fetch_endpoints_once() -> dict[str, dict[str, Any]]:
    """Fetch bulk Artemis endpoints at most once into data/artemis_api/."""
    ARTEMIS_DIR.mkdir(parents=True, exist_ok=True)
    status_map: dict[str, dict[str, Any]] = {}
    headers = {"User-Agent": USER_AGENT}

    for key, url, dest, strict_json_ct in ENDPOINTS:
        if dest.exists():
            status_map[key] = {
                "url": url,
                "path": str(dest.relative_to(ROOT)),
                "status": "cached",
                "bytes": dest.stat().st_size,
            }
            continue

        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                ct = resp.headers.get("Content-Type", "")
                raw = resp.read()
                if strict_json_ct and "application/json" not in ct.lower():
                    status_map[key] = {
                        "url": url,
                        "path": None,
                        "status": f"skipped_non_json_content_type:{ct}",
                        "bytes": len(raw),
                    }
                    continue
                json.loads(raw.decode("utf-8"))
                dest.write_bytes(raw)
                status_map[key] = {
                    "url": url,
                    "path": str(dest.relative_to(ROOT)),
                    "status": "fetched",
                    "content_type": ct,
                    "bytes": len(raw),
                }
        except (urllib.error.URLError, urllib.error.HTTPError, ValueError, UnicodeDecodeError) as exc:
            status_map[key] = {
                "url": url,
                "path": None,
                "status": f"error:{exc}",
                "bytes": 0,
            }
    return status_map


def normalize_exact(name: str) -> str:
    """Normalize a name by lowercasing and stripping punctuation/apostrophes/hyphens."""
    s = name.strip().lower()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u2013", "-").replace("\u2014", "-")
    s = re.sub(r"['\"`]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def canonicalize_comma(name: str) -> str:
    """Canonicalize Paizo comma-inverted names such as 'Cure Light Wounds, Mass'."""
    s = name.strip()
    if "," not in s:
        return normalize_exact(s)
    parts = [p.strip() for p in s.split(",") if p.strip()]
    if len(parts) >= 2:
        flipped = " ".join(reversed(parts))
        return normalize_exact(flipped)
    return normalize_exact(s)


def name_variants(name: str) -> set[str]:
    """Return both exact normalized and comma-canonicalized keys for a name."""
    exact = normalize_exact(name)
    comma = canonicalize_comma(name)
    return {v for v in (exact, comma) if v}


def make_slug(name: str) -> str:
    """Create a clean snake_case slug from a spell name."""
    return re.sub(r"[^a-z0-9]+", "_", normalize_exact(name)).strip("_")


def strip_sbl_title_suffix(name: str) -> str:
    """Strip Foundry statblock-library trailing '(CR X)' or '(class N)' tags."""
    s = name.strip()
    s2 = SBL_CR_SUFFIX_RE.sub("", s).strip()
    if s2 != s:
        return s2
    s3 = SBL_CLASS_SUFFIX_RE.sub("", s).strip()
    return s3 if s3 else s


def extract_yaml_top_name(text: str) -> tuple[str | None, bool]:
    """Extract top-level YAML `name` and detect Foundry folder files without `import yaml`."""
    lines = text.splitlines()
    is_folder = False
    for line in lines[:12]:
        if line.startswith("_key:") and "!folders!" in line:
            is_folder = True
            break
    if is_folder:
        return None, True

    for idx, line in enumerate(lines):
        if line.startswith("name:"):
            val = line[5:].strip()
            if val in (">-", ">", "|-", "|", ""):
                parts: list[str] = []
                for cont in lines[idx + 1 : idx + 15]:
                    if cont.startswith((" ", "\t")) and cont.strip():
                        parts.append(cont.strip())
                    else:
                        break
                joined = " ".join(parts).strip()
                return (joined if joined else None), False
            if (val.startswith("'") and val.endswith("'")) or (val.startswith('"') and val.endswith('"')):
                val = val[1:-1].replace("''", "'").replace('\\"', '"')
            return val.strip(), False
    return None, False


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Load non-empty lines from a JSONL file."""
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_yaml_names(directories: list[Path], strip_sbl: bool = False) -> list[dict[str, str]]:
    """Read entry names from Foundry YAML files across the given directories."""
    records: list[dict[str, str]] = []
    for base in directories:
        if not base.exists():
            continue
        yaml_paths = sorted(set(base.rglob("*.yaml")) | set(base.rglob("*.yml")))
        for path in yaml_paths:
            text = path.read_text(encoding="utf-8", errors="replace")
            raw_name, is_folder = extract_yaml_top_name(text)
            if is_folder or not raw_name:
                continue
            clean_name = strip_sbl_title_suffix(raw_name) if strip_sbl else raw_name
            pack = path.relative_to(base).parts[0] if len(path.relative_to(base).parts) > 1 else base.name
            records.append({
                "name": clean_name,
                "raw_name": raw_name,
                "pack": pack,
                "file": str(path.relative_to(ROOT)),
            })
    return records


def inspect_schema(data: Any) -> dict[str, Any]:
    """Summarize top-level shape and keys of an Artemis JSON payload."""
    if isinstance(data, list):
        all_keys: Counter[str] = Counter()
        for row in data:
            if isinstance(row, dict):
                all_keys.update(row.keys())
        return {
            "top_level_type": "list",
            "record_count": len(data),
            "all_keys_sorted": sorted(all_keys.keys()),
            "key_presence_counts": dict(sorted(all_keys.items())),
        }
    if isinstance(data, dict):
        return {
            "top_level_type": "dict",
            "record_count": len(data),
            "keys": list(data.keys()),
            "value_types": sorted({type(v).__name__ for v in data.values()}),
        }
    return {"top_level_type": type(data).__name__, "record_count": 0}


def build_index(records: list[dict[str, Any]], name_key: str = "name") -> dict[str, Any]:
    """Build exact-normalized and comma-canonicalized lookup structures for a corpus."""
    exact_to_indices: dict[str, list[int]] = defaultdict(list)
    canon_to_indices: dict[str, list[int]] = defaultdict(list)
    variant_to_indices: dict[str, list[int]] = defaultdict(list)

    for idx, rec in enumerate(records):
        nm = str(rec.get(name_key) or "").strip()
        if not nm:
            continue
        ex = normalize_exact(nm)
        cn = canonicalize_comma(nm)
        if ex:
            exact_to_indices[ex].append(idx)
            variant_to_indices[ex].append(idx)
        if cn:
            canon_to_indices[cn].append(idx)
            variant_to_indices[cn].append(idx)

    return {
        "records": records,
        "exact_to_indices": exact_to_indices,
        "canon_to_indices": canon_to_indices,
        "variant_to_indices": variant_to_indices,
        "unique_exact_count": len(exact_to_indices),
        "unique_canon_count": len(canon_to_indices),
    }


def diff_corpora(left_idx: dict[str, Any], right_idx: dict[str, Any]) -> dict[str, Any]:
    """Compare two indexed corpora under both exact normalized and canonicalized-comma matching."""
    left_records = left_idx["records"]
    right_records = right_idx["records"]

    exact_matched_left_rec = 0
    canon_matched_left_rec = 0
    only_left_indices: list[int] = []

    for i, rec in enumerate(left_records):
        nm = str(rec.get("name") or "").strip()
        ex = normalize_exact(nm)
        variants = name_variants(nm)
        if ex in right_idx["exact_to_indices"]:
            exact_matched_left_rec += 1
        if any(v in right_idx["variant_to_indices"] for v in variants):
            canon_matched_left_rec += 1
        else:
            only_left_indices.append(i)

    exact_matched_right_rec = 0
    canon_matched_right_rec = 0
    only_right_indices: list[int] = []

    for j, rec in enumerate(right_records):
        nm = str(rec.get("name") or "").strip()
        ex = normalize_exact(nm)
        variants = name_variants(nm)
        if ex in left_idx["exact_to_indices"]:
            exact_matched_right_rec += 1
        if any(v in left_idx["variant_to_indices"] for v in variants):
            canon_matched_right_rec += 1
        else:
            only_right_indices.append(j)

    exact_unique_overlap = len(set(left_idx["exact_to_indices"].keys()) & set(right_idx["exact_to_indices"].keys()))
    canon_unique_left_matched = sum(
        1 for ex_key in left_idx["exact_to_indices"]
        if any(
            v in right_idx["variant_to_indices"]
            for v in name_variants(left_records[left_idx["exact_to_indices"][ex_key][0]]["name"])
        )
    )
    canon_unique_right_matched = sum(
        1 for ex_key in right_idx["exact_to_indices"]
        if any(
            v in left_idx["variant_to_indices"]
            for v in name_variants(right_records[right_idx["exact_to_indices"][ex_key][0]]["name"])
        )
    )

    comma_rescued_left = [
        left_records[i]["name"]
        for i in range(len(left_records))
        if normalize_exact(left_records[i]["name"]) not in right_idx["exact_to_indices"]
        and any(v in right_idx["variant_to_indices"] for v in name_variants(left_records[i]["name"]))
    ]

    return {
        "left_total_records": len(left_records),
        "left_unique_exact_names": left_idx["unique_exact_count"],
        "right_total_records": len(right_records),
        "right_unique_exact_names": right_idx["unique_exact_count"],
        "exact_normalized": {
            "left_records_matched": exact_matched_left_rec,
            "right_records_matched": exact_matched_right_rec,
            "unique_names_overlap": exact_unique_overlap,
        },
        "canonicalized_comma": {
            "left_records_matched": canon_matched_left_rec,
            "right_records_matched": canon_matched_right_rec,
            "left_unique_names_matched": canon_unique_left_matched,
            "right_unique_names_matched": canon_unique_right_matched,
            "comma_rescued_count": len(comma_rescued_left),
            "comma_rescued_samples": comma_rescued_left[:15],
        },
        "only_in_left_record_count": len(only_left_indices),
        "only_in_right_record_count": len(only_right_indices),
        "only_left_indices": only_left_indices,
        "only_right_indices": only_right_indices,
    }


def extract_pfs_status(spell: dict[str, Any]) -> tuple[bool, str]:
    """Return (is_pfs_legal_unconditional_or_tagged, status_label) for an Artemis spell."""
    tags = spell.get("tags") or []
    names = {str(t.get("name") or "").strip() for t in tags if isinstance(t, dict)}
    if "PFS" in names:
        return True, "legal"
    if any(n.startswith("PFS") for n in names):
        return True, "conditional"
    if "3.5" in names:
        return False, "3.5_material"
    return False, "untagged_or_not_legal"


def analyze_spells(art_spells: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compare Artemis spells against local IR catalogs and Foundry pf1-core spells."""
    catalog_rows = load_jsonl(DATASET_DIR / "spells_catalog.jsonl")
    compiled_rows = load_jsonl(DATASET_DIR / "spells.jsonl")
    core_yaml_rows = load_yaml_names([PF1_REPOS_DIR / "pf1-core" / "packs" / "spells"])

    art_idx = build_index(art_spells)
    cat_idx = build_index(catalog_rows)
    comp_idx = build_index(compiled_rows)
    core_idx = build_index(core_yaml_rows)

    diff_catalog = diff_corpora(art_idx, cat_idx)
    diff_compiled = diff_corpora(art_idx, comp_idx)
    diff_core = diff_corpora(art_idx, core_idx)

    # Breakdown of Artemis spells missing from spells_catalog.jsonl
    missing_cat_indices = diff_catalog["only_left_indices"]
    missing_by_source: Counter[str] = Counter()
    missing_by_class: Counter[str] = Counter()
    missing_by_pfs: Counter[str] = Counter()
    delta_shard: list[dict[str, Any]] = []
    notable_candidates: list[dict[str, Any]] = []

    for i in missing_cat_indices:
        sp = art_spells[i]
        src = str(sp.get("source") or "Unknown").strip()
        missing_by_source[src] += 1
        s_lists = sp.get("spellLists") or {}
        for cls_name in s_lists.keys():
            missing_by_class[cls_name] += 1
        pfs_bool, pfs_label = extract_pfs_status(sp)
        missing_by_pfs[pfs_label] += 1

        delta_entry = {
            "id": sp.get("id"),
            "name": sp.get("name"),
            "slug": make_slug(str(sp.get("name") or "")),
            "school": sp.get("school"),
            "subschool": sp.get("subschool"),
            "descriptors": sp.get("descriptors") or [],
            "components": sp.get("components") or [],
            "spell_lists": s_lists,
            "short_description": sp.get("short_description"),
            "aon_url": sp.get("url"),
            "pfs_legal": pfs_bool,
            "source_book": src,
            "source_origin": "artemis_tabletop_api",
            "original_book_verified": False,
        }
        delta_shard.append(delta_entry)
        notable_candidates.append({
            "name": sp.get("name"),
            "source": src,
            "school": sp.get("school"),
            "spell_lists": s_lists,
            "pfs_status": pfs_label,
            "allerseelen_rating": sp.get("allerseelenRating") or 0,
            "po_count": sp.get("poCount") or 0,
            "class_count": len(s_lists),
            "short_description": sp.get("short_description"),
            "url": sp.get("url"),
        })

    notable_candidates.sort(
        key=lambda x: (x["pfs_status"] == "legal", x["allerseelen_rating"], x["po_count"], x["class_count"]),
        reverse=True,
    )

    # Breakdown of Artemis spells missing from pf1-core
    missing_core_by_source: Counter[str] = Counter()
    for i in diff_core["only_left_indices"]:
        missing_core_by_source[str(art_spells[i].get("source") or "Unknown").strip()] += 1

    # Occult + Unchained Summoner class-list coverage audit vs spells_catalog.jsonl
    class_mapping = [
        ("Psychic", "psychic"),
        ("Mesmerist", "mesmerist"),
        ("Occultist", "occultist"),
        ("Spiritualist", "spiritualist"),
        ("Medium", "medium"),
        ("Unchained Summoner", "summoner_unchained", "UnSummoner"),
    ]
    occult_audit: dict[str, Any] = {}
    for entry in class_mapping:
        if len(entry) == 2:
            display_name, cat_key = entry
            art_key = display_name
        else:
            display_name, cat_key, art_key = entry

        art_cls_spells = [sp for sp in art_spells if art_key in (sp.get("spellLists") or {})]
        cat_cls_spells = [row for row in catalog_rows if cat_key in (row.get("class_levels") or {})]

        cat_cls_variants: set[str] = set()
        for row in cat_cls_spells:
            cat_cls_variants.update(name_variants(row["name"]))

        missing_from_cat_cls = [
            sp["name"] for sp in art_cls_spells
            if not (name_variants(sp["name"]) & cat_cls_variants)
        ]
        # Distinguish: spell itself missing from catalog vs spell exists in catalog without this class tag
        missing_spell_entirely = [
            nm for nm in missing_from_cat_cls
            if not (name_variants(nm) & set(cat_idx["variant_to_indices"].keys()))
        ]
        missing_class_tag_only = [
            nm for nm in missing_from_cat_cls
            if (name_variants(nm) & set(cat_idx["variant_to_indices"].keys()))
        ]
        occult_audit[display_name] = {
            "artemis_key": art_key,
            "catalog_key": cat_key,
            "artemis_count": len(art_cls_spells),
            "spells_catalog_count": len(cat_cls_spells),
            "artemis_matched_on_catalog_class_list": len(art_cls_spells) - len(missing_from_cat_cls),
            "artemis_missing_from_catalog_class_list": len(missing_from_cat_cls),
            "missing_spell_entirely_count": len(missing_spell_entirely),
            "present_in_catalog_but_missing_class_tag_count": len(missing_class_tag_only),
            "missing_spell_samples": missing_spell_entirely[:15],
            "missing_class_tag_samples": missing_class_tag_only[:15],
        }

    def summarize_diff(d: dict[str, Any], left_list: list[dict[str, Any]], right_list: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "left_total_records": d["left_total_records"],
            "left_unique_exact_names": d["left_unique_exact_names"],
            "right_total_records": d["right_total_records"],
            "right_unique_exact_names": d["right_unique_exact_names"],
            "exact_normalized": d["exact_normalized"],
            "canonicalized_comma": d["canonicalized_comma"],
            "only_in_artemis_count": d["only_in_left_record_count"],
            "only_in_local_count": d["only_in_right_record_count"],
            "only_in_local_samples": [right_list[idx]["name"] for idx in d["only_right_indices"][:30]],
        }

    report = {
        "counts": {
            "artemis_api_spells": len(art_spells),
            "spells_catalog_jsonl": len(catalog_rows),
            "spells_jsonl_compiled": len(compiled_rows),
            "pf1_core_packs_spells": len(core_yaml_rows),
        },
        "vs_spells_catalog_jsonl": {
            **summarize_diff(diff_catalog, art_spells, catalog_rows),
            "only_in_artemis_by_source_top30": missing_by_source.most_common(30),
            "only_in_artemis_by_class_list": missing_by_class.most_common(),
            "only_in_artemis_by_pfs_status": dict(missing_by_pfs),
            "top_40_notable_missing_from_catalog": notable_candidates[:40],
        },
        "vs_spells_jsonl_compiled": summarize_diff(diff_compiled, art_spells, compiled_rows),
        "vs_pf1_core_packs_spells": {
            **summarize_diff(diff_core, art_spells, core_yaml_rows),
            "only_in_artemis_by_source_top20": missing_core_by_source.most_common(20),
        },
        "occult_and_unchained_summoner_vs_catalog": occult_audit,
        "delta_shard_exported": {
            "path": str(DELTA_SPELLS_PATH.relative_to(ROOT)),
            "count": len(delta_shard),
        },
    }
    return report, delta_shard


def cr_band(cr_raw: Any) -> str:
    """Bucket a creature CR string into a readable CR band."""
    if cr_raw is None:
        return "Unknown"
    s = str(cr_raw).strip()
    try:
        if "/" in s:
            num, den = s.split("/", 1)
            val = float(num) / float(den)
        else:
            val = float(s)
    except ValueError:
        return "Unknown"
    if val < 1:
        return "CR < 1"
    if val <= 4:
        return "CR 1-4"
    if val <= 8:
        return "CR 5-8"
    if val <= 12:
        return "CR 9-12"
    if val <= 16:
        return "CR 13-16"
    if val <= 20:
        return "CR 17-20"
    return "CR 21+"


def base_creature_type(raw_type: Any) -> str:
    """Extract the base creature type before parenthetical subtypes."""
    if not raw_type:
        return "unknown"
    return str(raw_type).split("(", 1)[0].strip().lower() or "unknown"


def analyze_bestiary(art_bestiary: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare Artemis bestiary against Foundry pf1-statblock-library packs."""
    sbl_root = PF1_REPOS_DIR / "pf1-statblock-library" / "src"
    b16_dirs = [sbl_root / "sb-bestiaries1-3", sbl_root / "sb-bestiaries4-6"]
    all_sbl_dirs = sorted(p for p in sbl_root.iterdir() if p.is_dir() and p.name.startswith("sb-"))

    sbl_b16_rows = load_yaml_names(b16_dirs, strip_sbl=True)
    sbl_all_rows = load_yaml_names(all_sbl_dirs, strip_sbl=True)

    art_idx = build_index(art_bestiary)
    b16_idx = build_index(sbl_b16_rows)
    all_idx = build_index(sbl_all_rows)

    diff_b16 = diff_corpora(art_idx, b16_idx)
    diff_all = diff_corpora(art_idx, all_idx)

    # Creatures only in Artemis vs ALL 48 SBL packs
    only_art_vs_all_types: Counter[str] = Counter()
    only_art_vs_all_cr: Counter[str] = Counter()
    only_art_vs_all_sources: Counter[str] = Counter()
    only_art_samples: list[dict[str, Any]] = []

    for i in diff_all["only_left_indices"]:
        cr_entry = art_bestiary[i]
        only_art_vs_all_types[base_creature_type(cr_entry.get("type"))] += 1
        only_art_vs_all_cr[cr_band(cr_entry.get("cr"))] += 1
        for src in (cr_entry.get("sources") or ["Unknown"]):
            only_art_vs_all_sources[str(src)] += 1
        if len(only_art_samples) < 30:
            only_art_samples.append({
                "name": cr_entry.get("name"),
                "cr": cr_entry.get("cr"),
                "type": cr_entry.get("type"),
                "size": cr_entry.get("size"),
                "sources": cr_entry.get("sources") or [],
            })

    # Also breakdown vs Bestiaries 1-6 specifically
    only_art_vs_b16_types: Counter[str] = Counter()
    only_art_vs_b16_cr: Counter[str] = Counter()
    for i in diff_b16["only_left_indices"]:
        cr_entry = art_bestiary[i]
        only_art_vs_b16_types[base_creature_type(cr_entry.get("type"))] += 1
        only_art_vs_b16_cr[cr_band(cr_entry.get("cr"))] += 1

    # Creatures only in SBL (all 48 packs) by pack
    only_sbl_by_pack: Counter[str] = Counter()
    only_sbl_samples: list[dict[str, str]] = []
    for j in diff_all["only_right_indices"]:
        rec = sbl_all_rows[j]
        only_sbl_by_pack[rec["pack"]] += 1
        if len(only_sbl_samples) < 30:
            only_sbl_samples.append({
                "name": rec["name"],
                "raw_name": rec["raw_name"],
                "pack": rec["pack"],
            })

    # Structured combat field coverage across all Artemis bestiary entries
    top_combat_fields = [
        "cr", "xp", "type", "size", "alignment", "meleeAttacks", "rangedAttacks",
        "specialAttacks", "specialAbilities", "specialQualities", "defensiveAbilities",
        "dr", "immunities", "resistances", "weaknesses", "auras", "castingSections",
        "psychicMagic", "feats", "senses", "movementAbilities", "healthAbilities",
    ]
    stats_combat_fields = [
        "ac", "ac_touch", "ac_flat", "hp", "fort", "ref", "will", "sr",
        "speeds", "init", "bab", "cmb", "cmd", "str", "dex", "con", "int",
        "wis", "cha", "skills", "space", "reach",
    ]
    total_b = len(art_bestiary)
    top_field_cov: dict[str, dict[str, Any]] = {}
    for field in top_combat_fields:
        cnt = sum(1 for b in art_bestiary if b.get(field) not in (None, "", [], {}))
        top_field_cov[field] = {"count": cnt, "pct": round(100.0 * cnt / total_b, 2) if total_b else 0.0}

    stats_field_cov: dict[str, dict[str, Any]] = {}
    for field in stats_combat_fields:
        cnt = sum(
            1 for b in art_bestiary
            if isinstance(b.get("stats"), dict) and b["stats"].get(field) not in (None, "", [], {})
        )
        stats_field_cov[field] = {"count": cnt, "pct": round(100.0 * cnt / total_b, 2) if total_b else 0.0}

    return {
        "counts": {
            "artemis_api_bestiary": len(art_bestiary),
            "artemis_unique_exact_names": art_idx["unique_exact_count"],
            "sbl_bestiaries_1_6": len(sbl_b16_rows),
            "sbl_all_48_packs": len(sbl_all_rows),
            "sbl_pack_count": len(all_sbl_dirs),
        },
        "vs_sbl_bestiaries_1_6": {
            "exact_normalized": diff_b16["exact_normalized"],
            "canonicalized_comma": diff_b16["canonicalized_comma"],
            "only_in_artemis_count": diff_b16["only_in_left_record_count"],
            "only_in_sbl_b1_6_count": diff_b16["only_in_right_record_count"],
            "only_in_artemis_by_base_type_top15": only_art_vs_b16_types.most_common(15),
            "only_in_artemis_by_cr_band": dict(only_art_vs_b16_cr),
            "only_in_sbl_b1_6_samples": [sbl_b16_rows[j]["raw_name"] for j in diff_b16["only_right_indices"][:25]],
        },
        "vs_sbl_all_48_packs": {
            "exact_normalized": diff_all["exact_normalized"],
            "canonicalized_comma": diff_all["canonicalized_comma"],
            "only_in_artemis_count": diff_all["only_in_left_record_count"],
            "only_in_sbl_all_count": diff_all["only_in_right_record_count"],
            "only_in_artemis_by_base_type": only_art_vs_all_types.most_common(),
            "only_in_artemis_by_cr_band": dict(only_art_vs_all_cr),
            "only_in_artemis_by_source_top20": only_art_vs_all_sources.most_common(20),
            "only_in_artemis_top_30_samples": only_art_samples,
            "only_in_sbl_by_pack_top25": only_sbl_by_pack.most_common(25),
            "only_in_sbl_samples": only_sbl_samples,
        },
        "artemis_structured_combat_fields": {
            "top_level_fields": top_field_cov,
            "nested_stats_fields": stats_field_cov,
        },
    }


def analyze_items(art_items: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare Artemis items against local IR item files and Foundry pf1-content packs."""
    ir_files = [
        ("items_standalone", DATASET_DIR / "items_standalone.jsonl"),
        ("items_dependent", DATASET_DIR / "items_dependent.jsonl"),
        ("weapons", DATASET_DIR / "weapons.jsonl"),
        ("armors_shields", DATASET_DIR / "armors_shields.jsonl"),
    ]
    ir_records: list[dict[str, Any]] = []
    ir_breakdown: dict[str, int] = {}
    for label, path in ir_files:
        rows = load_jsonl(path)
        ir_breakdown[label] = len(rows)
        for r in rows:
            ir_records.append({"name": r.get("name", ""), "source_file": label})

    content_root = PF1_REPOS_DIR / "pf1-content" / "src"
    pf_content_dirs = [
        content_root / "pf-wondrous",
        content_root / "pf-magic-items",
        content_root / "pf-items",
    ]
    foundry_records = load_yaml_names(pf_content_dirs)
    foundry_breakdown = Counter(r["pack"] for r in foundry_records)

    combined_local = ir_records + foundry_records

    art_idx = build_index(art_items)
    ir_idx = build_index(ir_records)
    foundry_idx = build_index(foundry_records)
    combined_idx = build_index(combined_local)

    diff_ir = diff_corpora(art_idx, ir_idx)
    diff_foundry = diff_corpora(art_idx, foundry_idx)
    diff_combined = diff_corpora(art_idx, combined_idx)

    # Category breakdown against combined local corpus
    cat_total: Counter[str] = Counter()
    cat_matched_combined: Counter[str] = Counter()
    cat_missing_combined: Counter[str] = Counter()
    cat_matched_ir: Counter[str] = Counter()

    missing_combined_set = set(diff_combined["only_left_indices"])
    missing_ir_set = set(diff_ir["only_left_indices"])
    missing_samples_by_cat: dict[str, list[str]] = defaultdict(list)

    for i, item in enumerate(art_items):
        cat = str(item.get("itemCategory") or "Unknown")
        cat_total[cat] += 1
        if i not in missing_combined_set:
            cat_matched_combined[cat] += 1
        else:
            cat_missing_combined[cat] += 1
            if len(missing_samples_by_cat[cat]) < 5:
                missing_samples_by_cat[cat].append(item.get("name", ""))
        if i not in missing_ir_set:
            cat_matched_ir[cat] += 1

    category_table = []
    for cat, total in cat_total.most_common():
        matched_comb = cat_matched_combined[cat]
        missing_comb = cat_missing_combined[cat]
        category_table.append({
            "itemCategory": cat,
            "artemis_count": total,
            "matched_combined_local": matched_comb,
            "missing_from_combined_local": missing_comb,
            "matched_ir_only": cat_matched_ir[cat],
            "coverage_pct_combined": round(100.0 * matched_comb / total, 2) if total else 0.0,
            "missing_samples": missing_samples_by_cat[cat],
        })

    return {
        "counts": {
            "artemis_api_items": len(art_items),
            "artemis_unique_exact_names": art_idx["unique_exact_count"],
            "ir_items_total": len(ir_records),
            "ir_breakdown": ir_breakdown,
            "foundry_pf_content_total": len(foundry_records),
            "foundry_breakdown": dict(foundry_breakdown),
            "combined_local_total": len(combined_local),
        },
        "vs_ir_items": {
            "exact_normalized": diff_ir["exact_normalized"],
            "canonicalized_comma": diff_ir["canonicalized_comma"],
            "only_in_artemis_count": diff_ir["only_in_left_record_count"],
            "only_in_ir_count": diff_ir["only_in_right_record_count"],
        },
        "vs_foundry_pf_content": {
            "exact_normalized": diff_foundry["exact_normalized"],
            "canonicalized_comma": diff_foundry["canonicalized_comma"],
            "only_in_artemis_count": diff_foundry["only_in_left_record_count"],
            "only_in_foundry_count": diff_foundry["only_in_right_record_count"],
        },
        "vs_combined_local": {
            "exact_normalized": diff_combined["exact_normalized"],
            "canonicalized_comma": diff_combined["canonicalized_comma"],
            "only_in_artemis_count": diff_combined["only_in_left_record_count"],
            "only_in_combined_local_count": diff_combined["only_in_right_record_count"],
        },
        "by_item_category": category_table,
    }


def analyze_polymorph(poly_path: Path, fetch_info: dict[str, Any]) -> dict[str, Any]:
    """Summarize /api/bestiary/polymorph if cached as JSON."""
    if not poly_path.exists():
        return {"available": False, "fetch_info": fetch_info}
    data = json.loads(poly_path.read_text(encoding="utf-8"))
    summary: dict[str, Any] = {
        "available": True,
        "fetch_info": fetch_info,
        "schema": inspect_schema(data),
    }
    if isinstance(data, dict):
        summary["entries"] = [
            {"key": k, "text_length": len(str(v)), "preview": str(v)[:160]}
            for k, v in data.items()
        ]
    return summary


def main() -> None:
    """Run Artemis API ingestion, coverage diffing, delta shard export, and reporting."""
    fetch_status = fetch_endpoints_once()

    art_spells = json.loads((ARTEMIS_DIR / "spells.json").read_text(encoding="utf-8"))
    art_bestiary = json.loads((ARTEMIS_DIR / "bestiary.json").read_text(encoding="utf-8"))
    art_items = json.loads((ARTEMIS_DIR / "items.json").read_text(encoding="utf-8"))
    poly_path = ARTEMIS_DIR / "polymorph.json"

    schemas = {
        "spells": inspect_schema(art_spells),
        "bestiary": inspect_schema(art_bestiary),
        "items": inspect_schema(art_items),
        "polymorph": inspect_schema(json.loads(poly_path.read_text(encoding="utf-8"))) if poly_path.exists() else None,
    }

    spells_report, delta_shard = analyze_spells(art_spells)
    bestiary_report = analyze_bestiary(art_bestiary)
    items_report = analyze_items(art_items)
    polymorph_report = analyze_polymorph(poly_path, fetch_status["polymorph"])

    DELTA_SPELLS_PATH.parent.mkdir(parents=True, exist_ok=True)
    DELTA_SPELLS_PATH.write_text(
        json.dumps(delta_shard, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    full_report = {
        "source_origin": "artemis_tabletop_api",
        "original_book_verified": False,
        "fetch_status": fetch_status,
        "artemis_schemas": schemas,
        "spells_coverage": spells_report,
        "bestiary_coverage": bestiary_report,
        "items_coverage": items_report,
        "polymorph_summary": polymorph_report,
    }
    OUT_REPORT.write_text(
        json.dumps(full_report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # Concise stdout summary
    print("=== ARTEMIS API COVERAGE DIFF SUMMARY ===")
    print(f"Report written: {OUT_REPORT}")
    print(f"Delta spells shard written: {DELTA_SPELLS_PATH} ({len(delta_shard)} spells)")
    print()

    sc = spells_report["counts"]
    print(f"[SPELLS] Artemis={sc['artemis_api_spells']}, spells_catalog={sc['spells_catalog_jsonl']}, "
          f"spells_compiled={sc['spells_jsonl_compiled']}, pf1_core={sc['pf1_core_packs_spells']}")
    for label, key in [
        ("vs spells_catalog", "vs_spells_catalog_jsonl"),
        ("vs spells_compiled", "vs_spells_jsonl_compiled"),
        ("vs pf1_core", "vs_pf1_core_packs_spells"),
    ]:
        blk = spells_report[key]
        print(
            f"  {label}: exact_matched={blk['exact_normalized']['left_records_matched']}, "
            f"comma_canon_matched={blk['canonicalized_comma']['left_records_matched']} "
            f"(+{blk['canonicalized_comma']['comma_rescued_count']} comma-rescued), "
            f"only_in_artemis={blk['only_in_artemis_count']}, only_in_local={blk['only_in_local_count']}"
        )
    print("  Top missing sources vs spells_catalog:", spells_report["vs_spells_catalog_jsonl"]["only_in_artemis_by_source_top30"][:10])
    print("  PFS breakdown of missing spells:", spells_report["vs_spells_catalog_jsonl"]["only_in_artemis_by_pfs_status"])
    print("  Occult + Unchained Summoner vs spells_catalog:")
    for cls_name, info in spells_report["occult_and_unchained_summoner_vs_catalog"].items():
        print(
            f"    {cls_name}: artemis={info['artemis_count']}, catalog={info['spells_catalog_count']}, "
            f"matched={info['artemis_matched_on_catalog_class_list']}, "
            f"missing_spell_entirely={info['missing_spell_entirely_count']}, "
            f"missing_class_tag_only={info['present_in_catalog_but_missing_class_tag_count']}"
        )
    print()

    bc = bestiary_report["counts"]
    print(f"[BESTIARY] Artemis={bc['artemis_api_bestiary']} (unique={bc['artemis_unique_exact_names']}), "
          f"SBL_B1_6={bc['sbl_bestiaries_1_6']}, SBL_All48={bc['sbl_all_48_packs']}")
    for label, key in [("vs SBL B1-6", "vs_sbl_bestiaries_1_6"), ("vs SBL All 48", "vs_sbl_all_48_packs")]:
        blk = bestiary_report[key]
        print(
            f"  {label}: artemis_exact_matched={blk['exact_normalized']['left_records_matched']}, "
            f"artemis_comma_canon_matched={blk['canonicalized_comma']['left_records_matched']}, "
            f"only_in_artemis={blk['only_in_artemis_count']}, only_in_sbl={blk[list(blk.keys())[3]]}"
        )
    print("  Missing from SBL All 48 by CR band:", bestiary_report["vs_sbl_all_48_packs"]["only_in_artemis_by_cr_band"])
    print("  Missing from SBL All 48 top types:", bestiary_report["vs_sbl_all_48_packs"]["only_in_artemis_by_base_type"][:10])
    print("  Artemis stats fields:", {k: v["count"] for k, v in bestiary_report["artemis_structured_combat_fields"]["nested_stats_fields"].items()})
    print("  Artemis top combat fields:", {k: v["count"] for k, v in bestiary_report["artemis_structured_combat_fields"]["top_level_fields"].items()})
    print()

    ic = items_report["counts"]
    print(f"[ITEMS] Artemis={ic['artemis_api_items']} (unique={ic['artemis_unique_exact_names']}), "
          f"IR={ic['ir_items_total']}, Foundry_content={ic['foundry_pf_content_total']}, Combined={ic['combined_local_total']}")
    for label, key in [
        ("vs IR", "vs_ir_items"),
        ("vs Foundry pf-content", "vs_foundry_pf_content"),
        ("vs Combined local", "vs_combined_local"),
    ]:
        blk = items_report[key]
        print(
            f"  {label}: artemis_exact_matched={blk['exact_normalized']['left_records_matched']}, "
            f"artemis_comma_canon_matched={blk['canonicalized_comma']['left_records_matched']}, "
            f"only_in_artemis={blk['only_in_artemis_count']}"
        )
    print("  Top 12 itemCategories (Artemis / matched_combined / missing_combined):")
    for row in items_report["by_item_category"][:12]:
        print(
            f"    {row['itemCategory']}: {row['artemis_count']} total, "
            f"{row['matched_combined_local']} matched ({row['coverage_pct_combined']}%), "
            f"{row['missing_from_combined_local']} missing"
        )
    print()

    print(f"[POLYMORPH] available={polymorph_report['available']}, schema={polymorph_report.get('schema')}")


if __name__ == "__main__":
    main()
