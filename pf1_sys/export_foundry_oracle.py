"""Export verified Z3 + Lean 4 build inventory and negative traps as a JSON proof oracle
for live Foundry VTT v14 validation (`tools/foundry-harness/oracle-validator.mjs`).

Usage:
  export PATH="$HOME/.elan/bin:$PATH"
  PYTHONPATH=. .venv/bin/python pf1_sys/export_foundry_oracle.py
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import pathlib
import re
import sys
from typing import Any, Dict, List, Optional

from pf1_sys.build_inventory import (
    ENTRIES_DIR,
    ROOT,
    _ensure_lean_path,
    _git_head_short,
    verify_entry,
)
from pf1_sys.z3_legality_prover import (
    BuildSpec,
    MetamagicClaim,
    PF1Catalog,
    verify_build_z3,
)

DEFAULT_OUT = ROOT / "out" / "foundry_proof_oracle.json"
PF1E_NEXT_MIRROR = pathlib.Path("/Users/taylor/Projects/pf1e-next/tools/foundry-harness/proof-oracle.json")

ABILITIES = ("str", "dex", "con", "int", "wis", "cha")


def _ability_mod(score: int) -> int:
    return math.floor((score - 10) / 2)


def _compute_final_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = {ab: int(entry["base_abilities"].get(ab, 10)) for ab in ABILITIES}
    bumps = entry.get("level_up_bumps") or {}
    for _, ab in bumps.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += 1
    gear = entry.get("gear_ability_bonuses") or {}
    for ab, val in gear.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += int(val)
    inherent = entry.get("inherent_bonuses") or {}
    for ab, val in inherent.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += int(val)
    return base


def _compute_pre_gear_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = {ab: int(entry["base_abilities"].get(ab, 10)) for ab in ABILITIES}
    bumps = entry.get("level_up_bumps") or {}
    for _, ab in bumps.items():
        ab_key = str(ab).strip().lower()
        if ab_key in base:
            base[ab_key] += 1
    return base


def _extract_cloak_resistance(items: List[Dict[str, Any]]) -> int:
    best = 0
    for it in items:
        name = str(it.get("name") or "")
        m = re.search(r"cloak of resistance\s*\+(\d+)", name, re.I)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _extract_ring_deflection(items: List[Dict[str, Any]]) -> int:
    best = 0
    for it in items:
        name = str(it.get("name") or "")
        m = re.search(r"ring of protection\s*\+(\d+)", name, re.I)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _extract_amulet_na(items: List[Dict[str, Any]]) -> int:
    best = 0
    for it in items:
        name = str(it.get("name") or "")
        m = re.search(r"amulet of natural armor\s*\+(\d+)", name, re.I)
        if m:
            best = max(best, int(m.group(1)))
    return best


def _foundry_ruleset(ruleset: str) -> str:
    return "eitr_2021" if ruleset == "elephant_in_the_room_2021" else "paizo_1pp"


def _build_negative_traps(cat: PF1Catalog) -> List[Dict[str, Any]]:
    """Run live Z3 verification on formal negative traps and bundle runtime engine traps."""
    traps: List[Dict[str, Any]] = []

    def add_z3_trap(
        trap_id: str,
        title: str,
        foundry_check: str,
        spec: BuildSpec,
        expected_axiom_substr: Optional[str] = None,
    ) -> None:
        res = verify_build_z3(spec, cat, check_lean=False)
        status = res.get("status")
        if status != "PROVEN_ILLEGAL_UNSAT":
            raise RuntimeError(
                f"Negative Z3 trap {trap_id} expected PROVEN_ILLEGAL_UNSAT, got {status!r} ({res})"
            )
        unsat = list(res.get("unsat_axioms") or [])
        if expected_axiom_substr and not any(expected_axiom_substr.lower() in ax.lower() for ax in unsat):
            raise RuntimeError(
                f"Negative Z3 trap {trap_id} unsat_axioms={unsat} missing expected {expected_axiom_substr!r}"
            )
        traps.append(
            {
                "trap_id": trap_id,
                "title": title,
                "oracle_kind": "z3_unsat",
                "z3_status": status,
                "unsat_axioms": unsat,
                "foundry_check": foundry_check,
            }
        )

    # 1. Cave Druid delays Wild Shape L4 -> L6; Natural Spell at L5 is illegal
    add_z3_trap(
        "trap_cave_druid_l5_natural_spell",
        "Cave Druid L5 Natural Spell blocked (Wild Shape delayed to L6)",
        "builder_cave_druid_l5_blocked_l6_legal",
        BuildSpec(
            name="Trap Cave Druid L5 Natural Spell",
            level=5,
            class_levels={"class:druid": 5},
            archetypes=["Cave Druid"],
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 14, "int": 10, "wis": 16, "cha": 8},
            feats=["Natural Spell"],
            pinned_feat_levels={"Natural Spell": 5},
        ),
    )

    # 2. Metamagic total effective slot > 9th is illegal
    add_z3_trap(
        "trap_metamagic_exceeds_9th_slot",
        "Fireball + Empower + Maximize + Quicken = 12th slot exceeds 9th-level cap",
        "metamagic_slot_over_9_blocked",
        BuildSpec(
            name="Trap Metamagic Over 9",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Empower Spell", "Maximize Spell", "Quicken Spell"],
                    metamagic_adjustments=[2, 3, 4],
                    reducer_total=0,
                    claimed_effective_slot=12,
                )
            ],
        ),
    )

    # 3. Metamagic reducers cannot drop a spell below its original spell level
    add_z3_trap(
        "trap_metamagic_below_original_level",
        "Magical Lineage + Wayang Spellhunter cannot reduce Fireball below 3rd level",
        "metamagic_floor_original_level",
        BuildSpec(
            name="Trap Metamagic Below Original",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            race="Human",
            base_abilities={"str": 8, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            traits=["Magical Lineage", "Wayang Spellhunter"],
            feats=["Still Spell"],
            metamagic_claims=[
                MetamagicClaim(
                    class_id="class:wizard",
                    spell_name="Fireball",
                    original_level=3,
                    metamagic_feats=["Still Spell"],
                    metamagic_adjustments=[1],
                    reducer_total=2,
                    claimed_effective_slot=2,
                )
            ],
        ),
    )

    # 4. Greater Weapon Focus requires Fighter level 8th (Wizard 12 is illegal)
    add_z3_trap(
        "trap_greater_weapon_focus_non_fighter",
        "Greater Weapon Focus blocked on Wizard 12 (missing Fighter level 8th)",
        "z3_only_prover_verified",
        BuildSpec(
            name="Trap Greater Weapon Focus Wizard",
            level=12,
            class_levels={"class:wizard": 12},
            alignment="N",
            race="Human",
            base_abilities={"str": 10, "dex": 14, "con": 14, "int": 18, "wis": 10, "cha": 10},
            feats=["Weapon Focus", "Greater Weapon Focus"],
            pinned_feat_levels={"Weapon Focus": 3, "Greater Weapon Focus": 9},
        ),
    )

    # 5. Power Attack requires BAB +1 (Wizard 1 has BAB 0)
    add_z3_trap(
        "trap_power_attack_bab0",
        "Power Attack blocked at BAB +0 (Wizard 1)",
        "builder_power_attack_bab0_blocked",
        BuildSpec(
            name="Trap Power Attack BAB 0",
            level=1,
            class_levels={"class:wizard": 1},
            alignment="N",
            race="Human",
            base_abilities={"str": 14, "dex": 12, "con": 12, "int": 16, "wis": 10, "cha": 8},
            feats=["Power Attack"],
            pinned_feat_levels={"Power Attack": 1},
        ),
    )

    # 6. Paladin requires Lawful Good alignment
    add_z3_trap(
        "trap_alignment_paladin_chaotic",
        "Paladin alignment restriction rejects Chaotic Evil",
        "z3_only_prover_verified",
        BuildSpec(
            name="Trap Chaotic Paladin",
            level=1,
            class_levels={"class:paladin": 1},
            alignment="CE",
            race="Human",
            base_abilities={"str": 16, "dex": 12, "con": 14, "int": 10, "wis": 10, "cha": 14},
            feats=[],
        ),
    )

    # 7. Precise Shot requires Point-Blank Shot in Paizo 1PP (unlike EitR 2021!)
    add_z3_trap(
        "trap_precise_shot_without_pbs_1pp",
        "Precise Shot without Point-Blank Shot is illegal in Paizo 1PP (legal in EitR 2021)",
        "eitr_vs_1pp_precise_shot_contrast",
        BuildSpec(
            name="Trap Precise Shot 1PP",
            level=1,
            class_levels={"class:fighter": 1},
            alignment="N",
            race="Human",
            base_abilities={"str": 12, "dex": 16, "con": 14, "int": 10, "wis": 10, "cha": 10},
            feats=["Precise Shot"],
            pinned_feat_levels={"Precise Shot": 1},
            use_elephant_in_the_room=False,
        ),
    )

    # 8-15. Runtime Foundry combat / stacking / metamagic / archetype / DR law traps
    runtime_traps = [
        {
            "trap_id": "trap_multiple_metamagic_rods",
            "title": "CRB p. 542 forbids applying two Metamagic Rods to one spell",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "metamagic_multiple_rods_forbidden",
        },
        {
            "trap_id": "trap_same_type_bonus_stacking",
            "title": "Two enhancement bonuses (+4 and +2) keep only +4 and shadow +2",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "bonus_ledger_same_type_non_stacking",
        },
        {
            "trap_id": "trap_faq2015_double_ability_addition",
            "title": "Paizo 2015 FAQ forbids adding the same ability score twice as untyped bonus",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "bonus_ledger_faq2015_same_ability",
        },
        {
            "trap_id": "trap_plus4_non_adamantine_vs_hardness",
            "title": "+4 steel weapon bypasses DR/adamantine but NOT Hardness 10",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "hardness_requires_actual_adamantine",
        },
        {
            "trap_id": "trap_archetype_feature_collision",
            "title": "Two archetypes replacing the same class feature trigger a hard conflict",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "archetype_replace_conflict",
        },
        {
            "trap_id": "trap_non_magical_vs_incorporeal",
            "title": "Incorporeal targets take 0 from non-magical weapons, 50% from +1, 100% from Ghost Touch",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "incorporeal_0_50_100_parity",
        },
        {
            "trap_id": "trap_er_before_vulnerability",
            "title": "Energy Resistance applies BEFORE Vulnerability (+50%): 20 fire vs ER 10 + vuln = 15",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "er_before_vulnerability_15",
        },
        {
            "trap_id": "trap_light_weapon_no_15x_2h",
            "title": "CRB p. 141: Light weapons do not gain 1.5x Str damage when held two-handed",
            "oracle_kind": "foundry_runtime_law",
            "foundry_check": "light_weapon_2h_str_cap",
        },
    ]
    traps.extend(runtime_traps)
    return traps


def export_oracle(out_path: pathlib.Path = DEFAULT_OUT, mirror_path: Optional[pathlib.Path] = PF1E_NEXT_MIRROR) -> Dict[str, Any]:
    _ensure_lean_path()
    cat = PF1Catalog()
    entry_paths = sorted(ENTRIES_DIR.glob("*.json"))
    if not entry_paths:
        raise RuntimeError(f"No build entries found in {ENTRIES_DIR}")

    exported_builds: List[Dict[str, Any]] = []
    for ep in entry_paths:
        entry = json.loads(ep.read_text(encoding="utf-8"))
        ver = verify_entry(entry, cat, check_lean=True)
        if ver["z3_status"] != "PROVEN_LEGAL" or not ver["lean_kernel_verified"]:
            raise RuntimeError(
                f"Build {entry['build_id']} failed formal verification: z3={ver['z3_status']}, lean={ver['lean_kernel_verified']}, err={ver.get('lean_error')}"
            )

        final_abilities = _compute_final_abilities(entry)
        pre_gear_abilities = _compute_pre_gear_abilities(entry)
        ability_mods = {ab: _ability_mod(sc) for ab, sc in final_abilities.items()}
        base_saves = {k: int(v) for k, v in (ver["computed_saves"] or {}).items()}
        cloak_res = _extract_cloak_resistance(entry.get("items") or [])
        ring_def = _extract_ring_deflection(entry.get("items") or [])
        amulet_na = _extract_amulet_na(entry.get("items") or [])

        # Compute baseline total saves from base + ability mod + Cloak of Resistance
        # (noting Paladin 2 Divine Grace / Indomitable Faith / Sacred Tattoo + Fate's Favored explicitly!)
        traits_lower = {str(t).strip().lower() for t in (entry.get("traits") or [])}
        alt_traits_lower = {str(t).strip().lower() for t in (entry.get("alternate_racial_traits") or [])}
        paladin_lvl = int(entry["class_levels"].get("class:paladin", 0))
        divine_grace = max(0, ability_mods["cha"]) if paladin_lvl >= 2 else 0
        indomitable_faith = 1 if "indomitable faith" in traits_lower else 0
        luck_saves = (2 if "fate's favored" in traits_lower else 1) if "sacred tattoo" in alt_traits_lower else 0

        expected_total_saves = {
            "fort": base_saves["fort"] + ability_mods["con"] + cloak_res + divine_grace + luck_saves,
            "ref": base_saves["ref"] + ability_mods["dex"] + cloak_res + divine_grace + luck_saves,
            "will": base_saves["will"] + ability_mods["wis"] + cloak_res + divine_grace + luck_saves + indomitable_faith,
        }

        exported_builds.append(
            {
                "build_id": entry["build_id"],
                "name": entry["name"],
                "category": entry["category"],
                "role": entry["role"],
                "ruleset": ver["ruleset"],
                "foundry_ruleset": _foundry_ruleset(ver["ruleset"]),
                "level": int(entry["level"]),
                "race": entry["race"],
                "alignment": entry["alignment"],
                "class_levels": entry["class_levels"],
                "class_progression": entry.get("class_progression"),
                "archetypes": list(entry.get("archetypes") or []),
                "alternate_racial_traits": list(entry.get("alternate_racial_traits") or []),
                "base_abilities": entry["base_abilities"],
                "racial_ability_bonuses": entry.get("racial_ability_bonuses") or {},
                "level_up_bumps": entry.get("level_up_bumps") or {},
                "gear_ability_bonuses": entry.get("gear_ability_bonuses") or {},
                "inherent_bonuses": entry.get("inherent_bonuses") or {},
                "traits": list(entry.get("traits") or []),
                "feats_by_level": entry.get("feats_by_level") or [],
                "skill_ranks": entry.get("skill_ranks") or {},
                "items": entry.get("items") or [],
                "metamagic_claims": entry.get("metamagic_claims") or [],
                "expected": {
                    "z3_status": ver["z3_status"],
                    "lean_kernel_verified": ver["lean_kernel_verified"],
                    "pre_gear_abilities": pre_gear_abilities,
                    "final_abilities": final_abilities,
                    "ability_mods": ability_mods,
                    "bab": int(ver["computed_bab"]),
                    "base_saves": base_saves,
                    "cloak_resistance": cloak_res,
                    "ring_deflection": ring_def,
                    "amulet_natural_armor": amulet_na,
                    "divine_grace": divine_grace,
                    "indomitable_faith": indomitable_faith,
                    "luck_saves": luck_saves,
                    "total_saves": expected_total_saves,
                    "total_cost_gp": int(ver["total_cost_gp"]),
                    "wbl_cap_gp": int(ver["wbl_cap_gp"]),
                    "point_buy_verified": ver["point_buy_verified"],
                },
            }
        )

    negative_traps = _build_negative_traps(cat)
    payload = {
        "schema_version": "1.0.0",
        "generated_at_utc": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "prover_commit": _git_head_short(),
        "original_book_verified": False,
        "build_count": len(exported_builds),
        "negative_trap_count": len(negative_traps),
        "builds": exported_builds,
        "negative_traps": negative_traps,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2) + "\n"
    out_path.write_text(text, encoding="utf-8")
    if mirror_path is not None and mirror_path.parent.exists():
        mirror_path.write_text(text, encoding="utf-8")
    return payload


if __name__ == "__main__":
    data = export_oracle()
    print(
        f"Exported {data['build_count']} Z3+Lean verified builds and {data['negative_trap_count']} negative traps "
        f"-> {DEFAULT_OUT} (mirrored to {PF1E_NEXT_MIRROR})"
    )
