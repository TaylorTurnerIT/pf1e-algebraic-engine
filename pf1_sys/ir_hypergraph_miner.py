#!/usr/bin/env python3
"""PF1e Rules-IR Exploit-DNA Hypergraph Miner.

Ingests Rules-IR v3.4.0 shards/JSONL catalogs and enriches them with
single-pass Paizo SRD (psrd-data) prose to classify entities across 8 PF1e
Exploit-DNA primitives, mine cross-subsystem 3-hop synergy cliques, flag
rule-conflict pairs, and export reusable macro-genes.
"""

from __future__ import annotations

import argparse
import glob
import html
import json
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# ---------------------------------------------------------------------------
# Constants & Compiled Patterns
# ---------------------------------------------------------------------------

DNA_PRIMITIVES: tuple[str, ...] = (
    "stat_substitution",
    "action_downgrade",
    "non_consumable_reuse",
    "cost_compression",
    "multiplier_or_dice_scaling",
    "trigger_chain",
    "body_multiplication",
    "defeasible_exception",
)

BONUS_TYPE_LIST: tuple[str, ...] = (
    "enhancement",
    "morale",
    "insight",
    "luck",
    "sacred",
    "deflection",
    "trait",
    "alchemical",
    "competence",
    "dodge",
    "untyped",
    "armor",
    "shield",
    "natural",
    "resistance",
    "circumstance",
    "inherent",
    "profane",
    "size",
)

TARGET_DOMAINS: tuple[str, ...] = (
    "ac",
    "attack",
    "damage",
    "saves",
    "initiative",
    "cmb_grapple",
    "action_economy",
    "spellcasting",
    "consumables_wbl",
    "natural_attacks",
    "mobility",
    "extra_bodies",
)

SUBSYSTEM_GROUP: dict[str, str] = {
    "class_feature": "class_or_archetype",
    "archetype": "class_or_archetype",
    "feat": "feat_or_trait",
    "trait": "feat_or_trait",
    "alternate_racial_trait": "feat_or_trait",
    "spell": "spell_or_item",
    "item": "spell_or_item",
}

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
BASE_ITEM_SUFFIX_RE = re.compile(
    r"(?:\([^)]*\)|\b\d+(?:st|nd|rd|th)?[- ]*level\b|\+\s*\d+|\b(?:lesser|greater|minor|major|standard|improved)\b)"
)

# Prose bonus type patterns
BONUS_TYPE_PATTERNS: dict[str, re.Pattern[str]] = {
    bt: re.compile(
        rf"\b{bt}(?:\s+armor)?\s+bonus(?:es)?\b|\bbonus\s+of\s+(?:the\s+)?{bt}\b",
        re.IGNORECASE,
    )
    for bt in BONUS_TYPE_LIST
    if bt != "untyped"
}
BONUS_TYPE_PATTERNS["natural"] = re.compile(
    r"\bnatural\s+armor(?:\s+enhancement)?\s+bonus(?:es)?\b|\bnatural\s+bonus\b",
    re.IGNORECASE,
)
UNTYPED_BONUS_RE = re.compile(
    r"\b(?:untyped\s+bonus|\+\d+\s+bonus\s+(?:on|to)\b|add\s+(?:your|his|her)\s+(?:strength|dexterity|constitution|intelligence|wisdom|charisma)\s+(?:modifier|bonus)\s+to)\b",
    re.IGNORECASE,
)

# Action slot extraction from prose
ACTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("immediate", re.compile(r"\bas\s+an\s+immediate\s+action\b|\bimmediate\s+action\b", re.IGNORECASE)),
    ("swift", re.compile(r"\bas\s+a\s+swift\s+action\b|\bswift\s+action\b", re.IGNORECASE)),
    ("free", re.compile(r"\bas\s+a\s+free\s+action\b|\bfree\s+action\b", re.IGNORECASE)),
    ("move", re.compile(r"\bas\s+a\s+move\s+action\b", re.IGNORECASE)),
    ("full_round", re.compile(r"\bas\s+a\s+full-round\s+action\b|\bfull-round\s+action\b", re.IGNORECASE)),
    ("standard", re.compile(r"\bas\s+a\s+standard\s+action\b", re.IGNORECASE)),
]

