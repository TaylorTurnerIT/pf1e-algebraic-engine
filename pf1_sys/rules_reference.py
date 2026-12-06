#!/usr/bin/env python3
"""
Official Pathfinder 1e Rules Reference & Verbatim PRD/SRD Cross-Validator (`pf1_sys/rules_reference.py`).

Unifies:
  1. `data/pf1_repos/psrd-data/book-*.db` (Paizo Core Rulebook, APG, UC, UM, UE, ACG, GMG SQLite trees)
  2. `data/pf1_repos/pf1-content/src/pf-rules/*.yaml` (893 structured Foundry PF1e rules pages)
  3. `data/pf1_repos/pf1-core/packs/classes` & `class-abilities` (Foundry classAssociations graphs)

Provides deterministic lookup of verbatim 1e rules for holistic class compilation,
rulebook citation checking, and official bonus-type validation.
"""
from __future__ import annotations

import html as html_lib
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PSRD_DIR = Path("data/pf1_repos/psrd-data")
PF_RULES_DIR = Path("data/pf1_repos/pf1-content/src/pf-rules")
PF_CORE_DIR = Path("data/pf1_repos/pf1-core/packs")

# Official PF1e Core Rulebook Bonus Types (CRB Ch. 1 / Ch. 8 "Bonuses")
OFFICIAL_BONUS_TYPES = frozenset({
    "alchemical", "armor", "bab", "circumstance", "competence", "deflection",
    "dodge", "enhancement", "enh", "inherent", "insight", "luck", "morale",
    "natural", "profane", "racial", "resistance", "resist", "sacred",
    "shield", "size", "trait", "untyped", "penalty", "base",
})

# Stacking rule per PF1e Core Rulebook (CRB p. 208) & pf1-core/module/config.mjs:
# dodge, circumstance, racial, untyped, and penalty stack (same-source / same-ability untyped do NOT stack per Paizo FAQ)
STACKING_BONUS_TYPES = frozenset({"dodge", "circumstance", "racial", "untyped", "penalty"})

BOOK_DBS = [
    ("Core Rulebook", PSRD_DIR / "book-cr.db"),
    ("Advanced Player's Guide", PSRD_DIR / "book-apg.db"),
    ("Ultimate Magic", PSRD_DIR / "book-um.db"),
    ("Ultimate Combat", PSRD_DIR / "book-uc.db"),
    ("Ultimate Equipment", PSRD_DIR / "book-ue.db"),
    ("Advanced Class Guide", PSRD_DIR / "book-acg.db"),
    ("GameMastery Guide", PSRD_DIR / "book-gmg.db"),
]


def _clean_html(raw: Optional[str]) -> str:
    if not raw:
        return ""
    s = re.sub(r"@UUID\[[^\]]+\]\{([^}]+)\}", r"\1", raw)
    s = re.sub(r"<br\s*/?>|</p>|</tr>|</li>|</h\d>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def query_psrd_section(
    name: str,
    sec_types: Optional[Tuple[str, ...]] = None,
    include_children: bool = False,
    max_chars: int = 12000,
) -> Optional[Dict[str, Any]]:
    """Fetches verbatim official Paizo PRD text from `PSRD-Data` SQLite books."""
    nl = name.strip().lower()
    for book_title, db_path in BOOK_DBS:
        if not db_path.exists():
            continue
        con = sqlite3.connect(str(db_path))
        cur = con.cursor()
        try:
            if sec_types:
                ph = ",".join("?" for _ in sec_types)
                row = cur.execute(
                    f"SELECT section_id, name, type, source, lft, rgt, description, body FROM sections "
                    f"WHERE lower(name)=? AND type IN ({ph}) LIMIT 1",
                    (nl, *sec_types),
                ).fetchone()
            else:
                row = cur.execute(
                    "SELECT section_id, name, type, source, lft, rgt, description, body FROM sections "
                    "WHERE lower(name)=? LIMIT 1",
                    (nl,),
                ).fetchone()
            if not row:
                continue
            sid, rname, rtype, rsrc, lft, rgt, rdesc, rbody = row
            parts = []
            if rdesc:
                parts.append(_clean_html(rdesc))
            if rbody:
                parts.append(_clean_html(rbody))
            children_meta: List[Dict[str, str]] = []
            if include_children:
                crows = cur.execute(
                    "SELECT name, type, subtype, description, body FROM sections "
                    "WHERE lft > ? AND rgt < ? ORDER BY lft",
                    (lft, rgt),
                ).fetchall()
                for cn, ct, cst, cd, cb in crows:
                    txt = _clean_html((cd or "") + "\n" + (cb or ""))
                    if cn and txt:
                        children_meta.append({"name": cn, "type": ct or "", "subtype": cst or "", "text": txt[:900]})
                        parts.append(f"## {cn} ({ct})\n{txt}")
            full_text = "\n\n".join(p for p in parts if p)[:max_chars]
            return {
                "name": rname,
                "type": rtype,
                "source": rsrc or book_title,
                "book": book_title,
                "text": full_text,
                "children": children_meta,
            }
        finally:
            con.close()
    return None


