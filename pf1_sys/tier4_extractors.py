#!/usr/bin/env python3
"""
Tier 4 Zero-Token Corpus Extractors (`pf1_sys/tier4_extractors.py`).

Deterministically extracts structured PF1e Tier 4 catalogs from local official
PSRD/Foundry corpora using pure Python stdlib (no PyYAML dependency):
  1. `dataset/pf1_ir_v1/shards/mythic_adventures_catalog.json`
     - All 6 Mythic Paths (`Archmage`, `Champion`, `Guardian`, `Hierophant`,
       `Marshal`, `Trickster`), 162 Mythic Feats (`type='feat'`),
       276 Mythic Spell entries (269 `type='mythic_spell'` + 7 mythic-only
       `type='spell'` in `mythic_spell_details`), and 511 `type='ability'`
       entries from `data/pf1_repos/psrd-data/book-ma.db`
     - Exact Tier 1-10 Mythic progression table
  2. `dataset/pf1_ir_v1/shards/occult_and_kineticist_catalog.json`
     - All 6 Occult classes (`psychic`, `kineticist`, `occultist`, `mesmerist`,
       `medium`, `spiritualist`) from `pf1-core/packs/classes/` & `class-abilities/`
     - All 81 Occult Rituals from `pf1-content/src/pf-occult-rituals/`
     - Structured Psychic Magic rules & Kineticist Burn / Overflow / Infusion
       Specialization / Gather Power tables
  3. `dataset/pf1_ir_v1/shards/class_pools_and_firearms_catalog.json`
     - All 35 firearms from `pf1-core/packs/weapons-and-ammo/firearms/` + exact
       PF1e Firearms rules table
     - Structured Class Resource Pool registry (`gunslinger_grit`,
       `swashbuckler_panache`, `monk_ki_pool`, `magus_arcane_pool`,
       `paladin_lay_on_hands_and_smite`, `alchemist_mutagen_and_infusion`,
       `barbarian_rage_and_fatigue_cycling`)
"""
from __future__ import annotations

import html
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pf1_sys.ir_schema import slugify
from pf1_sys.v6_zero_token_ports import PAIZO_SKU_MAP

REPO = Path("data/pf1_repos")
SHARD_DIR = Path("dataset/pf1_ir_v1/shards")

EXTRA_SKU_MAP: Dict[str, str] = {
    **PAIZO_SKU_MAP,
    "PZO1136": "Pathfinder RPG Villain Codex",
    "PZO1139": "Pathfinder RPG Ultimate Wilderness",
    "PZO9071": "Pathfinder Adventure Path #71: Rasputin Must Die!",
    "PZO9285": "Pathfinder Campaign Setting: Occult Mysteries",
    "PZO9286": "Pathfinder Campaign Setting: Occult Realms",
    "PZO9296": "Pathfinder Campaign Setting: Occult Bestiary",
    "PZO9410": "Pathfinder Player Companion: Adventurer's Armory",
    "PZO9461": "Pathfinder Player Companion: Occult Origins",
    "PZO9471": "Pathfinder Player Companion: Horror Adventures / Arcane Anthology",
}

MYTHIC_PATH_NAMES = (
    "Archmage",
    "Champion",
    "Guardian",
    "Hierophant",
    "Marshal",
    "Trickster",
)

OCCULT_CLASS_SLUGS = (
    "psychic",
    "kineticist",
    "occultist",
    "mesmerist",
    "medium",
    "spiritualist",
)