# Exploit-DNA regex banks
DNA_REGEX: dict[str, list[re.Pattern[str]]] = {
    "stat_substitution": [
        re.compile(
            r"\b(?:add|use|apply|substitute|replace|substitutes|replaces|uses|adds)\s+(?:your\s+|his\s+|her\s+)?(?:charisma|intelligence|wisdom|dexterity|constitution|strength)\s+(?:modifier|bonus)\s+(?:instead\s+of|in\s+place\s+of|rather\s+than)\s+(?:your\s+|his\s+|her\s+)?(?:dexterity|strength|wisdom|constitution|charisma|intelligence|armor\s+class|ac|initiative|saving\s+throws?|saves?|fortitude|reflex|will|attack|damage|combat\s+maneuver|cmb|cmd|hit\s+points?)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:add|apply|gain|grant[sd]?|adds)\s+(?:your\s+|his\s+|her\s+)?(?:charisma|intelligence|wisdom|constitution)\s+(?:modifier|bonus)\s+(?:to|in\s+addition\s+to)\s+(?:your\s+|his\s+|her\s+)?(?:armor\s+class|ac|initiative|all\s+saving\s+throws?|saving\s+throws?|saves?|fortitude|reflex|will|attack\s+rolls?|damage\s+rolls?|combat\s+maneuver|cmb|cmd|hit\s+points?)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:charisma|intelligence|wisdom|constitution)\s+(?:modifier|bonus)\s+(?:instead\s+of|in\s+place\s+of|to)\s+(?:armor\s+class|ac|initiative|all\s+saving\s+throws?|saving\s+throws?|reflex|fortitude|will|attack\s+rolls?|damage\s+rolls?|cmb)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\bdexterity\s+(?:modifier|bonus)\s+(?:instead\s+of|in\s+place\s+of|to)\s+(?:strength|damage\s+rolls?|melee\s+damage|combat\s+maneuver|cmb)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\buse[sd]?\s+(?:your\s+|his\s+|her\s+)?(?:charisma|intelligence|wisdom|dexterity)\s+(?:instead\s+of|in\s+place\s+of|for)\s+(?:wisdom|intelligence|charisma|strength|dexterity)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:uses?\s+charisma|uses?\s+intelligence|uses?\s+wisdom|uses?\s+dexterity)\s+(?:for|to\s+determine)\b",
            re.IGNORECASE,
        ),
    ],
    "action_downgrade": [
        re.compile(
            r"\b(?:instead\s+of\s+(?:a\s+)?(?:standard|full-round|move)\s+action|as\s+a\s+(?:swift|immediate|free|move)\s+action\s+(?:instead|rather)|(?:cast|drink|activate|use|draw|reload|make|perform|start|begin|enter)\s+(?:a\s+|an\s+|the\s+)?\w+(?:\s+\w+){0,3}\s+as\s+a\s+(?:swift|immediate|free|move)\s+action)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:extra|additional)\s+(?:standard|move|swift|attack|attacks)\s+(?:action|actions|per\s+round|during\s+(?:a\s+)?full\s+attack|at\s+(?:your|his|her)\s+highest)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:casting\s+a\s+quickened\s+spell\s+is\s+a\s+swift\s+action|starts?\s+as\s+a\s+standard\s+action,\s+move\s+action\s+at|swift\s+action\s+at\s+\d+th|drink\s+a\s+potion\s+as\s+a\s+(?:move|swift|free)\s+action|act\s+as\s+though\s+affected\s+by\s+(?:a\s+)?haste)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:cast\s+a\s+spell\s+(?:and|while)\s+(?:make|making)\s+(?:a\s+)?(?:full\s+attack|melee\s+attack)|spell\s+combat|fast\s+bombs|fervor)\b",
            re.IGNORECASE,
        ),
    ],
    "non_consumable_reuse": [
        re.compile(
            r"\b(?:without\s+(?:consuming|expending|spending|destroying|using\s+up)\s+(?:the\s+|it\b|a\s+charge|charges|a\s+spell\s+slot|the\s+potion|the\s+elixir|the\s+scroll|material\s+components?))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:not\s+consumed|not\s+expended|remains?\s+intact|recharge\s+any\s+one\s+(?:extract|spell)|recall\s+(?:any\s+)?(?:one\s+)?(?:expended|cast|prepared)\s+(?:spell|extract)|cast\s+(?:a|any)\s+spell\s+(?:she|he|you)\s+(?:has|have)\s+already\s+cast)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:preserve[sd]?\s+(?:alchemical\s+)?extracts?\s+indefinitely|uses?\s+(?:his|her|your)\s+own\s+(?:caster\s+level|ability\s+score|dc)\s+when\s+(?:using|activating)\s+a\s+(?:wand|staff|scroll))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:ignore\s+material\s+components|without\s+(?:providing\s+|any\s+)?(?:expensive\s+)?material\s+components|does\s+not\s+expend\s+(?:a\s+)?(?:spell\s+slot|charge|use))\b",
            re.IGNORECASE,
        ),
    ],
    "cost_compression": [
        re.compile(
            r"\b(?:reduce[sd]?|lower[sd]?)\s+(?:the\s+)?(?:metamagic\s+)?(?:spell\s+level|slot\s+increase|level\s+increase|cost\s+to\s+create|crafting\s+cost|gp\s+cost|price|time\s+required)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:treat\s+(?:its|the\s+spell.?s?)\s+(?:actual\s+)?level\s+as\s+\d+\s+lower|without\s+increasing\s+(?:the\s+)?(?:spell.?s?\s+)?level|apply\s+any\s+one\s+metamagic\s+feat.*?without\s+increasing)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:you\s+can\s+create\s+(?:magic\s+|wondrous\s+)?(?:items?|weapons?|armor|potions?|scrolls?|wands?|rings?|rods?|staves|staffs|constructs?)|half\s+(?:its|the)\s+(?:base\s+|market\s+)?price|cost\s+to\s+create\s+is\s+(?:halved|reduced))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:crafting\s+(?:cost|time)\s+(?:is\s+)?reduced|by\s+(?:5|10|20|25|50)%\s+(?:less|cheaper|discount)|increases?\s+the\s+amount\s+of\s+gp\s+you\s+can\s+craft)\b",
            re.IGNORECASE,
        ),
    ],
    "multiplier_or_dice_scaling": [
        re.compile(
            r"\b(?:double[sd]?|triple[sd]?|quadruple[sd]?|multipl(?:y|ies|ied))\s+(?:your\s+|the\s+)?(?:weapon\s+damage|damage|threat\s+range|critical\s+(?:threat|multiplier)|dice|hit\s+dice)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:threat\s+range\s+is\s+doubled|critical\s+multiplier\s+increases?\s+by|roll\s+the\s+weapon.?s\s+damage\s+dice\s+(?:twice|three\s+times|four\s+times)|damage\s+dice\s+for\s+the\s+weapon\s+(?:twice|three\s+times|four\s+times))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:as\s+(?:if|though)\s+(?:it|they|you|the\s+weapon)\s+were\s+(?:one|two|1|2)\s+size\s+categor(?:y|ies)\s+larger|effective\s+size\s+(?:increase|category))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:sneak\s+attack|precision\s+damage|deals?\s+(?:an\s+)?(?:extra|additional)\s+\d*d\d+\s+(?:points?\s+of\s+)?damage|variable,?\s+numeric\s+effects.*?(?:increased\s+by\s+half|maximized)|penalty\s+on\s+all\s+melee\s+attack.*?bonus\s+on\s+melee\s+damage)\b",
            re.IGNORECASE,
        ),
    ],
    "trigger_chain": [
        re.compile(
            r"\b(?:whenever\s+(?:you|an\s+ally|a\s+creature|an\s+opponent)\s+(?:confirm|score|hit|strike|deal|provoke|fail|attempt|make|cast)|on\s+a\s+confirmed\s+critical|when\s+you\s+hit\s+with)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:provokes?\s+an\s+attack\s+of\s+opportunity|additional\s+attacks?\s+of\s+opportunity|make\s+an\s+attack\s+of\s+opportunity\s+against|free\s+(?:attack|trip|bull\s+rush|intimidate|disarm|sunder|combat\s+maneuver))\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:deliver\s+(?:a\s+)?(?:touch\s+)?spell\s+through\s+(?:a\s+)?(?:weapon|melee)|spellstrike|automatically\s+confirm|target\s+(?:is|becomes)\s+(?:dazed|staggered|shaken|sickened|nauseated|prone|blinded|entangled)\s+(?:for|on\s+a\s+failed\s+save))\b",
            re.IGNORECASE,
        ),
    ],
    "body_multiplication": [
        re.compile(
            r"\b(?:gain[sd]?\s+(?:an?\s+)?(?:animal\s+companion|eidolon|familiar|cohort|phantom|mount)|attract\s+followers|tumor\s+familiar|animal\s+companion|eidolon|special\s+mount|spiritual\s+ally)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:summon(?:s|ed|ing)?\s+(?:a|an|one|1d\d+|\d+|extraplanar|allies|creatures?|monsters?|nature.?s\s+ally)|create[sd]?\s+(?:undead|skeletons?|zombies?|a\s+simulacrum|duplicate)|illusory\s+duplicate|leadership\s+score|share\s+spells)\b",
            re.IGNORECASE,
        ),
    ],
    "defeasible_exception": [
        re.compile(
            r"\b(?:even\s+(?:if|when|while|though)\s+(?:you\s+)?(?:do\s+not|don.?t|cannot|can.?t|normal|normally|have\s+not|lack)|counts?\s+as\s+(?:having|possessing)\s+(?:a|the)?|need\s+not\s+meet\s+the\s+prerequisites?|without\s+(?:having\s+to\s+meet|meeting)\s+(?:its|the)\s+prerequisites?)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:ignore[sd]?|ignoring|bypass(?:es|ing)?|overcome[sd]?|negate[sd]?)\s+(?:the\s+)?(?:penalty|penalties|restriction|restrictions|prerequisites?|requirement|spell\s+resistance|immunity|immunities|armor\s+check|arcane\s+spell\s+failure|critical\s+hits?|sneak\s+attack|difficult\s+terrain|concealment|cover|damage\s+reduction)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(?:does\s+not\s+provoke\s+attacks\s+of\s+opportunity|immune\s+to\s+poison,\s+sneak\s+attacks,\s+and\s+critical\s+hits|cast\s+spells\s+(?:even\s+)?while\s+(?:using\s+)?wild\s+shape|even\s+while\s+in\s+a\s+form\s+that\s+cannot|treat(?:ed)?\s+spell\s+resistance\s+(?:of|as)\s+\d+\s+lower)\b",
            re.IGNORECASE,
        ),
    ],
}

# Target domain regex banks
DOMAIN_REGEX: dict[str, re.Pattern[str]] = {
    "ac": re.compile(r"\b(?:armor\s+class|\bac\b|touch\s+ac|flat-footed|natural\s+armor|shield\s+bonus|deflection)\b", re.IGNORECASE),
    "attack": re.compile(r"\b(?:attack\s+rolls?|to\s+hit|melee\s+attack|ranged\s+attack|flanking|base\s+attack\s+bonus)\b", re.IGNORECASE),
    "damage": re.compile(r"\b(?:damage\s+rolls?|weapon\s+damage|sneak\s+attack|precision\s+damage|critical\s+(?:multiplier|threat|hit)|extra\s+\d*d\d+|energy\s+damage)\b", re.IGNORECASE),
    "saves": re.compile(r"\b(?:saving\s+throws?|fortitude|reflex|will\s+save|all\s+saves)\b", re.IGNORECASE),
    "initiative": re.compile(r"\binitiative\b", re.IGNORECASE),
    "cmb_grapple": re.compile(r"\b(?:combat\s+maneuver|\bcmb\b|\bcmd\b|grapple|trip|bull\s+rush|disarm|sunder|reposition|overrun|dirty\s+trick)\b", re.IGNORECASE),
    "action_economy": re.compile(r"\b(?:swift\s+action|immediate\s+action|free\s+action|move\s+action|extra\s+attack|additional\s+attack|attacks?\s+of\s+opportunity|quicken|haste|action\s+economy)\b", re.IGNORECASE),
    "spellcasting": re.compile(r"\b(?:spell\s+slot|caster\s+level|metamagic|concentration|spell\s+resistance|save\s+dc|extract|prepared\s+spell|spellbook|hex|arcane\s+pool)\b", re.IGNORECASE),
    "consumables_wbl": re.compile(r"\b(?:potion|elixir|scroll|wand|staff|craft|wondrous\s+item|material\s+component|gold\s+pieces|\bgp\b|charge|charges|recharge|alchemical)\b", re.IGNORECASE),
    "natural_attacks": re.compile(r"\b(?:natural\s+(?:weapon|weapons|attack|attacks)|claw|claws|bite|gore|slam|tentacle|wing|talon|wild\s+shape|polymorph|ooze)\b", re.IGNORECASE),
    "mobility": re.compile(r"\b(?:movement\s+rate|land\s+speed|fly\s+speed|swim|climb|teleport|dimension\s+door|difficult\s+terrain|provoke|charge|mounted|pounce|squeeze)\b", re.IGNORECASE),
    "extra_bodies": re.compile(r"\b(?:animal\s+companion|eidolon|familiar|cohort|followers?|summon|undead|skeleton|zombie|simulacrum|mount|share\s+spells)\b", re.IGNORECASE),
}

BONUS_TARGET_TO_DOMAIN: dict[str, str] = {
    "ac": "ac",
    "aac": "ac",
    "nac": "ac",
    "tac": "ac",
    "concealment": "ac",
    "dr": "ac",
    "energy_resist": "ac",
    "attack": "attack",
    "mattack": "attack",
    "rattack": "attack",
    "damage": "damage",
    "mdamage": "damage",
    "rdamage": "damage",
    "crit_threat": "damage",
    "sneak_dice": "damage",
    "allSavingThrows": "saves",
    "fort": "saves",
    "ref": "saves",
    "will": "saves",
    "init": "initiative",
    "cmb": "cmb_grapple",
    "cmd": "cmb_grapple",
    "cl": "spellcasting",
    "dc": "spellcasting",
    "spellResist": "spellcasting",
    "speed": "mobility",
    "fly": "mobility",
    "reach": "attack",
}


# ---------------------------------------------------------------------------
# Data Model
# ---------------------------------------------------------------------------

