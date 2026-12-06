#!/usr/bin/env python3
"""
Tier 3 Zero-Token Corpus Extractors (`pf1_sys/tier3_extractors.py`).

Deterministically extracts structured PF1e Tier 3 catalogs from local official
Foundry/PSRD corpora using pure Python stdlib (no PyYAML dependency):
  1. `dataset/pf1_ir_v1/shards/eidolon_evolutions_dag.json`
     - All 79 official `(N EP)` evolutions from `pf1-content/src/pf-eidolon-evolutions`
       + explicit `Huge` (10 EP total / +6 EP over Large, level 13) upgrade node
       + APG Table 2-9 & Unchained Table 1-6 evolution pools + Unchained overrides
       + Synthesist fused stat & Exploit-Loop Guard Policy registry
  2. `dataset/pf1_ir_v1/shards/alternate_racial_traits.json`
     - All 1,642 racial traits from `pf1-content/src/pf-racial-traits` with parsed
       `race`, `replaces_traits`, `is_alternate`, and SKU-mapped `source_book`
  3. `dataset/pf1_ir_v1/shards/drawbacks_and_fcb.json`
     - All 67 official Drawbacks (`pf1-content/src/pf-traits` Drawbacks folder,
       cross-referenced with `book-ucampaign.db` 17 core Ultimate Campaign drawbacks)
     - All Racial Favored Class Bonuses from `book-apg.db`, `book-arg.db`, `book-acg.db`
     - Unchained Fractional Base Bonuses progression specification
"""
from __future__ import annotations

import glob
import html
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pf1_sys.ir_schema import slugify
from pf1_sys.v6_zero_token_ports import PAIZO_SKU_MAP

REPO = Path("data/pf1_repos")
SHARD_DIR = Path("dataset/pf1_ir_v1/shards")
MULTIBODY_TABLE_PATH = Path("dataset/pf1_ir_v1/multibody_summon_tables.json")

BASE_FORMS_KNOWN = ("quadruped", "biped", "serpentine", "aquatic", "avian", "aberrant", "tauric")

