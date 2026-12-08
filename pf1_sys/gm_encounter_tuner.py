#!/usr/bin/env python3
"""Party-Aware GM Encounter & Campaign Balance Engine (`pf1_sys/gm_encounter_tuner.py`).

Connects:
  - All 23 Adventure Path / campaign corpora (`out/pf1_all23_ap_campaign_priors_report.json`)
  - 3,658 Bestiary priors (`out/pf1_artemis_3658_bestiary_priors.json`)
  - Verified character sheets (`builds/standard_30/`, `builds/entries/`, `builds/custom/`)
    plus `pf1_sys/roguelike/party_factory.py` presets & custom specs
  - Live multi-encounter `CombatSimV2` (`engine/sim.py`) stress testing

Diagnoses cakewalks, TPK risk, save/AC/SR weak-link PCs, and spotlight-hogging carries,
then automatically searches minimal GM encounter tweaks and re-simulates to validate
balance against a crisp "Tense & Fair" GM target zone.

All reports preserve `"original_book_verified": false`.
"""
from __future__ import annotations

import glob
import html
import json
import math
import os
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union

import numpy as np

from engine.pf1_ingest import avg_dice, load_bestiary_v2
from engine.sim import effective_aoos_per_round, run_battle_v2
from engine.tactical_ai import V2TacticalController
from engine.types import (
    SIZE_FOOTPRINT,
    ActiveBuff,
    AoESpec,
    AttackSpec,
    BuffSpec,
    ControlSpec,
    CreatureV2,
    HealSpec,
    TerrainSpec,
    UnitV2,
    VisibleAppearance,
    infer_buff_duration_minutes,
)
from pf1_sys.adventuring_day import ResourceAwareController
from pf1_sys.roguelike.encounter_director import EncounterDirector, build_tactical_arena
from pf1_sys.roguelike.models import PartyMemberConfig
from pf1_sys.roguelike.party_factory import (
    PARTY_PRESETS,
    build_party_for_level,
    compute_effective_apl,
    compute_role_coverage,
    infer_member_role,
    parse_custom_party_spec,
)
from pf1_sys.roguelike.runner import compute_gini
from pf1_sys.rules_compiler import PF1SystemIndex, apply_template

ORIGINAL_BOOK_VERIFIED: bool = False

REPO_ROOT = Path(__file__).resolve().parent.parent
AP_PRIORS_PATH = REPO_ROOT / "out" / "pf1_all23_ap_campaign_priors_report.json"
BESTIARY_PRIORS_PATH = REPO_ROOT / "out" / "pf1_artemis_3658_bestiary_priors.json"
STATBLOCK_LIB_SRC = REPO_ROOT / "data" / "pf1_repos" / "pf1-statblock-library" / "src"

BUILD_DIRECTORIES: Tuple[Path, ...] = (
    REPO_ROOT / "builds" / "standard_30" / "entries",
    REPO_ROOT / "builds" / "entries",
    REPO_ROOT / "builds" / "custom",
)


# ============================================================================
# 1. Data Contracts
# ============================================================================


@dataclass(frozen=True)
class GMTargetZone:
    """Target 'Tense & Fair' GM encounter balance envelope."""

    win_rate_min: float = 0.70
    win_rate_max: float = 0.95
    cakewalk_rate_max: float = 0.35
    tpk_rate_max: float = 0.25
    mean_hp_attrition_min: float = 0.20
    mean_hp_attrition_max: float = 0.70
    spotlight_gini_max: float = 0.35

    def to_dict(self) -> Dict[str, float]:
        return asdict(self)


@dataclass(frozen=True)
class EncounterTweak:
    """A concrete, minimal GM encounter adjustment tested in live re-simulation."""

    tweak_id: str
    label: str
    direction: str  # "none" | "escalate" | "dial_back"
    complexity_cost: float
    cr_delta: float = 0.0
    boss_cr_delta: float = 0.0
    early_minion_delta: int = 0
    minion_delta: int = 0
    apply_template_name: str = ""
    strip_elite_templates: bool = False
    add_dispel_support_caster: bool = False
    midday_rest_and_scroll_cache: bool = False
    gm_instructions: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TableMemberInfo:
    """Metadata describing one PC slot in a loaded table party."""

    slot_idx: int
    label: str
    source_kind: str  # "verified_build" | "preset" | "custom_spec"
    source_id: str
    class_summary: str
    role: str
    tier: str
    level: int
    has_companion: bool = False
    bypasses_sr: bool = False
    has_dispel: bool = False
    is_caster: bool = False
    caster_level: int = 0
    original_book_verified: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class LoadedParty:
    """A ready-to-audit and ready-to-simulate 3-8 PC table."""

    party_name: str
    party_level: int
    effective_apl: float
    ruleset: str
    core_specs: List[CreatureV2]
    companion_specs: List[CreatureV2]
    members: List[TableMemberInfo]
    role_pillars_covered: List[str]
    role_balance_score: float
    original_book_verified: bool = False

    @property
    def party_size(self) -> int:
        return len(self.core_specs)

    @property
    def all_specs(self) -> List[CreatureV2]:
        return list(self.core_specs) + list(self.companion_specs)

    def summary_dict(self) -> Dict[str, Any]:
        return {
            "party_name": self.party_name,
            "party_size": self.party_size,
            "party_level": self.party_level,
            "effective_apl": self.effective_apl,
            "ruleset": self.ruleset,
            "role_pillars_covered": list(self.role_pillars_covered),
            "role_balance_score": self.role_balance_score,
            "companion_count": len(self.companion_specs),
            "original_book_verified": ORIGINAL_BOOK_VERIFIED,
            "members": [
                {
                    **m.to_dict(),
                    "hp": self.core_specs[m.slot_idx].hp,
                    "ac": self.core_specs[m.slot_idx].ac,
                    "touch_ac": self.core_specs[m.slot_idx].touch_ac,
                    "fort": self.core_specs[m.slot_idx].fort,
                    "ref": self.core_specs[m.slot_idx].ref,
                    "will": self.core_specs[m.slot_idx].will,
                    "init_mod": self.core_specs[m.slot_idx].init_mod,
                    "sr_pen": self.core_specs[m.slot_idx].sr_pen,
                }
                for m in self.members
            ],
        }


# ============================================================================
# 2. All-23 AP Priors & 3,658 Bestiary Priors Catalog
# ============================================================================

_AP_ALIASES: Dict[str, str] = {
    "rise_of_the_runelords": "rise_of_runelords",
    "rotrl": "rise_of_runelords",
    "curse_of_the_crimson_throne": "curse_crimson_throne",
    "cotct": "curse_crimson_throne",
    "council_of_thieves": "council_of_thieves",
    "kingmaker": "kingmaker",
    "serpents_skull": "serpents_skull",
    "serpent_s_skull": "serpents_skull",
    "carrion_crown": "carrion_crown",
    "jade_regent": "jade_regent",
    "skull_and_shackles": "skull_shackles",
    "skull_&_shackles": "skull_shackles",
    "shattered_star": "shattered_star",
    "reign_of_winter": "reign_of_winter",
    "wrath_of_the_righteous": "wrath_righteous",
    "wotr": "wrath_righteous",
    "mummys_mask": "mummys_mask",
    "mummy_s_mask": "mummys_mask",
    "iron_gods": "iron_gods",
    "giantslayer": "giantslayer",
    "hells_rebels": "hells_rebels",
    "hell_s_rebels": "hells_rebels",
    "hells_vengeance": "hells_vengeance",
    "hell_s_vengeance": "hells_vengeance",
    "strange_aeons": "strange_aeons",
    "ironfang_invasion": "ironfang_invasion",
    "ruins_of_azlant": "ruins_of_azlant",
    "war_for_the_crown": "war_for_the_crown",
    "return_of_the_runelords": "return_of_runelords",
    "tyrants_grasp": "tyrants_grasp",
    "tyrant_s_grasp": "tyrants_grasp",
    "emerald_spire": "emerald_spire",
    "emerald_spire_megadungeon": "emerald_spire",
    "the_emerald_spire": "emerald_spire",
}

_DEFAULT_AP_BIOMES: Dict[str, Tuple[str, ...]] = {
    "rise_of_runelords": ("humanoid", "undead", "outsider", "monstrous humanoid"),
    "curse_crimson_throne": ("humanoid", "undead", "outsider", "aberration"),
    "council_of_thieves": ("outsider", "humanoid", "undead", "construct"),
    "kingmaker": ("fey", "magical beast", "humanoid", "monstrous humanoid"),
    "serpents_skull": ("monstrous humanoid", "humanoid", "magical beast", "aberration"),
    "carrion_crown": ("undead", "aberration", "humanoid", "outsider"),
    "jade_regent": ("humanoid", "outsider", "undead", "monstrous humanoid"),
    "skull_shackles": ("humanoid", "magical beast", "undead", "outsider"),
    "shattered_star": ("construct", "aberration", "outsider", "humanoid"),
    "reign_of_winter": ("fey", "humanoid", "outsider", "magical beast"),
    "wrath_righteous": ("outsider", "undead", "humanoid", "magical beast"),
    "mummys_mask": ("undead", "construct", "humanoid", "outsider"),
    "iron_gods": ("construct", "humanoid", "aberration", "outsider"),
    "giantslayer": ("humanoid", "monstrous humanoid", "magical beast", "dragon"),
    "hells_rebels": ("humanoid", "outsider", "undead", "construct"),
    "hells_vengeance": ("humanoid", "outsider", "magical beast", "construct"),
    "strange_aeons": ("undead", "aberration", "outsider", "humanoid"),
    "ironfang_invasion": ("humanoid", "monstrous humanoid", "magical beast", "plant"),
    "ruins_of_azlant": ("aberration", "monstrous humanoid", "magical beast", "construct"),
    "war_for_the_crown": ("humanoid", "outsider", "undead", "fey"),
    "return_of_runelords": ("humanoid", "outsider", "undead", "aberration"),
    "tyrants_grasp": ("undead", "humanoid", "construct", "outsider"),
    "emerald_spire": ("construct", "undead", "humanoid", "aberration"),
}


def _slugify(text: str) -> str:
    s = text.strip().lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"[^a-z0-9]+", "_", s)
    return s.strip("_")


def bestiary_cr_band_for_level(level: float) -> str:
    """Map an APL or CR to its `out/pf1_artemis_3658_bestiary_priors.json` CR band."""
    if level < 1.0:
        return "CR <1"
    if level <= 4.5:
        return "CR 1-4"
    if level <= 8.5:
        return "CR 5-8"
    if level <= 12.5:
        return "CR 9-12"
    if level <= 16.5:
        return "CR 13-16"
    if level <= 20.5:
        return "CR 17-20"
    return "CR 21+"