@dataclass
class EntityNode:
    id: str
    name: str
    kind: str
    source_book: str = ""
    prose: str = ""
    psrd_matched: bool = False
    psrd_match_mode: str = ""
    action_slot: str = "passive"
    bonus_types: list[str] = field(default_factory=list)
    target_domains: list[str] = field(default_factory=list)
    dna_tags: list[str] = field(default_factory=list)
    structured_hooks: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    degree: int = 0

    @property
    def subsystem(self) -> str:
        return SUBSYSTEM_GROUP.get(self.kind, self.kind)

    @property
    def typed_bonuses(self) -> set[str]:
        return {b for b in self.bonus_types if b != "untyped"}


# ---------------------------------------------------------------------------
# Normalization & PSRD Loading
# ---------------------------------------------------------------------------

def norm_name(text: str) -> str:
    return NON_ALNUM_RE.sub(" ", text.lower()).strip()


def norm_item_base(text: str) -> str:
    stripped = BASE_ITEM_SUFFIX_RE.sub(" ", text.lower())
    return NON_ALNUM_RE.sub(" ", stripped).strip()


def clean_html(raw: str) -> str:
    if not raw:
        return ""
    text = TAG_RE.sub(" ", raw)
    text = html.unescape(text)
    return WS_RE.sub(" ", text).strip()