# Unchained Summoner Eidolon Evolution Pool (Pathfinder Unchained, Table 1-6, p. 28)
# Exact formula: level - (level // 4), verified against Archives of Nethys.
UNCHAINED_EVOLUTION_POOL: Dict[str, int] = {
    str(lvl): lvl - (lvl // 4) for lvl in range(1, 21)
}

# Explicit Unchained evolution cost / level overrides relative to APG
UNCHAINED_EVOLUTION_OVERRIDES: Dict[str, Dict[str, Any]] = {
    "pounce": {
        "point_cost": 2,
        "min_summoner_level": 7,
        "required_base_forms": ["quadruped"],
        "source_citation": "Pathfinder Unchained, Ch. 1 (Unchained Summoner), p. 33",
    },
    "large": {
        "point_cost": 4,
        "min_summoner_level": 8,
        "prerequisite_evolutions": [],
        "source_citation": "Pathfinder Unchained, Ch. 1 (Unchained Summoner), p. 35",
    },
    "huge": {
        "point_cost": 6,
        "total_chain_cost": 10,
        "min_summoner_level": 13,
        "prerequisite_evolutions": ["large"],
        "source_citation": "Pathfinder Unchained, Ch. 1 (Unchained Summoner), p. 35",
    },
    "flight": {
        "point_cost": 2,
        "min_summoner_level": 5,
        "source_citation": "Pathfinder Unchained, Ch. 1 (Unchained Summoner), p. 33",
    },
    "spell_resistance": {
        "point_cost": 4,
        "min_summoner_level": 9,
        "source_citation": "Pathfinder Unchained, Ch. 1 (Unchained Summoner), p. 35",
    },
}

# Canonical Exploit-Loop & Special Multi-Body Rules Registry (Tier 0 Specificity Aligned)
EXPLOIT_LOOP_GUARD_POLICIES: Dict[str, Dict[str, Any]] = {
    "paragon_surge": {
        "id": "policy:paragon_surge",
        "name": "Paragon Surge (Half-Elf Feat Lock Errata)",
        "tier0_specificity": "EXPLICIT_PROHIBITION_OR_ERRATA",
        "rule_basis": "Paizo Advanced Race Guide Errata / FAQ",
        "original_book_verified": False,
        "rule": (
            "The first time per day a character casts Paragon Surge, they choose one feat "
            "(and any feat sub-choice such as Expanded Arcana). All subsequent castings "
            "that day MUST grant the exact same feat and sub-choice; feat-cycling within "
            "the same adventuring day is illegal."
        ),
        "max_distinct_feats_per_day": 1,
    },
    "blood_money": {
        "id": "policy:blood_money",
        "name": "Blood Money (No Permanent Creation / Crafting Guard)",
        "tier0_specificity": "EXPLICIT_PROHIBITION_OR_ERRATA",
        "rule_basis": "Rise of the Runelords Anniversary Edition, p. 424 + PFS/Campaign Policy",
        "original_book_verified": False,
        "rule": (
            "Blood Money creates material components only for a spell cast in the same round "
            "(swift action cast -> standard action spell, so 1-round/longer rituals like "
            "Wish crafting or permanent item creation are barred, and single-cast gp ceiling "
            "scales strictly by Strength damage taken: 500 gp per point of Str damage above 1)."
        ),
        "blocks_permanent_crafting": True,
        "requires_same_round_cast": True,
        "gp_per_str_damage_after_first": 500,
    },
    "simulacrum": {
        "id": "policy:simulacrum",
        "name": "Simulacrum Recursion & Wish-Chain Depth Cap",
        "tier0_specificity": "CAMPAIGN_OR_OPTIONAL_RULE",
        "rule_basis": "CRB p. 343 + Modeling Policy (Explicit Anti-Infinite-Recursion Bound)",
        "original_book_verified": False,
        "rule": (
            "A Simulacrum has at most half the target creature's HD and cannot exceed "
            "twice the caster's level (<= 2 * CL). Under modeling policy, recursive "
            "Simulacrum-casting-Simulacrum or free-Wish SLA chains are strictly bounded "
            "to recursion depth 0 (non-recursive)."
        ),
        "max_recursion_depth": 0,
        "max_hd_fraction_num": 1,
        "max_hd_fraction_den": 2,
        "max_hd_vs_cl_mult": 2,
    },
    "army_across_time_coven": {
        "id": "policy:army_across_time_coven",
        "name": "Army Across Time + Coven Hex Caster-Level Loop Cap",
        "tier0_specificity": "CAMPAIGN_OR_OPTIONAL_RULE",
        "rule_basis": "Pathfinder Player Companion: Legacy of the First World / APG Coven Hex + Modeling Policy",
        "original_book_verified": False,
        "rule": (
            "Prevents unbounded self-referential Aid Another CL escalation between Allied "
            "Spellcaster / Coven Hex / Ring of Tactical Precision / Army Across Time duplicates. "
            "Coven Aid Another bonus is capped at +4 CL total (standard 3-hag coven ceiling + 1) "
            "unless an explicit campaign override permits higher."
        ),
        "max_coven_cl_bonus": 4,
    },
    "sacred_summons": {
        "id": "policy:sacred_summons",
        "name": "Sacred Summons Exact Alignment Subtype Match",
        "tier0_specificity": "FEAT_OR_TRAIT_SPECIFIC",
        "rule_basis": "Pathfinder RPG Ultimate Magic, p. 155",
        "original_book_verified": False,
        "rule": (
            "Reduces Summon Monster casting time from 1 round to 1 standard action ONLY "
            "when the summoned creature has alignment subtype(s) that match the caster's "
            "aura class feature exactly (e.g. LG caster requires BOTH lawful and good subtypes; "
            "Celestial/Fiendish templates alone do NOT add alignment subtypes)."
        ),
        "requires_exact_aura_subtype_match": True,
        "template_adds_alignment_subtype": False,
    },
    "acadamae_graduate": {
        "id": "policy:acadamae_graduate",
        "name": "Acadamae Graduate (Standard-Action Summon + Fort Save vs Fatigue)",
        "tier0_specificity": "FEAT_OR_TRAIT_SPECIFIC",
        "rule_basis": "Curse of the Crimson Throne Player's Guide, p. 12",
        "original_book_verified": False,
        "rule": (
            "Allows a specialist conjurer to cast Summon Monster as a standard action, "
            "requiring a Fortitude save (DC 15 + spell level) or become fatigued; cannot be "
            "used if already fatigued or exhausted."
        ),
        "fort_dc_base": 15,
        "blocks_when_fatigued": True,
    },
    "synthesist_fused_stats": {
        "id": "policy:synthesist_fused_stats",
        "name": "Synthesist Summoner Fused Physical-Stat Replacement",
        "tier0_specificity": "CLASS_FEATURE_SPECIFIC",
        "rule_basis": "Pathfinder RPG Ultimate Magic, p. 80",
        "original_book_verified": False,
        "rule": (
            "While fused with his eidolon, a Synthesist uses the eidolon's physical ability "
            "scores (Str, Dex, Con) and retains his own mental ability scores (Int, Wis, Cha). "
            "He gains the eidolon's HP as temporary HP (not stacked with base HP for death) "
            "and uses the eidolon's base attack bonus only if using the eidolon's natural attacks "
            "or as defined in UM errata (uses eidolon BAB while fused)."
        ),
        "uses_eidolon_physical": True,
        "retains_pc_mental": True,
        "eidolon_hp_is_temporary": True,
    },
}


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    txt = re.sub(r"</p>\s*<p[^>]*>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = txt.replace("\xa0", " ")
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n+", "\n", txt)
    return txt.strip()


def _extract_yaml_scalar(txt: str, key: str) -> str:
    m = re.search(rf"(?m)^{re.escape(key)}:\s*(.+)$", txt)
    if not m:
        return ""
    return m.group(1).strip().strip("'\"")


def _extract_yaml_description_html(txt: str) -> str:
    # Matches indented multiline YAML scalar under description: -> value:
    m = re.search(r"(?m)^    value:\s*>-?\n((?:      .*\n)+)", txt)
    if m:
        return " ".join(ln.strip() for ln in m.group(1).splitlines())
    m2 = re.search(r"(?m)^    value:\s*(.+)$", txt)
    if m2:
        return m2.group(1).strip().strip("'\"")
    return ""


def _extract_source_book(txt: str, default: str) -> str:
    m = re.search(r"sources:\s*\n\s*-\s*id:\s*([A-Z0-9]+)(?:\s*\n\s*pages:\s*'?([^\n']+)'?)?", txt)
    if not m:
        return default
    sku = m.group(1).strip()
    pages = (m.group(2) or "").strip()
    book = PAIZO_SKU_MAP.get(sku, f"Paizo {sku}")
    return f"{book}, p. {pages}" if pages else book


def _extract_apg_evolution_set() -> Dict[str, int]:
    """Read authoritative 1/2/3/4-point APG evolution names from book-apg.db."""
    db_path = REPO / "psrd-data" / "book-apg.db"
    result: Dict[str, int] = {}
    if not db_path.exists():
        return result
    con = sqlite3.connect(str(db_path))
    for pts in (1, 2, 3, 4):
        row = con.execute(
            "SELECT section_id FROM sections WHERE name=?", (f"{pts}-Point Evolutions",)
        ).fetchone()
        if row:
            for (name,) in con.execute(
                "SELECT name FROM sections WHERE parent_id=?", (row[0],)
            ).fetchall():
                result[slugify(name)] = pts
    con.close()
    return result


def extract_eidolon_evolutions_dag() -> Dict[str, Any]:
    """Extract all 79 Foundry `(N EP)` evolutions + explicit Huge node + DAG constraints."""
    apg_evos = _extract_apg_evolution_set()

    # Read APG Table 2-9 evolution pool directly from verified multibody_summon_tables.json
    apg_pool: Dict[str, int] = {}
    if MULTIBODY_TABLE_PATH.exists():
        mb = json.loads(MULTIBODY_TABLE_PATH.read_text(encoding="utf-8"))
        for lvl, rec in mb.get("eidolon_apg_table_2_9", {}).items():
            apg_pool[str(lvl)] = int(rec["evolution_pool"])

    evo_dir = REPO / "pf1-content" / "src" / "pf-eidolon-evolutions"
    files = sorted(glob.glob(str(evo_dir / "*.yaml")))

    # Pass 1: collect all canonical evolution slugs so prerequisite matching only links valid nodes
    raw_items: List[Tuple[str, str, int, str, str]] = []
    known_slugs: Set[str] = set()
    for path in files:
        txt = Path(path).read_text(encoding="utf-8")
        if "!items!" not in txt:
            continue
        name = _extract_yaml_scalar(txt, "name")
        m_ep = re.match(r"^(.+?)\s*\((\d+)\s*EP\)\s*$", name)
        if not m_ep:
            continue
        base_name = m_ep.group(1).strip()
        cost = int(m_ep.group(2))
        slug = slugify(base_name)
        known_slugs.add(slug)
        raw_items.append((slug, base_name, cost, txt, Path(path).name))

    known_slugs.add("huge")

    records: List[Dict[str, Any]] = []
    for slug, base_name, cost, txt, fname in raw_items:
        desc_html = _extract_yaml_description_html(txt)
        desc_plain = _strip_html(desc_html)
        req_m = re.search(r"Requirements\s*(.+)$", desc_plain, flags=re.I | re.S)
        req_text = req_m.group(1).strip() if req_m else ""
        search_scope = req_text if req_text else desc_plain

        # Min summoner level
        lvl_m = re.search(r"summoner must be at least (\d+)(?:st|nd|rd|th)? level", search_scope, re.I)
        min_lvl = int(lvl_m.group(1)) if lvl_m else 1

        # Min eidolon Cha
        cha_m = re.search(r"Charisma score of at least (\d+)", search_scope, re.I)
        min_cha = int(cha_m.group(1)) if cha_m else None

        # Base form restrictions
        req_forms: List[str] = []
        bf_m = re.search(r"only available to eidolons of the ([^.]+) base form", search_scope, re.I)
        if bf_m:
            bf_clause = bf_m.group(1).lower()
            for form in BASE_FORMS_KNOWN:
                if form in bf_clause:
                    req_forms.append(form)

        # Prerequisite evolutions
        prereqs: List[str] = []
        for pm in re.finditer(
            r"must (?:possess|have) the ([a-zA-Z0-9 ,()'-]+?) evolution(?:s)?",
            search_scope,
            re.I,
        ):
            clause = pm.group(1).lower()
            # Handle compound requirements like "gills and scent"
            parts = re.split(r"\band\b|,", clause)
            for part in parts:
                # Strip parenthetical notes like "(arms)" or "(legs)"
                cleaned = re.sub(r"\([^)]*\)", "", part).strip()
                pslug = slugify(cleaned)
                if pslug in known_slugs and pslug != slug and pslug not in prereqs:
                    prereqs.append(pslug)
        # Special explicit text checks for known APG chains that phrase differently
        if slug == "swallow_whole" and "grab" not in prereqs:
            prereqs.append("grab")
        if slug == "wing_buffet" and "flight" not in prereqs:
            prereqs.append("flight")
        if slug == "major_magic" and "minor_magic" not in prereqs:
            prereqs.append("minor_magic")
        if slug == "ultimate_magic" and "major_magic" not in prereqs:
            prereqs.append("major_magic")

        # Alignment restriction
        align_req: Optional[str] = None
        if "must be good-aligned" in search_scope.lower():
            align_req = "good"
        elif "must be evil-aligned" in search_scope.lower():
            align_req = "evil"
        elif "evil or true neutral summoners cannot" in search_scope.lower():
            align_req = "non_evil_non_true_neutral"

        twinned_only = "twinned eidolon" in req_text.lower()
        repeatable = "can be selected more than once" in desc_plain.lower()
        is_apg_core = slug in apg_evos

        default_src = (
            "Pathfinder RPG Advanced Player's Guide, Ch. 2 (Summoner)"
            if is_apg_core
            else "Pathfinder RPG Ultimate Magic / Pathfinder Supplement (Foundry pf1-content)"
        )
        src_book = _extract_source_book(txt, default_src)

        rec: Dict[str, Any] = {
            "id": f"eidolon_evo:{slug}",
            "slug": slug,
            "name": base_name,
            "point_cost": cost,
            "min_summoner_level": min_lvl,
            "min_eidolon_cha": min_cha,
            "required_base_forms": req_forms,
            "prerequisite_evolutions": prereqs,
            "alignment_restriction": align_req,
            "twinned_only": twinned_only,
            "repeatable": repeatable,
            "ruleset": "apg_and_unchained" if is_apg_core else "apg_extended",
            "unchained_override": UNCHAINED_EVOLUTION_OVERRIDES.get(slug),
            "source_book": src_book,
            "source_file": fname,
            "original_book_verified": False,
        }
        records.append(rec)

    # Add explicit `Huge` node (embedded inside APG `Large (4 EP)` text: +6 EP, total 10 EP, level 13)
    records.append(
        {
            "id": "eidolon_evo:huge",
            "slug": "huge",
            "name": "Huge (Upgrade from Large)",
            "point_cost": 6,
            "total_chain_cost": 10,
            "min_summoner_level": 13,
            "min_eidolon_cha": None,
            "required_base_forms": [],
            "prerequisite_evolutions": ["large"],
            "alignment_restriction": None,
            "twinned_only": False,
            "repeatable": False,
            "ruleset": "apg_and_unchained",
            "unchained_override": UNCHAINED_EVOLUTION_OVERRIDES["huge"],
            "source_book": "Pathfinder RPG Advanced Player's Guide, Ch. 2 (Large Evolution upgrade), p. 62",
            "source_file": "Large__4_EP__Y9TQUVRlnkdFJoHG.yaml",
            "original_book_verified": False,
        }
    )

    records.sort(key=lambda r: (r["point_cost"], r["min_summoner_level"], r["slug"]))

    # Verify DAG acyclicity via Kahn's topological sort
    by_slug = {r["slug"]: r for r in records}
    indeg = {s: 0 for s in by_slug}
    adj: Dict[str, List[str]] = {s: [] for s in by_slug}
    for s, r in by_slug.items():
        for pre in r["prerequisite_evolutions"]:
            if pre in by_slug:
                adj[pre].append(s)
                indeg[s] += 1
    queue = [s for s, d in indeg.items() if d == 0]
    visited = 0
    while queue:
        u = queue.pop()
        visited += 1
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    if visited != len(by_slug):
        raise RuntimeError(f"Eidolon evolution DAG contains a cycle! visited={visited}/{len(by_slug)}")

    return {
        "schema_version": "tier3.eidolon_dag.v1",
        "source_origin": "local_foundry_pf1_content_and_psrd_apg",
        "original_book_verified": False,
        "summary": {
            "total_evolutions": len(records),
            "apg_core_count": len(apg_evos),
            "with_level_gate": sum(1 for r in records if r["min_summoner_level"] > 1),
            "with_prereq_evolutions": sum(1 for r in records if r["prerequisite_evolutions"]),
            "with_base_form_gate": sum(1 for r in records if r["required_base_forms"]),
            "dag_acyclic_verified": True,
        },
        "evolution_pools": {
            "apg": apg_pool,
            "unchained": UNCHAINED_EVOLUTION_POOL,
        },
        "evolutions": records,
        "exploit_loop_policies": EXPLOIT_LOOP_GUARD_POLICIES,
    }


def extract_alternate_racial_traits() -> Dict[str, Any]:
    """Extract all official racial trait records from pf1-content/src/pf-racial-traits."""
    rt_dir = REPO / "pf1-content" / "src" / "pf-racial-traits"
    files = sorted(glob.glob(str(rt_dir / "*.yaml")))

    # Pass 1: map folders for race fallback
    folders: Dict[str, Tuple[str, Optional[str]]] = {}
    for path in files:
        txt = Path(path).read_text(encoding="utf-8")
        if "!folders!" not in txt:
            continue
        fid = _extract_yaml_scalar(txt, "_id")
        name = _extract_yaml_scalar(txt, "name")
        parent = _extract_yaml_scalar(txt, "folder") or None
        if fid:
            folders[fid] = (name, parent)

    def resolve_folder_race(fid: str) -> str:
        seen: Set[str] = set()
        cur = fid
        chain: List[str] = []
        while cur and cur in folders and cur not in seen:
            seen.add(cur)
            nm, par = folders[cur]
            chain.append(nm)
            cur = par or ""
        # Return most specific non-generic folder name
        for nm in chain:
            if nm.lower() not in ("alternate racial traits", "standard racial traits", "racial traits"):
                return nm
        return chain[0] if chain else "Unknown"

    records: List[Dict[str, Any]] = []
    race_counts: Dict[str, int] = {}
    alt_count = 0

    for path in files:
        txt = Path(path).read_text(encoding="utf-8")
        if "!items!" not in txt:
            continue
        name = _extract_yaml_scalar(txt, "name")
        item_id = _extract_yaml_scalar(txt, "_id")
        fid = _extract_yaml_scalar(txt, "folder")
        desc_html = _extract_yaml_description_html(txt)
        desc_plain = _strip_html(desc_html)

        # Parse Race & Replaced Trait(s) strictly from the Foundry header block before <hr />
        header_html = re.split(r"<hr\s*/?>", desc_html, maxsplit=1, flags=re.I)[0]
        race_m = re.search(
            r"<strong>\s*Race\s*</strong>\s*:?\s*([^<]+)", header_html, flags=re.I
        )
        if race_m:
            race = html.unescape(race_m.group(1)).strip(" \xa0:;")
        else:
            race = resolve_folder_race(fid)

        replaces: List[str] = []
        rep_m = re.search(
            r"<strong>\s*Replaced Trait\(s\)\s*</strong>\s*:?\s*([^<]+)",
            header_html,
            flags=re.I,
        )
        if rep_m:
            raw_rep = html.unescape(rep_m.group(1)).strip(" \xa0:;")
            if raw_rep.lower() not in ("none", "n/a", "-", "—", "varies", "see text", "base statistics"):
                for part in re.split(r",|;|\band\b", raw_rep):
                    cleaned = part.strip(" .;")
                    if cleaned and len(cleaned) <= 50:
                        replaces.append(slugify(cleaned))
        replaces = sorted(set(r for r in replaces if r))
        is_alternate = len(replaces) > 0
        if is_alternate:
            alt_count += 1

        race_slug = slugify(race) if race else "unknown"
        race_counts[race_slug] = race_counts.get(race_slug, 0) + 1

        src_book = _extract_source_book(
            txt, "Pathfinder RPG Advanced Race Guide / Pathfinder Supplement"
        )
        records.append(
            {
                "id": f"racial_trait:{race_slug}:{slugify(name)}:{item_id[:6].lower()}",
                "slug": slugify(name),
                "name": name,
                "race": race,
                "race_slug": race_slug,
                "replaces_traits": replaces,
                "is_alternate": is_alternate,
                "source_book": src_book,
                "original_book_verified": False,
            }
        )

    records.sort(key=lambda r: (r["race_slug"], r["slug"], r["id"]))
    return {
        "schema_version": "tier3.alternate_racial_traits.v1",
        "source_origin": "local_foundry_pf1_content_pf_racial_traits",
        "original_book_verified": False,
        "summary": {
            "total_racial_traits": len(records),
            "alternate_traits_with_replacements": alt_count,
            "standard_or_unstructured_traits": len(records) - alt_count,
            "distinct_races": len(race_counts),
            "top_races": sorted(race_counts.items(), key=lambda kv: -kv[1])[:15],
        },
        "traits": records,
    }


def _extract_drawbacks() -> List[Dict[str, Any]]:
    """Extract all 67 Drawbacks from pf-traits Drawbacks folder + cross-check book-ucampaign.db."""
    # Core 17 Ultimate Campaign drawbacks from book-ucampaign.db
    core_uc: Dict[str, str] = {}
    uc_db = REPO / "psrd-data" / "book-ucampaign.db"
    if uc_db.exists():
        con = sqlite3.connect(str(uc_db))
        for nm, body in con.execute("SELECT name, body FROM sections WHERE type='drawback'").fetchall():
            core_uc[slugify(nm)] = _strip_html(body or "")
        con.close()

    tr_dir = REPO / "pf1-content" / "src" / "pf-traits"
    files = sorted(glob.glob(str(tr_dir / "*.yaml")))
    drawback_folder_ids: Set[str] = set()
    for path in files:
        txt = Path(path).read_text(encoding="utf-8")
        if "!folders!" in txt:
            nm = _extract_yaml_scalar(txt, "name")
            if "drawback" in nm.lower():
                drawback_folder_ids.add(_extract_yaml_scalar(txt, "_id"))

    drawbacks: Dict[str, Dict[str, Any]] = {}
    for path in files:
        txt = Path(path).read_text(encoding="utf-8")
        if "!items!" not in txt:
            continue
        fid = _extract_yaml_scalar(txt, "folder")
        if fid not in drawback_folder_ids:
            continue
        name = _extract_yaml_scalar(txt, "name")
        clean_name = re.sub(r"\s*\(Drawback\)\s*$", "", name, flags=re.I).strip()
        slug = slugify(clean_name)
        desc_plain = _strip_html(_extract_yaml_description_html(txt))
        src_book = _extract_source_book(
            txt,
            "Pathfinder RPG Ultimate Campaign, Ch. 1 (Drawbacks), p. 65"
            if slug in core_uc
            else "Pathfinder Supplement (Foundry pf1-content Drawbacks)",
        )
        drawbacks[slug] = {
            "id": f"drawback:{slug}",
            "slug": slug,
            "name": clean_name,
            "core_ultimate_campaign": slug in core_uc,
            "summary": desc_plain[:280],
            "source_book": src_book,
            "original_book_verified": False,
        }

    # Ensure every core Ultimate Campaign drawback is present
    for slug, text in core_uc.items():
        if slug not in drawbacks:
            drawbacks[slug] = {
                "id": f"drawback:{slug}",
                "slug": slug,
                "name": slug.replace("_", " ").title(),
                "core_ultimate_campaign": True,
                "summary": text[:280],
                "source_book": "Pathfinder RPG Ultimate Campaign, Ch. 1 (Drawbacks), p. 65",
                "original_book_verified": False,
            }

    return sorted(drawbacks.values(), key=lambda d: d["slug"])


def _extract_racial_fcb() -> List[Dict[str, Any]]:
    """Extract Racial Favored Class Bonuses from book-apg.db, book-arg.db, and book-acg.db."""
    entries: Dict[Tuple[str, str], Dict[str, Any]] = {}
    frac_re = re.compile(r"\+(\d+/\d+|\d+)\b")

    # 1. book-apg.db and book-arg.db: Race -> "Favored Class Options" -> Class child sections
    for db_name, book_label in (
        ("book-apg.db", "Pathfinder RPG Advanced Player's Guide"),
        ("book-arg.db", "Pathfinder RPG Advanced Race Guide"),
    ):
        db_path = REPO / "psrd-data" / db_name
        if not db_path.exists():
            continue
        con = sqlite3.connect(str(db_path))
        parents = con.execute(
            "SELECT s1.name, s2.section_id FROM sections s1 "
            "JOIN sections s2 ON s2.parent_id = s1.section_id "
            "WHERE s2.name = 'Favored Class Options'"
        ).fetchall()
        for race_name, fcb_sec_id in parents:
            race_norm = re.sub(r"s$", "", race_name.strip()) if race_name.endswith("s") and race_name.lower() not in ("dwarves", "elves", "half-elves") else race_name.strip()
            if race_name.lower() == "dwarves":
                race_norm = "Dwarf"
            elif race_name.lower() == "elves":
                race_norm = "Elf"
            elif race_name.lower() == "half-elves":
                race_norm = "Half-Elf"
            kids = con.execute(
                "SELECT name, body FROM sections WHERE parent_id = ?", (fcb_sec_id,)
            ).fetchall()
            for cls_name, body in kids:
                plain = _strip_html(body or "")
                if not plain:
                    continue
                rslug = slugify(race_norm)
                cslug = slugify(cls_name)
                fm = frac_re.search(plain)
                key = (rslug, cslug)
                if key not in entries:
                    entries[key] = {
                        "id": f"fcb:{rslug}:{cslug}",
                        "race": race_norm,
                        "race_slug": rslug,
                        "class_name": cls_name.strip(),
                        "class_slug": cslug,
                        "scaling_rate_hint": f"+{fm.group(1)}" if fm else None,
                        "effect_summary": plain[:280],
                        "source_book": book_label,
                        "original_book_verified": False,
                    }
        con.close()

    # 2. book-acg.db: "Racial Favored Class Options" -> Race -> Class child sections (or inline paragraphs)
    acg_db = REPO / "psrd-data" / "book-acg.db"
    if acg_db.exists():
        con = sqlite3.connect(str(acg_db))
        root = con.execute(
            "SELECT section_id FROM sections WHERE name='Racial Favored Class Options'"
        ).fetchone()
        if root:
            races = con.execute(
                "SELECT section_id, name, body FROM sections WHERE parent_id=?", (root[0],)
            ).fetchall()
            for r_id, r_name, r_body in races:
                race_norm = r_name.strip()
                if race_norm.lower() == "dwarves":
                    race_norm = "Dwarf"
                elif race_norm.lower() == "elves":
                    race_norm = "Elf"
                elif race_norm.lower() == "half-elves":
                    race_norm = "Half-Elf"
                elif race_norm.endswith("s"):
                    race_norm = race_norm[:-1]
                rslug = slugify(race_norm)
                kids = con.execute(
                    "SELECT name, body FROM sections WHERE parent_id=?", (r_id,)
                ).fetchall()
                if kids:
                    for cls_name, body in kids:
                        plain = _strip_html(body or "")
                        if not plain:
                            continue
                        cslug = slugify(cls_name)
                        fm = frac_re.search(plain)
                        key = (rslug, cslug)
                        if key not in entries:
                            entries[key] = {
                                "id": f"fcb:{rslug}:{cslug}",
                                "race": race_norm,
                                "race_slug": rslug,
                                "class_name": cls_name.strip(),
                                "class_slug": cslug,
                                "scaling_rate_hint": f"+{fm.group(1)}" if fm else None,
                                "effect_summary": plain[:280],
                                "source_book": "Pathfinder RPG Advanced Class Guide",
                                "original_book_verified": False,
                            }
                elif r_body:
                    # Inline "<p><b>Arcanist</b>: ...</p>" entries
                    for m in re.finditer(r"<b>([^<]+)</b>\s*:?\s*([^<]+(?:<[^/][^>]*>[^<]*</[^>]+>[^<]*)*)", r_body, re.I):
                        cls_name = m.group(1).strip(" :")
                        plain = _strip_html(m.group(2))
                        if not plain or len(cls_name) > 30:
                            continue
                        cslug = slugify(cls_name)
                        fm = frac_re.search(plain)
                        key = (rslug, cslug)
                        if key not in entries:
                            entries[key] = {
                                "id": f"fcb:{rslug}:{cslug}",
                                "race": race_norm,
                                "race_slug": rslug,
                                "class_name": cls_name,
                                "class_slug": cslug,
                                "scaling_rate_hint": f"+{fm.group(1)}" if fm else None,
                                "effect_summary": plain[:280],
                                "source_book": "Pathfinder RPG Advanced Class Guide",
                                "original_book_verified": False,
                            }
        con.close()

    return sorted(entries.values(), key=lambda e: (e["race_slug"], e["class_slug"]))


def extract_drawbacks_and_fcb() -> Dict[str, Any]:
    drawbacks = _extract_drawbacks()
    fcbs = _extract_racial_fcb()
    return {
        "schema_version": "tier3.drawbacks_fcb_fractional.v1",
        "source_origin": "local_foundry_pf1_content_and_psrd_apg_arg_acg_ucampaign",
        "original_book_verified": False,
        "drawback_rule": {
            "source_book": "Pathfinder RPG Ultimate Campaign, Ch. 1 (Drawbacks), p. 65",
            "standard_max_traits_without_drawback": 2,
            "max_traits_with_one_drawback": 3,
            "max_drawbacks_standard": 1,
            "category_uniqueness_still_applies": True,
            "original_book_verified": False,
        },
        "fractional_base_bonuses_rule": {
            "source_book": "Pathfinder Unchained, Ch. 2 (Fractional Base Bonuses), p. 40",
            "original_book_verified": False,
            "bab_quarters_per_level": {"full": 4, "med": 3, "low": 2},
            "save_sixths_per_level": {"good": 3, "poor": 2},
            "good_save_initial_bonus_once": 2,
            "rounding": "floor_after_summing_across_all_classes",
        },
        "summary": {
            "total_drawbacks": len(drawbacks),
            "core_ultimate_campaign_drawbacks": sum(1 for d in drawbacks if d["core_ultimate_campaign"]),
            "total_racial_fcb_options": len(fcbs),
            "distinct_fcb_races": len({f["race_slug"] for f in fcbs}),
            "distinct_fcb_classes": len({f["class_slug"] for f in fcbs}),
        },
        "drawbacks": drawbacks,
        "racial_favored_class_bonuses": fcbs,
    }


def main() -> None:
    SHARD_DIR.mkdir(parents=True, exist_ok=True)

    eidolon_dag = extract_eidolon_evolutions_dag()
    p1 = SHARD_DIR / "eidolon_evolutions_dag.json"
    p1.write_text(json.dumps(eidolon_dag, indent=2), encoding="utf-8")

    alt_rt = extract_alternate_racial_traits()
    p2 = SHARD_DIR / "alternate_racial_traits.json"
    p2.write_text(json.dumps(alt_rt, indent=2), encoding="utf-8")

    dr_fcb = extract_drawbacks_and_fcb()
    p3 = SHARD_DIR / "drawbacks_and_fcb.json"
    p3.write_text(json.dumps(dr_fcb, indent=2), encoding="utf-8")

    print("=== Tier 3 Zero-Token Extraction Complete ===")
    print(f"1. {p1}: {json.dumps(eidolon_dag['summary'])}")
    print(f"2. {p2}: total={alt_rt['summary']['total_racial_traits']}, "
          f"alternates_with_replacements={alt_rt['summary']['alternate_traits_with_replacements']}, "
          f"distinct_races={alt_rt['summary']['distinct_races']}")
    print(f"3. {p3}: {json.dumps(dr_fcb['summary'])}")


if __name__ == "__main__":
    main()