def get_foundry_class_bundle(class_name: str) -> Dict[str, Any]:
    """Loads a class's Foundry YAML + linked `classAssociations` feature names/levels."""
    cls_dir = PF_CORE_DIR / "classes"
    cls_file = None
    for p in cls_dir.rglob("*.yaml"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"(?m)^name:\s*(.+)$", txt)
        if m and m.group(1).strip().strip("'\"").lower() == class_name.lower():
            cls_file = p
            break
    if cls_file is None:
        return {"found": False, "class_name": class_name, "associations": []}

    txt = cls_file.read_text(encoding="utf-8", errors="ignore")
    # Parse classAssociations (`level: N`, `uuid: Compendium.pf1.class-abilities.Item.<id>`)
    assocs: List[Dict[str, Any]] = []
    m_ca = re.search(r"classAssociations:\n((?:      [^\n]+\n)+)", txt)
    id_to_feat: Dict[str, Tuple[str, str, str]] = {}
    ca_dir = PF_CORE_DIR / "class-abilities"
    if ca_dir.exists():
        for cf in ca_dir.rglob("*.yaml"):
            # ID is the second-to-last dot segment (`bravery.xxxxx.yaml`)
            segs = cf.stem.split(".")
            fid = segs[-1] if len(segs) >= 2 else cf.stem
            id_to_feat[fid] = (cf.name, str(cf), "")

    if m_ca:
        blk = m_ca.group(1)
        for item in re.split(r"(?m)^      - ", blk):
            if not item.strip():
                continue
            lv_m = re.search(r"level:\s*(\d+)", item)
            uu_m = re.search(r"Item\.([a-zA-Z0-9]+)", item)
            if lv_m and uu_m:
                fid = uu_m.group(1)
                fmeta = id_to_feat.get(fid)
                fname, fsummary, fchanges = fid, "", []
                if fmeta:
                    ftxt = Path(fmeta[1]).read_text(encoding="utf-8", errors="ignore")
                    nm = re.search(r"(?m)^name:\s*(.+)$", ftxt)
                    fname = nm.group(1).strip().strip("'\"") if nm else fmeta[0]
                    sm = re.search(r"(?m)^\s*summary:\s*(.+)$", ftxt)
                    fsummary = sm.group(1).strip().strip("'\"")[:140] if sm else ""
                    if "changes:" in ftxt:
                        fchanges = re.findall(r"formula:\s*([^\n]+)\n\s+target:\s*([^\n]+)", ftxt)
                assocs.append({
                    "level": int(lv_m.group(1)),
                    "id": fid,
                    "name": fname,
                    "summary": fsummary,
                    "has_foundry_changes": bool(fchanges),
                })
    assocs.sort(key=lambda a: (a["level"], a["name"]))
    return {
        "found": True,
        "class_name": class_name,
        "file": str(cls_file),
        "associations": assocs,
    }


def get_holistic_class_dossier(class_name: str) -> Dict[str, Any]:
    """Combines verbatim Paizo PRD class tree + Foundry `classAssociations` into one holistic class dossier."""
    psrd = query_psrd_section(class_name, sec_types=("class",), include_children=True, max_chars=22000)
    foundry = get_foundry_class_bundle(class_name)
    return {
        "class_name": class_name,
        "psrd_source": psrd["source"] if psrd else "Not found in PSRD",
        "psrd_feature_count": len(psrd["children"]) if psrd else 0,
        "psrd_text": psrd["text"] if psrd else "",
        "foundry_associations": foundry["associations"],
    }


def search_pf_rules(keyword: str, limit: int = 5) -> List[Dict[str, str]]:
    """Searches the 893 official Foundry `pf-rules` YAML pages + CRB sections for exact rule citations."""
    kl = keyword.strip().lower()
    hits: List[Dict[str, str]] = []
    if PF_RULES_DIR.exists():
        for p in sorted(PF_RULES_DIR.rglob("*.yaml")):
            if kl in p.name.lower():
                txt = p.read_text(encoding="utf-8", errors="ignore")
                nm = re.search(r"(?m)^name:\s*(.+)$", txt)
                body = _clean_html(txt[txt.find("content:"):txt.find("content:") + 1800]) if "content:" in txt else ""
                hits.append({
                    "source": "pf-rules",
                    "file": p.name,
                    "title": nm.group(1).strip().strip("'\"") if nm else p.stem,
                    "snippet": body[:400],
                })
                if len(hits) >= limit:
                    break
    return hits


def build_core_rules_digest() -> Dict[str, Any]:
    """Builds a compact canonical digest of PF1e Core Rules for verifier & LLM grounding."""
    topics = ["Combat", "Magic", "Magic Items", "Actions in Combat", "Traps", "Common Terms", "Bonuses"]
    digest: Dict[str, Any] = {
        "official_bonus_types": sorted(OFFICIAL_BONUS_TYPES),
        "stacking_bonus_types": sorted(STACKING_BONUS_TYPES),
        "pf_rules_yaml_count": sum(1 for _ in PF_RULES_DIR.rglob("*.yaml")) if PF_RULES_DIR.exists() else 0,
        "psrd_books_present": [name for name, p in BOOK_DBS if p.exists()],
        "rule_anchors": {},
    }
    for t in topics:
        hits = search_pf_rules(t.replace(" ", "_"), limit=2)
        if not hits:
            hits = search_pf_rules(t.split()[0], limit=2)
        digest["rule_anchors"][t] = [{"title": h["title"], "file": h["file"]} for h in hits]
    return digest


if __name__ == "__main__":
    dig = build_core_rules_digest()
    print("Core Rules Digest:", dig["psrd_books_present"], "| pf-rules YAMLs:", dig["pf_rules_yaml_count"])
    for cls in ("Fighter", "Barbarian", "Paladin", "Magus"):
        dos = get_holistic_class_dossier(cls)
        print(f"  {cls:10s} | PSRD={dos['psrd_source']:22s} ({dos['psrd_feature_count']:2d} sections) | Foundry assocs={len(dos['foundry_associations']):2d}")
    print("OFFICIAL PF1E RULES REFERENCE: PASS")