def _extract_psrd_text(doc: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("description", "body", "benefit", "normal", "special", "text"):
        val = doc.get(key)
        if isinstance(val, str) and val:
            parts.append(val)
    for sec in doc.get("sections") or ():
        if not isinstance(sec, dict):
            continue
        sec_name = str(sec.get("name") or "")
        if sec_name in ("Prerequisites", "Source"):
            continue
        for key in ("description", "body", "text"):
            val = sec.get(key)
            if isinstance(val, str) and val:
                parts.append(f"{sec_name}: {val}" if sec_name else val)
        for sub in sec.get("sections") or ():
            if not isinstance(sub, dict):
                continue
            for key in ("description", "body", "text"):
                val = sub.get(key)
                if isinstance(val, str) and val:
                    parts.append(val)
    return clean_html(" ".join(parts))


def load_psrd_prose(psrd_root: str) -> tuple[dict[str, dict[str, dict[str, str]]], dict[str, int]]:
    """Single-pass scan of psrd-data feat/*.json, spell/*.json, item/*.json."""
    index: dict[str, dict[str, dict[str, str]]] = {
        kind: {"exact": {}, "norm": {}, "base": {}} for kind in ("feat", "spell", "item")
    }
    scanned_files = {"feat": 0, "spell": 0, "item": 0}

    for kind in ("feat", "spell", "item"):
        pattern = os.path.join(psrd_root, "*", kind, "*.json")
        for path in glob.glob(pattern):
            scanned_files[kind] += 1
            with open(path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            raw_name = str(doc.get("name") or "").strip()
            if not raw_name:
                continue
            text = _extract_psrd_text(doc)
            if not text:
                continue

            exact_key = raw_name.lower()
            norm_key = norm_name(raw_name)
            buckets = index[kind]
            if exact_key not in buckets["exact"] or len(text) > len(buckets["exact"][exact_key]):
                buckets["exact"][exact_key] = text
            if norm_key and (norm_key not in buckets["norm"] or len(text) > len(buckets["norm"][norm_key])):
                buckets["norm"][norm_key] = text
            if kind == "item":
                base_key = norm_item_base(raw_name)
                if base_key and (base_key not in buckets["base"] or len(text) > len(buckets["base"][base_key])):
                    buckets["base"][base_key] = text

    return index, scanned_files


def match_psrd(name: str, kind: str, psrd_index: dict[str, dict[str, dict[str, str]]]) -> tuple[str, str]:
    if kind not in psrd_index:
        return "", ""
    buckets = psrd_index[kind]
    lc = name.strip().lower()
    if lc in buckets["exact"]:
        return buckets["exact"][lc], "exact_lowercase"
    nk = norm_name(name)
    if nk in buckets["norm"]:
        return buckets["norm"][nk], "normalized"
    if kind == "item":
        bk = norm_item_base(name)
        if bk in buckets["base"]:
            return buckets["base"][bk], "base_item"
    return "", ""


# ---------------------------------------------------------------------------
# IR Ingestion
# ---------------------------------------------------------------------------

def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _load_jsonl(path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def ingest_ir_entities(
    ir_root: str, psrd_index: dict[str, dict[str, dict[str, str]]]
) -> tuple[dict[str, EntityNode], dict[str, Any]]:
    nodes: dict[str, EntityNode] = {}
    stats: dict[str, Any] = {
        "classes_count": 0,
        "by_kind": Counter(),
        "psrd_matched_by_kind": Counter(),
        "psrd_match_modes": Counter(),
    }

    # 1. Classes -> Class Features
    for path in sorted(glob.glob(os.path.join(ir_root, "shards", "classes*.json"))):
        for cls in _load_json(path):
            stats["classes_count"] += 1
            cls_id = cls.get("id", "")
            cls_name = cls.get("name", "")
            cls_book = cls.get("source_book", "")
            cls_hooks = cls.get("interaction_hooks") or []
            for feat in cls.get("features") or []:
                fid = feat.get("id", "")
                if not fid:
                    continue
                node = EntityNode(
                    id=fid,
                    name=feat.get("name") or fid,
                    kind="class_feature",
                    source_book=cls_book,
                    prose=str(feat.get("summary") or ""),
                    metadata={
                        "class_id": cls_id,
                        "class_name": cls_name,
                        "min_level": feat.get("min_level"),
                        "activation": feat.get("activation") or "passive",
                        "bonuses": feat.get("bonuses") or [],
                        "class_interaction_hooks": cls_hooks,
                    },
                )
                nodes[fid] = node
                stats["by_kind"]["class_feature"] += 1

    # 2. Archetypes
    for path in sorted(glob.glob(os.path.join(ir_root, "shards", "archetypes*.json"))):
        for arch in _load_json(path):
            aid = arch.get("id", "")
            if not aid:
                continue
            parts: list[str] = []
            if arch.get("stacking_notes"):
                parts.append(str(arch["stacking_notes"]))
            if arch.get("casting_stat_override"):
                parts.append(f"casting stat override {arch['casting_stat_override']}")
            for added in arch.get("adds_features") or []:
                aname = added.get("name") or ""
                asum = added.get("summary") or ""
                if aname or asum:
                    parts.append(f"{aname}: {asum}".strip(": "))
            node = EntityNode(
                id=aid,
                name=arch.get("name") or aid,
                kind="archetype",
                source_book=str(arch.get("source_book") or ""),
                prose=" ".join(parts).strip(),
                metadata={
                    "base_class": arch.get("base_class") or "",
                    "replaces_features": arch.get("replaces_features") or [],
                    "alters_features": arch.get("alters_features") or [],
                    "adds_features": arch.get("adds_features") or [],
                    "casting_stat_override": arch.get("casting_stat_override"),
                },
            )
            nodes[aid] = node
            stats["by_kind"]["archetype"] += 1

    # 3. Feats
    for feat in _load_json(os.path.join(ir_root, "shards", "pc_feats_dag.json")):
        fid = feat.get("id", "")
        if not fid:
            continue
        fname = feat.get("name") or fid
        psrd_txt, mode = match_psrd(fname, "feat", psrd_index)
        prereq_txt = str(feat.get("prerequisites_text") or "")
        prose = psrd_txt if psrd_txt else prereq_txt
        node = EntityNode(
            id=fid,
            name=fname,
            kind="feat",
            source_book=str(feat.get("source_book") or ""),
            prose=prose,
            psrd_matched=bool(psrd_txt),
            psrd_match_mode=mode,
            metadata={
                "feat_type": feat.get("feat_type") or "",
                "bab": feat.get("bab") or 0,
                "abilities": feat.get("abilities") or {},
                "prerequisite_feats": feat.get("prerequisite_feats") or [],
                "prerequisites_text": prereq_txt,
            },
        )
        nodes[fid] = node
        stats["by_kind"]["feat"] += 1
        if psrd_txt:
            stats["psrd_matched_by_kind"]["feat"] += 1
            stats["psrd_match_modes"][mode] += 1

    # 4. Spells
    for sp in _load_json(os.path.join(ir_root, "shards", "pc_spells_catalog.json")):
        sid = sp.get("id", "")
        if not sid:
            continue
        sname = sp.get("name") or sid
        psrd_txt, mode = match_psrd(sname, "spell", psrd_index)
        node = EntityNode(
            id=sid,
            name=sname,
            kind="spell",
            source_book=str(sp.get("source_book") or ""),
            prose=psrd_txt,
            psrd_matched=bool(psrd_txt),
            psrd_match_mode=mode,
            metadata={
                "school": sp.get("school") or "",
                "subschool": sp.get("subschool") or "",
                "class_levels": sp.get("class_levels") or {},
                "casting_time": sp.get("casting_time") or "",
                "saving_throw": sp.get("saving_throw") or "",
                "sr": sp.get("sr"),
                "costly_components": sp.get("costly_components"),
                "material_costs_gp": sp.get("material_costs_gp"),
            },
        )
        nodes[sid] = node
        stats["by_kind"]["spell"] += 1
        if psrd_txt:
            stats["psrd_matched_by_kind"]["spell"] += 1
            stats["psrd_match_modes"][mode] += 1

    # 5. Foundry Traits
    for tr in _load_json(os.path.join(ir_root, "shards", "foundry_traits.json")):
        tid = tr.get("id", "")
        if not tid:
            continue
        notes = " ".join(str(x) for x in (tr.get("context_notes") or []) if x)
        node = EntityNode(
            id=tid,
            name=tr.get("name") or tid,
            kind="trait",
            source_book=str(tr.get("source_book") or ""),
            prose=notes,
            metadata={
                "trait_category": tr.get("trait_category") or "",
                "bonuses": tr.get("bonuses") or [],
                "context_notes": tr.get("context_notes") or [],
            },
        )
        nodes[tid] = node
        stats["by_kind"]["trait"] += 1

    # 6. Alternate Racial Traits
    art_doc = _load_json(os.path.join(ir_root, "shards", "alternate_racial_traits.json"))
    for rtr in art_doc.get("traits") or []:
        rid = rtr.get("id", "")
        if not rid:
            continue
        node = EntityNode(
            id=rid,
            name=rtr.get("name") or rid,
            kind="alternate_racial_trait",
            source_book=str(rtr.get("source_book") or ""),
            prose="",
            metadata={
                "race": rtr.get("race") or "",
                "replaces_traits": rtr.get("replaces_traits") or [],
                "is_alternate": bool(rtr.get("is_alternate")),
            },
        )
        nodes[rid] = node
        stats["by_kind"]["alternate_racial_trait"] += 1

    # 7. Items (standalone + dependent)
    for jsonl_name in ("items_standalone.jsonl", "items_dependent.jsonl"):
        for item in _load_jsonl(os.path.join(ir_root, jsonl_name)):
            iid = item.get("id", "")
            if not iid:
                continue
            iname = item.get("name") or iid
            psrd_txt, mode = match_psrd(iname, "item", psrd_index)
            extra_parts: list[str] = []
            if psrd_txt:
                extra_parts.append(psrd_txt)
            for cond in item.get("conditions") or []:
                if cond:
                    extra_parts.append(str(cond))
            for fm in item.get("feature_modifiers") or []:
                if isinstance(fm, dict) and fm.get("note"):
                    extra_parts.append(str(fm["note"]))
            for ga in item.get("granted_actions") or []:
                if isinstance(ga, dict) and ga.get("name"):
                    extra_parts.append(str(ga["name"]))
            node = EntityNode(
                id=iid,
                name=iname,
                kind="item",
                source_book=str(item.get("source_book") or ""),
                prose=" ".join(extra_parts).strip(),
                psrd_matched=bool(psrd_txt),
                psrd_match_mode=mode,
                metadata={
                    "slot": item.get("slot") or "",
                    "price_gp": item.get("price_gp") or 0,
                    "dependency_status": item.get("dependency_status") or "standalone",
                    "depends_on": item.get("depends_on") or [],
                    "activation": item.get("activation") or "passive",
                    "uses_per_day": item.get("uses_per_day"),
                    "is_consumable": bool(item.get("is_consumable")),
                    "bonuses": item.get("bonuses") or [],
                    "feature_modifiers": item.get("feature_modifiers") or [],
                    "granted_actions": item.get("granted_actions") or [],
                },
            )
            nodes[iid] = node
            stats["by_kind"]["item"] += 1
            if psrd_txt:
                stats["psrd_matched_by_kind"]["item"] += 1
                stats["psrd_match_modes"][mode] += 1

    return nodes, stats


# ---------------------------------------------------------------------------
# Typed Attribute Extraction & Exploit-DNA Classification
# ---------------------------------------------------------------------------

def _normalize_action_slot(raw: str) -> str:
    val = (raw or "").strip().lower()
    if not val:
        return "passive"
    if "immediate" in val:
        return "immediate"
    if "swift" in val:
        return "swift"
    if "free" in val or val == "triggered":
        return "free"
    if "move" in val:
        return "move"
    if "full" in val or "round" in val or "minute" in val or "hour" in val or "week" in val:
        return "full_round"
    if "standard" in val or "see text" in val:
        return "standard"
    if val == "passive":
        return "passive"
    return "passive"


def _extract_action_slot(node: EntityNode, text: str) -> str:
    meta = node.metadata
    if node.kind == "spell":
        return _normalize_action_slot(str(meta.get("casting_time") or ""))
    if node.kind in ("class_feature", "item"):
        act = _normalize_action_slot(str(meta.get("activation") or "passive"))
        if act != "passive":
            return act
        for ga in meta.get("granted_actions") or []:
            if isinstance(ga, dict) and ga.get("activation"):
                ga_act = _normalize_action_slot(str(ga["activation"]))
                if ga_act != "passive":
                    return ga_act
    for slot, pat in ACTION_PATTERNS:
        if pat.search(text):
            return slot
    return "passive"


def _extract_bonus_types(node: EntityNode, text: str) -> list[str]:
    found: set[str] = set()
    for b in node.metadata.get("bonuses") or []:
        if isinstance(b, dict):
            bt = str(b.get("bonus_type") or "").strip().lower()
            if bt and bt != "penalty" and bt != "base":
                found.add(bt)
    for bt, pat in BONUS_TYPE_PATTERNS.items():
        if pat.search(text):
            found.add(bt)
    if not found and UNTYPED_BONUS_RE.search(text):
        found.add("untyped")
    return sorted(found)


def _extract_target_domains(node: EntityNode, text: str, action_slot: str) -> list[str]:
    domains: set[str] = set()
    meta = node.metadata

    # Structured bonus targets
    for b in meta.get("bonuses") or []:
        if isinstance(b, dict):
            tgt = str(b.get("target") or "")
            if tgt in BONUS_TARGET_TO_DOMAIN:
                domains.add(BONUS_TARGET_TO_DOMAIN[tgt])

    # Structured feature modifier hooks & metadata
    hooks = [str(fm.get("hook") or "") for fm in (meta.get("feature_modifiers") or []) if isinstance(fm, dict)]
    hook_blob = " ".join(hooks).lower()
    if any(k in hook_blob for k in ("sneak_attack", "weapon_damage", "smite_evil_damage", "bane", "channel_energy_dice")):
        domains.add("damage")
    if any(k in hook_blob for k in ("extract_slots", "spell", "metamagic", "hex", "arcane_pool", "sorcerer")):
        domains.add("spellcasting")
    if any(k in hook_blob for k in ("companion", "eidolon", "coven", "share_spells", "bond_link")):
        domains.add("extra_bodies")
    if any(k in hook_blob for k in ("flurry", "activation_action", "spell_combat", "cackle", "trigger")):
        domains.add("action_economy")
    if any(k in hook_blob for k in ("dodge_ac", "monk_ac", "protection_judgment", "defensive_ward")):
        domains.add("ac")

    if node.kind == "spell":
        sub = str(meta.get("subschool") or "").lower()
        if "summoning" in sub or "calling" in sub:
            domains.add("extra_bodies")
        if "polymorph" in sub:
            domains.update(("natural_attacks", "ac"))
        if "teleportation" in sub:
            domains.add("mobility")
        if action_slot in ("swift", "immediate", "free"):
            domains.add("action_economy")

    if node.kind == "feat":
        ft = str(meta.get("feat_type") or "").lower()
        if "item creation" in ft:
            domains.add("consumables_wbl")
        if "metamagic" in ft:
            domains.add("spellcasting")
        if "familiar" in ft:
            domains.add("extra_bodies")

    if node.kind == "item":
        if meta.get("is_consumable"):
            domains.add("consumables_wbl")
        if meta.get("depends_on"):
            domains.add("spellcasting") if any("extract" in d or "spell" in d for d in meta["depends_on"]) else None

    for dom, pat in DOMAIN_REGEX.items():
        if pat.search(text):
            domains.add(dom)

    return sorted(domains)


def classify_entity(node: EntityNode) -> None:
    meta = node.metadata
    combined_text = f"{node.name}. {node.prose}".strip()

    node.action_slot = _extract_action_slot(node, combined_text)
    node.bonus_types = _extract_bonus_types(node, combined_text)
    node.target_domains = _extract_target_domains(node, combined_text, node.action_slot)

    dna: set[str] = set()
    hooks: list[str] = []

    # --- Structured field classification ---
    if meta.get("casting_stat_override"):
        dna.add("stat_substitution")
        hooks.append(f"casting_stat_override:{meta['casting_stat_override']}")

    for b in meta.get("bonuses") or []:
        if not isinstance(b, dict):
            continue
        tgt = str(b.get("target") or "")
        formula = str(b.get("formula") or "").lower()
        if ("@cha" in formula or "@abilities.cha" in formula) and tgt not in ("cha", "dc"):
            dna.add("stat_substitution")
            hooks.append(f"bonus_stat_hook:{tgt}={formula}")
        if ("@int" in formula or "@abilities.int" in formula) and tgt not in ("int", "cl"):
            dna.add("stat_substitution")
            hooks.append(f"bonus_stat_hook:{tgt}={formula}")
        if ("@wis" in formula or "@abilities.wis" in formula) and tgt not in ("wis",):
            dna.add("stat_substitution")
            hooks.append(f"bonus_stat_hook:{tgt}={formula}")
        if tgt in ("crit_threat", "sneak_dice") or (
            tgt in ("damage", "mdamage", "rdamage") and ("@cl" in formula or "@level" in formula)
        ):
            dna.add("multiplier_or_dice_scaling")
            hooks.append(f"bonus_scale_hook:{tgt}")

    for fm in meta.get("feature_modifiers") or []:
        if not isinstance(fm, dict):
            continue
        hk = str(fm.get("hook") or "").lower()
        if not hk:
            continue
        hooks.append(f"feature_mod:{hk}")
        if any(k in hk for k in ("flurry_extra", "spell_combat", "performance_activation_action", "cackle")):
            dna.add("action_downgrade")
        if hk == "extract_slots" and not meta.get("is_consumable"):
            dna.add("non_consumable_reuse")
        if any(k in hk for k in ("sneak_attack_dice", "sneak_attack_damage", "weapon_damage", "dice", "smite_evil_damage")):
            dna.add("multiplier_or_dice_scaling")
        if any(k in hk for k in ("trigger", "daze", "tactician")):
            dna.add("trigger_chain")
        if any(k in hk for k in ("companion", "eidolon", "coven", "share_spells")):
            dna.add("body_multiplication")
        if any(k in hk for k in ("immunity", "uncanny_dodge", "alternate_form", "vermin_shape", "sneak_attack_eligibility")):
            dna.add("defeasible_exception")

    if node.kind == "item" and meta.get("depends_on"):
        hooks.append(f"depends_on:{len(meta['depends_on'])}")
        if not meta.get("is_consumable") and meta.get("activation") in ("standard", "passive", "swift", "free"):
            lc_text = combined_text.lower()
            if any(
                k in lc_text
                for k in (
                    "recharge",
                    "recall",
                    "preserve",
                    "expended extract",
                    "expended spell",
                    "without expending",
                    "without consuming",
                    "not consumed",
                    "not expended",
                )
            ):
                dna.add("non_consumable_reuse")

    if node.kind == "spell":
        sub = str(meta.get("subschool") or "").lower()
        if "summoning" in sub or "calling" in sub:
            dna.add("body_multiplication")
            hooks.append(f"spell_subschool:{sub}")
        if node.action_slot in ("swift", "immediate"):
            dna.add("action_downgrade")
            hooks.append(f"casting_time:{node.action_slot}")

    if node.kind == "feat":
        ft = str(meta.get("feat_type") or "").lower()
        if "item creation" in ft:
            dna.add("cost_compression")
            hooks.append("feat_type:item_creation")
        if "familiar" in ft:
            dna.add("body_multiplication")
            hooks.append("feat_type:familiar")
        if meta.get("prerequisite_feats"):
            hooks.append(f"prereq_count:{len(meta['prerequisite_feats'])}")

    if node.kind == "class_feature":
        act = str(meta.get("activation") or "").lower()
        if act == "triggered":
            dna.add("trigger_chain")
            hooks.append("activation:triggered")
        elif act in ("swift", "immediate"):
            dna.add("action_downgrade")
            hooks.append(f"activation:{act}")

    # --- Regex over prose/name/summary ---
    for prim in DNA_PRIMITIVES:
        for pat in DNA_REGEX[prim]:
            if pat.search(combined_text):
                dna.add(prim)
                break

    # Preserve canonical primitive ordering
    node.dna_tags = [p for p in DNA_PRIMITIVES if p in dna]
    node.structured_hooks = sorted(set(hooks))


# ---------------------------------------------------------------------------
# Hypergraph Construction & Mining
# ---------------------------------------------------------------------------

def action_slots_orthogonal(slot_a: str, slot_b: str) -> bool:
    """Return True if two PF1e action slots do not compete in the same round."""
    if slot_a in ("passive", "free") or slot_b in ("passive", "free"):
        return True
    if slot_a == slot_b:
        return False
    pair = {slot_a, slot_b}
    if pair == {"swift", "immediate"}:
        return False
    if "full_round" in pair and ("standard" in pair or "move" in pair):
        return False
    return True


def build_hypergraph(
    nodes: dict[str, EntityNode],
) -> tuple[list[dict[str, Any]], dict[str, set[str]], dict[str, int]]:
    edges: list[dict[str, Any]] = []
    adj: dict[str, set[str]] = defaultdict(set)
    edge_counts: dict[str, int] = {"prereq": 0, "depends_on_feature": 0, "domain_synergy": 0}

    # Lookup map for feat names -> ids
    feat_name_to_id: dict[str, str] = {
        n.name.strip().lower(): n.id for n in nodes.values() if n.kind == "feat"
    }

    # 1. Prerequisite edges (feat -> prerequisite feat)
    for node in nodes.values():
        if node.kind != "feat":
            continue
        for prereq_name in node.metadata.get("prerequisite_feats") or []:
            pid = feat_name_to_id.get(str(prereq_name).strip().lower())
            if pid and pid != node.id:
                edges.append({"type": "prereq", "source": node.id, "target": pid})
                adj[node.id].add(pid)
                adj[pid].add(node.id)
                edge_counts["prereq"] += 1

    # 2. Item -> class_feature dependency edges
    seen_dep_pairs: set[tuple[str, str]] = set()
    for node in nodes.values():
        if node.kind != "item":
            continue
        dep_targets: set[str] = set(node.metadata.get("depends_on") or [])
        for fm in node.metadata.get("feature_modifiers") or []:
            if isinstance(fm, dict) and fm.get("feature_id"):
                dep_targets.add(str(fm["feature_id"]))
        for target_id in sorted(dep_targets):
            if target_id in nodes and (node.id, target_id) not in seen_dep_pairs:
                seen_dep_pairs.add((node.id, target_id))
                edges.append({"type": "depends_on_feature", "source": node.id, "target": target_id})
                adj[node.id].add(target_id)
                adj[target_id].add(node.id)
                edge_counts["depends_on_feature"] += 1

    # 3. Domain synergy edges (cross-kind, disjoint non-untyped bonus types, orthogonal action slots)
    # Candidate pool per (domain, kind) keeps graph sparse, fast, and high-signal.
    def _candidate_rank(n: EntityNode) -> tuple[int, int, int, int, int]:
        return (
            len(n.dna_tags),
            len(n.structured_hooks),
            len(n.typed_bonuses),
            1 if n.psrd_matched else 0,
            len(n.target_domains),
        )

    domain_kind_buckets: dict[str, dict[str, list[EntityNode]]] = defaultdict(lambda: defaultdict(list))
    action_or_econ_domains = {"action_economy", "spellcasting", "consumables_wbl", "extra_bodies", "natural_attacks"}
    for node in nodes.values():
        if not node.dna_tags or not node.target_domains:
            continue
        for dom in node.target_domains:
            if node.typed_bonuses or dom in action_or_econ_domains:
                domain_kind_buckets[dom][node.kind].append(node)

    seen_synergy_pairs: set[tuple[str, str, str]] = set()
    top_k_per_kind = 24

    for dom in TARGET_DOMAINS:
        by_kind = domain_kind_buckets.get(dom, {})
        trimmed_lists: list[list[EntityNode]] = []
        for kind, lst in sorted(by_kind.items()):
            lst_sorted = sorted(lst, key=_candidate_rank, reverse=True)[:top_k_per_kind]
            trimmed_lists.append(lst_sorted)

        for i in range(len(trimmed_lists)):
            for j in range(i + 1, len(trimmed_lists)):
                for a in trimmed_lists[i]:
                    tb_a = a.typed_bonuses
                    for b in trimmed_lists[j]:
                        tb_b = b.typed_bonuses
                        if not tb_a.isdisjoint(tb_b):
                            continue
                        if not (tb_a or tb_b or dom in action_or_econ_domains):
                            continue
                        if not action_slots_orthogonal(a.action_slot, b.action_slot):
                            continue
                        u, v = (a.id, b.id) if a.id < b.id else (b.id, a.id)
                        key = (u, v, dom)
                        if key in seen_synergy_pairs:
                            continue
                        seen_synergy_pairs.add(key)
                        edges.append(
                            {
                                "type": "domain_synergy",
                                "source": u,
                                "target": v,
                                "domain": dom,
                            }
                        )
                        adj[u].add(v)
                        adj[v].add(u)
                        edge_counts["domain_synergy"] += 1

    for nid, nbrs in adj.items():
        if nid in nodes:
            nodes[nid].degree = len(nbrs)

    return edges, adj, edge_counts


def compute_dna_census(nodes: dict[str, EntityNode]) -> dict[str, Any]:
    by_kind: dict[str, dict[str, int]] = defaultdict(lambda: {p: 0 for p in DNA_PRIMITIVES})
    primitive_totals: Counter[str] = Counter()
    exemplars: dict[str, list[dict[str, Any]]] = {}

    for node in nodes.values():
        for prim in node.dna_tags:
            primitive_totals[prim] += 1
            by_kind[node.kind][prim] += 1

    for prim in DNA_PRIMITIVES:
        candidates = [n for n in nodes.values() if prim in n.dna_tags]
        candidates.sort(
            key=lambda n: (
                len(n.structured_hooks) > 0,
                len(n.dna_tags),
                n.degree,
                1 if n.psrd_matched else 0,
                n.name,
            ),
            reverse=True,
        )
        exemplars[prim] = [
            {
                "id": n.id,
                "name": n.name,
                "kind": n.kind,
                "dna_tags": n.dna_tags,
                "action_slot": n.action_slot,
                "bonus_types": n.bonus_types,
            }
            for n in candidates[:12]
        ]

    return {
        "primitive_totals": {p: primitive_totals[p] for p in DNA_PRIMITIVES},
        "by_entity_kind": {k: by_kind[k] for k in sorted(by_kind)},
        "exemplars_per_primitive": exemplars,
    }


def compute_brokenness_hubs(nodes: dict[str, EntityNode], limit: int = 40) -> list[dict[str, Any]]:
    hubs = [n for n in nodes.values() if len(n.dna_tags) >= 2]
    hubs.sort(
        key=lambda n: (
            len(n.dna_tags),
            len(n.structured_hooks),
            n.degree,
            len(n.target_domains),
            1 if n.psrd_matched else 0,
        ),
        reverse=True,
    )
    return [
        {
            "rank": idx + 1,
            "id": n.id,
            "name": n.name,
            "kind": n.kind,
            "dna_count": len(n.dna_tags),
            "dna_tags": n.dna_tags,
            "structured_hooks": n.structured_hooks,
            "degree": n.degree,
            "action_slot": n.action_slot,
            "bonus_types": n.bonus_types,
            "target_domains": n.target_domains,
        }
        for idx, n in enumerate(hubs[:limit])
    ]


def mine_cross_subsystem_cliques(
    nodes: dict[str, EntityNode],
    edges: list[dict[str, Any]],
    limit: int = 30,
    max_node_appearances: int = 2,
    required_dna: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Mine 3-node triangles combining 3 distinct entity kinds sharing a target_domain."""
    # Build per-domain adjacency over domain_synergy edges
    dom_adj: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for e in edges:
        if e["type"] != "domain_synergy":
            continue
        dom = e["domain"]
        u, v = e["source"], e["target"]
        dom_adj[dom][u].add(v)
        dom_adj[dom][v].add(u)

    raw_cliques_by_triple: dict[tuple[str, str, str], dict[str, Any]] = {}

    for dom, graph in dom_adj.items():
        verts = sorted(graph.keys())
        for u in verts:
            nu = nodes[u]
            nbrs_u = [v for v in graph[u] if v > u]
            for v in nbrs_u:
                nv = nodes[v]
                if nu.kind == nv.kind:
                    continue
                common = graph[u] & graph[v]
                for w in common:
                    if w <= v:
                        continue
                    nw = nodes[w]
                    kinds = {nu.kind, nv.kind, nw.kind}
                    if len(kinds) < 3:
                        continue

                    combined_dna = set(nu.dna_tags) | set(nv.dna_tags) | set(nw.dna_tags)
                    if len(combined_dna) < 2:
                        continue
                    if required_dna and not required_dna.issubset(combined_dna):
                        continue

                    tb_u, tb_v, tb_w = nu.typed_bonuses, nv.typed_bonuses, nw.typed_bonuses
                    if not (tb_u.isdisjoint(tb_v) and tb_u.isdisjoint(tb_w) and tb_v.isdisjoint(tb_w)):
                        continue
                    if not (
                        action_slots_orthogonal(nu.action_slot, nv.action_slot)
                        and action_slots_orthogonal(nu.action_slot, nw.action_slot)
                        and action_slots_orthogonal(nv.action_slot, nw.action_slot)
                    ):
                        continue

                    subsystems = {nu.subsystem, nv.subsystem, nw.subsystem}
                    hook_score = (
                        len(nu.structured_hooks) + len(nv.structured_hooks) + len(nw.structured_hooks)
                    )
                    dna_span = len(combined_dna)
                    # Strong preference for triangles spanning all 3 broad subsystems:
                    # class_or_archetype + feat_or_trait + spell_or_item
                    score = round(
                        (30.0 if len(subsystems) == 3 else 10.0)
                        + dna_span * 6.5
                        + (6.0 if (tb_u and tb_v and tb_w) else 0.0)
                        + len(tb_u | tb_v | tb_w) * 2.0
                        + min(hook_score, 8) * 1.5
                        + (nu.degree + nv.degree + nw.degree) * 0.04,
                        2,
                    )

                    triple_key = (u, v, w)
                    existing = raw_cliques_by_triple.get(triple_key)
                    if existing and existing["score"] >= score:
                        continue

                    ordered_nodes = sorted((nu, nv, nw), key=lambda x: (x.subsystem, x.kind, x.name))
                    raw_cliques_by_triple[triple_key] = {
                        "target_domain": dom,
                        "score": score,
                        "distinct_subsystems": len(subsystems),
                        "disjoint_bonus_stack": True,
                        "orthogonal_action_slots": True,
                        "dna_primitives": [p for p in DNA_PRIMITIVES if p in combined_dna],
                        "bonus_types_union": sorted(tb_u | tb_v | tb_w),
                        "nodes": [
                            {
                                "id": n.id,
                                "name": n.name,
                                "kind": n.kind,
                                "subsystem": n.subsystem,
                                "action_slot": n.action_slot,
                                "bonus_types": sorted(n.typed_bonuses),
                                "dna_tags": n.dna_tags,
                            }
                            for n in ordered_nodes
                        ],
                    }

    raw_cliques = list(raw_cliques_by_triple.values())
    raw_cliques.sort(key=lambda c: (c["score"], c["distinct_subsystems"], len(c["dna_primitives"])), reverse=True)

    selected: list[dict[str, Any]] = []
    appearances: Counter[str] = Counter()
    for clique in raw_cliques:
        nids = [n["id"] for n in clique["nodes"]]
        if any(appearances[nid] >= max_node_appearances for nid in nids):
            continue
        for nid in nids:
            appearances[nid] += 1
        clique_with_rank = {"rank": len(selected) + 1, **clique}
        selected.append(clique_with_rank)
        if len(selected) >= limit:
            break

    return selected


def mine_rule_conflict_watchlist(
    nodes: dict[str, EntityNode],
    limit: int = 15,
    max_node_appearances: int = 2,
) -> list[dict[str, Any]]:
    """Flag top cross-entity pairs risking A_STACKING_03, A_WBL_01, or AMBIGUOUS_GM_RULING."""
    stat_nodes = [n for n in nodes.values() if "stat_substitution" in n.dna_tags and n.target_domains]
    wbl_nodes = [
        n
        for n in nodes.values()
        if ("cost_compression" in n.dna_tags or "non_consumable_reuse" in n.dna_tags)
        and "consumables_wbl" in n.target_domains
    ]
    defeasible_nodes = [n for n in nodes.values() if "defeasible_exception" in n.dna_tags and n.target_domains]

    def _node_prio(n: EntityNode) -> tuple[int, int, int, int]:
        return (len(n.structured_hooks), len(n.dna_tags), n.degree, 1 if n.psrd_matched else 0)

    stat_nodes.sort(key=_node_prio, reverse=True)
    wbl_nodes.sort(key=_node_prio, reverse=True)
    defeasible_nodes.sort(key=_node_prio, reverse=True)

    candidates: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    # 1. A_STACKING_03: Two stat_substitution nodes targeting the same derived stat domain
    for i, a in enumerate(stat_nodes[:45]):
        for b in stat_nodes[i + 1 : 45]:
            if a.kind == b.kind and a.kind in ("class_feature", "archetype") and a.metadata.get("class_name") == b.metadata.get("class_name"):
                continue
            shared = sorted(set(a.target_domains) & set(b.target_domains) & {"ac", "saves", "initiative", "attack", "damage", "cmb_grapple"})
            if not shared:
                continue
            pair_key = tuple(sorted((a.id, b.id)))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            candidates.append(
                {
                    "risk_axiom": "A_STACKING_03",
                    "shared_domains": shared,
                    "severity_score": round(25.0 + len(shared) * 4.0 + (len(a.structured_hooks) + len(b.structured_hooks)) * 2.0, 2),
                    "rationale": f"Dual stat substitution targeting {', '.join(shared)}; PF1e FAQ forbids adding the same ability modifier twice or stacking stat replacements.",
                    "pair": [
                        {"id": a.id, "name": a.name, "kind": a.kind, "dna_tags": a.dna_tags},
                        {"id": b.id, "name": b.name, "kind": b.kind, "dna_tags": b.dna_tags},
                    ],
                }
            )

    # 2. A_WBL_01: Crafting cost compression + non-consumable reuse / WBL bypass
    for a in wbl_nodes[:35]:
        for b in wbl_nodes[:35]:
            if a.id >= b.id or a.kind == b.kind:
                continue
            pair_key = (a.id, b.id)
            if pair_key in seen_pairs:
                continue
            if not (
                ("cost_compression" in a.dna_tags and "non_consumable_reuse" in b.dna_tags)
                or ("non_consumable_reuse" in a.dna_tags and "cost_compression" in b.dna_tags)
                or ("cost_compression" in a.dna_tags and "cost_compression" in b.dna_tags)
            ):
                continue
            seen_pairs.add(pair_key)
            candidates.append(
                {
                    "risk_axiom": "A_WBL_01",
                    "shared_domains": ["consumables_wbl"],
                    "severity_score": round(22.0 + (len(a.dna_tags) + len(b.dna_tags)) * 2.0 + (len(a.structured_hooks) + len(b.structured_hooks)) * 1.5, 2),
                    "rationale": "Compresses crafting/WBL outlay or bypasses consumable expenditure; requires WBL ledger audit against crafting discounts and free component caps.",
                    "pair": [
                        {"id": a.id, "name": a.name, "kind": a.kind, "dna_tags": a.dna_tags},
                        {"id": b.id, "name": b.name, "kind": b.kind, "dna_tags": b.dna_tags},
                    ],
                }
            )

    # 3. AMBIGUOUS_GM_RULING: Defeasible exceptions colliding across subsystems
    for i, a in enumerate(defeasible_nodes[:40]):
        for b in defeasible_nodes[i + 1 : 40]:
            if a.subsystem == b.subsystem:
                continue
            shared = sorted(set(a.target_domains) & set(b.target_domains))
            if not shared:
                continue
            pair_key = tuple(sorted((a.id, b.id)))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            candidates.append(
                {
                    "risk_axiom": "AMBIGUOUS_GM_RULING",
                    "shared_domains": shared,
                    "severity_score": round(20.0 + len(shared) * 3.0 + (len(a.dna_tags) + len(b.dna_tags)) * 1.5, 2),
                    "rationale": f"Cross-subsystem defeasible exceptions sharing {', '.join(shared)}; rule-override precedence requires explicit GM adjudication.",
                    "pair": [
                        {"id": a.id, "name": a.name, "kind": a.kind, "dna_tags": a.dna_tags},
                        {"id": b.id, "name": b.name, "kind": b.kind, "dna_tags": b.dna_tags},
                    ],
                }
            )

    # Balance across the 3 axioms and enforce node diversity cap
    candidates.sort(key=lambda c: c["severity_score"], reverse=True)
    selected: list[dict[str, Any]] = []
    appearances: Counter[str] = Counter()
    axiom_counts: Counter[str] = Counter()

    # First pass: guarantee representation from each axiom up to 5 each
    for target_axiom in ("A_STACKING_03", "A_WBL_01", "AMBIGUOUS_GM_RULING"):
        for item in candidates:
            if item["risk_axiom"] != target_axiom:
                continue
            ids = [p["id"] for p in item["pair"]]
            if any(appearances[i] >= max_node_appearances for i in ids):
                continue
            for i in ids:
                appearances[i] += 1
            axiom_counts[target_axiom] += 1
            selected.append({"rank": len(selected) + 1, **item})
            if axiom_counts[target_axiom] >= 5:
                break

    # Fill any remaining slots up to limit
    used_pairs = {tuple(sorted(p["id"] for p in s["pair"])) for s in selected}
    for item in candidates:
        if len(selected) >= limit:
            break
        pair_key = tuple(sorted(p["id"] for p in item["pair"]))
        if pair_key in used_pairs:
            continue
        ids = list(pair_key)
        if any(appearances[i] >= max_node_appearances for i in ids):
            continue
        for i in ids:
            appearances[i] += 1
        used_pairs.add(pair_key)
        selected.append({"rank": len(selected) + 1, **item})

    selected.sort(key=lambda x: x["severity_score"], reverse=True)
    for idx, item in enumerate(selected):
        item["rank"] = idx + 1
    return selected[:limit]


def export_macro_genes(
    cliques: list[dict[str, Any]],
    hubs: list[dict[str, Any]],
    nodes: dict[str, EntityNode],
    edges: list[dict[str, Any]],
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Format top 20 reusable cross-class ability motifs for downstream search/evolution."""
    genes: list[dict[str, Any]] = []
    seen_signatures: set[tuple[str, ...]] = set()

    # Seed from top cross-subsystem cliques
    for clique in cliques:
        if len(genes) >= 15:
            break
        comp_ids = tuple(sorted(n["id"] for n in clique["nodes"]))
        if comp_ids in seen_signatures:
            continue
        seen_signatures.add(comp_ids)
        dom = clique["target_domain"]
        names = " + ".join(n["name"] for n in clique["nodes"])
        genes.append(
            {
                "gene_id": f"gene_{len(genes) + 1:02d}_{dom}",
                "origin": "cross_subsystem_clique",
                "motif_name": f"[{dom}] {names}",
                "target_domain": dom,
                "dna_primitives": clique["dna_primitives"],
                "subsystems": sorted({n["subsystem"] for n in clique["nodes"]}),
                "stacking_signature": {
                    "bonus_types": clique["bonus_types_union"],
                    "action_slots": [n["action_slot"] for n in clique["nodes"]],
                    "disjoint_bonus_stack": True,
                    "orthogonal_action_slots": True,
                },
                "score": clique["score"],
                "components": clique["nodes"],
                "evolution_tags": sorted(set(clique["dna_primitives"]) | {dom}),
            }
        )

    # Supplement with item->class_feature dependency motifs from depends_on_feature edges
    dep_groups: dict[str, list[EntityNode]] = defaultdict(list)
    for e in edges:
        if e["type"] == "depends_on_feature":
            item_node = nodes.get(e["source"])
            cf_node = nodes.get(e["target"])
            if item_node and cf_node and (item_node.dna_tags or cf_node.dna_tags):
                dep_groups[cf_node.id].append(item_node)

    ranked_deps = sorted(
        dep_groups.items(),
        key=lambda kv: (len(nodes[kv[0]].dna_tags) + max((len(it.dna_tags) for it in kv[1]), default=0), len(kv[1])),
        reverse=True,
    )
    for cf_id, items in ranked_deps:
        if len(genes) >= limit:
            break
        cf = nodes[cf_id]
        best_item = max(items, key=lambda it: (len(it.dna_tags), len(it.structured_hooks)))
        sig = tuple(sorted((cf.id, best_item.id)))
        if sig in seen_signatures:
            continue
        seen_signatures.add(sig)
        comb_dna = [p for p in DNA_PRIMITIVES if p in (set(cf.dna_tags) | set(best_item.dna_tags))]
        if not comb_dna:
            continue
        dom = (cf.target_domains or best_item.target_domains or ["spellcasting"])[0]
        genes.append(
            {
                "gene_id": f"gene_{len(genes) + 1:02d}_dep_{dom}",
                "origin": "class_feature_item_hook",
                "motif_name": f"[{dom}] {cf.name} + {best_item.name}",
                "target_domain": dom,
                "dna_primitives": comb_dna,
                "subsystems": sorted({cf.subsystem, best_item.subsystem}),
                "stacking_signature": {
                    "bonus_types": sorted(cf.typed_bonuses | best_item.typed_bonuses),
                    "action_slots": [cf.action_slot, best_item.action_slot],
                    "disjoint_bonus_stack": cf.typed_bonuses.isdisjoint(best_item.typed_bonuses),
                    "orthogonal_action_slots": action_slots_orthogonal(cf.action_slot, best_item.action_slot),
                },
                "score": round(25.0 + len(comb_dna) * 5.0 + len(items) * 0.5, 2),
                "components": [
                    {
                        "id": cf.id,
                        "name": cf.name,
                        "kind": cf.kind,
                        "subsystem": cf.subsystem,
                        "action_slot": cf.action_slot,
                        "bonus_types": cf.bonus_types,
                        "dna_tags": cf.dna_tags,
                    },
                    {
                        "id": best_item.id,
                        "name": best_item.name,
                        "kind": best_item.kind,
                        "subsystem": best_item.subsystem,
                        "action_slot": best_item.action_slot,
                        "bonus_types": best_item.bonus_types,
                        "dna_tags": best_item.dna_tags,
                    },
                ],
                "evolution_tags": sorted(set(comb_dna) | {dom, "class_feature_dependent"}),
            }
        )

    # Fill any remaining slots with top multi-DNA hubs
    for hub in hubs:
        if len(genes) >= limit:
            break
        sig = (hub["id"],)
        if sig in seen_signatures:
            continue
        seen_signatures.add(sig)
        dom = (hub["target_domains"] or ["action_economy"])[0]
        genes.append(
            {
                "gene_id": f"gene_{len(genes) + 1:02d}_hub",
                "origin": "brokenness_hub",
                "motif_name": f"[{dom}] {hub['name']}",
                "target_domain": dom,
                "dna_primitives": hub["dna_tags"],
                "subsystems": [SUBSYSTEM_GROUP.get(hub["kind"], hub["kind"])],
                "stacking_signature": {
                    "bonus_types": hub["bonus_types"],
                    "action_slots": [hub["action_slot"]],
                    "disjoint_bonus_stack": True,
                    "orthogonal_action_slots": True,
                },
                "score": round(hub["dna_count"] * 8.0 + hub["degree"] * 0.1, 2),
                "components": [
                    {
                        "id": hub["id"],
                        "name": hub["name"],
                        "kind": hub["kind"],
                        "subsystem": SUBSYSTEM_GROUP.get(hub["kind"], hub["kind"]),
                        "action_slot": hub["action_slot"],
                        "bonus_types": hub["bonus_types"],
                        "dna_tags": hub["dna_tags"],
                    }
                ],
                "evolution_tags": sorted(set(hub["dna_tags"]) | set(hub["target_domains"])),
            }
        )

    return genes[:limit]


# ---------------------------------------------------------------------------
# Query Modes (--search & --dna) and Terminal Summaries
# ---------------------------------------------------------------------------

def run_search_query(nodes: dict[str, EntityNode], adj: dict[str, set[str]], keyword: str) -> None:
    kw = keyword.strip().lower()
    matches: list[tuple[tuple[int, int, int, int], EntityNode]] = []
    for node in nodes.values():
        name_lc = node.name.lower()
        id_lc = node.id.lower()
        prose_lc = node.prose.lower()
        meta_lc = str(node.metadata.get("base_class") or node.metadata.get("class_name") or "").lower()

        if kw == name_lc:
            tier = 4
        elif kw in name_lc or kw in id_lc:
            tier = 3
        elif kw in prose_lc or kw in meta_lc:
            tier = 2
        elif any(kw in t for t in node.dna_tags) or any(kw in d for d in node.target_domains):
            tier = 1
        else:
            continue

        score = (tier, len(node.dna_tags), len(node.structured_hooks), node.degree)
        matches.append((score, node))

    matches.sort(key=lambda x: x[0], reverse=True)
    print(f"\n=== Keyword Search: '{keyword}' ({len(matches)} matches) ===")
    for idx, (_, node) in enumerate(matches[:20], start=1):
        nbr_names = [nodes[nid].name for nid in sorted(adj.get(node.id, set()))[:4] if nid in nodes]
        snippet = (node.prose[:130] + "...") if len(node.prose) > 130 else node.prose
        print(
            f"{idx:2d}. [{node.kind}] {node.name} ({node.id})\n"
            f"    DNA={node.dna_tags or ['none']} | Slot={node.action_slot} | "
            f"Bonuses={node.bonus_types or ['none']} | Domains={node.target_domains or ['none']} | Deg={node.degree}"
        )
        if snippet:
            print(f"    Prose: {snippet}")
        if nbr_names:
            print(f"    Neighbors: {', '.join(nbr_names)}")


def run_dna_filter(
    nodes: dict[str, EntityNode],
    edges: list[dict[str, Any]],
    dna_arg: str,
) -> None:
    requested = [t.strip() for t in dna_arg.split(",") if t.strip()]
    invalid = [t for t in requested if t not in DNA_PRIMITIVES]
    if invalid:
        raise SystemExit(f"Unknown DNA primitive(s): {invalid}. Valid: {list(DNA_PRIMITIVES)}")

    req_set = set(requested)
    exact_nodes = [n for n in nodes.values() if req_set.issubset(set(n.dna_tags))]
    exact_nodes.sort(key=lambda n: (len(n.dna_tags), len(n.structured_hooks), n.degree), reverse=True)

    print(f"\n=== DNA Filter: {requested} ===")
    print(f"Entities carrying ALL requested DNA tags: {len(exact_nodes)}")
    for idx, n in enumerate(exact_nodes[:15], start=1):
        print(
            f"{idx:2d}. [{n.kind}] {n.name} ({n.id}) | DNA={n.dna_tags} | "
            f"Slot={n.action_slot} | Bonuses={n.bonus_types or ['none']} | Deg={n.degree}"
        )

    cliques = mine_cross_subsystem_cliques(nodes, edges, limit=15, required_dna=req_set)
    print(f"\nCross-Subsystem 3-Hop Cliques spanning {requested}: {len(cliques)}")
    for c in cliques[:10]:
        parts = [f"{x['name']} [{x['kind']}:{'/'.join(x['bonus_types'])}:{x['action_slot']}]" for x in c["nodes"]]
        print(f"{c['rank']:2d}. ({c['target_domain']}, score={c['score']}) {' + '.join(parts)}")
        print(f"    DNA={c['dna_primitives']}")


def print_summary_report(
    payload: dict[str, Any],
) -> None:
    meta = payload["metadata"]
    census = payload["dna_census"]
    print("=== PF1e Rules-IR Exploit-DNA Hypergraph Miner ===")
    print(
        f"Entities scanned: {meta['total_entities']:,} "
        f"(classes={meta['classes_count']}, class_features={meta['entity_counts']['class_feature']}, "
        f"archetypes={meta['entity_counts']['archetype']}, feats={meta['entity_counts']['feat']}, "
        f"spells={meta['entity_counts']['spell']}, traits={meta['entity_counts']['trait']}, "
        f"alt_racial={meta['entity_counts']['alternate_racial_trait']}, items={meta['entity_counts']['item']})"
    )
    print(
        f"PSRD prose matched: {meta['psrd_prose_matches']['total']:,} "
        f"(feats={meta['psrd_prose_matches']['by_kind'].get('feat', 0)}, "
        f"spells={meta['psrd_prose_matches']['by_kind'].get('spell', 0)}, "
        f"items={meta['psrd_prose_matches']['by_kind'].get('item', 0)}) | "
        f"Runtime: {meta['runtime_seconds']:.3f}s"
    )
    print(
        f"Hypergraph edges: {meta['total_edges']:,} "
        f"(prereq={meta['edge_counts']['prereq']}, "
        f"depends_on_feature={meta['edge_counts']['depends_on_feature']}, "
        f"domain_synergy={meta['edge_counts']['domain_synergy']})"
    )

    print("\n--- Exploit-DNA Census ---")
    for prim, count in census["primitive_totals"].items():
        top3 = ", ".join(ex["name"] for ex in census["exemplars_per_primitive"][prim][:3])
        print(f"  {prim:28s}: {count:4d}  (e.g. {top3})")

    print("\n--- Top 10 Brokenness Hubs (>= 2 DNA primitives) ---")
    for hub in payload["brokenness_hubs"][:10]:
        print(
            f"  {hub['rank']:2d}. {hub['name']} [{hub['kind']}] "
            f"dna={hub['dna_count']} ({', '.join(hub['dna_tags'])}) | deg={hub['degree']}"
        )

    print("\n--- Top 10 Cross-Subsystem 3-Hop Synergy Cliques ---")
    for c in payload["cross_subsystem_cliques"][:10]:
        parts = [f"{n['name']} ({n['kind']}, {'/'.join(n['bonus_types'])}, {n['action_slot']})" for n in c["nodes"]]
        print(f"  {c['rank']:2d}. [{c['target_domain']}] score={c['score']} | {' + '.join(parts)}")
        print(f"      DNA={', '.join(c['dna_primitives'])}")

    print(
        f"\nWatchlist conflicts: {len(payload['rule_conflict_watchlist'])} | "
        f"Macro-genes exported: {len(payload['macro_genes'])}"
    )


# ---------------------------------------------------------------------------
# Serialization & Main Entrypoint
# ---------------------------------------------------------------------------

def build_payload(
    ir_root: str = "dataset/pf1_ir_v1",
    psrd_root: str = "data/pf1_repos/psrd-data",
) -> tuple[dict[str, Any], dict[str, EntityNode], list[dict[str, Any]], dict[str, set[str]]]:
    t0 = time.perf_counter()

    psrd_index, scanned_psrd_files = load_psrd_prose(psrd_root)
    nodes, ingest_stats = ingest_ir_entities(ir_root, psrd_index)

    for node in nodes.values():
        classify_entity(node)

    edges, adj, edge_counts = build_hypergraph(nodes)
    dna_census = compute_dna_census(nodes)
    brokenness_hubs = compute_brokenness_hubs(nodes, limit=40)
    cliques = mine_cross_subsystem_cliques(nodes, edges, limit=30, max_node_appearances=2)
    watchlist = mine_rule_conflict_watchlist(nodes, limit=15, max_node_appearances=2)
    macro_genes = export_macro_genes(cliques, brokenness_hubs, nodes, edges, limit=20)

    runtime_seconds = round(time.perf_counter() - t0, 3)

    compact_nodes = {
        nid: {
            "id": n.id,
            "name": n.name,
            "kind": n.kind,
            "subsystem": n.subsystem,
            "dna_tags": n.dna_tags,
            "bonus_types": n.bonus_types,
            "action_slot": n.action_slot,
            "target_domains": n.target_domains,
            "structured_hooks": n.structured_hooks,
            "psrd_matched": n.psrd_matched,
            "degree": n.degree,
        }
        for nid, n in nodes.items()
        if n.dna_tags or n.degree > 0
    }

    payload: dict[str, Any] = {
        "schema_version": "pf1_exploit_dna_hypergraph_v1",
        "original_book_verified": False,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "metadata": {
            "total_entities": len(nodes),
            "indexed_active_nodes": len(compact_nodes),
            "classes_count": ingest_stats["classes_count"],
            "entity_counts": dict(sorted(ingest_stats["by_kind"].items())),
            "psrd_files_scanned": scanned_psrd_files,
            "psrd_prose_matches": {
                "total": sum(ingest_stats["psrd_matched_by_kind"].values()),
                "by_kind": dict(sorted(ingest_stats["psrd_matched_by_kind"].items())),
                "match_modes": dict(sorted(ingest_stats["psrd_match_modes"].items())),
            },
            "total_edges": len(edges),
            "edge_counts": edge_counts,
            "runtime_seconds": runtime_seconds,
        },
        "dna_census": dna_census,
        "brokenness_hubs": brokenness_hubs,
        "cross_subsystem_cliques": cliques,
        "rule_conflict_watchlist": watchlist,
        "macro_genes": macro_genes,
        "nodes": compact_nodes,
        "edges": edges,
    }
    return payload, nodes, edges, adj


def main() -> None:
    parser = argparse.ArgumentParser(description="PF1e Rules-IR Exploit-DNA Hypergraph Miner")
    parser.add_argument(
        "--out",
        default="out/pf1_exploit_dna_hypergraph.json",
        help="Output JSON path (default: out/pf1_exploit_dna_hypergraph.json)",
    )
    parser.add_argument(
        "--dna",
        default="",
        help="Comma-separated Exploit-DNA primitives to filter entities and cliques",
    )
    parser.add_argument(
        "--search",
        default="",
        help="Keyword lookup across indexed entities and prose",
    )
    args = parser.parse_args()

    payload, nodes, edges, adj = build_payload()

    if args.search:
        run_search_query(nodes, adj, args.search)
        return

    if args.dna:
        run_dna_filter(nodes, edges, args.dna)
        return

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    print_summary_report(payload)
    print(f"Wrote: {args.out}")


if __name__ == "__main__":
    main()