POOL_CLASS_SLUGS = (
    "gunslinger",
    "swashbuckler",
    "monk",
    "monk-unchained",
    "magus",
    "paladin",
    "alchemist",
    "barbarian",
    "barbarian-unchained",
)


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    txt = re.sub(r"</p>\s*<p[^>]*>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = txt.replace("\xa0", " ").replace("\u2014", "—").replace("\u2013", "-")
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n+", "\n", txt)
    return txt.strip()


def _extract_yaml_scalar(txt: str, key: str) -> str:
    m = re.search(rf"(?m)^{re.escape(key)}:\s*(.+)$", txt)
    if not m:
        return ""
    return m.group(1).strip().strip("'\"")


def _extract_yaml_indented_scalar(txt: str, key: str, indent: int = 2) -> str:
    pad = " " * indent
    m = re.search(rf"(?m)^{pad}{re.escape(key)}:\s*(.+)$", txt)
    if not m:
        return ""
    return m.group(1).strip().strip("'\"")


def _extract_yaml_block_text(txt: str, parent_key: str = "description", field: str = "value") -> str:
    # Matches indented YAML folded/literal block under e.g. `  description:` -> `    value: >-`
    block_m = re.search(
        rf"(?m)^  {re.escape(parent_key)}:\n((?:    .*\n?)+)",
        txt,
    )
    if not block_m:
        return ""
    sub = block_m.group(1)
    m = re.search(rf"(?m)^    {re.escape(field)}:\s*[>-]+\n((?:      .*\n?)+)", sub)
    if m:
        return " ".join(ln.strip() for ln in m.group(1).splitlines())
    m2 = re.search(rf"(?m)^    {re.escape(field)}:\s*(.+)$", sub)
    if m2:
        val = m2.group(1).strip().strip("'\"")
        if val not in (">-", "|", ">", "|-"):
            return val
    return ""


def _extract_yaml_list(txt: str, indent: int, key: str) -> List[str]:
    pad = " " * indent
    item_pad = " " * (indent + 2)
    m = re.search(
        rf"(?m)^{pad}{re.escape(key)}:\n((?:{item_pad}- .+\n?)+)",
        txt,
    )
    if not m:
        return []
    return [
        line.strip()[2:].strip().strip("'\"")
        for line in m.group(1).splitlines()
        if line.strip().startswith("- ")
    ]


def _extract_source_info(txt: str, default_book: str) -> Tuple[Optional[str], str]:
    m = re.search(
        r"sources:\s*\n\s*-\s*id:\s*([A-Z0-9-]+)(?:\s*\n\s*pages:\s*'?([^\n']+)'?)?",
        txt,
    )
    if not m:
        return None, default_book
    sku = m.group(1).strip()
    pages = (m.group(2) or "").strip()
    book = EXTRA_SKU_MAP.get(sku, f"Paizo {sku}")
    return sku, (f"{book}, p. {pages}" if pages else book)


def _extract_nested_block(txt: str, key: str, indent: int = 2) -> str:
    pad = " " * indent
    m = re.search(rf"(?m)^{pad}{re.escape(key)}:\n((?:{pad}  .*\n?)+)", txt)
    return m.group(1) if m else ""


def _parse_tier_number(label: str) -> Optional[int]:
    m = re.search(r"(\d+)(?:st|nd|rd|th)?", label or "")
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Deliverable 1: Mythic Adventures Catalog (`book-ma.db`)
# ---------------------------------------------------------------------------

def _build_mythic_progression(con: sqlite3.Connection) -> Dict[str, Any]:
    surge_die_by_tier = {
        str(t): ("1d6" if t <= 3 else "1d8" if t <= 6 else "1d10" if t <= 9 else "1d12")
        for t in range(1, 11)
    }

    row = con.execute(
        "SELECT body FROM sections WHERE type='table' AND name='Base Mythic Abilities'"
    ).fetchone()
    table_html = row[0] if row else ""
    tiers: List[Dict[str, Any]] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", table_html, flags=re.S | re.I):
        tds = [_strip_html(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        if len(tds) != 4:
            continue
        tier_num = _parse_tier_number(tds[0])
        if tier_num is None:
            continue
        ab_score = _parse_tier_number(tds[1])
        m_feat = _parse_tier_number(tds[2])
        base_abilities = [a.strip() for a in tds[3].split(",") if a.strip()]
        tiers.append({
            "tier": tier_num,
            "tier_label": tds[0],
            "mythic_power_pool": 3 + 2 * tier_num,
            "surge_die": surge_die_by_tier[str(tier_num)],
            "ability_score_bonus_ordinal": ab_score,
            "mythic_feat_ordinal": m_feat,
            "base_mythic_abilities_gained": base_abilities,
        })

    return {
        "source_book": "Pathfinder RPG Mythic Adventures",
        "original_book_verified": False,
        "mythic_power_pool_formula": "3 + 2 * tier",
        "surge_die": surge_die_by_tier,
        "hard_to_kill_death_mult": 2,
        "amazing_initiative_extra_standard_allows_spell": False,
        "dual_path_max_paths": 2,
        "tiers": tiers,
    }


def _extract_mythic_paths(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    paths: List[Dict[str, Any]] = []
    for pname in MYTHIC_PATH_NAMES:
        overview_row = con.execute(
            "SELECT body FROM sections WHERE name=? AND parent_id=1446", (pname,)
        ).fetchone()
        main_row = con.execute(
            "SELECT section_id, body FROM sections WHERE name=? AND parent_id=1435", (pname,)
        ).fetchone()
        if not main_row:
            continue
        sec_id, main_body = main_row
        children = con.execute(
            "SELECT section_id, type, name, body FROM sections WHERE parent_id=? ORDER BY lft",
            (sec_id,),
        ).fetchall()

        role_text = ""
        classes_text = ""
        bonus_hp_per_tier = None
        tier_features: List[Dict[str, Any]] = []
        base_feature_name = None
        ability_counts: Dict[str, int] = {"1st": 0, "3rd": 0, "6th": 0}

        for cid, ctype, cname, cbody in children:
            if cname == "Role":
                role_text = _strip_html(cbody or "")
            elif cname == "Classes":
                classes_text = _strip_html(cbody or "")
            elif cname == "Bonus Hit Points":
                plain_hp = _strip_html(cbody or "")
                m_hp = re.search(r"gain\s+(\d+)\s+bonus hit points", plain_hp, flags=re.I)
                if m_hp:
                    bonus_hp_per_tier = int(m_hp.group(1))
                tbl = con.execute(
                    "SELECT body FROM sections WHERE parent_id=? AND type='table'", (cid,)
                ).fetchone()
                if tbl and tbl[0]:
                    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl[0], flags=re.S | re.I):
                        tds = [
                            _strip_html(td)
                            for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)
                        ]
                        if len(tds) == 2:
                            tnum = _parse_tier_number(tds[0])
                            if tnum is not None:
                                tier_features.append({"tier": tnum, "path_features": tds[1]})
            elif "Features" in cname:
                sub = con.execute(
                    "SELECT section_id, type, name FROM sections WHERE parent_id=? ORDER BY lft",
                    (cid,),
                ).fetchall()
                for sid2, stype2, sname2 in sub:
                    if stype2 == "section" and "Tier" not in sname2 and sname2 != "Path Ability":
                        base_feature_name = sname2
                    elif "1st-Tier" in sname2:
                        ability_counts["1st"] = con.execute(
                            "SELECT count(*) FROM sections WHERE parent_id=? AND type='ability'",
                            (sid2,),
                        ).fetchone()[0]
                    elif "3rd-Tier" in sname2:
                        ability_counts["3rd"] = con.execute(
                            "SELECT count(*) FROM sections WHERE parent_id=? AND type='ability'",
                            (sid2,),
                        ).fetchone()[0]
                    elif "6th-Tier" in sname2:
                        ability_counts["6th"] = con.execute(
                            "SELECT count(*) FROM sections WHERE parent_id=? AND type='ability'",
                            (sid2,),
                        ).fetchone()[0]
            elif "1st-Tier" in cname:
                ability_counts["1st"] = con.execute(
                    "SELECT count(*) FROM sections WHERE parent_id=? AND type='ability'",
                    (cid,),
                ).fetchone()[0]
            elif "3rd-Tier" in cname:
                ability_counts["3rd"] = con.execute(
                    "SELECT count(*) FROM sections WHERE parent_id=? AND type='ability'",
                    (cid,),
                ).fetchone()[0]
            elif "6th-Tier" in cname:
                ability_counts["6th"] = con.execute(
                    "SELECT count(*) FROM sections WHERE parent_id=? AND type='ability'",
                    (cid,),
                ).fetchone()[0]

        pslug = slugify(pname)
        paths.append({
            "id": f"mythic_path:{pslug}",
            "slug": pslug,
            "name": pname,
            "bonus_hp_per_tier": bonus_hp_per_tier,
            "base_path_feature": base_feature_name,
            "overview": _strip_html(overview_row[0] if overview_row else (main_body or ""))[:320],
            "role": role_text,
            "classes_summary": classes_text,
            "tier_progression": tier_features,
            "path_ability_counts_by_tier": ability_counts,
            "source_book": "Pathfinder RPG Mythic Adventures",
            "original_book_verified": False,
        })
    return paths


def _extract_mythic_feats(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = con.execute(
        """
        SELECT s.section_id, s.name, s.description, s.body, s.source,
               ft.feat_type, ftd.feat_type_description
        FROM sections s
        LEFT JOIN feat_types ft ON s.section_id = ft.section_id
        LEFT JOIN feat_type_descriptions ftd ON s.section_id = ftd.section_id
        WHERE s.type = 'feat'
        ORDER BY s.name, s.section_id
        """
    ).fetchall()

    feats: List[Dict[str, Any]] = []
    seen_slugs: Dict[str, int] = {}
    for sec_id, name, desc, body, source, feat_type, feat_type_desc in rows:
        kids = con.execute(
            "SELECT name, description, body FROM sections WHERE parent_id=? ORDER BY lft",
            (sec_id,),
        ).fetchall()
        prereqs = ""
        benefits = ""
        for kname, kdesc, kbody in kids:
            txt = _strip_html((kdesc or "") + "\n" + (kbody or ""))
            if kname == "Prerequisites":
                prereqs = txt
            elif kname == "Benefits":
                benefits = txt

        base_slug = slugify(name)
        seen_slugs[base_slug] = seen_slugs.get(base_slug, 0) + 1
        slug = base_slug if seen_slugs[base_slug] == 1 else f"{base_slug}_{seen_slugs[base_slug]}"
        feats.append({
            "id": f"mythic_feat:{slug}",
            "section_id": sec_id,
            "slug": slug,
            "name": name,
            "feat_type": feat_type or "Mythic",
            "feat_type_description": feat_type_desc or "(Mythic)",
            "prerequisites": prereqs,
            "summary": _strip_html(desc or body or benefits)[:280],
            "benefit_summary": benefits[:400],
            "source_book": f"Pathfinder RPG {source}" if source else "Pathfinder RPG Mythic Adventures",
            "original_book_verified": False,
        })
    return feats


def _extract_mythic_spells(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    rows = con.execute(
        """
        SELECT s.section_id, s.type, s.name, s.source, s.description, s.body,
               m.spell_source, sd.school, sd.level_text, sd.casting_time,
               sd.saving_throw, sd.spell_resistance
        FROM mythic_spell_details m
        JOIN sections s ON m.section_id = s.section_id
        LEFT JOIN spell_details sd ON s.section_id = sd.section_id
        ORDER BY s.name, s.section_id
        """
    ).fetchall()

    spells: List[Dict[str, Any]] = []
    seen_slugs: Dict[str, int] = {}
    for (
        sec_id, stype, name, source, desc, body,
        spell_source, school, level_text, cast_time, save, sr,
    ) in rows:
        base_slug = slugify(name)
        seen_slugs[base_slug] = seen_slugs.get(base_slug, 0) + 1
        slug = base_slug if seen_slugs[base_slug] == 1 else f"{base_slug}_{seen_slugs[base_slug]}"
        spells.append({
            "id": f"mythic_spell:{slug}",
            "section_id": sec_id,
            "slug": slug,
            "name": name,
            "entry_type": stype,
            "spell_source": spell_source,
            "school": school,
            "level_text": level_text,
            "casting_time": cast_time,
            "saving_throw": save,
            "spell_resistance": sr,
            "summary": _strip_html(desc or body or "")[:320],
            "source_book": f"Pathfinder RPG {source}" if source else "Pathfinder RPG Mythic Adventures",
            "original_book_verified": False,
        })
    return spells


def _classify_ability_lineage(
    sec_id: int,
    parent_map: Dict[int, Tuple[Optional[int], str]],
) -> Tuple[str, Optional[str], Optional[int], str]:
    """Walk parent chain to classify mythic ability category, path, and min tier."""
    chain: List[str] = []
    cur: Optional[int] = sec_id
    visited = set()
    while cur is not None and cur not in visited:
        visited.add(cur)
        if cur not in parent_map:
            break
        pid, pname = parent_map[cur]
        chain.append(pname)
        cur = pid

    parent_name = chain[1] if len(chain) > 1 else ""
    path_name: Optional[str] = None
    for p in MYTHIC_PATH_NAMES:
        if any(p.lower() in c.lower() for c in chain[1:]):
            path_name = p
            break
    if path_name is None and any("universal path" in c.lower() for c in chain[1:]):
        path_name = "Universal"

    min_tier: Optional[int] = None
    m_tier = re.search(r"(\d+)(?:st|nd|rd|th)-Tier", parent_name)
    if m_tier:
        min_tier = int(m_tier.group(1))
    elif parent_name in ("Archmage Arcana", "Champion's Strike", "Guardian's Call",
                         "Divine Surge", "Marshal's Order", "Trickster Attack"):
        min_tier = 1
    elif parent_name.endswith("Features") and path_name:
        min_tier = 10

    if path_name == "Universal":
        category = "universal_path_ability"
    elif path_name in MYTHIC_PATH_NAMES:
        category = "path_ability"
    elif "Base Mythic Abilities" in chain:
        category = "base_mythic_ability"
    elif any("Monster" in c or "Special Abilities" in c or "Creating a Mythic" in c for c in chain[1:]):
        category = "monster_or_template_ability"
    else:
        category = "mythic_other_ability"

    return category, path_name, min_tier, parent_name


def _extract_mythic_abilities(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    parent_map: Dict[int, Tuple[Optional[int], str]] = {
        sid: (pid, nm)
        for sid, pid, nm in con.execute("SELECT section_id, parent_id, name FROM sections").fetchall()
    }
    rows = con.execute(
        """
        SELECT s.section_id, s.name, s.source, s.description, s.body, at.ability_type
        FROM sections s
        LEFT JOIN ability_types at ON s.section_id = at.section_id
        WHERE s.type = 'ability'
        ORDER BY s.section_id
        """
    ).fetchall()

    abilities: List[Dict[str, Any]] = []
    seen_slugs: Dict[str, int] = {}
    for sec_id, name, source, desc, body, ab_type in rows:
        category, path_name, min_tier, parent_name = _classify_ability_lineage(sec_id, parent_map)
        base_slug = slugify(f"{path_name or parent_name}_{name}")
        seen_slugs[base_slug] = seen_slugs.get(base_slug, 0) + 1
        slug = base_slug if seen_slugs[base_slug] == 1 else f"{base_slug}_{seen_slugs[base_slug]}"
        abilities.append({
            "id": f"mythic_ability:{slug}",
            "section_id": sec_id,
            "slug": slug,
            "name": name,
            "ability_type": ab_type,
            "category": category,
            "path": path_name,
            "min_tier": min_tier,
            "parent_section": parent_name,
            "summary": _strip_html(desc or body or "")[:300],
            "source_book": f"Pathfinder RPG {source}" if source else "Pathfinder RPG Mythic Adventures",
            "original_book_verified": False,
        })
    return abilities


def extract_mythic_adventures_catalog() -> Dict[str, Any]:
    db_path = REPO / "psrd-data" / "book-ma.db"
    con = sqlite3.connect(str(db_path))
    try:
        progression = _build_mythic_progression(con)
        paths = _extract_mythic_paths(con)
        feats = _extract_mythic_feats(con)
        spells = _extract_mythic_spells(con)
        abilities = _extract_mythic_abilities(con)
    finally:
        con.close()

    return {
        "schema_version": "tier4.mythic_adventures.v1",
        "source_origin": "local_psrd_book_ma_db",
        "original_book_verified": False,
        "summary": {
            "total_mythic_paths": len(paths),
            "total_mythic_feats": len(feats),
            "total_mythic_spell_entries": len(spells),
            "augmented_mythic_spells": sum(1 for s in spells if s["entry_type"] == "mythic_spell"),
            "mythic_only_spells": sum(1 for s in spells if s["entry_type"] != "mythic_spell"),
            "total_abilities": len(abilities),
            "path_abilities_count": sum(
                1 for a in abilities if a["category"] in ("path_ability", "universal_path_ability")
            ),
            "base_mythic_abilities_count": sum(
                1 for a in abilities if a["category"] == "base_mythic_ability"
            ),
            "monster_or_template_abilities_count": sum(
                1 for a in abilities if a["category"] == "monster_or_template_ability"
            ),
        },
        "mythic_progression": progression,
        "mythic_paths": paths,
        "mythic_feats": feats,
        "mythic_spells": spells,
        "mythic_abilities": abilities,
    }


# ---------------------------------------------------------------------------
# Deliverable 2: Occult Classes, Occult Rituals & Kineticist Catalog
# ---------------------------------------------------------------------------

def _index_class_abilities() -> Dict[str, Dict[str, Any]]:
    ca_dir = REPO / "pf1-core" / "packs" / "class-abilities"
    index: Dict[str, Dict[str, Any]] = {}
    for path in sorted(ca_dir.glob("*.yaml")):
        txt = path.read_text(encoding="utf-8")
        if "!items!" not in txt:
            continue
        _id = _extract_yaml_scalar(txt, "_id")
        if not _id:
            continue
        name = _extract_yaml_scalar(txt, "name")
        ab_type = _extract_yaml_indented_scalar(txt, "abilityType", indent=2)
        max_formula = _extract_yaml_indented_scalar(txt, "maxFormula", indent=4)
        per = _extract_yaml_indented_scalar(txt, "per", indent=4)
        recharge = _extract_yaml_indented_scalar(txt, "rechargeFormula", indent=4)
        desc = _strip_html(_extract_yaml_block_text(txt, "description", "value"))
        sku, src_book = _extract_source_info(txt, "Pathfinder RPG")
        index[_id] = {
            "id": _id,
            "slug": slugify(name),
            "name": name,
            "ability_type": ab_type or None,
            "uses_max_formula": max_formula or None,
            "uses_per": per or None,
            "uses_recharge_formula": recharge or None,
            "summary": desc[:300],
            "source_sku": sku,
            "source_book": src_book,
            "file": path.name,
        }
    return index


def _extract_class_record(
    class_slug: str,
    ca_index: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    cdir = REPO / "pf1-core" / "packs" / "classes"
    matches = sorted(cdir.glob(f"{class_slug}.*.yaml"))
    if not matches:
        raise FileNotFoundError(f"Missing class YAML for {class_slug} in {cdir}")
    txt = matches[0].read_text(encoding="utf-8")

    name = _extract_yaml_scalar(txt, "name")
    hd = int(_extract_yaml_indented_scalar(txt, "hd", indent=2) or 0)
    bab = _extract_yaml_indented_scalar(txt, "bab", indent=2)
    skills_per_level = int(_extract_yaml_indented_scalar(txt, "skillsPerLevel", indent=2) or 0)
    tag = _extract_yaml_indented_scalar(txt, "tag", indent=2) or slugify(name)
    subtype = _extract_yaml_indented_scalar(txt, "subType", indent=2)
    wealth = _extract_yaml_indented_scalar(txt, "wealth", indent=2)
    class_skills = _extract_yaml_list(txt, indent=2, key="classSkills")
    armor_prof = _extract_yaml_list(txt, indent=2, key="armorProf")
    weapon_prof = _extract_yaml_list(txt, indent=2, key="weaponProf")

    saves_blk = _extract_nested_block(txt, "savingThrows", indent=2)
    saves: Dict[str, str] = {}
    for sv in ("fort", "ref", "will"):
        m_sv = re.search(rf"(?m)^    {sv}:\n\s+value:\s*(\w+)", saves_blk)
        saves[sv] = m_sv.group(1) if m_sv else "unknown"

    cast_blk = _extract_nested_block(txt, "casting", indent=2)
    casting: Optional[Dict[str, Any]] = None
    if cast_blk:
        ab_m = re.search(r"(?m)^    ability:\s*(\w+)", cast_blk)
        pr_m = re.search(r"(?m)^    progression:\s*(\w+)", cast_blk)
        sp_m = re.search(r"(?m)^    spells:\s*(\w+)", cast_blk)
        tp_m = re.search(r"(?m)^    type:\s*(\w+)", cast_blk)
        ca_m = re.search(r"(?m)^    cantrips:\s*(true|false)", cast_blk)
        casting = {
            "ability": ab_m.group(1) if ab_m else None,
            "progression": pr_m.group(1) if pr_m else None,
            "spell_list": sp_m.group(1) if sp_m else None,
            "type": tp_m.group(1) if tp_m else None,
            "cantrips": (ca_m.group(1) == "true") if ca_m else False,
        }

    supplements: List[Dict[str, Any]] = []
    for m_sup in re.finditer(
        r"-\s*level:\s*(\d+)\s*\n\s*uuid:\s*Compendium\.pf1\.class-abilities\.Item\.(\w+)",
        txt,
    ):
        lvl = int(m_sup.group(1))
        uid = m_sup.group(2)
        ab = ca_index.get(uid)
        supplements.append({
            "level": lvl,
            "ability_id": uid,
            "slug": ab["slug"] if ab else uid,
            "name": ab["name"] if ab else uid,
            "ability_type": ab["ability_type"] if ab else None,
            "uses_max_formula": ab["uses_max_formula"] if ab else None,
            "summary": ab["summary"] if ab else "",
        })

    sku, src_book = _extract_source_info(txt, "Pathfinder RPG Occult Adventures")
    desc_summary = _extract_yaml_block_text(txt, "description", "summary")
    if not desc_summary:
        desc_summary = _strip_html(_extract_yaml_block_text(txt, "description", "value"))[:280]

    return {
        "id": f"class:{tag}",
        "slug": tag,
        "name": name,
        "sub_type": subtype,
        "hd": hd,
        "bab": bab,
        "saves": saves,
        "skills_per_level": skills_per_level,
        "class_skills": class_skills,
        "armor_proficiencies": armor_prof,
        "weapon_proficiencies": weapon_prof,
        "starting_wealth": wealth or None,
        "casting_stat": casting["ability"] if casting else None,
        "casting": casting,
        "summary": desc_summary,
        "class_abilities": supplements,
        "source_sku": sku,
        "source_book": src_book,
        "original_book_verified": False,
    }


def _extract_occult_rituals() -> List[Dict[str, Any]]:
    rdir = REPO / "pf1-content" / "src" / "pf-occult-rituals"
    rituals: List[Dict[str, Any]] = []
    for path in sorted(rdir.glob("*.yaml")):
        txt = path.read_text(encoding="utf-8")
        if "!items!" not in txt:
            continue
        raw_name = _extract_yaml_scalar(txt, "name")
        clean_name = re.sub(r"\s*\(Occult Ritual\)\s*$", "", raw_name, flags=re.I).strip()
        slug = slugify(clean_name)

        school = _extract_yaml_indented_scalar(txt, "school", indent=2)
        level_raw = _extract_yaml_indented_scalar(txt, "level", indent=2)
        level = int(level_raw) if level_raw.isdigit() else None

        desc_html = _extract_yaml_block_text(txt, "description", "value")
        plain = _strip_html(desc_html)

        m_school_line = re.search(r"School\s+([^;\n]+);\s*Level\s+(\d+)", plain, flags=re.I)
        school_full = m_school_line.group(1).strip() if m_school_line else school

        m_cast = re.search(
            r"Casting Time\s+(.+?)(?=\s+(?:Components|Skill Checks|Range|Target|Effect|Area|Duration|Saving Throw|SR|Backlash|Failure)\b)",
            plain,
            flags=re.I,
        )
        m_skills = re.search(
            r"Skill Checks?\s+(.+?)(?=\s+(?:Range|Target|Effect|Area|Duration|Saving Throw|SR|Backlash|Failure)\b)",
            plain,
            flags=re.I,
        )
        m_backlash = re.search(
            r"Backlash\s+(.+?)(?=\s+(?:Failure|Effect)\b|$)",
            plain,
            flags=re.I,
        )
        m_failure = re.search(
            r"Failure\s+(.+?)(?=\s+(?:Effect|Description)\b|$)",
            plain,
            flags=re.I,
        )

        sku, src_book = _extract_source_info(txt, "Pathfinder RPG Occult Adventures")
        rituals.append({
            "id": f"occult_ritual:{slug}",
            "slug": slug,
            "name": clean_name,
            "school": school,
            "school_detail": school_full,
            "level": level,
            "casting_time": m_cast.group(1).strip() if m_cast else None,
            "skill_checks": m_skills.group(1).strip() if m_skills else None,
            "backlash_summary": m_backlash.group(1).strip()[:280] if m_backlash else None,
            "failure_summary": m_failure.group(1).strip()[:280] if m_failure else None,
            "source_sku": sku,
            "source_book": src_book,
            "original_book_verified": False,
        })
    return sorted(rituals, key=lambda r: (r["level"] if r["level"] is not None else 99, r["slug"]))


def _build_psychic_magic_rules() -> Dict[str, Any]:
    rules_path = REPO / "pf1-content" / "src" / "pf-rules" / "7_0_5_1__Components_U5kuu9Bq7kqY3mpK.yaml"
    excerpt = ""
    if rules_path.exists():
        txt = rules_path.read_text(encoding="utf-8")
        m = re.search(r"(?m)^      content:\s*>-\n((?:        .*\n?)+)", txt)
        if m:
            excerpt = _strip_html(" ".join(ln.strip() for ln in m.group(1).splitlines()))[:420]

    return {
        "source_book": "Pathfinder RPG Occult Adventures",
        "original_book_verified": False,
        "thought_component_concentration_penalty": 10,
        "center_self_action": "move",
        "emotion_component_blocked_by_fear_or_emotion": True,
        "ignores_arcane_spell_failure": True,
        "ignores_silence_verbal": True,
        "replaces_verbal_with": "thought",
        "replaces_somatic_with": "emotion",
        "castable_while_pinned_or_paralyzed": True,
        "undercasting_supported": True,
        "rule_excerpt": excerpt,
    }


def _build_kineticist_burn_rules(ca_index: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    # Verify Kineticist core ability definitions exist in pf1-core
    burn_ref = ca_index.get("GJQ0VVH3rishb9X1", {})
    gather_ref = ca_index.get("1omEP6hrq86Bt46B", {})
    overflow_ref = ca_index.get("NOhmhKgboJ9qdGvg", {})
    infusion_spec_ref = ca_index.get("3QJ79Cq3qXHRxJZq", {})

    max_burn_per_round: Dict[str, int] = {}
    for lvl in range(1, 21):
        if lvl <= 5:
            val = 1
        elif lvl <= 17:
            val = 2 + (lvl - 6) // 3
        elif lvl <= 19:
            val = 6
        else:
            val = 7
        max_burn_per_round[str(lvl)] = val

    infusion_spec: Dict[str, int] = {
        str(lvl): (0 if lvl < 5 else 1 + (lvl - 5) // 3)
        for lvl in range(1, 21)
    }

    overflow_attack_cap: Dict[str, int] = {
        str(lvl): lvl // 3 for lvl in range(1, 21)
    }

    return {
        "source_book": "Pathfinder RPG Occult Adventures",
        "original_book_verified": False,
        "max_burn_per_round_by_level": max_burn_per_round,
        "daily_burn_cap_formula": "3 + max(0, con_mod)",
        "foundry_max_formula": burn_ref.get("uses_max_formula", "3 + @abilities.con.mod"),
        "nonlethal_per_burn": "kineticist_level",
        "nonlethal_unhealable_until_full_rest": True,
        "gather_power_reduction": {
            "move": 1,
            "full_round": 2,
            "full_round_plus_move": 3,
        },
        "infusion_specialization_by_level": infusion_spec,
        "elemental_overflow": {
            "unlock_level": 3,
            "max_attack_bonus_by_level": overflow_attack_cap,
            "damage_bonus_multiplier": 2,
            "fortification_pct_per_burn": 5,
            "physical_size_bonuses": [
                {
                    "min_level": 6,
                    "min_burn": 3,
                    "size_bonuses": [2, 2],
                    "summary": "+2 size bonus to two physical ability scores",
                },
                {
                    "min_level": 11,
                    "min_burn": 5,
                    "size_bonuses": [4, 2, 2],
                    "summary": "+4 size bonus to one physical ability score and +2 to the other two",
                },
                {
                    "min_level": 16,
                    "min_burn": 7,
                    "size_bonuses": [6, 4, 2],
                    "summary": "+6 size bonus to one physical ability score, +4 to a second, +2 to third",
                },
            ],
        },
        "verified_ability_refs": {
            "burn": burn_ref.get("file"),
            "gather_power": gather_ref.get("file"),
            "elemental_overflow": overflow_ref.get("file"),
            "infusion_specialization": infusion_spec_ref.get("file"),
        },
    }


def extract_occult_and_kineticist_catalog(
    ca_index: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    if ca_index is None:
        ca_index = _index_class_abilities()

    occult_classes = [_extract_class_record(slug, ca_index) for slug in OCCULT_CLASS_SLUGS]
    rituals = _extract_occult_rituals()
    psychic_rules = _build_psychic_magic_rules()
    kineticist_rules = _build_kineticist_burn_rules(ca_index)

    return {
        "schema_version": "tier4.occult_and_kineticist.v1",
        "source_origin": "local_foundry_pf1_core_and_pf1_content_occult_rituals",
        "original_book_verified": False,
        "summary": {
            "total_occult_classes": len(occult_classes),
            "total_occult_rituals": len(rituals),
            "distinct_ritual_schools": len({r["school"] for r in rituals if r["school"]}),
            "total_occult_class_abilities": sum(len(c["class_abilities"]) for c in occult_classes),
        },
        "occult_classes": occult_classes,
        "occult_rituals": rituals,
        "psychic_magic_rules": psychic_rules,
        "kineticist_burn_rules": kineticist_rules,
    }


# ---------------------------------------------------------------------------
# Deliverable 3: Class Resource Pools & Firearms Catalog
# ---------------------------------------------------------------------------

def _extract_firearms() -> List[Dict[str, Any]]:
    fdir = REPO / "pf1-core" / "packs" / "weapons-and-ammo" / "firearms"
    firearms: List[Dict[str, Any]] = []

    for path in sorted(fdir.glob("*.yaml")):
        txt = path.read_text(encoding="utf-8")
        if "!items!" not in txt:
            continue
        name = _extract_yaml_scalar(txt, "name")
        slug = slugify(name)
        tags = _extract_yaml_list(txt, indent=2, key="tags")

        if any("early" in t.lower() for t in tags):
            era = "early"
        elif any("advanced" in t.lower() for t in tags):
            era = "advanced"
        elif any("modern" in t.lower() for t in tags):
            era = "modern"
        elif "PZO9071" in txt:
            era = "modern"
        else:
            era = "early"

        ammo_blk = _extract_nested_block(txt, "ammo", indent=2)
        cap_m = re.search(r"(?m)^\s*capacity:\s*(\d+)", ammo_blk)
        mis_m = re.search(r"(?m)^\s*misfire:\s*(\d+)", ammo_blk)
        exp_m = re.search(r"(?m)^\s*explode:\s*(\d+)", ammo_blk)
        atype_m = re.search(r"(?m)^\s*type:\s*(\w+)", ammo_blk)

        capacity = int(cap_m.group(1)) if cap_m else None
        if capacity is None:
            desc_plain = _strip_html(_extract_yaml_block_text(txt, "description", "unidentified"))
            cm2 = re.search(r"Capacity\s+([0-9,\s]+(?:or\s+\d+)?)", desc_plain, flags=re.I)
            if cm2:
                nums = re.findall(r"\d+", cm2.group(1))
                capacity = int(nums[-1]) if nums else None

        rng_m = re.search(
            r"(?ms)range:\s*\n(?:\s+\w+:[^\n]*\n)*?\s+units:\s*(\w+)\s*\n(?:\s+\w+:[^\n]*\n)*?\s+value:\s*'?(\d+)'?",
            txt,
        )
        if not rng_m:
            rng_m2 = re.search(r"(?ms)range:\s*\n(?:\s+\w+:[^\n]*\n)*?\s+value:\s*'?(\d+)'?", txt)
            range_val = int(rng_m2.group(1)) if rng_m2 else None
            range_units = "ft"
        else:
            range_units = rng_m.group(1)
            range_val = int(rng_m.group(2))

        dmg_m = re.search(r"formula:\s*([^\n]+)", txt)
        dmg_formula = dmg_m.group(1).strip().strip("'\"") if dmg_m else None
        dmg_nice = dmg_formula
        if dmg_formula:
            sr_m = re.match(r"sizeRoll\(\s*(\d+)\s*,\s*(\d+)", dmg_formula)
            if sr_m:
                dmg_nice = f"{sr_m.group(1)}d{sr_m.group(2)}"

        dmg_types = re.findall(r"(?m)^ {14}- (\w+)$", txt)
        crit_mult_m = re.search(r"(?m)^\s+critMult:\s*(\d+)", txt)
        crit_rng_m = re.search(r"(?m)^\s+critRange:\s*(\d+)", txt)
        price_m = re.search(r"(?ms)price:\s*\n\s+base:\s*(\d+(?:\.\d+)?)", txt)
        weight_m = re.search(r"(?ms)weight:\s*\n\s+value:\s*(\d+(?:\.\d+)?)", txt)
        held = _extract_yaml_indented_scalar(txt, "held", indent=2) or "1h"
        hands_raw = _extract_yaml_indented_scalar(txt, "hands", indent=2)
        hands = int(hands_raw) if hands_raw.isdigit() else (2 if held == "2h" else 1)

        sku, src_book = _extract_source_info(txt, "Pathfinder RPG Ultimate Combat")
        firearms.append({
            "id": f"firearm:{slug}",
            "slug": slug,
            "name": name,
            "firearm_era": era,
            "tags": tags,
            "range_increment": range_val,
            "range_units": range_units,
            "misfire": int(mis_m.group(1)) if mis_m else None,
            "explode": int(exp_m.group(1)) if exp_m else None,
            "capacity": capacity,
            "ammo_type": atype_m.group(1) if atype_m else None,
            "damage": dmg_nice,
            "damage_formula_raw": dmg_formula,
            "damage_types": dmg_types,
            "crit_mult": int(crit_mult_m.group(1)) if crit_mult_m else 4,
            "crit_range": int(crit_rng_m.group(1)) if crit_rng_m else 20,
            "price_gp": float(price_m.group(1)) if price_m else None,
            "weight": float(weight_m.group(1)) if weight_m else None,
            "held": held,
            "hands": hands,
            "source_sku": sku,
            "source_book": src_book,
            "original_book_verified": False,
        })
    return firearms


def _build_firearms_rules() -> Dict[str, Any]:
    return {
        "source_book": "Pathfinder RPG Ultimate Combat",
        "original_book_verified": False,
        "early_touch_ac_increments": 1,
        "advanced_touch_ac_increments": 5,
        "early_max_range_increments": 5,
        "advanced_max_range_increments": 10,
        "broken_misfire_increase": 4,
        "broken_misfire_increase_with_gun_training": 2,
        "nonproficient_load_misfire_increase": 4,
        "broken_misfire_explodes": True,
        "touch_ac_counts_as_touch_attack_for_deadly_aim": False,
    }


def _build_class_resource_pools(ca_index: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    class_records = {slug: _extract_class_record(slug, ca_index) for slug in POOL_CLASS_SLUGS}

    def ab_meta(uid: str) -> Dict[str, Any]:
        ab = ca_index.get(uid, {})
        return {
            "ability_id": uid,
            "name": ab.get("name"),
            "foundry_max_formula": ab.get("uses_max_formula"),
            "uses_per": ab.get("uses_per"),
            "source_book": ab.get("source_book"),
        }

    return {
        "gunslinger_grit": {
            "id": "pool:gunslinger_grit",
            "class_slug": "gunslinger",
            "class_hd": class_records["gunslinger"]["hd"],
            "class_bab": class_records["gunslinger"]["bab"],
            "pool_name": "Grit",
            "resource_stat": "wis",
            "daily_start_formula": "max(1, wis_mod)",
            "max_pool_formula": "max(1, wis_mod)",
            "min_daily_points": 1,
            "foundry_ability": ab_meta("Rh4www7gtV7wvUzg"),
            "recovery_triggers": [
                "critical_hit_with_firearm_against_valid_target",
                "killing_blow_with_firearm_against_valid_target",
            ],
            "invalid_target_exclusions": [
                "helpless_or_unaware_creature",
                "creature_with_fewer_hd_than_half_character_level",
            ],
            "source_book": "Pathfinder RPG Ultimate Combat, p. 9",
            "original_book_verified": False,
        },
        "swashbuckler_panache": {
            "id": "pool:swashbuckler_panache",
            "class_slug": "swashbuckler",
            "class_hd": class_records["swashbuckler"]["hd"],
            "class_bab": class_records["swashbuckler"]["bab"],
            "pool_name": "Panache",
            "resource_stat": "cha",
            "daily_start_formula": "max(1, cha_mod)",
            "max_pool_formula": "max(1, cha_mod)",
            "min_daily_points": 1,
            "foundry_ability": ab_meta("LPAbzynGlOwYcGx7"),
            "recovery_triggers": [
                "critical_hit_with_light_or_one_handed_piercing_melee_weapon",
                "killing_blow_with_light_or_one_handed_piercing_melee_weapon",
            ],
            "stacks_with_grit_under_amateur_or_multiclass": True,
            "source_book": "Pathfinder RPG Advanced Class Guide, p. 56",
            "original_book_verified": False,
        },
        "monk_ki_pool": {
            "id": "pool:monk_ki_pool",
            "class_slug": "monk",
            "unchained_class_slug": "monk-unchained",
            "class_hd": class_records["monk"]["hd"],
            "unchained_class_hd": class_records["monk-unchained"]["hd"],
            "unlock_level": 4,
            "unchained_unlock_level": 3,
            "pool_name": "Ki Pool",
            "resource_stat": "wis",
            "daily_max_formula": "floor(monk_level / 2) + wis_mod",
            "foundry_abilities": {
                "chained": ab_meta("2Og23i3rRXu5QQlg"),
                "unchained": ab_meta("7BfYNNkYjjBevun8"),
            },
            "recovery_triggers": ["daily_rest_and_meditation"],
            "notes": "Unchained Monk grants Ki Pool at 3rd level instead of 4th level.",
            "source_book": "Pathfinder RPG Core Rulebook, p. 59 / Pathfinder Unchained, p. 15",
            "original_book_verified": False,
        },
        "magus_arcane_pool": {
            "id": "pool:magus_arcane_pool",
            "class_slug": "magus",
            "class_hd": class_records["magus"]["hd"],
            "class_bab": class_records["magus"]["bab"],
            "unlock_level": 1,
            "pool_name": "Arcane Pool",
            "resource_stat": "int",
            "daily_max_formula": "max(1, floor(magus_level / 2)) + int_mod",
            "weapon_enhancement_progression": {
                "unlock_level": 1,
                "formula": "min(5, 1 + floor((magus_level - 1) / 4))",
                "action": "swift",
                "duration_minutes": 1,
            },
            "foundry_ability": ab_meta("mpe3JHJMINddqLWr"),
            "recovery_triggers": ["daily_spell_preparation"],
            "source_book": "Pathfinder RPG Ultimate Magic, p. 9",
            "original_book_verified": False,
        },
        "paladin_lay_on_hands_and_smite": {
            "id": "pool:paladin_lay_on_hands_and_smite",
            "class_slug": "paladin",
            "class_hd": class_records["paladin"]["hd"],
            "class_bab": class_records["paladin"]["bab"],
            "lay_on_hands": {
                "unlock_level": 2,
                "daily_max_formula": "floor(paladin_level / 2) + cha_mod",
                "healing_dice_formula": "floor(paladin_level / 2)d6",
                "self_use_action": "swift",
                "other_use_action": "standard",
                "foundry_ability": ab_meta("WhE4j0Jc82npdMCP"),
            },
            "smite_evil": {
                "unlock_level": 1,
                "daily_max_formula": "1 + floor((paladin_level - 1) / 3)",
                "attack_bonus_stat": "cha",
                "deflection_ac_bonus_stat": "cha",
                "damage_bonus_formula": "paladin_level",
                "first_hit_double_damage_types": [
                    "outsider_evil_subtype",
                    "evil_dragon",
                    "undead",
                ],
                "bypasses_all_dr": True,
                "foundry_ability": ab_meta("2TsDfK0SKC8IGVx4"),
            },
            "recovery_triggers": ["daily_rest_and_prayer"],
            "source_book": "Pathfinder RPG Core Rulebook, pp. 60-61",
            "original_book_verified": False,
        },
        "alchemist_mutagen_and_infusion": {
            "id": "pool:alchemist_mutagen_and_infusion",
            "class_slug": "alchemist",
            "class_hd": class_records["alchemist"]["hd"],
            "class_bab": class_records["alchemist"]["bab"],
            "mutagen": {
                "unlock_level": 1,
                "active_doses_max": 1,
                "brew_time_minutes": 60,
                "duration_formula": "10 * alchemist_level minutes",
                "physical_alchemical_bonus": 4,
                "natural_armor_bonus": 2,
                "mental_penalty": -2,
                "persistent_mutagen_level": 14,
                "foundry_ability": ab_meta("zrTVb83VhkFnEv6G"),
            },
            "infusion_discovery": {
                "unlock_min_level": 2,
                "occupies_daily_extract_slot_until_used": True,
                "usable_by_non_alchemist": True,
                "foundry_ability": ab_meta("01lGus1TU5hTsrO3"),
            },
            "alchemy_extracts": {
                "foundry_ability": ab_meta("7GNdI4zKfTcxNCk4"),
            },
            "source_book": "Pathfinder RPG Advanced Player's Guide, pp. 26-31",
            "original_book_verified": False,
        },
        "barbarian_rage_and_fatigue_cycling": {
            "id": "pool:barbarian_rage_and_fatigue_cycling",
            "class_slug": "barbarian",
            "unchained_class_slug": "barbarian-unchained",
            "class_hd": class_records["barbarian"]["hd"],
            "class_bab": class_records["barbarian"]["bab"],
            "rage": {
                "unlock_level": 1,
                "daily_rounds_formula": "4 + con_mod + 2 * (barbarian_level - 1)",
                "post_rage_fatigue_rounds_formula": "2 * rounds_raged",
                "cannot_enter_rage_while_fatigued_or_exhausted": True,
                "foundry_abilities": {
                    "chained": ab_meta("WSqWT9ZIshtC5vlV"),
                    "unchained": ab_meta("2Az38ZPYwjYBKZd2"),
                },
            },
            "rage_cycling_fatigue_immunity_requirements": [
                {
                    "name": "Tireless Rage",
                    "kind": "class_feature",
                    "class": "barbarian",
                    "min_level": 17,
                    "foundry_ability": ab_meta("aYdjgDZJCNvKpLQP"),
                    "effect": "Barbarian is no longer fatigued at the end of her rage.",
                },
                {
                    "name": "Lame Curse",
                    "kind": "oracle_curse",
                    "class": "oracle",
                    "min_effective_curse_level": 5,
                    "foundry_ability": ab_meta("u9KUlA4J4xUm8Wj8"),
                    "effect": "Immune to the fatigued condition at effective curse level 5+.",
                },
                {
                    "name": "Allnight",
                    "kind": "alchemical_drug",
                    "price_gp": 75,
                    "duration_hours": 8,
                    "effect": "Suppresses fatigue for 8 hours (user becomes exhausted when it ends; -2 skill checks).",
                },
                {
                    "name": "Scarlet and Green Cabochon",
                    "kind": "ioun_stone",
                    "effect": "Converts fatigued condition when afflicted; flawed version converts exhausted to fatigued or suppresses fatigue loops.",
                },
            ],
            "source_book": "Pathfinder RPG Core Rulebook, pp. 31-34",
            "original_book_verified": False,
        },
    }


def extract_class_pools_and_firearms_catalog(
    ca_index: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    if ca_index is None:
        ca_index = _index_class_abilities()

    firearms = _extract_firearms()
    firearms_rules = _build_firearms_rules()
    pools = _build_class_resource_pools(ca_index)

    return {
        "schema_version": "tier4.class_pools_and_firearms.v1",
        "source_origin": "local_foundry_pf1_core_weapons_classes_and_abilities",
        "original_book_verified": False,
        "summary": {
            "total_firearms": len(firearms),
            "early_firearms": sum(1 for f in firearms if f["firearm_era"] == "early"),
            "advanced_firearms": sum(1 for f in firearms if f["firearm_era"] == "advanced"),
            "modern_firearms": sum(1 for f in firearms if f["firearm_era"] == "modern"),
            "total_class_resource_pools": len(pools),
        },
        "firearms_rules": firearms_rules,
        "firearms": firearms,
        "class_resource_pools": pools,
    }


def main() -> None:
    SHARD_DIR.mkdir(parents=True, exist_ok=True)
    ca_index = _index_class_abilities()

    mythic = extract_mythic_adventures_catalog()
    p1 = SHARD_DIR / "mythic_adventures_catalog.json"
    p1.write_text(json.dumps(mythic, indent=2), encoding="utf-8")

    occult = extract_occult_and_kineticist_catalog(ca_index)
    p2 = SHARD_DIR / "occult_and_kineticist_catalog.json"
    p2.write_text(json.dumps(occult, indent=2), encoding="utf-8")

    pools_fw = extract_class_pools_and_firearms_catalog(ca_index)
    p3 = SHARD_DIR / "class_pools_and_firearms_catalog.json"
    p3.write_text(json.dumps(pools_fw, indent=2), encoding="utf-8")

    print("=== Tier 4 Zero-Token Extraction Complete ===")
    print(f"1. {p1}: {json.dumps(mythic['summary'])}")
    print(f"2. {p2}: {json.dumps(occult['summary'])}")
    print(f"3. {p3}: {json.dumps(pools_fw['summary'])}")


if __name__ == "__main__":
    main()
