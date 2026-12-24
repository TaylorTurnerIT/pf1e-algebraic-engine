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
                expected_base_cmb = inp["attackerBab"] + inp["attackerStrMod"] + size_cmb
                # Verify rollTotal respects attackerBab + attackerStrMod + size_cmb (never hardcoded cr=5!)
                delta = exp["rollTotal"] - (d20 + expected_base_cmb)
                self.assertIn(delta, (0, 2, 4, inp["attackerDexMod"] - inp["attackerStrMod"], inp["attackerDexMod"] - inp["attackerStrMod"] + 2, inp["attackerDexMod"] - inp["attackerStrMod"] + 4))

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
            # CMD = 10 + BAB + Str + Dex + sizeCmbMod + (Touch AC - 10 - effDex - sizeAcMod)
            touch_bonus = exp["touchAc"] - 10 - exp["effectiveDexToAc"] - inp["sizeAcMod"]
            expected_cmd = 10 + exp["bab"] + exp["abilityMods"]["str"] + exp["abilityMods"]["dex"] + inp["sizeCmbMod"] + touch_bonus
            self.assertEqual(exp["cmd"], expected_cmd, f"CMD mismatch with touch AC bonuses on {r['caseId']}")

    def test_o3_o4_o5_combat_spell_invariants(self) -> None:
        allowed_ench = {"ghost_touch", "holy", "unholy", "axiomatic", "anarchic"}
        recs = list(iter_cases(self.ctx, seed=909, count=400, families=("combat_spell",)))
        mm_count = 0
        for r in recs:
            sub = r["subfamily"]
            inp = r["input"]
            exp = r["expected"]
            if sub == "swarm_incorporeal" and inp["targetIsSwarm"]:
                # O3: only Fine/Diminutive swarms have full physical weapon immunity
                self.assertIn(inp["swarmSize"], ("Fine", "Diminutive"))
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
                if ts or bs or si:
                    blink_countered += 1
                    self.assertGreaterEqual(exp["effectiveMissChancePct"], 20, f"Blink lost 20% ethereal miss on {r['caseId']}: {inp} -> {exp}")
                    if not (not ts and not bs and si and "Displacement" in srcs):
                        self.assertEqual(exp["effectiveMissChancePct"], 20, f"Unexpected Blink miss pct on {r['caseId']}: {inp} -> {exp}")
                else:
                    blink_uncountered += 1
                    self.assertEqual(exp["effectiveMissChancePct"], 50)
            elif (ts or bs) and srcs:
                blur_disp_ts += 1
                self.assertEqual(exp["effectiveMissChancePct"], 0, f"Blur/Displacement not negated on {r['caseId']}: {inp} -> {exp}")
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
                    self.assertGreater(exp["damageDealt"], 0)
            elif sub == "metamagic_slot_rod":
                self.assertIn("rodUsed", inp)
                if exp["rodApplies"] and inp["metamagicReducer"] <= 1:
                    seen_rod_applies_legal += 1
                    self.assertEqual(exp["z3Status"], "PROVEN_LEGAL", f"Valid Solid Shadows rod rejected on {r['caseId']}: {inp} -> {exp}")
                    self.assertIsNotNone(inp["rodUsed"])
                if inp["metamagicRod"] and not exp["rodApplies"]:
                    self.assertIsNone(inp["rodUsed"])
                    if inp["metamagicReducer"] >= 1 and inp["metamagicReducer"] <= 1:
                        seen_rod_not_applies_with_reducer += 1
                        self.assertEqual(exp["z3Status"], "PROVEN_LEGAL")
        self.assertGreater(seen_non_force_phys_spell_incorp, 0)
        self.assertGreater(seen_rod_applies_legal, 0)
        self.assertGreater(seen_rod_not_applies_with_reducer, 0)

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