class CampaignPriorsCatalog:
    """Read-only loader for all 23 AP corpora + 3,658 Bestiary priors + cached AP offense stats."""

    def __init__(
        self,
        ap_priors_path: Path = AP_PRIORS_PATH,
        bestiary_priors_path: Path = BESTIARY_PRIORS_PATH,
        statblock_lib_src: Path = STATBLOCK_LIB_SRC,
    ) -> None:
        self.ap_priors_path = Path(ap_priors_path)
        self.bestiary_priors_path = Path(bestiary_priors_path)
        self.statblock_lib_src = Path(statblock_lib_src)

        with open(self.ap_priors_path, "r", encoding="utf-8") as f:
            raw_ap = json.load(f)
        self.ap_report_meta: Dict[str, Any] = {
            "schema_version": raw_ap.get("schema_version"),
            "statblock_unit": raw_ap.get("statblock_unit"),
            "original_book_verified": ORIGINAL_BOOK_VERIFIED,
            "summary_totals": raw_ap.get("summary_totals", {}),
        }
        self.baseline_bestiaries_1_6: Dict[str, Any] = raw_ap.get("baseline_bestiaries_1_6", {})

        self.aps: Dict[str, Dict[str, Any]] = {}
        for k, v in raw_ap.get("adventure_paths", {}).items():
            self.aps[k] = v
        em = raw_ap.get("readme_listed_megadungeon_emerald_spire")
        if isinstance(em, dict):
            em_key = str(em.get("corpus_key", "emerald_spire"))
            self.aps[em_key] = em

        # Build reverse alias lookup
        self._alias_map: Dict[str, str] = {}
        for key, ap in self.aps.items():
            self._alias_map[_slugify(key)] = key
            if ap.get("name"):
                self._alias_map[_slugify(str(ap["name"]))] = key
            for dn in ap.get("directories", ()):
                self._alias_map[_slugify(str(dn).replace("sb-", ""))] = key
        for alias, canon in _AP_ALIASES.items():
            if canon in self.aps:
                self._alias_map[_slugify(alias)] = canon

        with open(self.bestiary_priors_path, "r", encoding="utf-8") as f:
            self.bestiary_priors: Dict[str, Any] = json.load(f)

        self._offense_cache: Dict[Tuple[str, float, float], Dict[str, Any]] = {}

    def list_ap_keys(self) -> List[str]:
        return list(self.aps.keys())

    def resolve_ap_key(self, ap_name_or_key: str) -> str:
        slug = _slugify(ap_name_or_key)
        if slug in self._alias_map:
            return self._alias_map[slug]
        # Partial match fallback
        for alias, canon in self._alias_map.items():
            if slug and (slug in alias or alias in slug):
                return canon
        raise KeyError(
            f"Unknown Adventure Path {ap_name_or_key!r}. Available ({len(self.aps)}): {', '.join(self.list_ap_keys())}"
        )

    def get_ap(self, ap_name_or_key: str) -> Dict[str, Any]:
        return self.aps[self.resolve_ap_key(ap_name_or_key)]

    def get_bestiary_band(self, level: float) -> Dict[str, Any]:
        band = bestiary_cr_band_for_level(level)
        return self.bestiary_priors.get("cr_bands", {}).get(band, self.bestiary_priors.get("overall", {}))

    def get_ap_offense_profile(self, ap_name_or_key: str, target_apl: float) -> Dict[str, Any]:
        """Extract CR-banded empirical attack bonuses, save DCs, and creature types for an AP.

        Reads the AP's statblock folder under `data/pf1_repos/pf1-statblock-library/src/` when
        present (~25ms per AP), and blends sparse save-type buckets with PF1e Bestiary CR-band
        benchmarks so every save axis (Fort/Ref/Will) and attack axis (Full/Touch) is well-calibrated.
        """
        ap_key = self.resolve_ap_key(ap_name_or_key)
        cr_min = max(0.5, round(target_apl - 3.0, 1))
        cr_max = min(25.0, round(target_apl + 3.0, 1))
        cache_key = (ap_key, cr_min, cr_max)
        if cache_key in self._offense_cache:
            return self._offense_cache[cache_key]

        ap = self.aps[ap_key]
        triggers = ap.get("trigger_prevalences", {})
        best_band = self.get_bestiary_band(target_apl)

        # PF1e Bestiary Monster Creation Table baselines at target_apl (high/primary values for APL..APL+2 threats)
        eff_cr = max(1.0, float(target_apl) + 0.5)
        bench_atk = round(1.45 * eff_cr + 2.2, 1)
        bench_touch_atk = round(1.10 * eff_cr + 1.2, 1)
        # Primary ability DC ~ 10 + 0.5*CR + ability_mod (~3..6), modulated by AP threat profile
        base_dc = 10.0 + 0.52 * eff_cr + min(6.5, 2.0 + 0.30 * eff_cr)

        raw_atks: List[int] = []
        raw_touch_atks: List[int] = []
        raw_dcs: Dict[str, List[int]] = {"fort": [], "ref": [], "will": [], "any": []}
        raw_band_acs: List[int] = []
        raw_band_touch_acs: List[int] = []
        raw_band_srs: List[int] = []
        ctype_counts: Dict[str, int] = {}
        scanned_files = 0
        matched_band_files = 0

        for dn in ap.get("directories", ()):
            ap_dir = self.statblock_lib_src / dn
            if not ap_dir.is_dir():
                continue
            for fn in sorted(os.listdir(ap_dir)):
                if not fn.endswith(".yml"):
                    continue
                scanned_files += 1
                try:
                    raw = (ap_dir / fn).read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(raw)))
                m_cr = re.search(r"\bCR\s+(\d+(?:/\d+)?)", txt)
                if not m_cr:
                    continue
                cr_s = m_cr.group(1)
                try:
                    cr_val = float(cr_s.split("/")[0]) / float(cr_s.split("/")[1]) if "/" in cr_s else float(cr_s)
                except (ValueError, ZeroDivisionError):
                    continue
                if not (cr_min <= cr_val <= cr_max):
                    continue
                matched_band_files += 1

                # Creature type
                m_ct = re.search(
                    r"\b(?:LG|NG|CG|LN|N|CN|LE|NE|CE)\s+"
                    r"(?:Fine|Diminutive|Tiny|Small|Medium|Large|Huge|Gargantuan|Colossal)\s+"
                    r"(aberration|animal|construct|dragon|fey|humanoid|magical beast|"
                    r"monstrous humanoid|ooze|outsider|plant|undead|vermin)\b",
                    txt,
                    re.I,
                )
                if m_ct:
                    ct = m_ct.group(1).lower()
                    ctype_counts[ct] = ctype_counts.get(ct, 0) + 1

                # AC / Touch AC / SR in CR band
                m_ac = re.search(r"\bAC\s+(\d+),\s*touch\s+(\d+)", txt, re.I)
                if m_ac:
                    raw_band_acs.append(int(m_ac.group(1)))
                    raw_band_touch_acs.append(int(m_ac.group(2)))
                m_sr = re.search(r"\bSR\s+(\d+)\b", txt)
                if m_sr:
                    sr_v = int(m_sr.group(1))
                    if 5 <= sr_v <= 45:
                        raw_band_srs.append(sr_v)

                # Primary melee/ranged attack bonuses (parenthetical damage stripped first!)
                for sec in re.findall(
                    r"(?:Melee|Ranged)\s+(.+?)(?=\b(?:Ranged|Space|Special Attacks|Spell-Like|Spells|TACTICS|STATISTICS)\b|$)",
                    txt,
                ):
                    no_paren = re.sub(r"\([^)]*\)", " ", sec)
                    for chunk in re.split(r"\bor\b|,|;", no_paren):
                        ms = [int(x) for x in re.findall(r"(?<![d\d])\+([1-9]\d?)\b", chunk)]
                        if not ms:
                            continue
                        top = max(ms)
                        if top > 45:
                            continue
                        if "touch" in chunk.lower():
                            raw_touch_atks.append(top)
                        else:
                            raw_atks.append(top)

                # Save DCs (explicit Fort/Ref/Will + parenthetical spell/ability DCs)
                for m in re.finditer(r"DC\s+(\d{1,2})\s+(Fort(?:itude)?|Ref(?:lex)?|Will)", txt, re.I):
                    val = int(m.group(1))
                    if 10 <= val <= 40:
                        k = "fort" if m.group(2).lower().startswith("fort") else (
                            "ref" if m.group(2).lower().startswith("ref") else "will"
                        )
                        raw_dcs[k].append(val)
                        raw_dcs["any"].append(val)
                for m in re.finditer(r"(Fort(?:itude)?|Ref(?:lex)?|Will)\s+DC\s+(\d{1,2})", txt, re.I):
                    val = int(m.group(2))
                    if 10 <= val <= 40:
                        k = "fort" if m.group(1).lower().startswith("fort") else (
                            "ref" if m.group(1).lower().startswith("ref") else "will"
                        )
                        raw_dcs[k].append(val)
                        raw_dcs["any"].append(val)
                for m in re.finditer(r"\(DC\s+(\d{1,2})\)", txt, re.I):
                    val = int(m.group(1))
                    if 10 <= val <= 40:
                        raw_dcs["any"].append(val)

        # Blend empirical AP samples with APL-calibrated prior (empirical weight rises smoothly with sample count)
        def _blend_dist(samples: List[int], prior_mean: float, spread: float = 2.5) -> Tuple[List[float], float, bool]:
            n = len(samples)
            if n >= 8:
                return [float(x) for x in samples], round(float(np.mean(samples)), 2), False
            if n > 0:
                emp_m = float(np.mean(samples))
                w = n / 8.0
                blended_m = w * emp_m + (1.0 - w) * prior_mean
                # Keep real samples plus prior-anchored synthetic quantiles
                dist = [float(x) for x in samples] + [
                    round(blended_m - spread, 1),
                    round(blended_m, 1),
                    round(blended_m + spread, 1),
                ]
                return dist, round(blended_m, 2), True
            dist = [
                round(prior_mean - spread, 1),
                round(prior_mean - 0.5 * spread, 1),
                round(prior_mean, 1),
                round(prior_mean + 0.5 * spread, 1),
                round(prior_mean + spread, 1),
            ]
            return dist, round(prior_mean, 2), True

        # AP-specific DC shift from empirical trigger profile (compulsion/fear -> Will; energy_drain/grab -> Fort; fire -> Ref)
        will_pressure = float(triggers.get("compulsion_or_summon", 0.20)) + float(triggers.get("fear", 0.10))
        fort_pressure = float(triggers.get("energy_drain_death", 0.12)) + 0.5 * float(triggers.get("grab_paralyze", 0.25))
        ref_pressure = float(triggers.get("fire", 0.10)) + 0.25 * float(triggers.get("swarm", 0.02))

        any_dc_anchor = float(np.mean(raw_dcs["any"])) if len(raw_dcs["any"]) >= 12 else base_dc
        will_prior = round(0.55 * base_dc + 0.45 * any_dc_anchor + (1.2 if will_pressure >= 0.35 else (0.5 if will_pressure >= 0.25 else -0.5)), 1)
        fort_prior = round(0.55 * base_dc + 0.45 * any_dc_anchor + (1.0 if fort_pressure >= 0.35 else 0.0), 1)
        ref_prior = round(0.55 * base_dc + 0.45 * any_dc_anchor + (0.6 if ref_pressure >= 0.15 else -0.4), 1)

        atk_dist, atk_mean, atk_blended = _blend_dist(raw_atks, bench_atk, spread=3.0)
        touch_dist, touch_mean, touch_blended = _blend_dist(raw_touch_atks, bench_touch_atk, spread=2.5)
        fort_dc_dist, fort_dc_mean, fort_blended = _blend_dist(raw_dcs["fort"], fort_prior, spread=2.5)
        ref_dc_dist, ref_dc_mean, ref_blended = _blend_dist(raw_dcs["ref"], ref_prior, spread=2.5)
        will_dc_dist, will_dc_mean, will_blended = _blend_dist(raw_dcs["will"], will_prior, spread=2.5)

        band_ac_mean = (
            round(float(np.mean(raw_band_acs)), 2)
            if len(raw_band_acs) >= 5
            else float(best_band.get("ac", {}).get("mean", ap.get("combat_defense_summary", {}).get("full_ac_mean", 23.0)))
        )
        band_touch_ac_mean = (
            round(float(np.mean(raw_band_touch_acs)), 2)
            if len(raw_band_touch_acs) >= 5
            else float(best_band.get("ac_touch", {}).get("mean", ap.get("combat_defense_summary", {}).get("touch_ac_mean", 13.5)))
        )
        if len(raw_band_srs) >= 4:
            sr_dist = [float(x) for x in raw_band_srs]
            sr_mean = round(float(np.mean(raw_band_srs)), 2)
        else:
            sr_bench = float(best_band.get("sr_mean_when_present", round(11.0 + eff_cr, 1)))
            ap_sr_m = float(ap.get("sr_value_stats", {}).get("mean", sr_bench))
            # Scale AP mean SR toward current APL band
            sr_mean = round(0.65 * sr_bench + 0.35 * ap_sr_m, 2)
            sr_dist = [round(sr_mean - 3.0, 1), round(sr_mean, 1), round(sr_mean + 3.0, 1)]

        # Biome tags for AP-themed encounter selection
        if ctype_counts:
            top_biomes = tuple(k for k, _ in sorted(ctype_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4])
        else:
            top_biomes = _DEFAULT_AP_BIOMES.get(ap_key, ("humanoid", "undead", "outsider", "magical beast"))

        profile = {
            "ap_key": ap_key,
            "ap_name": str(ap.get("name", ap_key)),
            "cr_window": [cr_min, cr_max],
            "bestiary_cr_band": bestiary_cr_band_for_level(target_apl),
            "empirical_statblocks_scanned": scanned_files,
            "empirical_band_statblocks": matched_band_files,
            "fallback_blended": bool(atk_blended or fort_blended or ref_blended or will_blended),
            "attack_bonus_dist": atk_dist,
            "attack_bonus_mean": atk_mean,
            "touch_attack_dist": touch_dist,
            "touch_attack_mean": touch_mean,
            "fort_dc_dist": fort_dc_dist,
            "fort_dc_mean": fort_dc_mean,
            "ref_dc_dist": ref_dc_dist,
            "ref_dc_mean": ref_dc_mean,
            "will_dc_dist": will_dc_dist,
            "will_dc_mean": will_dc_mean,
            "band_enemy_ac_mean": band_ac_mean,
            "band_enemy_touch_ac_mean": band_touch_ac_mean,
            "band_enemy_sr_dist": sr_dist,
            "band_enemy_sr_mean": sr_mean,
            "sr_prevalence": float(triggers.get("sr", ap.get("combat_defense_summary", {}).get("sr_prevalence", 0.25))),
            "trigger_prevalences": dict(triggers),
            "top_trigger_deltas_vs_baseline": list(ap.get("top_trigger_deltas_vs_baseline", []))[:6],
            "combat_defense_summary": dict(ap.get("combat_defense_summary", {})),
            "biome_tags": list(top_biomes),
            "creature_type_counts": dict(sorted(ctype_counts.items(), key=lambda kv: -kv[1])),
            "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        }
        self._offense_cache[cache_key] = profile
        return profile


# ============================================================================
# 3. Self-Contained Verified Build JSON -> CreatureV2 Converter & Party Loader
# ============================================================================

_BUILD_INDEX_CACHE: Optional[Dict[str, Path]] = None


def discover_verified_build_files() -> Dict[str, Path]:
    """Index all verified build JSON files in `builds/standard_30/`, `builds/entries/`, and `builds/custom/`."""
    global _BUILD_INDEX_CACHE
    if _BUILD_INDEX_CACHE is not None:
        return dict(_BUILD_INDEX_CACHE)
    mapping: Dict[str, Path] = {}
    for directory in BUILD_DIRECTORIES:
        if not directory.is_dir():
            continue
        for fp in sorted(directory.glob("*.json")):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                bid = str(data.get("build_id") or fp.stem)
            except (OSError, json.JSONDecodeError):
                bid = fp.stem
            mapping[bid] = fp
            mapping[fp.stem] = fp
    _BUILD_INDEX_CACHE = mapping
    return dict(mapping)


def _extract_first_int(text: str, default: int) -> int:
    m = re.search(r"([+-]?\d+)", str(text or ""))
    return int(m.group(1)) if m else default


def _compute_final_abilities(data: Dict[str, Any]) -> Dict[str, int]:
    base = data.get("base_abilities") or {}
    racial = data.get("racial_ability_bonuses") or {}
    gear = data.get("gear_ability_bonuses") or {}
    bumps = data.get("level_up_bumps") or {}

    out: Dict[str, int] = {}
    for stat in ("str", "dex", "con", "int", "wis", "cha"):
        val = int(base.get(stat, 10)) + int(racial.get(stat, 0)) + int(gear.get(stat, 0))
        out[stat] = val
    for _, stat_name in bumps.items():
        s = str(stat_name).strip().lower()
        if s in out:
            out[s] += 1
    return out


def _primary_class_name(class_levels: Dict[str, int]) -> str:
    if not class_levels:
        return "Fighter"
    best_k = max(class_levels.items(), key=lambda kv: int(kv[1]))[0]
    cleaned = str(best_k).replace("class:", "").replace("unchained_", "").strip()
    return cleaned.replace("_", " ").title()


def _infer_role_from_build(data: Dict[str, Any], primary_cls: str) -> str:
    role_raw = str(data.get("role", "")).lower()
    tags = {str(t).lower() for t in data.get("tags", ())}
    if "tank" in role_raw or "tank" in tags or "shield" in tags:
        return "tank"
    if any(k in role_raw for k in ("support", "healer", "buffer", "channel", "triage")) or primary_cls in ("Cleric", "Oracle", "Bard", "Shaman"):
        return "support"
    if any(k in role_raw for k in ("controller", "illusion", "hexer", "blaster", "caster", "wizard", "arcanist")) or primary_cls in ("Wizard", "Sorcerer", "Witch", "Arcanist"):
        return "controller"
    if any(k in role_raw for k in ("flank", "rogue", "scout", "sneak", "precision")) or primary_cls in ("Rogue", "Slayer"):
        return "flanker"
    if any(k in role_raw for k in ("ranged", "archer", "bow", "bomber", "kineticist")) or primary_cls in ("Ranger", "Alchemist", "Kineticist"):
        return "ranged"
    return "frontliner"


def _parse_attack_line_from_build(
    data: Dict[str, Any],
    abilities: Dict[str, int],
    bab: int,
    level: int,
    primary_cls: str,
) -> Tuple[Tuple[AttackSpec, ...], Optional[AttackSpec], Tuple[AttackSpec, ...], Optional[AttackSpec], int, int]:
    """Parse melee/ranged full-attack routines, reach, and sneak dice from a verified build JSON."""
    cs = data.get("combat_summary") or {}
    tags = {str(t).lower() for t in data.get("tags", ())}
    feats_lower = {str(f.get("feat", f) if isinstance(f, dict) else f).lower() for f in data.get("feats_by_level", ())}
    text_blob = " ".join(
        str(cs.get(k, ""))
        for k in ("attack_line", "attack_line_hasted_pa", "headline_metric", "dpr_vs_ac27", "ooze_forms")
    )
    attack_str = str(cs.get("attack_line") or cs.get("attack_line_hasted_pa") or "")

    str_m = (abilities["str"] - 10) // 2
    dex_m = (abilities["dex"] - 10) // 2
    is_ranged_main = (
        any(k in tags for k in ("archer", "longbow", "ranged", "bomber", "fast-bombs", "kineticist", "firearm", "gunslinger"))
        or any(k in attack_str.lower() for k in ("arrow", "longbow", "shortbow", "manyshot", "bomb", "blast", "musket", "pistol"))
    )
    is_caster_only = primary_cls in ("Wizard", "Sorcerer", "Witch", "Arcanist") and not attack_str

    reach_sq = 2 if (
        any(k in tags for k in ("reach", "polearm", "fauchard", "longspear", "glaive", "lance"))
        or any(k in attack_str.lower() for k in ("longspear", "fauchard", "glaive", "polearm", "reach"))
    ) else 1

    # Sneak attack dice
    sneak_dice = 0
    m_sa = re.search(r"(\d+)d6\s*(?:SA|Sneak|sneak)", text_blob)
    if m_sa:
        sneak_dice = int(m_sa.group(1))
    elif primary_cls == "Rogue" or "vivisectionist" in tags:
        sneak_dice = max(1, (level + 1) // 2)
    elif primary_cls == "Slayer":
        sneak_dice = max(1, level // 3)

    # Weapon crit & damage type
    dmg_type = "slashing"
    if any(k in (attack_str + " " + " ".join(tags)).lower() for k in ("longbow", "arrow", "spear", "rapier", "lance", "pierc")):
        dmg_type = "piercing"
    elif any(k in (attack_str + " " + " ".join(tags)).lower() for k in ("slam", "unarmed", "fist", "kick", "hammer", "earth", "bludgeon")):
        dmg_type = "bludgeoning"

    crit_mult = 3.0 if "x3" in attack_str.lower() else (2.0 if "x2" in attack_str.lower() else 2.0)
    crit_range = 15 if "15-20" in attack_str else (17 if "17-20" in attack_str else (18 if "18-20" in attack_str else (19 if "19-20" in attack_str else 20)))
    # Expected crit multiplier bump baked lightly via crit_mult when threat range is wide
    eff_crit_mult = round(crit_mult + (0.25 if crit_range <= 17 else 0.0), 2)

    materials = frozenset({"magic", "cold_iron", "silver"}) if cs.get("bypasses_dr") or level >= 10 else frozenset({"magic"})

    # Special verified build: Cave Ooze Shaper (7d8 slam -> 14d8 Vital Strike!)
    if "cave-druid" in tags or "carnivorous-crystal" in tags or data.get("build_id") == "druid12_cave_ooze_shaper":
        pa_pen = -(1 + bab // 4)
        pa_dmg = int(round(3 * (1 + bab // 4)))
        atk_val = bab + str_m + 2 + 2 + 1 + pa_pen  # Beast Shape +4 Str already ~+2, GMF +2, WF +1
        slam_dmg = round(31.5 + int((str_m + 2) * 1.5) + 2 + pa_dmg, 1)
        slam = AttackSpec(
            name="Carnivorous Crystal Slam (7d8)",
            atk=atk_val,
            dmg=slam_dmg,
            dmg_type="bludgeoning",
            materials=frozenset({"magic", "cold_iron", "silver"}),
            attack_kind="natural",
            is_primary=True,
            bonus_dice_dmg=3.5,
            str_mod=str_m + 2,
            crit_mult=2.0,
        )
        return (slam,), slam, (), None, 1, 0

    # Parse explicit iterative bonuses like "+26/+17/+12" (strip weapon enhancement prefixes like "+3 Longspear ...:")
    base_attack_clause = attack_str.split("|")[0]
    base_attack_clause = re.sub(r"\([^)]*hasted[^)]*\)", " ", base_attack_clause, flags=re.I)
    # If there is a header prefix before ":" (e.g. "+3 Longspear Power Attack: +14/+9..."), read after ":"
    search_clause = base_attack_clause.split(":", 1)[1] if ":" in base_attack_clause else base_attack_clause
    # Strip weapon enhancement prefixes like "+2 Keen Adamantine Falchion" or "GMF +3"
    cleaned_clause = re.sub(r"(?:GMF\s*)?\+[1-5]\s+(?=[A-Z])", " ", search_clause)
    iter_bonuses: List[int] = []
    # 1. Prefer explicit slash-separated iterative chain (+26/+17/+12)
    m_chain = re.search(r"(\+\d+(?:/\+\d+)+)", cleaned_clause)
    if m_chain:
        iter_bonuses = [int(x) for x in re.findall(r"\+(\d+)", m_chain.group(1))][:5]
    else:
        # 2. Check multi-natural-attack routine (e.g. "Bite +17 ..., 2 Claws +17 ...")
        nat_hits = re.findall(r"(?:(\d+)\s+)?(?:bite|claws?|slams?|gore|wings?|tail|tentacles?|hooves|talons?)\s*\+(\d+)", cleaned_clause, re.I)
        if nat_hits:
            for cnt_s, atk_s in nat_hits:
                cnt = min(4, int(cnt_s)) if cnt_s else 1
                iter_bonuses.extend([int(atk_s)] * cnt)
            iter_bonuses = iter_bonuses[:5]
        else:
            # 3. Single attack bonus (ignore small +1..+5 enhancement numbers if a higher bonus exists)
            singles = [int(x) for x in re.findall(r"(?<![d\d])\+([1-9]\d?)\b", re.sub(r"\([^)]*\)", " ", cleaned_clause))]
            if singles:
                iter_bonuses = [max(singles)]

    # Parse damage expression like "2d6+31" or "1d8+14" or "1d4+10"
    dmg_matches = re.findall(r"(\d+d\d+(?:\s*[+-]\s*\d+)?)", base_attack_clause)
    if not dmg_matches:
        dmg_matches = re.findall(r"(\d+d\d+(?:\s*[+-]\s*\d+)?)", attack_str)
    parsed_dmgs: List[float] = []
    for dm in dmg_matches:
        # Skip sneak attack dice like "6d6" if preceded/followed by sneak
        val = avg_dice(dm.replace(" ", ""))
        if val > 0:
            parsed_dmgs.append(val)

    # Also check explicit "(38.0 avg)" or "(35.5 avg)"
    m_avg = re.search(r"(\d+(?:\.\d+)?)\s*avg", base_attack_clause, re.I)
    main_dmg = float(m_avg.group(1)) if m_avg else (parsed_dmgs[0] if parsed_dmgs else 0.0)
    off_dmg = parsed_dmgs[1] if len(parsed_dmgs) >= 2 and abs(parsed_dmgs[1] - main_dmg) >= 2.0 else main_dmg

    # Fallback synthesis when attack_line is absent (e.g. Valet Alchemist / Bombers / Casters)
    if not iter_bonuses:
        if is_caster_only:
            staff = AttackSpec("Quarterstaff", atk=max(1, bab + str_m), dmg=max(2.0, 3.5 + str_m), dmg_type="bludgeoning")
            ray = AttackSpec("Arcane Ray", atk=max(2, bab + dex_m), dmg=round(max(4.5, level * 1.4), 1), dmg_type="acid", is_touch=True, is_spell=True)
            return (staff,), staff, (ray,), ray, 1, 0
        if "alchemist" in tags and "bomber" not in tags and "vivisectionist" in str(data.get("build_id", "")).lower() or "valet" in str(data.get("build_id", "")).lower():
            atk0 = bab + max(str_m, dex_m) + 3
            dmg0 = round(5.5 + max(str_m, dex_m) + 4.0, 1)
            bite = AttackSpec("Feral Bite", atk=atk0, dmg=dmg0, dmg_type="piercing", materials=materials, attack_kind="natural", is_primary=True)
            claw = AttackSpec("Feral Claw", atk=atk0, dmg=round(dmg0 - 1.0, 1), dmg_type="slashing", materials=materials, attack_kind="natural", is_primary=True)
            return (bite, claw, claw), bite, (), None, 1, sneak_dice
        if "bomber" in tags or "fast-bombs" in tags or "kineticist" in tags:
            is_ranged_main = True
            atk0 = bab + dex_m + 2
            # Parse headline DPR if present to estimate blast/bomb hit
            m_dpr = re.search(r"(\d+(?:\.\d+)?)", str(cs.get("dpr_vs_ac27", "")))
            dpr_est = float(m_dpr.group(1)) if m_dpr else float(level * 4.5)
            n_shots = 3 if ("fast-bombs" in tags or "bomber" in tags) else 1
            iter_bonuses = [atk0 - 5 * i for i in range(n_shots) if atk0 - 5 * i > 0]
            main_dmg = round(max(12.0, dpr_est / max(1.0, 0.78 * len(iter_bonuses))), 1)
            off_dmg = main_dmg
        else:
            # Generic martial/gish fallback from BAB + Str/Dex
            use_dex = "weapon finesse" in feats_lower or primary_cls in ("Rogue", "Swashbuckler")
            stat_m = dex_m if use_dex else str_m
            enh = max(1, min(4, level // 3))
            atk0 = bab + stat_m + enh
            iter_bonuses = [atk0 - 5 * i for i in range(max(1, 1 + (bab - 1) // 5))]
            if main_dmg <= 0:
                main_dmg = round(max(6.0, 5.5 + stat_m * 1.2 + enh * 2.0 + (level * 0.5 if "power attack" in feats_lower else 0.0)), 1)
                off_dmg = main_dmg

    if main_dmg <= 0:
        main_dmg = round(max(6.0, 5.5 + max(str_m, dex_m) * 1.2 + level * 0.6), 1)
        off_dmg = main_dmg

    is_twf = bool((data.get("combat_routine") or {}).get("uses_twf")) or ("twf" in tags)
    weapon_name = "Primary Strike"
    if is_ranged_main:
        weapon_name = "Ranged Volley"
        ranged_attacks: List[AttackSpec] = []
        is_touch = ("bomber" in tags) or ("fast-bombs" in tags) or ("firearm" in tags) or ("touch" in attack_str.lower())
        for idx_a, b in enumerate(iter_bonuses):
            d_val = main_dmg * (1.8 if (idx_a == 0 and "manyshot" in attack_str.lower()) else 1.0)
            ranged_attacks.append(
                AttackSpec(
                    name=weapon_name,
                    atk=b,
                    dmg=round(d_val, 1),
                    dmg_type="fire" if ("bomber" in tags or "fast-bombs" in tags) else dmg_type,
                    is_touch=is_touch,
                    materials=materials,
                    crit_mult=eff_crit_mult,
                    str_mod=str_m,
                )
            )
        backup_melee = AttackSpec(
            name="Backup Melee",
            atk=max(1, bab + max(str_m, dex_m) + 1),
            dmg=round(max(5.5, 4.5 + str_m + 2.0), 1),
            dmg_type="slashing",
            materials=materials,
        )
        return (backup_melee,), backup_melee, tuple(ranged_attacks), ranged_attacks[0], 1, sneak_dice

    # Melee main
    melee_attacks: List[AttackSpec] = []
    for idx_a, b in enumerate(iter_bonuses):
        use_dmg = off_dmg if (is_twf and idx_a % 2 == 1) else main_dmg
        melee_attacks.append(
            AttackSpec(
                name="Off-Hand Strike" if (is_twf and idx_a % 2 == 1) else "Primary Weapon",
                atk=b,
                dmg=round(use_dmg, 1),
                dmg_type=dmg_type,
                materials=materials,
                crit_mult=eff_crit_mult,
                str_mod=str_m,
                has_trip=("trip" in tags or "improved trip" in feats_lower),
            )
        )
    # Standard backup Composite Bow for non-ooze martials against flyers
    bow = AttackSpec(
        name="Backup Composite Bow",
        atk=max(1, bab + dex_m + 1),
        dmg=round(max(4.5, 4.5 + max(0, str_m) + 1.0), 1),
        dmg_type="piercing",
        materials=frozenset({"magic"}) if level >= 6 else frozenset(),
    )
    return tuple(melee_attacks), melee_attacks[0], (bow,), bow, reach_sq, sneak_dice


def _synthesize_spell_kit_for_build(
    data: Dict[str, Any],
    abilities: Dict[str, int],
    level: int,
    primary_cls: str,
    role: str,
) -> Tuple[Tuple[AoESpec, ...], Tuple[ControlSpec, ...], Tuple[HealSpec, ...], Tuple[BuffSpec, ...], Tuple[TerrainSpec, ...], int, bool, bool]:
    """Build authentic PF1e spell/ability kits for verified casters, supports, illusionists, and hybrids."""
    cs = data.get("combat_summary") or {}
    tags = {str(t).lower() for t in data.get("tags", ())}
    feats_lower = {str(f.get("feat", f) if isinstance(f, dict) else f).lower() for f in data.get("feats_by_level", ())}
    bid = str(data.get("build_id", "")).lower()
    cast_str = str(cs.get("casting_stat", ""))

    aoes: List[AoESpec] = []
    ctrls: List[ControlSpec] = []
    heals: List[HealSpec] = []
    buffs: List[BuffSpec] = []
    terrains: List[TerrainSpec] = []

    int_m = (abilities["int"] - 10) // 2
    wis_m = (abilities["wis"] - 10) // 2
    cha_m = (abilities["cha"] - 10) // 2

    sr_pen = 0
    if "greater spell penetration" in feats_lower:
        sr_pen = 4
    elif "spell penetration" in feats_lower or "+2 sp" in cast_str.lower() or "spell penetration +14" in cast_str.lower():
        sr_pen = 2

    max_slv = min(6, max(1, (level + 1) // 2))
    is_full_arcane = primary_cls in ("Wizard", "Sorcerer", "Witch", "Arcanist")
    is_full_divine = primary_cls in ("Cleric", "Druid", "Oracle", "Shaman")
    is_partial_caster = primary_cls in ("Bard", "Inquisitor", "Magus", "Alchemist", "Summoner", "Warpriest", "Hunter", "Paladin", "Ranger", "Bloodrager")

    # 1. Custom Gnome Illusionist Tactician (special authentic kit!)
    if "illusion" in tags or "gnome_illusionist" in bid:
        dc_base = 10 + int_m + 2  # Spell Focus (Illusion) + Gnome Magic (+1)
        buffs.extend([
            BuffSpec("Mage Armor", "self", ac_bonus=4, duration=30, uses=1, spell_level=1, bonus_type="armor", duration_minutes=float(60 * level)),
            BuffSpec("Mirror Image", "self", mirror_images=min(8, 3 + level // 3), duration=10, uses=2, spell_level=2, duration_minutes=float(level)),
            BuffSpec("Displacement", "self", concealment=0.50, duration=level, uses=2, spell_level=3, duration_minutes=round(0.1 * level, 2)),
            BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)),
        ])
        ctrls.extend([
            ControlSpec("Phantasmal Web / Confusion", 14, dc_base + 5, "will", "nauseated", duration=3, is_spell=True, subject_to_sr=True, is_mind_affecting=True, uses=3, spell_level=5),
            ControlSpec("Glitterdust / Blindness Figment", 14, dc_base + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, is_mind_affecting=False, uses=3, spell_level=2),
            ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2, spell_level=3),
        ])
        aoes.append(
            AoESpec("Solid Shadow Evocation (40-60% Real)", "burst", 3, 14, dmg=round(min(10, level) * 3.5 * 0.72, 1), dmg_type="force", dc=dc_base + 5, save_type="will", half_on_save=True, is_spell=True, subject_to_sr=True, uses=3, spell_level=5)
        )
        terrains.append(
            TerrainSpec("Silent/Major Image LOS Wall", "wall", 2, 14, difficult=True, blocks_move=False, blocks_los=True, dc=dc_base + 3, duration=6, uses=3, spell_level=3)
        )
        return tuple(aoes), tuple(ctrls), tuple(heals), tuple(buffs), tuple(terrains), sr_pen, True, True

    # 2. Full Arcane Casters (Wizard / Sorcerer / Witch / Arcanist)
    if is_full_arcane:
        cast_m = int_m if primary_cls in ("Wizard", "Witch", "Arcanist") else cha_m
        sf_bon = 2 if ("greater spell focus" in feats_lower) else (1 if "spell focus" in feats_lower else 0)
        dc_base = 10 + cast_m + sf_bon
        buffs.extend([
            BuffSpec("Mage Armor", "self", ac_bonus=4, duration=30, uses=1, spell_level=1, bonus_type="armor", duration_minutes=float(60 * level)),
            BuffSpec("Mirror Image", "self", mirror_images=min(7, 3 + level // 3), duration=10, uses=2, spell_level=2, duration_minutes=float(level)),
            BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)),
        ])
        if "blaster" in tags or "metamagic" in bid or primary_cls == "Sorcerer":
            fb_dmg = round(min(10, level) * 3.5 * (1.5 if "empower spell" in feats_lower else 1.2), 1)
            aoes.append(AoESpec("Empowered Fireball", "burst", 3, 16, dmg=fb_dmg, dmg_type="fire", dc=dc_base + 4, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=4, spell_level=4))
            aoes.append(AoESpec("Cone of Cold", "cone", 5, 6, dmg=round(min(12, level) * 3.5, 1), dmg_type="cold", dc=dc_base + 5, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=5))
        else:
            aoes.append(AoESpec("Acid Fog / Cloudkill Burst", "burst", 3, 14, dmg=round(min(10, level) * 3.0, 1), dmg_type="acid", dc=dc_base + 5, save_type="fort", half_on_save=True, is_spell=True, subject_to_sr=False, uses=2, spell_level=5))
        ctrls.extend([
            ControlSpec("Persistent Glitterdust" if "persistent spell" in feats_lower else "Glitterdust", 14, dc_base + 2, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=3, spell_level=2),
            ControlSpec("Slow / Slumber Control", 14, dc_base + min(5, max_slv), "will", "staggered", duration=3, is_spell=True, subject_to_sr=(primary_cls != "Witch"), uses=3, spell_level=min(5, max_slv)),
            ControlSpec("Greater Dispel Magic" if level >= 11 else "Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2, spell_level=6 if level >= 11 else 3),
        ])
        terrains.append(
            TerrainSpec("Wall of Stone / Black Tentacles", "wall" if level >= 9 else "burst", 2, 14, difficult=True, blocks_move=(level >= 9), blocks_los=(level >= 9), dc=dc_base + 4, duration=5, uses=2, spell_level=5 if level >= 9 else 4)
        )
        return tuple(aoes), tuple(ctrls), tuple(heals), tuple(buffs), tuple(terrains), sr_pen, True, True

    # 3. Full Divine Casters (Cleric / Druid / Oracle / Shaman)
    if is_full_divine:
        cast_m = cha_m if primary_cls == "Oracle" else wis_m
        dc_base = 10 + cast_m + (1 if "spell focus" in feats_lower else 0)
        if primary_cls == "Druid":
            buffs.append(BuffSpec("Barkskin", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)))
            aoes.append(AoESpec("Flame Strike / Sirocco", "burst", 2, 14, dmg=round(min(12, level) * 3.5, 1), dmg_type="fire", dc=dc_base + 5, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=5))
            ctrls.append(ControlSpec("Tar Pool / Entangle", 12, dc_base + 5, "ref", "staggered", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=5))
            heals.append(HealSpec("Cure Serious Wounds", 1, round(13.5 + min(15, level), 1), False, 0, uses=2))
            if level >= 6:
                ctrls.append(ControlSpec("Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=1, spell_level=3))
        else:
            buffs.extend([
                BuffSpec("Blessing of Fervor", "allies", ac_bonus=2, touch_ac_bonus=2, atk_bonus=2, extra_attack=True, duration=level, uses=2, spell_level=4, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)),
                BuffSpec("Prayer", "allies", atk_bonus=1, ac_bonus=1, duration=level, uses=2, spell_level=3, bonus_type="luck", duration_minutes=round(0.1 * level, 2)),
            ])
            heals.extend([
                HealSpec("Heal" if level >= 11 else "Cure Critical Wounds", 2, float(min(150, level * 10)) if level >= 11 else round(18.0 + level, 1), False, 0, uses=2),
                HealSpec("Channel Positive Energy", 6, round(((level + 1) // 2) * 3.5, 1), True, 6, uses=4),
            ])
            aoes.append(AoESpec("Flame Strike / Blade Barrier", "burst", 2, 14, dmg=round(min(12, level) * 3.5, 1), dmg_type="fire", dc=dc_base + 5, save_type="ref", half_on_save=True, is_spell=True, subject_to_sr=True, uses=2, spell_level=5))
            ctrls.extend([
                ControlSpec("Chains of Light / Hold", 14, dc_base + 5, "ref", "paralyzed", duration=2, is_spell=True, subject_to_sr=False, uses=2, spell_level=5),
                ControlSpec("Greater Dispel Magic" if level >= 11 else "Dispel Magic", 20, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=2, spell_level=6 if level >= 11 else 3),
            ])
        return tuple(aoes), tuple(ctrls), tuple(heals), tuple(buffs), tuple(terrains), sr_pen, True, True

    # 4. Partial casters / Paladins / Martials with self-heals or buffs
    has_dispel = False
    is_caster = False
    if primary_cls == "Paladin":
        loh_dice = max(1, level // 2)
        heals.append(HealSpec("Lay on Hands", 1, round(loh_dice * 3.5 + level, 1), False, 0, uses=max(3, level // 2 + max(1, cha_m))))
    elif primary_cls == "Bard":
        is_caster = True
        buffs.extend([
            BuffSpec("Inspire Courage", "allies", atk_bonus=max(1, 1 + (level + 1) // 6), duration=10, uses=3, spell_level=1, bonus_type="competence", duration_minutes=1.0),
            BuffSpec("Good Hope", "allies", atk_bonus=2, duration=level, uses=2, spell_level=3, bonus_type="morale", duration_minutes=float(level)),
            BuffSpec("Haste", "allies", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True, duration=level, uses=2, spell_level=3, bonus_type="dodge", duration_minutes=round(0.1 * level, 2)),
        ])
        ctrls.append(ControlSpec("Glitterdust", 12, 12 + cha_m, "will", "blinded", duration=3, is_spell=True, subject_to_sr=False, uses=2, spell_level=2))
        heals.append(HealSpec("Cure Serious Wounds", 1, round(13.5 + min(15, level), 1), False, 0, uses=2))
    elif primary_cls in ("Inquisitor", "Warpriest", "Hunter", "Summoner", "Magus"):
        is_caster = True
        buffs.append(BuffSpec("Shield / Divine Favor", "self", ac_bonus=3, atk_bonus=2, duration=level, uses=2, spell_level=2, bonus_type="luck", duration_minutes=float(level)))
        if primary_cls in ("Inquisitor", "Warpriest", "Hunter"):
            heals.append(HealSpec("Cure Moderate Wounds", 1, round(9.0 + min(10, level), 1), False, 0, uses=2))
        if primary_cls in ("Inquisitor", "Magus", "Summoner") and level >= 7:
            ctrls.append(ControlSpec("Dispel Magic", 18, 0, "none", "dispel", duration=0, is_spell=True, subject_to_sr=False, uses=1, spell_level=3))
            has_dispel = True
    elif primary_cls == "Alchemist":
        is_caster = True
        buffs.extend([
            BuffSpec("Shield Extract", "self", ac_bonus=4, duration=10, uses=2, spell_level=1, bonus_type="shield", duration_minutes=float(level)),
            BuffSpec("Barkskin Extract", "self", ac_bonus=min(5, 2 + level // 3), duration=20, uses=2, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * level)),
            BuffSpec("Displacement Extract", "self", concealment=0.50, duration=level, uses=2, spell_level=3, duration_minutes=round(0.1 * level, 2)),
        ])
        heals.append(HealSpec("Cure Serious Extract", 1, round(13.5 + min(15, level), 1), False, 0, uses=2))
    elif primary_cls == "Ranger":
        buffs.append(BuffSpec("Barkskin", "self", ac_bonus=min(4, 2 + level // 4), duration=20, uses=1, spell_level=2, bonus_type="natural_armor", duration_minutes=float(10 * max(1, level - 3))))

    return tuple(aoes), tuple(ctrls), tuple(heals), tuple(buffs), tuple(terrains), sr_pen, has_dispel, is_caster


def compile_verified_build_json_to_creatures(
    build_path: Union[str, Path],
    *,
    slot_idx: int = 0,
    target_level: Optional[int] = None,
    ruleset: str = "paizo_1pp",
) -> Tuple[CreatureV2, Optional[CreatureV2], TableMemberInfo]:
    """Self-contained converter translating any verified build JSON into `(CreatureV2, optional_companion, info)`."""
    fp = Path(build_path)
    data = json.loads(fp.read_text(encoding="utf-8"))

    bid = str(data.get("build_id") or fp.stem)
    name = str(data.get("name") or bid)
    build_level = int(data.get("level") or 12)
    eff_level = int(target_level) if target_level is not None else build_level
    scale = eff_level / float(max(1, build_level))

    class_levels = data.get("class_levels") or {"class:fighter": build_level}
    primary_cls = _primary_class_name(class_levels)
    class_summary = " / ".join(
        f"{k.replace('class:', '').replace('_', ' ').title()} {v}" for k, v in class_levels.items()
    )
    role = _infer_role_from_build(data, primary_cls)
    tags = {str(t).lower() for t in data.get("tags", ())}
    feats_list = [str(f.get("feat", f) if isinstance(f, dict) else f) for f in data.get("feats_by_level", ())]
    feats_lower = {f.lower() for f in feats_list}

    abilities = _compute_final_abilities(data)
    str_m = (abilities["str"] - 10) // 2
    dex_m = (abilities["dex"] - 10) // 2
    con_m = (abilities["con"] - 10) // 2
    int_m = (abilities["int"] - 10) // 2
    wis_m = (abilities["wis"] - 10) // 2

    cs = data.get("combat_summary") or {}
    verif = data.get("verification") or {}

    bab = int(verif.get("computed_bab", max(1, int(build_level * (1.0 if primary_cls in ("Fighter", "Barbarian", "Paladin", "Ranger", "Cavalier", "Slayer", "Swashbuckler", "Bloodrager") else 0.75)))))

    # Parse HP
    hp_raw = str(cs.get("hp", ""))
    hp_val = _extract_first_int(hp_raw, max(12, build_level * (6 + con_m)))

    # Parse AC / Touch / Flat-Footed
    ac_raw = str(cs.get("ac", ""))
    ac_val = _extract_first_int(ac_raw, 10 + dex_m + min(12, build_level))
    m_touch = re.search(r"touch\s+(\d+)", ac_raw, re.I)
    touch_ac = int(m_touch.group(1)) if m_touch else max(10, min(ac_val, 10 + dex_m + (2 if build_level >= 8 else 1)))
    m_ff = re.search(r"flat[- ]footed\s+(\d+)", ac_raw, re.I)
    ff_ac = int(m_ff.group(1)) if m_ff else max(10, ac_val - max(0, dex_m))

    # Parse Fort / Ref / Will
    sv_raw = str(cs.get("saves") or cs.get("total_standard_saves") or "")
    comp_sv = verif.get("computed_saves") or {}
    m_fort = re.search(r"fort\s*([+-]?\d+)", sv_raw, re.I)
    m_ref = re.search(r"ref\s*([+-]?\d+)", sv_raw, re.I)
    m_will = re.search(r"will\s*([+-]?\d+)", sv_raw, re.I)
    cloak_est = 3 if build_level >= 10 else (2 if build_level >= 6 else 1)
    fort_val = int(m_fort.group(1)) if m_fort else int(comp_sv.get("fort", build_level // 2 + 2)) + con_m + cloak_est
    ref_val = int(m_ref.group(1)) if m_ref else int(comp_sv.get("ref", build_level // 3)) + dex_m + cloak_est
    will_val = int(m_will.group(1)) if m_will else int(comp_sv.get("will", build_level // 3)) + wis_m + cloak_est

    # Parse Initiative & Speed
    init_val = _extract_first_int(str(cs.get("initiative", "")), dex_m + (4 if "improved initiative" in feats_lower else 0))
    race = str(data.get("race", "Human"))
    size = "Small" if any(r in race.lower() for r in ("gnome", "halfling", "goblin", "kobold")) else "Medium"
    land_sq = 4 if size == "Small" or "dwarf" in race.lower() else 6
    m_spd = re.search(r"(\d+)\s*ft", str(cs.get("speed", "")))
    if m_spd:
        land_sq = max(4, min(12, int(m_spd.group(1)) // 5))

    # DR & immunities
    dr_amount = 0
    dr_bypass: Set[str] = set()
    m_dr = re.search(r"DR\s+(\d+)\s*/\s*([a-zA-Z—\-]+)", json.dumps(cs))
    if m_dr:
        dr_amount = int(m_dr.group(1))
        byp = m_dr.group(2).strip().lower()
        if byp not in ("-", "—", "none"):
            dr_bypass.add(byp)

    is_ooze_build = ("ooze" in tags and "carnivorous-crystal" in tags) or bid == "druid12_cave_ooze_shaper"
    prec_imm = is_ooze_build
    cond_imm: Set[str] = set()
    if is_ooze_build:
        cond_imm.update({"prone", "trip", "flanking", "paralysis", "sleep", "stun", "polymorph", "critical_hits"})
    if "immune to fear" in sv_raw.lower() or primary_cls == "Paladin":
        cond_imm.update({"fear", "shaken", "frightened", "panicked"})

    # Attacks & Spell kit
    melee_full, melee_single, ranged_full, ranged_single, reach_sq, sneak_dice = _parse_attack_line_from_build(
        data, abilities, bab, build_level, primary_cls
    )
    aoes, ctrls, heals, buffs, terrains, sr_pen, has_dispel, is_caster = _synthesize_spell_kit_for_build(
        data, abilities, build_level, primary_cls, role
    )

    # Apply proportional level scaling if user requested a level != build_level
    if abs(scale - 1.0) > 1e-3:
        d_lvl = eff_level - build_level
        hp_val = max(12, int(round(hp_val * scale)))
        ac_val = max(12, int(round(ac_val + d_lvl * 1.1)))
        touch_ac = max(10, int(round(touch_ac + d_lvl * 0.55)))
        ff_ac = max(10, int(round(ff_ac + d_lvl * 0.9)))
        fort_val = max(1, int(round(fort_val + d_lvl * 0.75)))
        ref_val = max(1, int(round(ref_val + d_lvl * 0.65)))
        will_val = max(1, int(round(will_val + d_lvl * 0.70)))
        bab = max(1, int(round(bab * scale)))
        melee_full = tuple(
            replace(a, atk=max(1, int(round(a.atk + d_lvl * 1.15))), dmg=round(max(3.5, a.dmg * (0.35 + 0.65 * scale)), 1))
            for a in melee_full
        )
        melee_single = melee_full[0] if melee_full else None
        ranged_full = tuple(
            replace(a, atk=max(1, int(round(a.atk + d_lvl * 1.15))), dmg=round(max(3.5, a.dmg * (0.35 + 0.65 * scale)), 1))
            for a in ranged_full
        )
        ranged_single = ranged_full[0] if ranged_full else None
        aoes = tuple(replace(a, dc=max(11, int(round(a.dc + d_lvl * 0.65))), dmg=round(max(7.0, a.dmg * scale), 1)) for a in aoes)
        ctrls = tuple(replace(c, dc=max(11, int(round(c.dc + d_lvl * 0.65))) if c.dc > 0 else 0) for c in ctrls)

    cmd_val = 10 + bab + str_m + dex_m + (2 if "improved" in " ".join(feats_lower) else 0) + (wis_m if is_ooze_build else 0)
    aoos = max(1, 1 + max(0, dex_m)) if "combat reflexes" in feats_lower else 1

    # Archetype tactical weights for V2TacticalController
    if role == "controller":
        dom_arch, arch_w = 0, (0.85, 0.0, 0.0, 0.15, 0.0, 0.0)
        armor_vis, wep_vis = "robes", "staff_focus"
    elif role == "support":
        dom_arch, arch_w = 0, (0.70, 0.20, 0.0, 0.0, 0.0, 0.10)
        armor_vis, wep_vis = "medium_armor", "polearm_or_focus"
    elif role == "ranged":
        dom_arch, arch_w = 2, (0.05, 0.10, 0.85, 0.0, 0.0, 0.0)
        armor_vis, wep_vis = "light_armor", "longbow"
    elif role == "flanker":
        dom_arch, arch_w = 4, (0.05, 0.25, 0.0, 0.0, 0.70, 0.0)
        armor_vis, wep_vis = "light_armor", "dual_blades"
    else:
        dom_arch, arch_w = 1, (0.05, 0.90, 0.0, 0.0, 0.05, 0.0)
        armor_vis, wep_vis = ("amorphous" if is_ooze_build else "heavy_armor"), ("natural_claws" if is_ooze_build else "greatsword")

    tier = "verified_carry" if ("builds/entries/" in str(fp).replace("\\", "/") and "franken" not in bid) else "standard_verified"
    if "custom" in str(fp).replace("\\", "/"):
        tier = "custom_verified"

    spec = CreatureV2(
        name=name,
        cr=float(eff_level),
        ctype="ooze" if is_ooze_build else "humanoid",
        size=size,
        footprint=SIZE_FOOTPRINT.get(size, 1),
        hp=hp_val,
        ac=ac_val,
        touch_ac=touch_ac,
        flat_footed_ac=ff_ac,
        fort=fort_val,
        ref=ref_val,
        will=will_val,
        cmd=cmd_val,
        init_mod=init_val,
        land_sq=land_sq,
        fly_sq=12 if ("fly" in str(cs.get("speed", "")).lower() or (is_caster and eff_level >= 10)) else 0,
        reach_sq=reach_sq,
        melee_full=melee_full,
        melee_single=melee_single,
        ranged_full=ranged_full,
        ranged_single=ranged_single,
        ranged_range_sq=16 if ranged_single is not None else 0,
        aoes=aoes,
        controls=ctrls,
        heals=heals,
        buffs=buffs,
        terrains=terrains,
        dr_amount=dr_amount,
        dr_bypass=frozenset(dr_bypass),
        sr_pen=sr_pen,
        precision_immune=prec_imm,
        condition_immunities=frozenset(cond_imm),
        has_sneak=(sneak_dice > 0),
        sneak_dice=sneak_dice,
        has_trip=("trip" in tags or "improved trip" in feats_lower),
        has_vital_strike=("vital strike" in feats_lower or is_ooze_build),
        aoos_per_round=aoos,
        acrobatics_mod=eff_level + dex_m,
        perception_mod=eff_level + wis_m + 2,
        int_val=abilities["int"],
        wis_val=abilities["wis"],
        int_tier=5 if int_m >= 5 else (4 if int_m >= 2 else 3),
        knowledge_bonuses=(("arcana", eff_level + int_m), ("religion", eff_level + int_m), ("nature", eff_level + int_m), ("planes", eff_level + int_m)),
        dom_arch=dom_arch,
        arch_w=arch_w,
        appearance=VisibleAppearance(size, SIZE_FOOTPRINT.get(size, 1), "ooze" if is_ooze_build else "humanoid", armor_vis, wep_vis, False),
        feats=tuple(feats_list[:14]),
        tags=frozenset(tags | {f"tier_{tier}", f"role_{role}", bid}),
        hit_dice=eff_level,
        str_val=abilities["str"],
        dex_val=abilities["dex"],
        bab=bab,
        use_elephant_in_the_room=(ruleset == "eitr_2021"),
    )

    # Linked Companion / Eidolon if present in build JSON
    companion_spec: Optional[CreatureV2] = None
    if data.get("companion") or any(k in tags for k in ("animal-companion", "eidolon", "boon-companion")):
        c_hd = max(3, int(round(eff_level * 0.85)))
        c_atk = int(round(c_hd * 0.75)) + 5 + (2 if eff_level >= 10 else 1)
        c_dmg = round(6.5 + 5.0 + (2.0 if eff_level >= 10 else 1.0), 1)
        c_bite = AttackSpec("Companion Bite", atk=c_atk, dmg=c_dmg, dmg_type="piercing", materials=frozenset({"magic"}), has_grab=True, attack_kind="natural")
        c_claw = AttackSpec("Companion Claw", atk=c_atk, dmg=round(c_dmg - 1.5, 1), dmg_type="slashing", materials=frozenset({"magic"}), attack_kind="natural")
        companion_spec = CreatureV2(
            name=f"{name} Companion",
            cr=max(2.0, float(eff_level - 2)),
            ctype="outsider" if "eidolon" in tags else "animal",
            size="Large" if eff_level >= 7 else "Medium",
            footprint=2 if eff_level >= 7 else 1,
            hp=max(24, int(round(c_hd * 7.5 + 14))),
            ac=max(18, 16 + eff_level),
            touch_ac=max(12, 11 + eff_level // 3),
            fort=4 + c_hd // 2 + 3,
            ref=4 + c_hd // 2 + 2,
            will=2 + c_hd // 3 + 2,
            cmd=14 + c_hd + 6,
            init_mod=4,
            land_sq=8,
            fly_sq=0,
            reach_sq=1,
            melee_full=(c_bite, c_claw, c_claw),
            melee_single=c_bite,
            has_pounce=(eff_level >= 7),
            has_grab=True,
            aoos_per_round=1,
            dom_arch=1,
            arch_w=(0.0, 0.90, 0.0, 0.0, 0.10, 0.0),
            appearance=VisibleAppearance("Large" if eff_level >= 7 else "Medium", 2 if eff_level >= 7 else 1, "beast", "natural_scales", "natural_claws", False),
            dependent_kind="eidolon" if "eidolon" in tags else "animal_companion",
            owner_slot_idx=slot_idx,
            share_spells=True,
            hit_dice=c_hd,
            tags=frozenset({"companion", f"owner_{bid}"}),
        )

    bypasses_sr = bool(cs.get("bypasses_sr")) or any(not c.subject_to_sr for c in ctrls if c.effect != "dispel") or (not is_caster)
    info = TableMemberInfo(
        slot_idx=slot_idx,
        label=name,
        source_kind="verified_build",
        source_id=bid,
        class_summary=class_summary,
        role=role,
        tier=tier,
        level=eff_level,
        has_companion=(companion_spec is not None),
        bypasses_sr=bypasses_sr,
        has_dispel=has_dispel or any(c.effect == "dispel" for c in ctrls),
        is_caster=is_caster,
        caster_level=eff_level if is_caster else 0,
        original_book_verified=ORIGINAL_BOOK_VERIFIED,
    )
    return spec, companion_spec, info


def load_table_party(
    party_spec: Union[str, Sequence[str]],
    *,
    level: int = 12,
    ruleset: str = "paizo_1pp",
    party_name: Optional[str] = None,
    sys_index: Optional[PF1SystemIndex] = None,
) -> LoadedParty:
    """Flexible 3-8 PC table loader accepting presets, verified build IDs, custom specs, or mixed lists."""
    idx = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
    build_index = discover_verified_build_files()

    # Case 1: Named preset from PARTY_PRESETS
    if isinstance(party_spec, str) and party_spec.strip() in PARTY_PRESETS:
        preset_key = party_spec.strip()
        preset = PARTY_PRESETS[preset_key]
        p_members: Tuple[PartyMemberConfig, ...] = preset["members"]
        all_specs, core_indices = build_party_for_level(p_members, level, idx, ruleset=ruleset, enable_prestige=True)
        core_specs = all_specs[: len(core_indices)]
        comp_specs = all_specs[len(core_indices) :]
        infos: List[TableMemberInfo] = []
        for i, m in enumerate(p_members):
            sp = core_specs[i]
            is_c = bool(sp.aoes or sp.controls or sp.heals or sp.terrains)
            infos.append(
                TableMemberInfo(
                    slot_idx=i,
                    label=sp.name,
                    source_kind="preset",
                    source_id=f"{preset_key}:{m.carry_archetype or m.class_name}",
                    class_summary=f"{m.class_name} {level}",
                    role=infer_member_role(m),
                    tier=m.tier,
                    level=level,
                    has_companion=any(c.owner_slot_idx == i for c in comp_specs),
                    bypasses_sr=(not is_c) or any(not c.subject_to_sr for c in sp.controls if c.effect != "dispel"),
                    has_dispel=any(c.effect == "dispel" for c in sp.controls),
                    is_caster=is_c,
                    caster_level=level if is_c else 0,
                    original_book_verified=ORIGINAL_BOOK_VERIFIED,
                )
            )
        pillars, rscore = compute_role_coverage(p_members)
        return LoadedParty(
            party_name=party_name or f"Preset: {preset_key} (Lv {level})",
            party_level=level,
            effective_apl=compute_effective_apl(level, len(core_specs)),
            ruleset=ruleset,
            core_specs=core_specs,
            companion_specs=comp_specs,
            members=infos,
            role_pillars_covered=pillars,
            role_balance_score=rscore,
            original_book_verified=ORIGINAL_BOOK_VERIFIED,
        )

    # Case 2: Token list or comma-separated mix of verified build IDs, JSON paths, and custom specs
    if isinstance(party_spec, str):
        tokens = [t.strip() for t in party_spec.split(",") if t.strip()]
    else:
        tokens = [str(t).strip() for t in party_spec if str(t).strip()]

    if not (3 <= len(tokens) <= 8):
        raise ValueError(f"Table party must contain 3-8 PCs, got {len(tokens)}: {tokens}")

    core_specs: List[CreatureV2] = []
    companion_specs: List[CreatureV2] = []
    infos: List[TableMemberInfo] = []
    pseudo_cfg: List[PartyMemberConfig] = []

    for slot_i, tok in enumerate(tokens):
        clean_tok = tok[6:].strip() if tok.lower().startswith("build:") else tok
        # Check verified build ID or direct JSON file path
        build_fp: Optional[Path] = None
        if clean_tok in build_index:
            build_fp = build_index[clean_tok]
        elif clean_tok.endswith(".json") and Path(clean_tok).is_file():
            build_fp = Path(clean_tok)
        elif (REPO_ROOT / clean_tok).is_file():
            build_fp = REPO_ROOT / clean_tok

        if build_fp is not None:
            sp, comp, info = compile_verified_build_json_to_creatures(
                build_fp, slot_idx=slot_i, target_level=level, ruleset=ruleset
            )
            core_specs.append(sp)
            if comp is not None:
                companion_specs.append(comp)
            infos.append(info)
            pseudo_cfg.append(
                PartyMemberConfig(
                    slot_idx=slot_i,
                    class_name=info.class_summary.split()[0],
                    tier=info.tier,
                    label=info.label,
                    role=info.role,
                )
            )
        else:
            # Parse single custom spec token via party_factory helper (pad to 3 internally for parser validation)
            parsed = parse_custom_party_spec(f"{tok},standard:Fighter,standard:Cleric")[0]
            m_cfg = replace(parsed, slot_idx=slot_i)
            built_all, built_core = build_party_for_level([m_cfg], level, idx, ruleset=ruleset, enable_prestige=True)
            sp = built_all[0]
            core_specs.append(sp)
            for comp in built_all[len(built_core) :]:
                companion_specs.append(replace(comp, owner_slot_idx=slot_i))
            is_c = bool(sp.aoes or sp.controls or sp.heals or sp.terrains)
            infos.append(
                TableMemberInfo(
                    slot_idx=slot_i,
                    label=sp.name,
                    source_kind="custom_spec",
                    source_id=tok,
                    class_summary=f"{m_cfg.class_name} {level}",
                    role=infer_member_role(m_cfg),
                    tier=m_cfg.tier,
                    level=level,
                    has_companion=(len(built_all) > len(built_core)),
                    bypasses_sr=(not is_c) or any(not c.subject_to_sr for c in sp.controls if c.effect != "dispel"),
                    has_dispel=any(c.effect == "dispel" for c in sp.controls),
                    is_caster=is_c,
                    caster_level=level if is_c else 0,
                    original_book_verified=ORIGINAL_BOOK_VERIFIED,
                )
            )
            pseudo_cfg.append(m_cfg)

    pillars, rscore = compute_role_coverage(pseudo_cfg)
    return LoadedParty(
        party_name=party_name or f"Custom Table ({len(core_specs)} PCs, Lv {level})",
        party_level=level,
        effective_apl=compute_effective_apl(level, len(core_specs)),
        ruleset=ruleset,
        core_specs=core_specs,
        companion_specs=companion_specs,
        members=infos,
        role_pillars_covered=pillars,
        role_balance_score=rscore,
        original_book_verified=ORIGINAL_BOOK_VERIFIED,
    )


# ============================================================================
# 4. AP Threat-Vector Auditor
# ============================================================================


def _d20_fail_prob(save_mod: int, dc: float) -> float:
    """Exact PF1e d20 save failure probability (nat 1 always fails, nat 20 always succeeds)."""
    need = int(math.ceil(dc)) - int(save_mod)
    # Fail on roll < need -> count of failing faces = need - 1
    return max(0.05, min(0.95, (need - 1) / 20.0))


def _d20_hit_prob(atk_bonus: float, target_ac: int) -> float:
    """Exact PF1e d20 attack hit probability (nat 1 always misses, nat 20 always hits)."""
    need = int(target_ac) - int(round(atk_bonus))
    return max(0.05, min(0.95, (21 - need) / 20.0))


def _d20_sr_bypass_prob(cl_plus_pen: int, sr_val: float) -> float:
    """PF1e caster level check (d20 + CL + pen >= SR; SR checks do NOT auto-fail on 1)."""
    need = int(math.ceil(sr_val)) - int(cl_plus_pen)
    if need <= 1:
        return 1.0
    if need > 20:
        return 0.0
    return round((21 - need) / 20.0, 4)


def audit_party_against_ap(
    party: LoadedParty,
    ap_name_or_key: str,
    *,
    catalog: Optional[CampaignPriorsCatalog] = None,
) -> Dict[str, Any]:
    """Cross-check every PC's Fort/Ref/Will/AC/Touch AC/SR bypass against an AP's empirical threat vectors."""
    cat = catalog if catalog is not None else CampaignPriorsCatalog()
    off = cat.get_ap_offense_profile(ap_name_or_key, party.effective_apl)
    ap_key = off["ap_key"]
    ap_name = off["ap_name"]
    triggers = off["trigger_prevalences"]

    member_audits: List[Dict[str, Any]] = []
    weak_link_flags: List[Dict[str, Any]] = []

    for m_info, spec in zip(party.members, party.core_specs):
        # Account for reliable all-day Mage Armor (+4 AC) on robe casters when auditing full AC
        has_mage_armor = any("mage armor" in b.name.lower() for b in spec.buffs)
        eff_ac = spec.ac + (4 if (has_mage_armor and spec.appearance.armor_class_visual == "robes") else 0)

        fort_fail = float(np.mean([_d20_fail_prob(spec.fort, dc) for dc in off["fort_dc_dist"]]))
        ref_fail = float(np.mean([_d20_fail_prob(spec.ref, dc) for dc in off["ref_dc_dist"]]))
        will_fail = float(np.mean([_d20_fail_prob(spec.will, dc) for dc in off["will_dc_dist"]]))
        ac_hit = float(np.mean([_d20_hit_prob(atk, eff_ac) for atk in off["attack_bonus_dist"]]))
        touch_hit = float(np.mean([_d20_hit_prob(atk, spec.touch_ac) for atk in off["touch_attack_dist"]]))

        sr_bypass: Optional[float] = None
        if m_info.is_caster:
            cl_total = max(1, m_info.caster_level) + spec.sr_pen
            sr_bypass = float(np.mean([_d20_sr_bypass_prob(cl_total, sr) for sr in off["band_enemy_sr_dist"]]))

        pc_flags: List[Dict[str, Any]] = []
        # Save weak-link thresholds
        for sv_name, sv_mod, f_prob, dc_m, trig_note in (
            ("Will", spec.will, will_fail, off["will_dc_mean"], f"compulsion/summon {triggers.get('compulsion_or_summon', 0)*100:.0f}%, fear {triggers.get('fear', 0)*100:.0f}%"),
            ("Fort", spec.fort, fort_fail, off["fort_dc_mean"], f"energy_drain/death {triggers.get('energy_drain_death', 0)*100:.0f}%, grab/paralyze {triggers.get('grab_paralyze', 0)*100:.0f}%"),
            ("Ref", spec.ref, ref_fail, off["ref_dc_mean"], f"fire/AoE {triggers.get('fire', 0)*100:.0f}%"),
        ):
            if f_prob >= 0.45:
                sev = "HIGH" if f_prob >= 0.55 else "MODERATE"
                msg = (
                    f"{m_info.label} fails {f_prob * 100:.0f}% of {ap_name} {sv_name} saves "
                    f"({sv_name} +{sv_mod} vs AP CR-band mean DC {dc_m:.1f}; {trig_note})."
                )
                flag = {"severity": sev, "vector": f"{sv_name.lower()}_save", "member": m_info.label, "fail_rate": round(f_prob, 3), "message": msg}
                pc_flags.append(flag)
                weak_link_flags.append(flag)

        # Full AC vulnerability (frontliners/tanks taking >62% hit rate, or backliners >75%)
        ac_thresh = 0.62 if m_info.role in ("tank", "frontliner", "flanker") else 0.78
        if ac_hit >= ac_thresh:
            sev = "HIGH" if ac_hit >= ac_thresh + 0.12 else "MODERATE"
            msg = (
                f"{m_info.label} is hit on {ac_hit * 100:.0f}% of {ap_name} primary attacks "
                f"(eff. AC {eff_ac} vs AP CR-band mean attack +{off['attack_bonus_mean']:.1f})."
            )
            flag = {"severity": sev, "vector": "full_ac", "member": m_info.label, "hit_rate": round(ac_hit, 3), "message": msg}
            pc_flags.append(flag)
            weak_link_flags.append(flag)

        # Touch AC vulnerability (critical in incorporeal/firearm APs or very low Touch AC)
        touch_pressure = triggers.get("incorporeal", 0.0) >= 0.06 or off["touch_attack_mean"] >= 15.0
        touch_thresh = 0.72 if touch_pressure else 0.85
        if touch_hit >= touch_thresh:
            sev = "HIGH" if (touch_hit >= 0.82 and touch_pressure) else "MODERATE"
            msg = (
                f"{m_info.label} faces {touch_hit * 100:.0f}% hit rate against {ap_name} touch/incorporeal attacks "
                f"(Touch AC {spec.touch_ac} vs AP mean touch +{off['touch_attack_mean']:.1f}; incorporeal {triggers.get('incorporeal', 0)*100:.1f}%)."
            )
            flag = {"severity": sev, "vector": "touch_ac", "member": m_info.label, "hit_rate": round(touch_hit, 3), "message": msg}
            pc_flags.append(flag)
            weak_link_flags.append(flag)

        # SR bypass risk for casters in SR-heavy APs
        if sr_bypass is not None and off["sr_prevalence"] >= 0.18 and sr_bypass < 0.65:
            sev = "HIGH" if (off["sr_prevalence"] >= 0.25 and sr_bypass < 0.55 and not m_info.bypasses_sr) else "MODERATE"
            note = "Mitigated by SR-ignoring spells." if m_info.bypasses_sr else "Needs Spell Penetration or SR:No spells."
            msg = (
                f"{m_info.label} penetrates only {sr_bypass * 100:.0f}% of {ap_name} Spell Resistance checks "
                f"(CL+{spec.sr_pen} vs AP CR-band mean SR {off['band_enemy_sr_mean']:.1f}, SR in {off['sr_prevalence']*100:.0f}% of statblocks). {note}"
            )
            flag = {"severity": sev, "vector": "sr_bypass", "member": m_info.label, "bypass_rate": round(sr_bypass, 3), "message": msg}
            pc_flags.append(flag)
            weak_link_flags.append(flag)

        member_audits.append({
            "slot_idx": m_info.slot_idx,
            "label": m_info.label,
            "role": m_info.role,
            "hp": spec.hp,
            "ac_effective": eff_ac,
            "touch_ac": spec.touch_ac,
            "fort": spec.fort,
            "ref": spec.ref,
            "will": spec.will,
            "fort_fail_rate": round(fort_fail, 3),
            "ref_fail_rate": round(ref_fail, 3),
            "will_fail_rate": round(will_fail, 3),
            "primary_ac_hit_rate": round(ac_hit, 3),
            "touch_ac_hit_rate": round(touch_hit, 3),
            "sr_bypass_rate": round(sr_bypass, 3) if sr_bypass is not None else None,
            "flags": pc_flags,
        })

    # Campaign-wide special hazard coverage advisories
    campaign_advisories: List[str] = []
    has_any_dispel = any(m.has_dispel for m in party.members)
    if not has_any_dispel:
        campaign_advisories.append(
            f"No party member carries Dispel Magic / Greater Dispel Magic; enemy buffs and compulsions in {ap_name} will run unchecked."
        )
    if triggers.get("invisibility", 0.0) >= 0.25:
        campaign_advisories.append(
            f"{ap_name} has elevated invisibility ({triggers['invisibility']*100:.1f}% of statblocks); ensure See Invisibility, Glitterdust, or Blindsense coverage."
        )
    if triggers.get("energy_drain_death", 0.0) >= 0.18:
        campaign_advisories.append(
            f"{ap_name} has heavy energy drain / death effects ({triggers['energy_drain_death']*100:.1f}% of statblocks); prepare Death Ward and Restoration scrolls."
        )
    if triggers.get("grab_paralyze", 0.0) >= 0.35:
        campaign_advisories.append(
            f"{ap_name} features frequent grab/paralyze threats ({triggers['grab_paralyze']*100:.1f}% of statblocks); Freedom of Movement or high CMD is essential."
        )
    if triggers.get("incorporeal", 0.0) >= 0.07:
        campaign_advisories.append(
            f"{ap_name} features elevated incorporeal enemies ({triggers['incorporeal']*100:.1f}% of statblocks); verify magic/ghost-touch weapons and Force effects."
        )
    if triggers.get("compulsion_or_summon", 0.0) >= 0.25:
        campaign_advisories.append(
            f"{ap_name} features heavy compulsion/summon pressure ({triggers['compulsion_or_summon']*100:.1f}% of statblocks); Protection from Evil / Magic Circle is high-EV."
        )

    weak_link_flags.sort(key=lambda f: (0 if f["severity"] == "HIGH" else 1, f["vector"], f["member"]))

    return {
        "ap_key": ap_key,
        "ap_name": ap_name,
        "party_level": party.party_level,
        "effective_apl": party.effective_apl,
        "bestiary_cr_band": off["bestiary_cr_band"],
        "ap_offense_benchmarks": {
            "cr_window": off["cr_window"],
            "empirical_statblocks_scanned": off["empirical_statblocks_scanned"],
            "empirical_band_statblocks": off["empirical_band_statblocks"],
            "attack_bonus_mean": off["attack_bonus_mean"],
            "touch_attack_mean": off["touch_attack_mean"],
            "fort_dc_mean": off["fort_dc_mean"],
            "ref_dc_mean": off["ref_dc_mean"],
            "will_dc_mean": off["will_dc_mean"],
            "band_enemy_ac_mean": off["band_enemy_ac_mean"],
            "band_enemy_touch_ac_mean": off["band_enemy_touch_ac_mean"],
            "band_enemy_sr_mean": off["band_enemy_sr_mean"],
            "sr_prevalence": off["sr_prevalence"],
            "biome_tags": off["biome_tags"],
            "top_trigger_deltas_vs_baseline": off["top_trigger_deltas_vs_baseline"][:5],
        },
        "member_audits": member_audits,
        "weak_link_flags": weak_link_flags,
        "high_risk_flag_count": sum(1 for f in weak_link_flags if f["severity"] == "HIGH"),
        "campaign_advisories": campaign_advisories,
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
    }


# ============================================================================
# 5. Live 4-Encounter Adventuring Day Simulator & Spotlight Telemetry
# ============================================================================

ENCOUNTER_DAY_SLOTS: Tuple[Dict[str, Any], ...] = (
    {"slot": 1, "kind": "scout_skirmish", "title": "Scout / Skirmish", "base_cr_offset": 0.0, "arena": "flanking_courtyard"},
    {"slot": 2, "kind": "bruiser_pack", "title": "Bruiser Pack", "base_cr_offset": 0.5, "arena": "pillared_hall"},
    {"slot": 3, "kind": "caster_dispel_ambush", "title": "Caster / Dispel Ambush", "base_cr_offset": 0.5, "arena": "asymmetric_lair"},
    {"slot": 4, "kind": "boss_and_minions", "title": "Boss + Minions", "base_cr_offset": 1.5, "arena": "ruined_sanctum"},
)


def _ensure_dispel_and_control(creature: CreatureV2, target_cr: float) -> CreatureV2:
    """Equip an enemy support/ambush caster with authentic PF1e Dispel Magic + battlefield control."""
    ctrls = list(creature.controls)
    aoes = list(creature.aoes)
    is_greater = target_cr >= 11.0
    dc_est = max(14, int(round(11 + 0.65 * target_cr)))

    if not any(c.effect == "dispel" for c in ctrls):
        ctrls.append(
            ControlSpec(
                name="Greater Dispel Magic" if is_greater else "Dispel Magic",
                range_sq=20,
                dc=0,
                save_type="none",
                effect="dispel",
                duration=0,
                is_spell=True,
                subject_to_sr=False,
                is_mind_affecting=False,
                uses=2,
                spell_level=6 if is_greater else 3,
            )
        )
    if not any(c.effect != "dispel" for c in ctrls):
        ctrls.append(
            ControlSpec(
                name="Confusion / Slow",
                range_sq=14,
                dc=dc_est,
                save_type="will",
                effect="staggered",
                duration=3,
                is_spell=True,
                subject_to_sr=True,
                is_mind_affecting=True,
                uses=2,
                spell_level=min(6, max(3, int(round(target_cr / 2.2)))),
            )
        )
    if not aoes:
        aoes.append(
            AoESpec(
                name="Unholy Blight / Fireball",
                shape="burst",
                radius_sq=3,
                range_sq=14,
                dmg=round(max(14.0, target_cr * 3.0), 1),
                dmg_type="fire",
                dc=dc_est,
                save_type="ref",
                half_on_save=True,
                is_spell=True,
                subject_to_sr=True,
                uses=2,
                spell_level=min(5, max(3, int(round(target_cr / 2.5)))),
            )
        )
    return replace(
        creature,
        controls=tuple(ctrls),
        aoes=tuple(aoes),
        int_tier=max(4, creature.int_tier),
        dom_arch=0,
        arch_w=(0.80, 0.05, 0.0, 0.15, 0.0, 0.0),
    )


def _safe_apply_template(creature: CreatureV2, template_name: str, sys_index: PF1SystemIndex) -> CreatureV2:
    if not template_name:
        return creature
    if sys_index.lookup_template(template_name) is None:
        return creature
    try:
        return apply_template(creature, template_name, sys_index)
    except (KeyError, ValueError):
        return creature


def _pick_bestiary_enemy(
    director: EncounterDirector,
    target_cr: float,
    biome_tags: Sequence[str],
    rng: np.random.Generator,
    *,
    exclude_names: Set[str],
    prefer_caster: bool = False,
    prefer_bruiser: bool = False,
    prefer_boss: bool = False,
) -> CreatureV2:
    clamped_cr = max(1.0, min(16.0, float(target_cr)))
    bio = set(biome_tags)
    cands = [c for c in director.pool if abs(c.cr - clamped_cr) <= 1.0 and c.name not in exclude_names]
    if not cands:
        cands = [c for c in director.pool if abs(c.cr - clamped_cr) <= 2.0]
    if not cands:
        cands = [min(director.pool, key=lambda c: abs(c.cr - clamped_cr))]

    weights = np.ones(len(cands), dtype=float)
    for i, c in enumerate(cands):
        if c.ctype in bio:
            weights[i] *= 2.8
        if prefer_caster and (c.aoes or c.controls or c.buffs or c.heals):
            weights[i] *= 3.5
        if prefer_bruiser and c.melee_single is not None and c.hp >= max(30, int(clamped_cr * 9)):
            weights[i] *= 2.4
        if prefer_boss and (c.aoes or c.controls or c.reach_sq >= 2 or c.has_grab or c.fly_sq > 0):
            weights[i] *= 2.4
        if abs(c.cr - round(clamped_cr)) < 0.1:
            weights[i] *= 1.35
    weights /= float(np.sum(weights))
    return cands[int(rng.choice(len(cands), p=weights))]


def _build_ap_day_encounter(
    slot_def: Dict[str, Any],
    *,
    effective_apl: float,
    party_size: int,
    biome_tags: Sequence[str],
    tweak: EncounterTweak,
    director: EncounterDirector,
    sys_index: PF1SystemIndex,
    rng: np.random.Generator,
    used_boss_names: Set[str],
) -> Tuple[List[CreatureV2], float]:
    """Build one AP-themed encounter slot applying any GM `EncounterTweak` levers cleanly."""
    kind = slot_def["kind"]
    slot_extra_cr = tweak.boss_cr_delta if kind == "boss_and_minions" else 0.0
    target_enc_cr = max(2.0, min(16.5, effective_apl + float(slot_def["base_cr_offset"]) + tweak.cr_delta + slot_extra_cr))
    enemies: List[CreatureV2] = []

    if kind == "scout_skirmish":
        n_foes = 3 if party_size <= 4 else (4 if party_size <= 6 else 5)
        n_foes = max(1, n_foes + tweak.minion_delta + tweak.early_minion_delta)
        # Authentic CRB p. 397 squad budget: 3 foes ~= CR-2.0, 4-5 foes ~= CR-2.5
        cr_shift = 1.5 if n_foes <= 2 else (2.0 if n_foes <= 3 else 2.5)
        base_cr = max(1.0, target_enc_cr - cr_shift)
        front = _pick_bestiary_enemy(director, base_cr, biome_tags, rng, exclude_names=set(), prefer_bruiser=True)
        supp = _pick_bestiary_enemy(director, base_cr, biome_tags, rng, exclude_names={front.name}, prefer_caster=True)
        if n_foes == 1:
            enemies = [front]
        else:
            enemies = [front] * (n_foes - 1) + [supp]
        if tweak.apply_template_name:
            enemies[0] = _safe_apply_template(enemies[0], tweak.apply_template_name, sys_index)
            if len(enemies) >= 2 and tweak.direction == "escalate":
                enemies[1] = _safe_apply_template(enemies[1], tweak.apply_template_name, sys_index)

    elif kind == "bruiser_pack":
        lead_cr = max(2.0, target_enc_cr - (1.5 if party_size >= 6 else 1.0))
        lead = _pick_bestiary_enemy(director, lead_cr, biome_tags, rng, exclude_names=set(), prefer_bruiser=True)
        if tweak.apply_template_name:
            lead = _safe_apply_template(lead, tweak.apply_template_name, sys_index)
        elif not tweak.strip_elite_templates and party_size >= 6:
            lead = _safe_apply_template(lead, "Advanced (Quick)", sys_index)
        minion_cr = max(1.0, lead_cr - 1.5)
        minion = _pick_bestiary_enemy(director, minion_cr, biome_tags, rng, exclude_names={lead.name}, prefer_bruiser=True)
        n_minions = 1 if party_size <= 3 else (2 if party_size <= 5 else 3)
        n_minions = max(0, n_minions + tweak.minion_delta + tweak.early_minion_delta)
        enemies = [lead] + [minion] * n_minions
        if tweak.add_dispel_support_caster:
            c_cr = max(2.0, target_enc_cr - 2.0)
            caster = _pick_bestiary_enemy(director, c_cr, biome_tags, rng, exclude_names={lead.name, minion.name}, prefer_caster=True)
            enemies.append(_ensure_dispel_and_control(caster, c_cr))

    elif kind == "caster_dispel_ambush":
        caster_cr = max(3.0, target_enc_cr - 0.5)
        caster = _pick_bestiary_enemy(director, caster_cr, biome_tags, rng, exclude_names=used_boss_names, prefer_caster=True)
        caster = _ensure_dispel_and_control(caster, caster_cr)
        if tweak.apply_template_name:
            caster = _safe_apply_template(caster, tweak.apply_template_name, sys_index)
        guard_cr = max(1.0, caster_cr - 1.5)
        guard = _pick_bestiary_enemy(director, guard_cr, biome_tags, rng, exclude_names={caster.name}, prefer_bruiser=True)
        n_guards = 1 if party_size <= 3 else (2 if party_size <= 5 else 3)
        n_guards = max(0, n_guards + tweak.minion_delta)
        enemies = [caster] + [guard] * n_guards
        if tweak.add_dispel_support_caster:
            caster2 = _ensure_dispel_and_control(
                _pick_bestiary_enemy(director, max(2.0, guard_cr), biome_tags, rng, exclude_names={caster.name, guard.name}, prefer_caster=True),
                max(2.0, guard_cr),
            )
            enemies.append(caster2)

    else:  # boss_and_minions
        boss_cr = max(3.0, target_enc_cr - (1.0 if party_size >= 6 else 0.5))
        boss = _pick_bestiary_enemy(director, boss_cr, biome_tags, rng, exclude_names=used_boss_names, prefer_boss=True)
        used_boss_names.add(boss.name)
        if tweak.apply_template_name:
            boss = _safe_apply_template(boss, tweak.apply_template_name, sys_index)
        elif not tweak.strip_elite_templates and party_size >= 6:
            boss = _safe_apply_template(boss, "Advanced (Quick)", sys_index)
        if boss.int_tier >= 3 and (boss.aoes or boss.controls or boss.buffs):
            boss = _ensure_dispel_and_control(boss, boss_cr)

        aide_cr = max(2.0, boss_cr - 2.0)
        aide = _pick_bestiary_enemy(director, aide_cr, biome_tags, rng, exclude_names={boss.name}, prefer_caster=True)
        n_aides = 1 if party_size <= 4 else (2 if party_size <= 6 else 3)
        n_aides = max(0, n_aides + tweak.minion_delta)
        enemies = [boss] + [aide] * n_aides
        if tweak.add_dispel_support_caster:
            disp_cr = max(3.0, boss_cr - 1.5)
            disp = _pick_bestiary_enemy(director, disp_cr, biome_tags, rng, exclude_names={boss.name, aide.name}, prefer_caster=True)
            enemies.append(_ensure_dispel_and_control(disp, disp_cr))

    return enemies, round(target_enc_cr, 1)


def _apply_long_day_buffs(units: List[UnitV2], party_level: int) -> None:
    """Pre-cast >= 40 min buffs (Mage Armor, Barkskin, Mutagen) at start of adventuring day."""
    for u in units:
        if not u.alive:
            continue
        for bidx, bspec in enumerate(u.spec.buffs):
            if bidx >= len(u.buff_uses) or u.buff_uses[bidx] <= 0:
                continue
            dur_m = bspec.duration_minutes if bspec.duration_minutes > 0.0 else infer_buff_duration_minutes(bspec.name, party_level, bspec.duration)
            if dur_m < 40.0:
                continue
            if any(ab.name == bspec.name for ab in u.active_buffs):
                continue
            u.buff_uses[bidx] -= 1
            u.active_buffs.append(
                ActiveBuff(
                    name=bspec.name,
                    ac_bonus=bspec.ac_bonus,
                    touch_ac_bonus=bspec.touch_ac_bonus,
                    atk_bonus=bspec.atk_bonus,
                    extra_attack=bspec.extra_attack,
                    concealment=bspec.concealment,
                    mirror_images=bspec.mirror_images,
                    turns_left=max(10, min(100, int(round(dur_m * 10.0)))),
                    bonus_type=bspec.bonus_type,
                    duration_minutes_left=dur_m,
                    caster_level=max(1, party_level),
                )
            )


def _apply_midday_rest_and_cache(units: List[UnitV2], core_n: int, party_level: int) -> None:
    """Apply a mid-day tactical breather + healing/scroll supply cache between Encounters 2 & 3."""
    pot_avg = 18.5 if party_level >= 9 else 12.0
    pot_name = "Scroll/Potion of Cure Serious Wounds" if party_level >= 9 else "Potion of Cure Moderate Wounds"
    for u in units[:core_n]:
        if not u.alive:
            u.hp = max(1, int(round(u.spec.hp * 0.50)))
            u.fled = False
        else:
            u.hp = min(u.spec.hp, u.hp + int(round(u.spec.hp * 0.35)))
        # Refresh 1 tactical slot per category (capped at max spec uses)
        for i, a in enumerate(u.spec.aoes):
            if i < len(u.aoe_uses) and a.uses > 0:
                u.aoe_uses[i] = min(a.uses, u.aoe_uses[i] + 1)
        for i, c in enumerate(u.spec.controls):
            if i < len(u.ctrl_uses) and c.uses > 0:
                u.ctrl_uses[i] = min(c.uses, u.ctrl_uses[i] + 1)
        for i, h in enumerate(u.spec.heals):
            if i < len(u.heal_uses) and h.uses > 0:
                u.heal_uses[i] = min(h.uses, u.heal_uses[i] + 1)
        for i, b in enumerate(u.spec.buffs):
            if i < len(u.buff_uses) and b.uses > 0:
                u.buff_uses[i] = min(b.uses, u.buff_uses[i] + 1)
        u.combat_consumables.append({"name": pot_name, "kind": "heal", "heal_avg": pot_avg, "qty": 1, "is_potion": True})


def _credit_owner_slot(uid: int, party_size: int, party_units: Sequence[UnitV2]) -> int:
    if 0 <= uid < party_size:
        return uid
    if 0 <= uid < len(party_units):
        owner = party_units[uid].spec.owner_slot_idx
        if 0 <= owner < party_size:
            return owner
    return 0


def evaluate_encounter_day(
    party: LoadedParty,
    ap_name_or_key: str,
    *,
    tweak: Optional[EncounterTweak] = None,
    n_trials: int = 8,
    seed: int = 202605,
    max_rounds_per_fight: int = 16,
    catalog: Optional[CampaignPriorsCatalog] = None,
    director: Optional[EncounterDirector] = None,
    sys_index: Optional[PF1SystemIndex] = None,
) -> Dict[str, Any]:
    """Run `n_trials` seeded 4-encounter PF1e adventuring days in live `CombatSimV2`."""
    idx = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
    enc_dir = director if director is not None else EncounterDirector(sys_index=idx)
    cat = catalog if catalog is not None else CampaignPriorsCatalog()
    off = cat.get_ap_offense_profile(ap_name_or_key, party.effective_apl)
    biome_tags = off["biome_tags"]
    active_tweak = tweak if tweak is not None else EncounterTweak(
        tweak_id="baseline", label="Baseline AP Day (Unmodified)", direction="none", complexity_cost=0.0,
        gm_instructions="Run standard 4-encounter AP adventuring day as written."
    )

    party_size = party.party_size
    labels = [m.label for m in party.members]
    all_specs = party.all_specs
    party_max_hp = float(max(1, sum(sp.hp for sp in party.core_specs)))

    days_cleared = 0
    days_tpk = 0
    total_fights = 0
    fights_won = 0
    cakewalk_fights = 0
    attrition_samples: List[float] = []
    rounds_samples: List[int] = []
    slot_stats: Dict[int, Dict[str, Any]] = {
        s["slot"]: {"slot": s["slot"], "title": s["title"], "fights": 0, "wins": 0, "cakewalks": 0, "hp_loss_sum": 0.0, "rounds_sum": 0, "cr_sum": 0.0}
        for s in ENCOUNTER_DAY_SLOTS
    }

    # Spotlight contribution accumulators per PC
    pc_damage: List[float] = [0.0 for _ in range(party_size)]
    pc_healing: List[float] = [0.0 for _ in range(party_size)]
    pc_control_score: List[float] = [0.0 for _ in range(party_size)]
    pc_control_actions: List[int] = [0 for _ in range(party_size)]
    pc_kills: List[int] = [0 for _ in range(party_size)]
    pc_kos: List[int] = [0 for _ in range(party_size)]

    for trial_i in range(n_trials):
        rng = np.random.default_rng(seed + trial_i * 7919)
        used_boss_names: Set[str] = set()

        party_units: List[UnitV2] = [
            UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
            for i, sp in enumerate(all_specs)
        ]
        # Give realistic starting healing potion per PC
        pot_avg = 18.5 if party.party_level >= 9 else 12.0
        for u in party_units[:party_size]:
            u.combat_consumables.append({"name": "Potion of Cure Wounds", "kind": "heal", "heal_avg": pot_avg, "qty": 1, "is_potion": True})
        _apply_long_day_buffs(party_units, party.party_level)

        wand_charges = 30
        day_survived = True

        for s_idx, slot_def in enumerate(ENCOUNTER_DAY_SLOTS):
            if not day_survived:
                break

            enemies, enc_cr = _build_ap_day_encounter(
                slot_def,
                effective_apl=party.effective_apl,
                party_size=party_size,
                biome_tags=biome_tags,
                tweak=active_tweak,
                director=enc_dir,
                sys_index=idx,
                rng=rng,
                used_boss_names=used_boss_names,
            )
            mean_enemy_hp = float(np.mean([e.hp for e in enemies])) if enemies else 60.0
            hp_before = float(sum(max(0, u.hp) for u in party_units[:party_size]))

            bmap = build_tactical_arena(slot_def["arena"], party_size)
            rem_fights = len(ENCOUNTER_DAY_SLOTS) - 1 - s_idx
            ctrl_party = ResourceAwareController(encounters_remaining=min(2, rem_fights))
            ctrl_enemy = V2TacticalController()

            res = run_battle_v2(
                [u.spec for u in party_units],
                enemies,
                ctrl_party,
                ctrl_enemy,
                seed=int(rng.integers(1, 10_000_000)),
                bmap=bmap,
                belief_mode0="realistic",
                belief_mode1="realistic",
                max_rounds=max_rounds_per_fight,
                record_receipts=True,
                initial_team0_units=party_units,
            )

            party_units = res["team0_final_units"]
            st = res["stats"]
            rounds = int(st.get("rounds", 1))
            won = int(res["winner"]) == 0
            hp_after = float(sum(max(0, u.hp) for u in party_units[:party_size]))

            per_u = res.get("per_unit_stats", {})
            gross_pc_dmg_taken = sum(
                float(u_st.get("damage_taken", 0))
                for uid_k, u_st in per_u.items()
                if int(u_st.get("team", -1)) == 0 and int(uid_k) < party_size
            )
            if won:
                net_loss_pct = max(0.0, min(1.0, (hp_before - hp_after) / party_max_hp))
                gross_loss_pct = max(0.0, min(1.0, gross_pc_dmg_taken / party_max_hp))
                # Gross damage taken captures real HP attrition even when healers spend combat slots to recover HP!
                hp_loss_pct = max(net_loss_pct, gross_loss_pct)
            else:
                hp_loss_pct = 1.0

            is_cakewalk = bool(won and hp_loss_pct < 0.15)
            total_fights += 1
            if won:
                fights_won += 1
            if is_cakewalk:
                cakewalk_fights += 1
            attrition_samples.append(hp_loss_pct)
            rounds_samples.append(rounds)

            ss = slot_stats[slot_def["slot"]]
            ss["fights"] += 1
            ss["wins"] += 1 if won else 0
            ss["cakewalks"] += 1 if is_cakewalk else 0
            ss["hp_loss_sum"] += hp_loss_pct
            ss["rounds_sum"] += rounds
            ss["cr_sum"] += enc_cr

            # Per-unit spotlight accounting (Damage + Healing + Control/Buff/Dispel/Maneuver)
            for uid_k, u_st in per_u.items():
                if int(u_st.get("team", -1)) != 0:
                    continue
                owner_slot = _credit_owner_slot(int(uid_k), party_size, party_units)
                pc_damage[owner_slot] += float(u_st.get("damage_dealt", 0))
                pc_healing[owner_slot] += float(u_st.get("healing_done", 0))
                pc_kills[owner_slot] += int(u_st.get("kills", 0))
                if int(uid_k) < party_size and int(u_st.get("ko_count", 0)) > 0:
                    pc_kos[owner_slot] += int(u_st.get("ko_count", 0))
                # Direct maneuvers & dispels landed
                man_disp = int(u_st.get("maneuvers_landed", 0)) + int(u_st.get("dispels_landed", 0))
                if man_disp > 0:
                    pc_control_actions[owner_slot] += man_disp
                    pc_control_score[owner_slot] += man_disp * (0.45 * mean_enemy_hp)

            # Credit tactical control / terrain / ally-buff / summon / dispel turns from DecisionReceipts
            for rec in res.get("receipts", ()):
                if int(rec.get("team", -1)) != 0:
                    continue
                act_s = str(rec.get("chosen_action", "")).lower()
                if any(k in act_s for k in ("control ", "terrain ", "summon ", "buff ", "dispel", "polymorph ")):
                    owner_slot = _credit_owner_slot(int(rec.get("actor_uid", 0)), party_size, party_units)
                    # Weight team buffs, terrain walls, and controls realistically in HP-equivalent impact
                    weight = 0.45 if any(k in act_s for k in ("control ", "terrain ", "summon ", "dispel")) else 0.36
                    pc_control_actions[owner_slot] += 1
                    pc_control_score[owner_slot] += weight * mean_enemy_hp

            if not won:
                day_survived = False
                break

            # Out-of-combat Wand of CLW top-up & dungeon travel between fights (10 min)
            if s_idx < len(ENCOUNTER_DAY_SLOTS) - 1:
                wand_used_here = 0
                for u in party_units[:party_size]:
                    if not u.alive and wand_charges >= 2:
                        u.hp = 1
                        u.fled = False
                        wand_charges -= 2
                        wand_used_here += 2
                for u in party_units[:party_size]:
                    while u.alive and u.hp < int(u.spec.hp * 0.88) and wand_charges > 0:
                        u.hp = min(u.spec.hp, u.hp + int(rng.integers(2, 10)))
                        wand_charges -= 1
                        wand_used_here += 1
                step_mins = 10.0 + rounds * 0.1 + wand_used_here * 0.1
                for u in party_units:
                    u.advance_dungeon_minutes(step_mins)

                # Optional GM dial-back: mid-day rest + scroll cache after Encounter 2
                if s_idx == 1 and active_tweak.midday_rest_and_scroll_cache:
                    _apply_midday_rest_and_cache(party_units, party_size, party.party_level)

        if day_survived:
            days_cleared += 1
        else:
            days_tpk += 1

    # Aggregate spotlight & disparity metrics
    composite_vals = [pc_damage[i] + pc_control_score[i] + 1.15 * pc_healing[i] for i in range(party_size)]
    tot_comp = float(sum(composite_vals))
    tot_dmg = float(sum(pc_damage))
    equal_share = 1.0 / float(max(1, party_size))

    spotlight_gini = round(compute_gini(composite_vals), 4)
    damage_gini = round(compute_gini(pc_damage), 4)

    member_spotlight: List[Dict[str, Any]] = []
    spotlight_hogs: List[str] = []
    sidelined_pcs: List[str] = []

    for i in range(party_size):
        c_share = (composite_vals[i] / tot_comp) if tot_comp > 0 else equal_share
        d_share = (pc_damage[i] / tot_dmg) if tot_dmg > 0 else equal_share
        status = "BALANCED"
        if c_share > max(0.38, 1.55 * equal_share):
            status = "SPOTLIGHT_HOG"
            spotlight_hogs.append(labels[i])
        elif c_share < 0.50 * equal_share:
            status = "SIDELINED"
            sidelined_pcs.append(labels[i])
        member_spotlight.append({
            "slot_idx": i,
            "label": labels[i],
            "role": party.members[i].role,
            "spotlight_share": round(c_share, 4),
            "damage_share": round(d_share, 4),
            "total_damage": int(round(pc_damage[i])),
            "total_healing": int(round(pc_healing[i])),
            "control_support_actions": pc_control_actions[i],
            "control_hp_equiv": int(round(pc_control_score[i])),
            "kills": pc_kills[i],
            "ko_count": pc_kos[i],
            "spotlight_status": status,
        })

    day_win_rate = round(days_cleared / float(max(1, n_trials)), 4)
    tpk_rate = round(days_tpk / float(max(1, n_trials)), 4)
    enc_win_rate = round(fights_won / float(max(1, total_fights)), 4)
    cakewalk_rate = round(cakewalk_fights / float(max(1, total_fights)), 4)
    mean_attrition = round(float(np.mean(attrition_samples)) if attrition_samples else 0.0, 4)
    mean_rounds = round(float(np.mean(rounds_samples)) if rounds_samples else 0.0, 2)

    per_slot_summary = []
    for s in ENCOUNTER_DAY_SLOTS:
        ss = slot_stats[s["slot"]]
        nf = max(1, ss["fights"])
        per_slot_summary.append({
            "slot": s["slot"],
            "title": s["title"],
            "mean_cr": round(ss["cr_sum"] / nf, 2),
            "fights_reached": ss["fights"],
            "win_rate": round(ss["wins"] / nf, 4),
            "cakewalk_rate": round(ss["cakewalks"] / nf, 4),
            "mean_hp_attrition_pct": round(ss["hp_loss_sum"] / nf, 4),
            "mean_rounds": round(ss["rounds_sum"] / nf, 2),
        })

    return {
        "tweak_id": active_tweak.tweak_id,
        "tweak_label": active_tweak.label,
        "n_trials": n_trials,
        "seed": seed,
        "total_encounters_simulated": total_fights,
        "win_rate": day_win_rate,
        "encounter_win_rate": enc_win_rate,
        "tpk_rate": tpk_rate,
        "cakewalk_rate": cakewalk_rate,
        "mean_hp_attrition_pct": mean_attrition,
        "mean_rounds": mean_rounds,
        "spotlight_gini": spotlight_gini,
        "damage_gini": damage_gini,
        "spotlight_hogs": spotlight_hogs,
        "sidelined_pcs": sidelined_pcs,
        "member_spotlight": member_spotlight,
        "per_encounter_slots": per_slot_summary,
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
    }


# ============================================================================
# 6. Automated Minimal GM Rebalancer & Spotlight Equalization Engine
# ============================================================================

ESCALATION_TWEAKS: Tuple[EncounterTweak, ...] = (
    EncounterTweak(
        tweak_id="reinforce_early_rooms_mook",
        label="Reinforce Early Rooms (+1 AP Mook in Scout & Bruiser Rooms)",
        direction="escalate",
        complexity_cost=0.9,
        early_minion_delta=1,
        gm_instructions="Add 1 extra AP-themed mook to Scout and Bruiser rooms to eliminate early cakewalks without spiking Boss TPK lethality.",
    ),
    EncounterTweak(
        tweak_id="add_1_mook",
        label="Add +1 AP-Themed Mook",
        direction="escalate",
        complexity_cost=1.0,
        minion_delta=1,
        gm_instructions="Add 1 extra AP-themed minion to every encounter to tighten action economy without inflating boss save DCs.",
    ),
    EncounterTweak(
        tweak_id="template_advanced",
        label="Apply Advanced (+2) Template to Leaders",
        direction="escalate",
        complexity_cost=1.2,
        apply_template_name="Advanced (Quick)",
        gm_instructions="Apply the official Advanced (Quick) simple template (+2 attack/AC/saves/DCs, +2 HP/HD) to each room's lead monster.",
    ),
    EncounterTweak(
        tweak_id="template_giant",
        label="Apply Giant (Quick) Template to Frontliners",
        direction="escalate",
        complexity_cost=1.4,
        apply_template_name="Giant (Quick)",
        gm_instructions="Apply the Giant (Quick) simple template (+1 size step, reach, Str/Con boost) to lead bruisers and bosses.",
    ),
    EncounterTweak(
        tweak_id="add_support_dispel_caster",
        label="Add Enemy Support / Dispel Caster",
        direction="escalate",
        complexity_cost=1.7,
        add_dispel_support_caster=True,
        gm_instructions="Add an AP-themed support caster with Dispel Magic / Greater Dispel Magic and Will control to Bruiser, Ambush, and Boss rooms.",
    ),
    EncounterTweak(
        tweak_id="cr_plus_1",
        label="Shift Encounter Budget CR +1",
        direction="escalate",
        complexity_cost=1.9,
        cr_delta=1.0,
        gm_instructions="Raise each encounter's target budget by +1 CR while keeping standard enemy count.",
    ),
    EncounterTweak(
        tweak_id="cr_plus_1_and_mook",
        label="Shift CR +1 and Add +1 Mook",
        direction="escalate",
        complexity_cost=2.5,
        cr_delta=1.0,
        minion_delta=1,
        gm_instructions="Raise encounter budgets by +1 CR and add +1 AP-themed mook to contest high-op or 6+ PC action economy.",
    ),
    EncounterTweak(
        tweak_id="cr_plus_2",
        label="Shift Encounter Budget CR +2",
        direction="escalate",
        complexity_cost=2.8,
        cr_delta=2.0,
        gm_instructions="Raise each encounter's target budget by +2 CR for optimized tables or large 6-8 PC rosters.",
    ),
    EncounterTweak(
        tweak_id="cr_plus_2_and_dispel_caster",
        label="Shift CR +2 + Enemy Support/Dispel Caster",
        direction="escalate",
        complexity_cost=3.4,
        cr_delta=2.0,
        add_dispel_support_caster=True,
        gm_instructions="Raise encounter budgets by +2 CR and embed a Dispel/Control support caster in key rooms to pressure buff-stacked carries.",
    ),
    EncounterTweak(
        tweak_id="cr_plus_3_advanced_caster",
        label="Shift CR +3 + Advanced Leaders + Dispel Support",
        direction="escalate",
        complexity_cost=4.2,
        cr_delta=3.0,
        apply_template_name="Advanced (Quick)",
        add_dispel_support_caster=True,
        gm_instructions="Escalate budgets by +3 CR with Advanced leaders and Dispel support casters for extreme high-op/large-party steamrolls.",
    ),
)

DIAL_BACK_TWEAKS: Tuple[EncounterTweak, ...] = (
    EncounterTweak(
        tweak_id="midday_rest_scroll_cache",
        label="Add Mid-Day Rest & Scroll/Potion Cache",
        direction="dial_back",
        complexity_cost=1.0,
        midday_rest_and_scroll_cache=True,
        gm_instructions="Insert a safe mid-day breather and supply cache (35% HP recovery, 1 refreshed slot per tier, extra Cure potion) after Encounter 2.",
    ),
    EncounterTweak(
        tweak_id="remove_1_minion",
        label="Remove -1 Minion per Multi-Foe Room",
        direction="dial_back",
        complexity_cost=1.2,
        minion_delta=-1,
        gm_instructions="Remove 1 supporting minion from multi-enemy rooms to reduce incoming flanking and focus-fire spikes.",
    ),
    EncounterTweak(
        tweak_id="strip_elite_template",
        label="Remove Elite / Advanced Templates",
        direction="dial_back",
        complexity_cost=1.3,
        strip_elite_templates=True,
        gm_instructions="Run Bruiser and Boss monsters using standard un-templated Bestiary statblocks instead of Advanced elites.",
    ),
    EncounterTweak(
        tweak_id="smooth_pacing_early_mook_trim_boss",
        label="Smooth Day Pacing (+1 Early Mook, Trim Boss CR -1)",
        direction="dial_back",
        complexity_cost=1.4,
        boss_cr_delta=-1.0,
        early_minion_delta=1,
        strip_elite_templates=True,
        gm_instructions="Eliminate bimodal pacing by reinforcing early scout/bruiser rooms (+1 mook) while trimming Boss spike by -1 CR.",
    ),
    EncounterTweak(
        tweak_id="template_young",
        label="Apply Young (Quick) Template to Leads",
        direction="dial_back",
        complexity_cost=1.5,
        apply_template_name="Young (Quick)",
        strip_elite_templates=True,
        gm_instructions="Apply the official Young (Quick) simple template (-1 CR, smaller size, lower Str/Con/AC) to Bruiser and Boss leads.",
    ),
    EncounterTweak(
        tweak_id="cr_minus_1",
        label="Shift Encounter Budget CR -1",
        direction="dial_back",
        complexity_cost=1.8,
        cr_delta=-1.0,
        gm_instructions="Lower each encounter's target budget by -1 CR across the adventuring day.",
    ),
    EncounterTweak(
        tweak_id="cr_minus_1_and_rest",
        label="Shift CR -1 + Mid-Day Rest & Scroll Cache",
        direction="dial_back",
        complexity_cost=2.5,
        cr_delta=-1.0,
        midday_rest_and_scroll_cache=True,
        gm_instructions="Lower encounter budgets by -1 CR and add a mid-day rest/supply cache between Encounters 2 and 3.",
    ),
    EncounterTweak(
        tweak_id="cr_minus_2_young_rest",
        label="Shift CR -2 + Young Leads + Mid-Day Rest",
        direction="dial_back",
        complexity_cost=3.4,
        cr_delta=-2.0,
        minion_delta=-1,
        apply_template_name="Young (Quick)",
        strip_elite_templates=True,
        midday_rest_and_scroll_cache=True,
        gm_instructions="Lower encounter budgets by -2 CR, trim 1 minion, apply Young template to leads, and add a mid-day rest cache for severely outmatched tables.",
    ),
)


def compute_zone_distance(metrics: Dict[str, Any], target: GMTargetZone) -> Tuple[float, List[str]]:
    """Compute violation distance from the Tense & Fair zone (0.0 iff every bound is satisfied)."""
    violations: List[str] = []
    dist = 0.0

    wr = float(metrics["win_rate"])
    cw = float(metrics["cakewalk_rate"])
    tpk = float(metrics["tpk_rate"])
    att = float(metrics["mean_hp_attrition_pct"])

    if wr < target.win_rate_min:
        d = target.win_rate_min - wr
        dist += 2.5 * d
        violations.append(f"win_rate {wr:.2f} < {target.win_rate_min:.2f}")
    elif wr > target.win_rate_max:
        d = wr - target.win_rate_max
        dist += 1.2 * d
        violations.append(f"win_rate {wr:.2f} > {target.win_rate_max:.2f}")

    if tpk > target.tpk_rate_max:
        d = tpk - target.tpk_rate_max
        dist += 3.0 * d
        violations.append(f"tpk_rate {tpk:.2f} > {target.tpk_rate_max:.2f}")

    if cw > target.cakewalk_rate_max:
        d = cw - target.cakewalk_rate_max
        dist += 2.0 * d
        violations.append(f"cakewalk_rate {cw:.2f} > {target.cakewalk_rate_max:.2f}")

    if att < target.mean_hp_attrition_min:
        d = target.mean_hp_attrition_min - att
        dist += 2.0 * d
        violations.append(f"mean_hp_attrition_pct {att:.2f} < {target.mean_hp_attrition_min:.2f}")
    elif att > target.mean_hp_attrition_max:
        d = att - target.mean_hp_attrition_max
        dist += 2.0 * d
        violations.append(f"mean_hp_attrition_pct {att:.2f} > {target.mean_hp_attrition_max:.2f}")

    return round(dist, 5), violations


def classify_balance_diagnosis(metrics: Dict[str, Any], target: GMTargetZone) -> str:
    """Classify baseline encounter day as TENSE_AND_FAIR, TOO_EASY_CAKEWALK, or TOO_LETHAL_TPK_RISK."""
    dist, _ = compute_zone_distance(metrics, target)
    if dist <= 1e-6:
        return "TENSE_AND_FAIR"
    tpk = float(metrics["tpk_rate"])
    wr = float(metrics["win_rate"])
    att = float(metrics["mean_hp_attrition_pct"])
    if tpk > target.tpk_rate_max or wr < target.win_rate_min or att > target.mean_hp_attrition_max:
        return "TOO_LETHAL_TPK_RISK"
    return "TOO_EASY_CAKEWALK"


def generate_spotlight_tips(
    party: LoadedParty,
    eval_metrics: Dict[str, Any],
    ap_audit: Dict[str, Any],
    target: GMTargetZone,
) -> List[str]:
    """Generate concrete PF1e GM spotlight-equalization advice when Gini disparity or carry hogging appears."""
    tips: List[str] = []
    sg = float(eval_metrics["spotlight_gini"])
    dg = float(eval_metrics["damage_gini"])
    hogs = list(eval_metrics.get("spotlight_hogs", ()))
    sidelined = list(eval_metrics.get("sidelined_pcs", ()))
    dmg_hogs = [
        m["label"]
        for m in eval_metrics.get("member_spotlight", ())
        if float(m.get("damage_share", 0.0)) >= max(0.42, 1.70 / float(max(1, party.party_size)))
    ]

    if sg <= target.spotlight_gini_max and dg <= 0.40 and not hogs and not dmg_hogs and not sidelined:
        tips.append(
            f"Spotlight distribution is healthy (composite Gini {sg:.3f} <= {target.spotlight_gini_max:.2f}, damage Gini {dg:.3f}); rotate terrain objectives so every pillar keeps contributing."
        )
        return tips

    if sg > target.spotlight_gini_max or hogs or dmg_hogs:
        top_names = hogs or dmg_hogs
        hog_str = ", ".join(top_names) if top_names else max(eval_metrics["member_spotlight"], key=lambda x: x["spotlight_share"])["label"]
        tips.append(
            f"Carry spotlight concentration detected (composite Gini {sg:.3f}, damage Gini {dg:.3f}): {hog_str} drives disproportionate encounter output. Add split-arena secondary objectives (disrupting a ritual, disabling a haunt, or holding a flanking choke) so one carry cannot solve every threat alone."
        )
        tips.append(
            f"Deploy targeted anti-carry counterplay rather than global stat inflation: pair bosses with a Dispel Magic caster (stripping Barkskin/Strong Jaw/Haste) or terrain/elevation barriers instead of boosting global monster AC/DCs that punish non-carry PCs."
        )

    if sidelined:
        for pc_name in sidelined:
            m = next((x for x in party.members if x.label == pc_name), None)
            if m is None:
                continue
            if m.role == "flanker":
                tips.append(
                    f"Elevate sidelined flanker ({pc_name}): include tight corridors, rear-line enemy casters, and non-ooze/non-elemental targets vulnerable to precision damage and flanking."
                )
            elif m.role == "controller":
                tips.append(
                    f"Elevate sidelined controller ({pc_name}): add clustered low-Will mooks, chokepoints, and non-SR humanoids/undead where walls, figments, and Will/Ref control decide the fight."
                )
            elif m.role == "support":
                tips.append(
                    f"Elevate sidelined support ({pc_name}): use AP-signature conditions ({ap_audit['ap_name']} dispels, fear, energy drain, or area attrition) that reward Channel Energy, Blessing of Fervor, and status removal."
                )
            elif m.role == "ranged":
                tips.append(
                    f"Elevate sidelined ranged PC ({pc_name}): add flying scouts, elevated snipers, or multi-lane sightlines where melee frontliners cannot immediately reach."
                )
            else:
                tips.append(
                    f"Elevate sidelined PC ({pc_name}): place a dedicated frontline bruiser or chokepoint hold tailored to their role ({m.role})."
                )

    # Tie in top AP weak-link warning if a non-carry PC is getting knocked out
    ko_pcs = [m for m in eval_metrics["member_spotlight"] if m["ko_count"] > 0]
    if ko_pcs:
        worst_ko = max(ko_pcs, key=lambda x: x["ko_count"])
        tips.append(
            f"Protect repeat-KO target ({worst_ko['label']}, {worst_ko['ko_count']} KOs across {eval_metrics['n_trials']} trials): telegraph {ap_audit['ap_name']} save/ambush hazards and seed tactical cover or a single-use ward scroll."
        )

    return tips


def tune_encounter_day(
    party: LoadedParty,
    ap_name_or_key: str,
    *,
    target_zone: Optional[GMTargetZone] = None,
    n_trials: int = 8,
    seed: int = 202605,
    max_rounds_per_fight: int = 16,
    catalog: Optional[CampaignPriorsCatalog] = None,
    director: Optional[EncounterDirector] = None,
    sys_index: Optional[PF1SystemIndex] = None,
) -> Dict[str, Any]:
    """Run full Party-Aware GM Audit + Baseline Stress Test + Automated Minimal GM Rebalancing."""
    idx = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
    enc_dir = director if director is not None else EncounterDirector(sys_index=idx)
    cat = catalog if catalog is not None else CampaignPriorsCatalog()
    target = target_zone if target_zone is not None else GMTargetZone()

    # 1. Empirical AP Threat-Vector Audit
    ap_audit = audit_party_against_ap(party, ap_name_or_key, catalog=cat)

    # 2. Live Baseline 4-Encounter Day Simulation
    baseline_tweak = EncounterTweak(
        tweak_id="baseline",
        label="Baseline AP Day (Unmodified)",
        direction="none",
        complexity_cost=0.0,
        gm_instructions="Run standard 4-encounter AP adventuring day as written.",
    )
    before_metrics = evaluate_encounter_day(
        party,
        ap_name_or_key,
        tweak=baseline_tweak,
        n_trials=n_trials,
        seed=seed,
        max_rounds_per_fight=max_rounds_per_fight,
        catalog=cat,
        director=enc_dir,
        sys_index=idx,
    )
    before_dist, before_violations = compute_zone_distance(before_metrics, target)
    diagnosis = classify_balance_diagnosis(before_metrics, target)

    # 3. Search minimal GM tweaks if baseline is outside Tense & Fair zone
    candidates_tested: List[Dict[str, Any]] = []
    chosen_tweak = baseline_tweak
    after_metrics = before_metrics
    after_dist = before_dist
    after_violations = list(before_violations)
    landed_in_target_zone = (before_dist <= 1e-6)

    if diagnosis != "TENSE_AND_FAIR":
        ladder = ESCALATION_TWEAKS if diagnosis == "TOO_EASY_CAKEWALK" else DIAL_BACK_TWEAKS
        best_tuple = (before_dist, 0.0)
        for cand in ladder:
            cand_metrics = evaluate_encounter_day(
                party,
                ap_name_or_key,
                tweak=cand,
                n_trials=n_trials,
                seed=seed,
                max_rounds_per_fight=max_rounds_per_fight,
                catalog=cat,
                director=enc_dir,
                sys_index=idx,
            )
            c_dist, c_viols = compute_zone_distance(cand_metrics, target)
            in_zone = (c_dist <= 1e-6)
            candidates_tested.append({
                "tweak_id": cand.tweak_id,
                "label": cand.label,
                "complexity_cost": cand.complexity_cost,
                "win_rate": cand_metrics["win_rate"],
                "tpk_rate": cand_metrics["tpk_rate"],
                "cakewalk_rate": cand_metrics["cakewalk_rate"],
                "mean_hp_attrition_pct": cand_metrics["mean_hp_attrition_pct"],
                "spotlight_gini": cand_metrics["spotlight_gini"],
                "zone_distance": c_dist,
                "in_target_zone": in_zone,
                "violations": c_viols,
            })

            if in_zone:
                # Ladder is ordered by ascending complexity_cost -> first hit is the minimal clean tweak!
                chosen_tweak = cand
                after_metrics = cand_metrics
                after_dist = c_dist
                after_violations = c_viols
                landed_in_target_zone = True
                break

            if (c_dist, cand.complexity_cost) < best_tuple:
                best_tuple = (c_dist, cand.complexity_cost)
                chosen_tweak = cand
                after_metrics = cand_metrics
                after_dist = c_dist
                after_violations = c_viols

    # 4. Spotlight Equalization Tips (evaluated on final tuned encounter day)
    spotlight_tips = generate_spotlight_tips(party, after_metrics, ap_audit, target)

    return {
        "schema_version": "pf1_gm_encounter_tuner_v1",
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        "ap_key": ap_audit["ap_key"],
        "ap_name": ap_audit["ap_name"],
        "target_zone": target.to_dict(),
        "party": party.summary_dict(),
        "ap_threat_audit": ap_audit,
        "diagnosis": diagnosis,
        "before": {
            "tweak": baseline_tweak.to_dict(),
            "metrics": before_metrics,
            "zone_distance": before_dist,
            "in_target_zone": (before_dist <= 1e-6),
            "violations": before_violations,
        },
        "after": {
            "tweak": chosen_tweak.to_dict(),
            "metrics": after_metrics,
            "zone_distance": after_dist,
            "in_target_zone": landed_in_target_zone,
            "violations": after_violations,
        },
        "improvement_summary": {
            "tweak_applied": chosen_tweak.tweak_id != "baseline",
            "selected_tweak_id": chosen_tweak.tweak_id,
            "selected_tweak_label": chosen_tweak.label,
            "gm_instructions": chosen_tweak.gm_instructions,
            "zone_distance_delta": round(after_dist - before_dist, 5),
            "win_rate_delta": round(after_metrics["win_rate"] - before_metrics["win_rate"], 4),
            "tpk_rate_delta": round(after_metrics["tpk_rate"] - before_metrics["tpk_rate"], 4),
            "cakewalk_rate_delta": round(after_metrics["cakewalk_rate"] - before_metrics["cakewalk_rate"], 4),
            "mean_hp_attrition_delta": round(after_metrics["mean_hp_attrition_pct"] - before_metrics["mean_hp_attrition_pct"], 4),
            "spotlight_gini_delta": round(after_metrics["spotlight_gini"] - before_metrics["spotlight_gini"], 4),
            "candidates_evaluated_count": len(candidates_tested),
        },
        "candidates_tested": candidates_tested,
        "spotlight_equalization_tips": spotlight_tips,
    }


# ============================================================================
# 7. Default 4-Table Showcase Scenarios & Markdown Report Formatter
# ============================================================================

SHOWCASE_SCENARIOS: Tuple[Dict[str, Any], ...] = (
    {
        "scenario_id": "scenario_a_balanced_std4_runelords",
        "title": "Scenario A: Balanced Standard-4 vs Rise of the Runelords",
        "ap": "rise_of_the_runelords",
        "level": 12,
        "party_name": "Balanced Standard-4 (Fighter, Unchained Rogue, Reach Cleric, Conjurer Wizard)",
        "party_spec": [
            "std_01_fighter_greatsword_2h",
            "std_10_urogue_twf_finesse",
            "std_25_cleric_reach_buffer",
            "std_19_wizard_conjurer_controller",
        ],
        "seed": 202611,
    },
    {
        "scenario_id": "scenario_b_mixed_spotlight_strange_aeons",
        "title": "Scenario B: Mixed Spotlight Table (3 Standard + Cave Ooze Druid Carry) vs Strange Aeons",
        "ap": "strange_aeons",
        "level": 12,
        "party_name": "Mixed Spotlight-4 (Invulnerable Rager, Unchained Rogue, Channel Cleric, Cave Ooze Druid Carry)",
        "party_spec": [
            "std_04_barbarian_invulnerable_rager",
            "std_10_urogue_twf_finesse",
            "std_26_cleric_caster_channeler",
            "druid12_cave_ooze_shaper",
        ],
        "seed": 202622,
    },
    {
        "scenario_id": "scenario_c_creative_illusionist_skull_shackles",
        "title": "Scenario C: Creative Illusionist Party vs Skull & Shackles",
        "ap": "skull_and_shackles",
        "level": 12,
        "party_name": "Creative Illusionist-4 (Standard Fighter, Reach Cleric, Unchained Rogue, Custom Gnome Illusionist)",
        "party_spec": [
            "std_01_fighter_greatsword_2h",
            "std_25_cleric_reach_buffer",
            "std_10_urogue_twf_finesse",
            "custom_01_gnome_illusionist_tactician",
        ],
        "seed": 202633,
    },
    {
        "scenario_id": "scenario_d_large_6pc_tyrants_grasp",
        "title": "Scenario D: Large 6-PC Table vs Tyrant's Grasp",
        "ap": "tyrants_grasp",
        "level": 12,
        "party_name": "Large Balanced-6 (Paladin, Barbarian, Unchained Rogue, Pure Archer Ranger, Channel Cleric, Conjurer Wizard)",
        "party_spec": [
            "std_05_paladin_2h_smiter",
            "std_04_barbarian_invulnerable_rager",
            "std_10_urogue_twf_finesse",
            "std_08_ranger_pure_archer",
            "std_26_cleric_caster_channeler",
            "std_19_wizard_conjurer_controller",
        ],
        "seed": 202644,
    },
)


def run_four_table_showcase(
    *,
    n_trials: int = 8,
    ruleset: str = "paizo_1pp",
) -> Dict[str, Any]:
    """Execute all 4 realistic GM tuning scenarios sharing loaded catalog/bestiary/index."""
    sys_index = PF1SystemIndex.load_or_build()
    bestiary = load_bestiary_v2()
    director = EncounterDirector(bestiary=bestiary, sys_index=sys_index)
    catalog = CampaignPriorsCatalog()
    target = GMTargetZone()

    results: List[Dict[str, Any]] = []
    for sc in SHOWCASE_SCENARIOS:
        party = load_table_party(
            sc["party_spec"],
            level=int(sc["level"]),
            ruleset=ruleset,
            party_name=sc["party_name"],
            sys_index=sys_index,
        )
        tuned = tune_encounter_day(
            party,
            sc["ap"],
            target_zone=target,
            n_trials=n_trials,
            seed=int(sc["seed"]),
            catalog=catalog,
            director=director,
            sys_index=sys_index,
        )
        results.append({
            "scenario_id": sc["scenario_id"],
            "title": sc["title"],
            "report": tuned,
        })

    return {
        "schema_version": "pf1_gm_encounter_tuner_showcase_v1",
        "original_book_verified": ORIGINAL_BOOK_VERIFIED,
        "ap_corpora_available": len(catalog.list_ap_keys()),
        "bestiary_priors_total_records": int(catalog.bestiary_priors.get("schema_inspection", {}).get("total_records", 3658)),
        "verified_builds_indexed": len(set(discover_verified_build_files().values())),
        "target_zone": target.to_dict(),
        "trials_per_evaluation": n_trials,
        "ruleset": ruleset,
        "scenarios": results,
    }


def format_showcase_markdown(showcase: Dict[str, Any]) -> str:
    """Format the 4-table showcase into clear Simplified Technical English Markdown."""
    lines: List[str] = [
        "# Party-Aware GM Encounter & Campaign Balance Tuner Showcase",
        "",
        f"- **Provenance:** `original_book_verified: false` (all priors derive from community-digitized AP statblocks, Bestiary datasets, and verified build JSONs).",
        f"- **Corpora Linked:** `{showcase['ap_corpora_available']}` Adventure Path / campaign priors, `{showcase['bestiary_priors_total_records']}` Bestiary priors, and `{showcase['verified_builds_indexed']}` verified build files.",
        f"- **Target 'Tense & Fair' Zone:** `win_rate` in `[0.70, 0.95]`, `cakewalk_rate <= 0.35`, `tpk_rate <= 0.25`, `mean_hp_attrition_pct` in `[0.20, 0.70]`, `spotlight_gini <= 0.35`.",
        f"- **Simulation Budget:** `{showcase['trials_per_evaluation']}` seeded 4-encounter adventuring days (`{showcase['trials_per_evaluation'] * 4}` live `CombatSimV2` battles per configuration).",
        "",
        "## Before vs After Tuning Summary",
        "",
        "| Scenario | AP | Diagnosis | Selected Minimal Tweak | Win Rate (B -> A) | TPK Rate (B -> A) | Cakewalk (B -> A) | HP Attrition (B -> A) | Spotlight Gini (B -> A) | Target Zone |",
        "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for item in showcase["scenarios"]:
        rep = item["report"]
        bm = rep["before"]["metrics"]
        am = rep["after"]["metrics"]
        zone_ok = "IN ZONE" if rep["after"]["in_target_zone"] else f"DIST {rep['after']['zone_distance']:.3f}"
        lines.append(
            f"| {item['title']} | {rep['ap_name']} | `{rep['diagnosis']}` | {rep['after']['tweak']['label']} "
            f"| {bm['win_rate']*100:.0f}% -> {am['win_rate']*100:.0f}% "
            f"| {bm['tpk_rate']*100:.0f}% -> {am['tpk_rate']*100:.0f}% "
            f"| {bm['cakewalk_rate']*100:.0f}% -> {am['cakewalk_rate']*100:.0f}% "
            f"| {bm['mean_hp_attrition_pct']*100:.1f}% -> {am['mean_hp_attrition_pct']*100:.1f}% "
            f"| {bm['spotlight_gini']:.3f} -> {am['spotlight_gini']:.3f} "
            f"| {zone_ok} |"
        )

    lines.append("")

    for item in showcase["scenarios"]:
        rep = item["report"]
        audit = rep["ap_threat_audit"]
        bench = audit["ap_offense_benchmarks"]
        bm = rep["before"]["metrics"]
        am = rep["after"]["metrics"]

        lines.extend([
            f"## {item['title']}",
            "",
            f"- **Party:** {rep['party']['party_name']} (`{rep['party']['party_size']}` PCs, Lv `{rep['party']['party_level']}`, Effective APL `{rep['party']['effective_apl']:.1f}`, Role Coverage `{rep['party']['role_balance_score']*100:.0f}%`).",
            f"- **AP Benchmarks ({rep['ap_name']}, CR {bench['cr_window'][0]:.0f}–{bench['cr_window'][1]:.0f}):** Mean Attack `+{bench['attack_bonus_mean']:.1f}`, Touch `+{bench['touch_attack_mean']:.1f}`, Fort DC `{bench['fort_dc_mean']:.1f}`, Ref DC `{bench['ref_dc_mean']:.1f}`, Will DC `{bench['will_dc_mean']:.1f}`, SR prevalence `{bench['sr_prevalence']*100:.1f}%` (mean SR `{bench['band_enemy_sr_mean']:.1f}`).",
            f"- **Baseline Diagnosis:** `{rep['diagnosis']}` (`zone_distance = {rep['before']['zone_distance']:.4f}`).",
            f"- **Recommended Minimal GM Tweak:** **{rep['after']['tweak']['label']}** (`{rep['after']['tweak']['tweak_id']}`, cost `{rep['after']['tweak']['complexity_cost']}`). {rep['after']['tweak']['gm_instructions']}",
            f"- **Post-Tweak Status:** `{'IN TARGET ZONE' if rep['after']['in_target_zone'] else 'IMPROVED (DIST ' + str(rep['after']['zone_distance']) + ')'}` — Win `{bm['win_rate']*100:.0f}% -> {am['win_rate']*100:.0f}%`, TPK `{bm['tpk_rate']*100:.0f}% -> {am['tpk_rate']*100:.0f}%`, Cakewalk `{bm['cakewalk_rate']*100:.0f}% -> {am['cakewalk_rate']*100:.0f}%`, HP Attrition `{bm['mean_hp_attrition_pct']*100:.1f}% -> {am['mean_hp_attrition_pct']*100:.1f}%`, Mean Rounds `{bm['mean_rounds']:.1f} -> {am['mean_rounds']:.1f}`.",
            "",
            "### Party Threat-Vector Audit",
            "",
            "| PC | Role | HP | Eff AC / Touch | Fort / Ref / Will Fail % | Primary / Touch Hit % | SR Bypass % |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
        ])
        for ma in audit["member_audits"]:
            sr_txt = f"{ma['sr_bypass_rate']*100:.0f}%" if ma["sr_bypass_rate"] is not None else "N/A"
            lines.append(
                f"| {ma['label']} | {ma['role']} | {ma['hp']} | {ma['ac_effective']} / {ma['touch_ac']} "
                f"| {ma['fort_fail_rate']*100:.0f}% / {ma['ref_fail_rate']*100:.0f}% / {ma['will_fail_rate']*100:.0f}% "
                f"| {ma['primary_ac_hit_rate']*100:.0f}% / {ma['touch_ac_hit_rate']*100:.0f}% | {sr_txt} |"
            )

        lines.append("")
        if audit["weak_link_flags"]:
            lines.append("**Weak-Link Flags:**")
            for fl in audit["weak_link_flags"][:6]:
                lines.append(f"- `[{fl['severity']}]` {fl['message']}")
            lines.append("")

        lines.extend([
            "### Spotlight Share (Post-Tuning)",
            "",
            "| PC | Role | Composite Share | Damage Share | Total Dmg | Total Heal | Control/Buff Actions | KOs | Status |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ])
        for ms in am["member_spotlight"]:
            lines.append(
                f"| {ms['label']} | {ms['role']} | {ms['spotlight_share']*100:.1f}% | {ms['damage_share']*100:.1f}% "
                f"| {ms['total_damage']} | {ms['total_healing']} | {ms['control_support_actions']} | {ms['ko_count']} | `{ms['spotlight_status']}` |"
            )

        lines.append("")
        if rep["spotlight_equalization_tips"]:
            lines.append("**Spotlight Equalization Tips:**")
            for tip in rep["spotlight_equalization_tips"]:
                lines.append(f"- {tip}")
            lines.append("")

        if rep["candidates_tested"]:
            lines.append("**Candidate Tweaks Tested:**")
            for ct in rep["candidates_tested"]:
                tag = "SELECTED/IN-ZONE" if ct["in_target_zone"] else f"dist={ct['zone_distance']:.3f}"
                lines.append(
                    f"- `{ct['tweak_id']}` (cost {ct['complexity_cost']}): Win `{ct['win_rate']*100:.0f}%`, "
                    f"TPK `{ct['tpk_rate']*100:.0f}%`, Cakewalk `{ct['cakewalk_rate']*100:.0f}%`, "
                    f"Attrition `{ct['mean_hp_attrition_pct']*100:.1f}%` ({tag})."
                )
            lines.append("")

    return "\n".join(lines).strip() + "\n"
