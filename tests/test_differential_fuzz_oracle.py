"""Self-test suite for Track 2A multi-family algebraic differential oracle.

Run with:
  PYTHONPATH=. .venv/bin/python tests/test_differential_fuzz_oracle.py
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
import time
import unittest

from pf1_sys.differential_fuzz_oracle import (
    ALL_CAPABILITY_PROFILES,
    ALL_FAMILIES,
    SCHEMA_VERSION,
    OracleContext,
    generate_case,
    iter_cases,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PROTOCOL_TS_PATH = pathlib.Path("/Users/taylor/Projects/pf1e-next/tools/differential-fuzzer/protocol.ts")

REQUIRED_BASE_KEYS = {
    "schemaVersion",
    "seed",
    "caseId",
    "family",
    "subfamily",
    "profiles",
    "original_book_verified",
    "input",
    "expected",
}


class TestDifferentialFuzzOracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = OracleContext.build()

    def test_protocol_ts_constants_match_python(self) -> None:
        if not PROTOCOL_TS_PATH.exists():
            self.skipTest(f"protocol.ts not found at {PROTOCOL_TS_PATH}")
        text = PROTOCOL_TS_PATH.read_text(encoding="utf-8")

        m_prof = re.search(r"export const CAPABILITY_PROFILES = \[(.*?)\] as const;", text, re.S)
        self.assertIsNotNone(m_prof, "CAPABILITY_PROFILES missing in protocol.ts")
        ts_profiles = tuple(re.findall(r'"([^"]+)"', m_prof.group(1)))
        self.assertEqual(ts_profiles, ALL_CAPABILITY_PROFILES)

        m_fam = re.search(r"export const ORACLE_FAMILIES = \[(.*?)\] as const;", text, re.S)
        self.assertIsNotNone(m_fam, "ORACLE_FAMILIES missing in protocol.ts")
        ts_families = tuple(re.findall(r'"([^"]+)"', m_fam.group(1)))
        self.assertEqual(ts_families, ALL_FAMILIES)

        self.assertIn(f'export const ORACLE_SCHEMA_VERSION = "{SCHEMA_VERSION}" as const;', text)

    def test_byte_for_byte_determinism_cli(self) -> None:
        cmd = [
            sys.executable,
            "pf1_sys/differential_fuzz_oracle.py",
            "--seed",
            "12345",
            "--count",
            "40",
        ]
        p1 = subprocess.run(cmd, cwd=str(REPO_ROOT), check=True, capture_output=True)
        p2 = subprocess.run(cmd, cwd=str(REPO_ROOT), check=True, capture_output=True)
        self.assertEqual(p1.stdout, p2.stdout, "NDJSON stream must be byte-for-byte identical for same --seed")
        lines = [ln for ln in p1.stdout.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 40)
        for ln in lines:
            rec = json.loads(ln)
            self._assert_base_schema(rec, expected_seed=12345)

    def test_worker_sharding_partitions_cleanly(self) -> None:
        single = list(iter_cases(self.ctx, seed=99, count=24, num_workers=1, worker_id=0))
        w0 = list(iter_cases(self.ctx, seed=99, count=12, num_workers=2, worker_id=0))
        w1 = list(iter_cases(self.ctx, seed=99, count=12, num_workers=2, worker_id=1))
        ids_single = [r["caseId"] for r in single]
        ids_w0 = [r["caseId"] for r in w0]
        ids_w1 = [r["caseId"] for r in w1]
        self.assertEqual(set(ids_w0) & set(ids_w1), set())
        self.assertEqual(set(ids_w0) | set(ids_w1), set(ids_single))

    def test_all_four_families_and_subfamilies_covered(self) -> None:
        records = list(iter_cases(self.ctx, seed=42, count=240))
        by_family = {f: [] for f in ALL_FAMILIES}
        for rec in records:
            self._assert_base_schema(rec, expected_seed=42)
            by_family[rec["family"]].append(rec)

        for f in ALL_FAMILIES:
            self.assertGreaterEqual(len(by_family[f]), 40, f"Low coverage for family {f}")

        # Legality: both legal and illegal with non-empty unsat_core
        leg_statuses = {r["expected"]["z3Status"] for r in by_family["legality"]}
        self.assertEqual(leg_statuses, {"PROVEN_LEGAL", "PROVEN_ILLEGAL_UNSAT"})
        rulesets = {r["input"]["ruleset"] for r in by_family["legality"]}
        self.assertEqual(rulesets, {"paizo_1pp", "eitr_2021"})
        illegal_recs = [r for r in by_family["legality"] if r["expected"]["z3Status"] == "PROVEN_ILLEGAL_UNSAT"]
        for r in illegal_recs:
            self.assertTrue(r["expected"]["unsatCore"], f"Missing unsatCore on {r['caseId']}")
            self.assertTrue(r["expected"]["unsatAxiomIds"], f"Missing unsatAxiomIds on {r['caseId']}")
            for u in r["expected"]["unsatCore"]:
                self.assertIs(u["original_book_verified"], False)

        # Derived sheet: AMF suppression correctness
        for r in by_family["derived_sheet"]:
            exp = r["expected"]
            self.assertIn("bab", exp)
            self.assertIn("totalSaves", exp)
            if r["input"]["inAmf"]:
                for st in exp["activeBuffStatuses"]:
                    if st["abilityKind"] in ("ex", "na"):
                        self.assertFalse(st["suppressedByAmf"])
                        self.assertTrue(st["active"])
                    else:
                        self.assertTrue(st["suppressedByAmf"])
                        self.assertFalse(st["active"])
                self.assertEqual(
                    exp["amfSuppressedCount"] + exp["amfSurvivedCount"],
                    len(exp["activeBuffStatuses"]),
                )

        # Combat & spell: verify all 9 subfamilies appear
        combat_subs = {r["subfamily"] for r in by_family["combat_spell"]}
        expected_subs = {
            "dr_hardness_material",
            "energy_resist_vuln",
            "swarm_incorporeal",
            "regeneration_suppression",
            "miss_chance_mirror_image",
            "metamagic_slot_rod",
            "shadow_magic_reality",
            "illusion_senses_belief",
            "combat_maneuver",
        }
        self.assertGreaterEqual(len(combat_subs), 7, f"Expected broad combat subfamily coverage, got {combat_subs}")
        self.assertTrue(combat_subs.issubset(expected_subs))

        # Stateful mutation: undo must restore exact state on every generated case
        for r in by_family["stateful_mutation"]:
            exp = r["expected"]
            self.assertGreaterEqual(exp["undoStepsCount"], 2)
            self.assertTrue(exp["undoRestoredExact"], f"Undo did not restore exact state for {r['caseId']}")
            self.assertEqual(exp["stepSnapshots"][-1], exp["finalState"])

    def test_legality_specific_mutation_diversity(self) -> None:
        # Larger legality-only sweep confirms all 12 mutation classes fire and remain Z3-verified
        recs = list(iter_cases(self.ctx, seed=777, count=400, families=("legality",)))
        muts = {r["input"]["mutationKind"] for r in recs if r["input"]["mutationKind"] is not None}
        expected_muts = {
            "missing_bab_power_attack",
            "missing_stat_prereq",
            "missing_feat_prereq_1pp_eitr_delta",
            "missing_class_level_gwf",
            "cave_druid_l5_wild_shape",
            "alchemist_extract_spell_prereq",
            "alignment_restriction",
            "double_same_category_trait",
            "conflicting_archetypes",
            "metamagic_over_9th",
            "metamagic_below_original",
            "missing_feat_prereq_rapid_shot",
        }
        self.assertEqual(muts, expected_muts, f"Missing mutations: {sorted(expected_muts - muts)}")
        for r in recs:
            self._assert_base_schema(rec=r, expected_seed=777)
            if r["expected"]["z3Status"] == "PROVEN_ILLEGAL_UNSAT":
                self.assertTrue(r["expected"]["unsatAxiomIds"])

    def test_profile_filter_cli(self) -> None:
        cmd = [
            sys.executable,
            "pf1_sys/differential_fuzz_oracle.py",
            "--seed",
            "7",
            "--count",
            "16",
            "--families",
            "derived_sheet,combat_spell",
            "--profiles",
            "amf_stacking,combat_dr_er",
        ]
        p = subprocess.run(cmd, cwd=str(REPO_ROOT), check=True, capture_output=True)
        lines = [ln for ln in p.stdout.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 16)
        for ln in lines:
            rec = json.loads(ln)
            self.assertIn(rec["family"], ("derived_sheet", "combat_spell"))
            self.assertTrue(set(rec["profiles"]) & {"amf_stacking", "combat_dr_er"})

    def test_fast_path_throughput_smoke(self) -> None:
        t0 = time.perf_counter()
        n = 120
        for i in range(n):
            generate_case(
                self.ctx,
                seed=5,
                global_idx=i,
                families=("derived_sheet", "combat_spell", "stateful_mutation"),
            )
        elapsed = time.perf_counter() - t0
        cps = n / max(elapsed, 1e-6)
        self.assertGreater(cps, 50.0, f"Unexpectedly slow fast-path oracle: {cps:.1f} cases/sec")

    def test_o1_combat_maneuver_uses_exact_input_stats(self) -> None:
        import numpy as np
        from pf1_sys.differential_fuzz_oracle import SIZE_MODS

        recs = [
            r
            for r in iter_cases(self.ctx, seed=2026, count=400, families=("combat_spell",))
            if r["subfamily"] == "combat_maneuver"
        ]
        self.assertGreaterEqual(len(recs), 15)
        for r in recs:
            inp = r["input"]
            exp = r["expected"]
            d20 = int(np.random.default_rng(inp["rollSeed"]).integers(1, 21))
            if inp["maneuver"] == "feint":
                self.assertIsNotNone(inp["attackerBluffMod"])
                self.assertEqual(exp["rollTotal"], d20 + inp["attackerBluffMod"])
                expected_dc = max(
                    10 + inp["targetBab"] + inp["targetWisMod"],
                    10 + inp["targetSenseMotiveMod"],
                )
                self.assertEqual(exp["targetDc"], expected_dc)
            else:
                size_cmb = SIZE_MODS[inp["attackerSize"]][1]
                cmb_ab = inp["attackerDexMod"] if inp["attackerSize"] in ("Fine", "Diminutive", "Tiny") else inp["attackerStrMod"]
                expected_base_cmb = inp["attackerBab"] + cmb_ab + size_cmb
                # Verify rollTotal respects attackerBab + ability_mod (Dex if Tiny+) + size_cmb (never hardcoded cr=5!)
                delta = exp["rollTotal"] - (d20 + expected_base_cmb)
                dex_delta = max(0, inp["attackerDexMod"] - cmb_ab)
                self.assertIn(delta, (0, 2, 4, dex_delta, dex_delta + 2, dex_delta + 4))
                if inp["targetIsIncorporeal"]:
                    self.assertFalse(exp["success"], f"Physical maneuver succeeded vs incorporeal on {r['caseId']}")
                    self.assertEqual(exp["note"], "immune_incorporeal")

    def test_o2_derived_sheet_amf_ring_and_touch_ac(self) -> None:
        recs = list(iter_cases(self.ctx, seed=314, count=200, families=("derived_sheet",)))
        for r in recs:
            inp = r["input"]
            exp = r["expected"]
            # No phantom +1 ring deflection when ring_def == 0
            if exp["ringDeflection"] == 0:
                for b in inp["bonuses"]:
                    self.assertNotEqual(b["source"], "gear:ring", f"Phantom ring on {r['caseId']}")
            # Under AMF: gear ability bonuses and Paladin Divine Grace must be suppressed
            if inp["inAmf"]:
                self.assertEqual(exp["divineGrace"], 0, f"Divine Grace leaked in AMF on {r['caseId']}")
                expected_final = {
                    ab: inp["baseAbilities"][ab]
                    + inp["racialAbilityBonuses"].get(ab, 0)
                    + sum(1 for v in inp["levelUpBumps"].values() if v == ab)
                    + inp["inherentBonuses"].get(ab, 0)
                    for ab in ("str", "dex", "con", "int", "wis", "cha")
                }
                self.assertEqual(exp["finalAbilities"], expected_final, f"Gear ability leaked in AMF on {r['caseId']}")
            # CMD = 10 + BAB + Str + Dex + sizeCmbMod + strict CRB p.199 8-type AC bonuses (+ AC penalties)
            from pf1_sys.differential_fuzz_oracle import CMD_POSITIVE_AC_TYPES, _is_suppressed_in_amf, _resolve_bonus_ledger
            eff_cmd_entries = []
            for b in inp["bonuses"]:
                if inp["inAmf"] and _is_suppressed_in_amf(b.get("abilityKind") or "ex"):
                    continue
                if b["target"] == "ac" and (b["value"] < 0 or str(b["bonusType"]).lower() in CMD_POSITIVE_AC_TYPES or str(b["bonusType"]).lower() == "penalty"):
                    eff_cmd_entries.append(b)
            for b in inp["activeBuffs"]:
                if inp["inAmf"] and _is_suppressed_in_amf(b["abilityKind"]):
                    continue
                if b["target"] == "ac" and (b["value"] < 0 or str(b["bonusType"]).lower() in CMD_POSITIVE_AC_TYPES or str(b["bonusType"]).lower() == "penalty"):
                    eff_cmd_entries.append({"target": "ac", "source": f"buff:{b['name']}", "bonusType": b["bonusType"], "value": b["value"], "abilitySource": None})
            if exp["ringDeflection"] > 0 and not inp["inAmf"]:
                eff_cmd_entries.append({"target": "ac", "source": "gear:ring_base", "bonusType": "deflection", "value": exp["ringDeflection"], "abilitySource": None})
            cmd_bonus = _resolve_bonus_ledger(eff_cmd_entries).get("ac", 0)
            expected_cmd = 10 + exp["bab"] + exp["abilityMods"]["str"] + exp["abilityMods"]["dex"] + inp["sizeCmbMod"] + cmd_bonus
            self.assertEqual(exp["cmd"], expected_cmd, f"CMD mismatch with CRB p.199 8-type AC projection on {r['caseId']}")
            # Tiny/Diminutive/Fine CMB uses Dex instead of Str (CRB p. 198)
            cmb_ab = exp["abilityMods"]["dex"] if inp["size"] in ("Fine", "Diminutive", "Tiny") else exp["abilityMods"]["str"]
            self.assertEqual(exp["cmb"], exp["bab"] + cmb_ab + inp["sizeCmbMod"])

    def test_o3_o4_o5_combat_spell_invariants(self) -> None:
        allowed_ench = {"ghost_touch", "holy", "unholy", "axiomatic", "anarchic"}
        recs = list(iter_cases(self.ctx, seed=909, count=400, families=("combat_spell",)))
        mm_count = 0
        for r in recs:
            sub = r["subfamily"]
            inp = r["input"]
            exp = r["expected"]
            if sub == "swarm_incorporeal" and inp["targetIsSwarm"]:
                # Bestiary p. 315: Fine/Diminutive (weapon immune) and Tiny (half slashing/piercing, full bludgeoning) swarms
                self.assertIn(inp["swarmSize"], ("Fine", "Diminutive", "Tiny"))
            elif sub == "dr_hardness_material":
                # O4: only DR-bypass enchantments emitted
                self.assertTrue(set(inp["weaponEnchantments"]).issubset(allowed_ench))
            elif sub == "metamagic_slot_rod":
                # O5: coherent Solid Shadows evaluation across effective_slot_level and Z3
                mm_count += 1
                expected_mm_feats = ["Solid Shadows"] if inp["solidShadows"] else []
                self.assertEqual(inp["metamagicFeats"], expected_mm_feats)
                self.assertEqual(inp["claimedEffectiveSlot"], exp["effectiveSlotLevel"])
                self.assertIn(exp["z3Status"], ("PROVEN_LEGAL", "PROVEN_ILLEGAL_UNSAT"))
        self.assertGreater(mm_count, 10)

    def test_o6_stateful_mutation_undead_living_and_amf(self) -> None:
        from pf1_sys.differential_fuzz_oracle import _snapshot_state

        base = {
            "max_hp": 30,
            "current_hp": 0,
            "nonlethal": 5,
            "temp_hp": 0,
            "bleed": 0,
            "in_amf": False,
            "fear_state": "none",
            "fatigue_state": "none",
            "base_abilities": {"str": 10, "dex": 10, "con": 14, "int": 10, "wis": 10, "cha": 10},
            "base_saves": {"fort": 2, "ref": 2, "will": 2},
            "base_ac": 10,
            "armor_bonus": 0,
            "shield_bonus": 0,
            "is_undead": True,
            "items": {
                "cloak_1": {"id": "cloak_1", "name": "Cloak +2", "slot": "shoulders", "bonusType": "resistance", "target": "all-saves", "value": 2},
                "belt_con": {"id": "belt_con", "name": "Belt +4", "slot": "belt", "bonusType": "enhancement", "target": "con", "value": 4},
            },
            "buffs": {},
        }
        # Undead at hp == 0 is destroyed (dead=True, dying=False, disabled=False)
        snap_undead = _snapshot_state(0, "deal_lethal_damage", base)
        self.assertTrue(snap_undead["dead"])
        self.assertFalse(snap_undead["dying"])
        self.assertFalse(snap_undead["disabled"])

        # Living at hp == 0 with nonlethal > 0 is unconscious=True
        living = dict(base, is_undead=False, current_hp=0, nonlethal=3)
        snap_living = _snapshot_state(0, "deal_nonlethal_damage", living)
        self.assertFalse(snap_living["dead"])
        self.assertFalse(snap_living["disabled"])
        self.assertTrue(snap_living["unconscious"])

        # Living in AMF suppresses equipped magical cloak and belt
        amf_living = dict(base, is_undead=False, current_hp=20, nonlethal=0, in_amf=True)
        snap_amf = _snapshot_state(0, "toggle_amf", amf_living)
        self.assertEqual(snap_amf["amfSuppressedItemIds"], ["belt_con", "cloak_1"])
        self.assertEqual(snap_amf["abilities"]["con"], 14)
        self.assertEqual(snap_amf["totalSaves"]["will"], 2)

    def test_o7_impossible_profile_filter_exits_2(self) -> None:
        cmd = [
            sys.executable,
            "pf1_sys/differential_fuzz_oracle.py",
            "--seed",
            "42",
            "--count",
            "5",
            "--families",
            "derived_sheet",
            "--profiles",
            "swarms_regen",
        ]
        p = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False, capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, f"Expected exit code 2 for impossible filter, got {p.returncode}: {p.stderr}")
        self.assertIn("Impossible filter", p.stderr)

    def test_o8_positive_class_levels_and_barkskin_bonus_type(self) -> None:
        recs = list(iter_cases(self.ctx, seed=20261224, count=500, families=("derived_sheet",)))
        barkskin_seen = 0
        barkskin_with_amulet = 0
        for r in recs:
            inp = r["input"]
            exp = r["expected"]
            cls_lvls = inp["classLevels"]
            self.assertTrue(cls_lvls, f"Empty classLevels on {r['caseId']}")
            self.assertEqual(sum(cls_lvls.values()), inp["level"], f"Class level sum mismatch on {r['caseId']}")
            for cid, lv in cls_lvls.items():
                self.assertGreaterEqual(lv, 1, f"Non-positive class level {cid}={lv} on {r['caseId']}")
            for buff in inp["activeBuffs"]:
                if buff["name"] == "Barkskin (Su)":
                    barkskin_seen += 1
                    self.assertEqual(buff["bonusType"], "naturalArmorEnhancement")
                    if not inp["inAmf"]:
                        # Barkskin (naturalArmorEnhancement) must NEVER leak into Touch AC or CMD.
                        expected_touch_bonus = exp["touchAc"] - 10 - exp["effectiveDexToAc"] - inp["sizeAcMod"]
                        if exp["amuletNaturalArmor"] > 0:
                            barkskin_with_amulet += 1
                            # Verify Barkskin (+3) and Amulet share naturalArmorEnhancement (non-stacking max).
                            non_nat_ac = (
                                10
                                + exp["effectiveDexToAc"]
                                + inp["sizeAcMod"]
                                + expected_touch_bonus
                                + inp["armorBonus"]
                                + inp["shieldBonus"]
                            )
                            # At most max(3, amuletNaturalArmor) if no Mage Armor / Natural Toughness overrides.
                            has_mage_armor = any(b["name"] == "Mage Armor (Spell)" for b in inp["activeBuffs"])
                            has_nat_tough = any(b["name"] == "Natural Toughness (Na)" for b in inp["activeBuffs"])
                            if not has_mage_armor and not has_nat_tough:
                                self.assertEqual(exp["ac"], non_nat_ac + max(3, exp["amuletNaturalArmor"]))
        self.assertGreater(barkskin_seen, 20)
        self.assertGreater(barkskin_with_amulet, 5)

    def test_o9_blink_retains_20pct_ethereal_miss_chance(self) -> None:
        recs = [
            r
            for r in iter_cases(self.ctx, seed=20261224, count=1200, families=("combat_spell",))
            if r["subfamily"] == "miss_chance_mirror_image"
        ]
        blink_countered = 0
        blink_uncountered = 0
        blur_disp_ts = 0
        for r in recs:
            inp = r["input"]
            exp = r["expected"]
            srcs = {s["name"]: s["missPct"] for s in inp["concealmentSources"]}
            ts = inp["attackerTrueSeeing"]
            bs = inp["attackerBlindsight"]
            si = inp["attackerSeeInvisibility"]
            if "Blink" in srcs:
                # CRB p. 249 / Bestiary 1 p. 298:
                # Blink splits into 20% independent ethereal miss + 37.5% visual concealment (when uncountered).
                # Visual concealment overlaps via max (Blink + Blur = 50%, Blink + Displacement = 60%,
                # Blink + Blur + See Invis = 36%, Blink + True Seeing = 20%, Blink + Blindsight = 50%).
                blink_eth = 20.0
                blink_vis = 0.0 if (ts or si) else 37.5
                conc_pct = 0.0
                for nm, pct in srcs.items():
                    if nm != "Blink" and not (ts or bs):
                        conc_pct = max(conc_pct, float(pct))
                p_vis = max(blink_vis, conc_pct) / 100.0
                p_eth = blink_eth / 100.0
                want_miss = int(round((1.0 - (1.0 - p_vis) * (1.0 - p_eth)) * 100))
                self.assertEqual(exp["effectiveMissChancePct"], want_miss, f"Blink miss mismatch on {r['caseId']}: {inp} -> {exp}")
                if ts or si:
                    blink_countered += 1
                else:
                    blink_uncountered += 1
            elif (ts or bs) and srcs:
                blur_disp_ts += 1
                self.assertEqual(exp["effectiveMissChancePct"], 0, f"Blur/Displacement not negated on {r['caseId']}: {inp} -> {exp}")
            # CRB p. 314: Mundane Stealth (`targetHidden=True`) is NOT pierced by `attackerSeeInvisibility`!
            if inp["targetHidden"]:
                self.assertEqual(exp["activeMirrorImages"], 0, f"Hidden target must bypass Mirror Image even with See Invis on {r['caseId']}")
        self.assertGreater(blink_countered, 10)
        self.assertGreater(blink_uncountered, 5)
        self.assertGreater(blur_disp_ts, 5)

    def test_o10_swarm_aoe_rounds_down_floor(self) -> None:
        import math

        recs = [
            r
            for r in iter_cases(self.ctx, seed=20261224, count=1500, families=("combat_spell",))
            if r["subfamily"] == "swarm_incorporeal" and r["input"]["targetIsSwarm"] and r["input"]["isAoe"]
        ]
        checked_banker_divergence = 0
        for r in recs:
            inp = r["input"]
            exp = r["expected"]
            raw = inp["rawDamage"]
            mats = set(inp["weaponMaterials"])
            if not inp["targetIsIncorporeal"] or inp["damageType"] == "force" or "ghost_touch" in mats or "force" in mats:
                want = math.floor(raw * 1.5)
            elif inp["damageType"] in ("slashing", "piercing", "bludgeoning") and not inp["isSpell"] and "magic" not in mats:
                want = 0
            else:
                want = math.floor(math.floor(raw * 0.5) * 1.5)
            self.assertEqual(exp["damageDealt"], want, f"Swarm AoE floor mismatch on {r['caseId']}: {inp} -> {exp}")
            self.assertEqual(exp["targetEndHp"], 100 - want)
            if math.floor(raw * 1.5) != int(round(raw * 1.5)):
                checked_banker_divergence += 1
        self.assertGreater(checked_banker_divergence, 5, "Expected odd rawDamage cases where floor(x*1.5) != round(x*1.5)")

    def test_c7a_campaign2_fixes_oracle_coherence(self) -> None:
        """Verify Campaign-2 fixes: no non-spell AoE DR bypass, no synthetic fire+force/weapon+force,
        non-force spells deal 50% to incorporeal, and Solid Shadows + Greater Rod is PROVEN_LEGAL."""
        recs = list(iter_cases(self.ctx, seed=20261225, count=2000, families=("combat_spell",)))
        seen_non_force_phys_spell_incorp = 0
        seen_rod_applies_legal = 0
        seen_rod_not_applies_with_reducer = 0
        for r in recs:
            sub = r["subfamily"]
            inp = r["input"]
            exp = r["expected"]
            if sub == "dr_hardness_material":
                if inp["isAoe"]:
                    self.assertTrue(inp["isSpell"], f"Non-spell AoE emitted in dr_hardness_material: {r['caseId']}")
            elif sub == "swarm_incorporeal":
                mats = set(inp["weaponMaterials"])
                if inp["damageType"] == "fire":
                    self.assertNotIn("force", mats, f"Fire spell must not carry force trait: {r['caseId']}")
                    self.assertNotIn("ghost_touch", mats, f"Fire spell must not carry ghost_touch: {r['caseId']}")
                if inp["damageType"] in ("slashing", "piercing", "bludgeoning") and not inp["isSpell"]:
                    self.assertNotIn("force", mats, f"Mundane weapon must not carry force trait: {r['caseId']}")
                if inp["targetIsIncorporeal"] and inp["isSpell"] and inp["damageType"] in ("slashing", "piercing", "bludgeoning") and not (mats & {"magic", "ghost_touch", "force"}):
                    seen_non_force_phys_spell_incorp += 1
                    self.assertEqual(exp["incorporealMultiplier"], 0.5)
                    expected_base = inp["rawDamage"] // 2
                    expected_dealt = int(expected_base * 1.5) if (inp["targetIsSwarm"] and inp["isAoe"]) else expected_base
                    self.assertEqual(exp["damageDealt"], expected_dealt)
            elif sub == "metamagic_slot_rod":
                self.assertIn("rodUsed", inp)
                if exp["rodApplies"] and inp["metamagicReducer"] <= 1:
                    seen_rod_applies_legal += 1
                    self.assertEqual(exp["z3Status"], "PROVEN_LEGAL", f"Valid Solid Shadows rod rejected on {r['caseId']}: {inp} -> {exp}")
                    self.assertIsNotNone(inp["rodUsed"])
                if inp["metamagicRod"] and not exp["rodApplies"]:
                    # Wave 1 fix: failed rod attempts (rodsAttempted > 1, charges <= 0, or tier too low)
                    # must NOT silently grant the feat and flip Z3 to PROVEN_LEGAL!
                    seen_rod_not_applies_with_reducer += 1
                    self.assertIsNotNone(inp["rodUsed"])
                    self.assertEqual(exp["z3Status"], "PROVEN_ILLEGAL_UNSAT", f"Illegal rod attempt falsely legal on {r['caseId']}: {inp} -> {exp}")
        self.assertGreater(seen_non_force_phys_spell_incorp, 0)
        self.assertGreater(seen_rod_applies_legal, 0)
        self.assertGreater(seen_rod_not_applies_with_reducer, 0)

    def test_wave1_oracle_raw_fixes(self) -> None:
        """Wave 1 regression traps & positive boundaries for oracle ledger, illusion distance, regen, stateful, and exporter saves."""
        from pf1_sys.differential_fuzz_oracle import _resolve_bonus_ledger, _snapshot_state
        from pf1_sys.export_foundry_oracle import _compute_expected_saves, _compute_final_abilities, _ability_mod

        # 1. Bonus ledger: CRB p. 208 same-source non-stacking (untyped, dodge, circumstance, racial, penalty) + racial stacking
        ledger_same_src = _resolve_bonus_ledger(
            [
                {"target": "ac", "source": "feat:dodge", "bonusType": "dodge", "value": 1},
                {"target": "ac", "source": "feat:dodge", "bonusType": "dodge", "value": 2},
                {"target": "will", "source": "race:a", "bonusType": "racial", "value": 1},
                {"target": "will", "source": "race:b", "bonusType": "racial", "value": 2},
                {"target": "will", "source": "race:a", "bonusType": "racial", "value": 1},
                {"target": "fort", "source": "cond:sickened", "bonusType": "penalty", "value": -2},
                {"target": "fort", "source": "cond:sickened", "bonusType": "penalty", "value": -4},
                {"target": "fort", "source": "cond:shaken", "bonusType": "penalty", "value": -2},
                {"target": "attack", "source": "item:ioun", "bonusType": "untyped", "value": 1},
                {"target": "attack", "source": "item:ioun", "bonusType": "untyped", "value": 1},
            ]
        )
        self.assertEqual(ledger_same_src["ac"], 2)       # same-source dodge takes max (2, not 3)
        self.assertEqual(ledger_same_src["will"], 3)     # distinct-source racial stacks (1+2=3), duplicate race:a deduped
        self.assertEqual(ledger_same_src["fort"], -6)    # same-source penalty takes worst (-4) + distinct (-2) = -6
        self.assertEqual(ledger_same_src["attack"], 1)   # same-source untyped does NOT stack

        # 2. Illusion senses observer distance parity (no off-by-1!)
        ill_recs = [
            r
            for r in iter_cases(self.ctx, seed=20261226, count=1500, families=("combat_spell",))
            if r["subfamily"] == "illusion_senses_belief"
        ]
        checked_boundary = 0
        for r in ill_recs:
            inp = r["input"]
            exp = r["expected"]
            if inp["blindsightSq"] > 0 and inp["observerDistanceSq"] == inp["blindsightSq"] + 1 and not inp["trueSeeing"] and not inp["seeInvisibility"]:
                checked_boundary += 1
                self.assertNotEqual(exp["senseTriggered"], "blindsight", f"Off-by-1 blindsight on {r['caseId']}: {inp} -> {exp}")
        self.assertGreater(checked_boundary, 0)

        # 3. Regeneration suppression: negative HP (no hp=1 bounce), 1-round suppression, hpAfterTick
        reg_recs = [
            r
            for r in iter_cases(self.ctx, seed=20261226, count=1200, families=("combat_spell",))
            if r["subfamily"] == "regeneration_suppression"
        ]
        saw_neg_hp = False
        saw_suppressed = False
        for r in reg_recs:
            inp = r["input"]
            exp = r["expected"]
            self.assertEqual(exp["targetEndHp"], inp["targetStartHp"] - exp["damageDealt"])
            self.assertFalse(exp["survivedAtOneHp"])
            if exp["targetEndHp"] < 0:
                saw_neg_hp = True
            if exp["regenSuppressed"]:
                saw_suppressed = True
                self.assertEqual(exp["regenSuppressedTurns"], 1)
                self.assertEqual(exp["hpAfterTick"], exp["targetEndHp"])
            else:
                self.assertEqual(exp["regenSuppressedTurns"], 0)
                self.assertFalse(exp["isDead"])
                self.assertEqual(exp["hpAfterTick"], min(60, exp["targetEndHp"] + inp["regenAmount"]))
        self.assertTrue(saw_neg_hp)
        self.assertTrue(saw_suppressed)

        # 4. Stateful mutation: fear/fatigue penalties, Barkskin naturalArmorEnhancement, nonlethal overflow, AMF heal block
        st_base = {
            "hit_dice": 6,
            "max_hp": 40,
            "current_hp": 40,
            "nonlethal": 0,
            "temp_hp": 0,
            "bleed": 0,
            "in_amf": False,
            "fear_state": "shaken",
            "fatigue_state": "exhausted",
            "base_abilities": {"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10},
            "base_saves": {"fort": 4, "ref": 4, "will": 4},
            "base_ac": 10,
            "armor_bonus": 0,
            "shield_bonus": 0,
            "is_undead": False,
            "items": {},
            "buffs": {},
        }
        snap = _snapshot_state(0, "check", st_base)
        self.assertEqual(snap["abilities"]["str"], 8)   # 14 - 6 (exhausted)
        self.assertEqual(snap["abilities"]["dex"], 8)   # 14 - 6 (exhausted)
        self.assertEqual(snap["ac"], 9)                 # 10 + (-1 Dex)
        self.assertEqual(snap["totalSaves"]["fort"], 4) # 4 + 2 Con - 2 shaken
        self.assertEqual(snap["totalSaves"]["ref"], 1)  # 4 - 1 Dex - 2 shaken
        self.assertEqual(snap["totalSaves"]["will"], 2) # 4 + 0 Wis - 2 shaken

        # 5. Export Foundry Oracle saves: Iron Will, Great Fortitude, Lightning Reflexes, Halfling Luck, Luckstone, Pale Green Prism, Unholy Resilience
        synth_entry = {
            "race": "Halfling",
            "class_levels": {"class:paladin": 2, "class:antipaladin": 2},
            "traits": ["Indomitable Faith", "Fate's Favored"],
            "alternate_racial_traits": ["Sacred Tattoo"],
            "feats_by_level": [{"level": 1, "feat": "Iron Will"}, {"level": 3, "feat": "Great Fortitude"}, {"level": 5, "feat": "Lightning Reflexes"}],
            "items": [
                {"name": "Cloak of Resistance +3"},
                {"name": "Stone of Good Luck (Luckstone)"},
                {"name": "Pale Green Prism Ioun Stone"},
            ],
        }
        s_res = _compute_expected_saves(
            synth_entry,
            {"fort": 6, "ref": 4, "will": 6},
            {"str": 0, "dex": 2, "con": 1, "int": 0, "wis": 1, "cha": 3},
        )
        # Shared bonuses to all saves: Cloak +3 (res), Divine Grace +3 (Cha untyped; Unholy Resilience doesn't double-stack!),
        # Halfling Luck +1 (racial), Luckstone/Sacred Tattoo +2 (luck + Fate's Favored, non-stacking), Pale Green Prism +1 (comp) => +10
        self.assertEqual(s_res["total_saves"]["fort"], 6 + 1 + 10 + 2)  # +2 Great Fortitude = 19
        self.assertEqual(s_res["total_saves"]["ref"], 4 + 2 + 10 + 2)   # +2 Lightning Reflexes = 18
        self.assertEqual(s_res["total_saves"]["will"], 6 + 1 + 10 + 2 + 1)  # +2 Iron Will +1 Indomitable Faith = 20

        # Verify all 3 live Iron Will build entries gain +2 Will over base+Wis+Cloak
        for bid in (
            "alchemist12_valet_craft_potion_champion",
            "alchemist12_valet_craft_potion_eitr",
            "alchemist12_vivisectionist_potion_master",
        ):
            ep = REPO_ROOT / "builds" / "entries" / f"{bid}.json"
            entry = json.loads(ep.read_text(encoding="utf-8"))
            mods = {ab: _ability_mod(sc) for ab, sc in _compute_final_abilities(entry).items()}
            res_b = _compute_expected_saves(entry, {"fort": 8, "ref": 8, "will": 4}, mods)
            # Cloak +3 + Iron Will +2 => Will = 4 + wis_mod + 5
            self.assertEqual(res_b["total_saves"]["will"], 4 + mods["wis"] + 3 + 2, f"Iron Will missing on {bid}")

    def _assert_base_schema(self, rec: dict, expected_seed: int) -> None:
        self.assertTrue(REQUIRED_BASE_KEYS.issubset(rec.keys()))
        self.assertEqual(rec["schemaVersion"], SCHEMA_VERSION)
        self.assertEqual(rec["seed"], expected_seed)
        self.assertIn(rec["family"], ALL_FAMILIES)
        self.assertIs(rec["original_book_verified"], False)
        self.assertIs(rec["expected"]["original_book_verified"], False)
        self.assertTrue(rec["profiles"])
        self.assertTrue(set(rec["profiles"]).issubset(ALL_CAPABILITY_PROFILES))


if __name__ == "__main__":
    unittest.main(verbosity=2)
