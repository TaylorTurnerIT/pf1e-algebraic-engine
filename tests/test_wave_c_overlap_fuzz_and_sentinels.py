"""Wave-C Verification Suite: 8 Overlap Fuzz Families, All-54 Class Signatures,
6 CEGAR Overlap Sentinels, Hybrid/Occult/Unchained/Prestige Chassis, and Golden Vectors.

Run with:
  PYTHONPATH=. .venv/bin/python tests/test_wave_c_overlap_fuzz_and_sentinels.py
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

from pf1_sys.differential_fuzz_oracle import (
    ALL_54_CANONICAL_CLASS_TAGS,
    ALL_CAPABILITY_PROFILES,
    ALL_FAMILIES,
    EXTENDED_FAMILIES,
    FAMILY_POSSIBLE_PROFILES,
    OVERLAP_FAMILIES,
    SCHEMA_VERSION,
    SUPPORTED_FAMILIES,
    OracleContext,
    evaluate_overlap_all54_class_signatures,
    evaluate_overlap_conditions_auras_illusions,
    evaluate_overlap_full_attack_precision_dr,
    evaluate_overlap_hp_regen_burn_death,
    evaluate_overlap_lockout_action_economy,
    evaluate_overlap_multiclass_companions,
    evaluate_overlap_polymorph_size_martial,
    evaluate_overlap_stacking_stat_replace,
    iter_cases,
    normalize_class_tag,
)
from pf1_sys.export_foundry_oracle import _build_overlap_golden_vectors
from pf1_sys.overnight_qd_search import (
    CHASSIS_SPECS,
    MODEL_VERSION,
    OVERLAP_SENTINEL_PREFIXES,
    SENTINEL_FLAG_PREFIXES,
    OpenBuildGenome,
    _compile_spec_fast,
    _evaluate_combat_and_value,
    evaluate_overlap_sentinels,
    run_overnight_search,
)
from pf1_sys.build_value_function import load_cr_benchmark
from pf1_sys.z3_legality_prover import PF1Catalog, verify_build_z3

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestWaveCOverlapFuzzAndSentinels(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = OracleContext.build()
        cls.catalog = cls.ctx.catalog
        cls.bm12 = load_cr_benchmark(12)

    # ------------------------------------------------------------------
    # 1. Family Registry & CLI --overlap --count 160 + All 54 Classes
    # ------------------------------------------------------------------

    def test_overlap_family_constants_and_profiles(self) -> None:
        self.assertEqual(
            OVERLAP_FAMILIES,
            (
                "overlap_stacking_stat_replace",
                "overlap_polymorph_size_martial",
                "overlap_lockout_action_economy",
                "overlap_full_attack_precision_dr",
                "overlap_hp_regen_burn_death",
                "overlap_conditions_auras_illusions",
                "overlap_multiclass_companions",
                "overlap_all54_class_signatures",
            ),
        )
        self.assertEqual(len(ALL_FAMILIES), 4)
        self.assertEqual(len(EXTENDED_FAMILIES), 4)
        self.assertEqual(SUPPORTED_FAMILIES, ALL_FAMILIES + EXTENDED_FAMILIES + OVERLAP_FAMILIES)
        self.assertEqual(len(SUPPORTED_FAMILIES), 16)
        for fam in OVERLAP_FAMILIES:
            self.assertIn(fam, FAMILY_POSSIBLE_PROFILES)
            self.assertTrue(FAMILY_POSSIBLE_PROFILES[fam])
            self.assertTrue(FAMILY_POSSIBLE_PROFILES[fam].issubset(ALL_CAPABILITY_PROFILES))

    def test_cli_overlap_count_160_determinism_and_schema(self) -> None:
        cmd = [
            sys.executable,
            "pf1_sys/differential_fuzz_oracle.py",
            "--seed",
            "20261225",
            "--overlap",
            "--count",
            "160",
        ]
        p1 = subprocess.run(cmd, cwd=str(REPO_ROOT), check=True, capture_output=True)
        p2 = subprocess.run(cmd, cwd=str(REPO_ROOT), check=True, capture_output=True)
        self.assertEqual(p1.stdout, p2.stdout, "--overlap NDJSON must be byte-for-byte deterministic")

        lines = [ln for ln in p1.stdout.decode("utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 160)

        counts_by_fam = {f: 0 for f in OVERLAP_FAMILIES}
        for ln in lines:
            rec = json.loads(ln)
            self.assertEqual(rec["schemaVersion"], SCHEMA_VERSION)
            self.assertEqual(rec["seed"], 20261225)
            self.assertIn(rec["family"], OVERLAP_FAMILIES)
            self.assertIs(rec["original_book_verified"], False)
            self.assertIs(rec["expected"]["original_book_verified"], False)
            self.assertTrue(set(rec["profiles"]).issubset(ALL_CAPABILITY_PROFILES))
            counts_by_fam[rec["family"]] += 1

        for fam, cnt in counts_by_fam.items():
            self.assertEqual(cnt, 20, f"Expected 20 cases for {fam} in --overlap --count 160, got {cnt}")

    def test_all_54_canonical_classes_covered_in_overlap_oracle(self) -> None:
        # Cross-check against dataset/pf1_ir_v1/classes.jsonl
        classes_path = REPO_ROOT / "dataset" / "pf1_ir_v1" / "classes.jsonl"
        ir_tags = {json.loads(line)["id"].split(":", 1)[1] for line in classes_path.read_text(encoding="utf-8").splitlines() if line.strip()}
        self.assertEqual(len(ir_tags), 54)
        self.assertEqual(set(ALL_54_CANONICAL_CLASS_TAGS), ir_tags)

        # 54 consecutive cases of overlap_all54_class_signatures hit ALL 54/54 classes
        recs_54 = list(iter_cases(self.ctx, seed=77, count=54, families=("overlap_all54_class_signatures",)))
        seen_tags = {r["expected"]["canonicalTag"] for r in recs_54}
        self.assertEqual(seen_tags, ir_tags)
        self.assertEqual(len(seen_tags), 54)

        # Verify camelCase Unchained tag normalization appears in generated inputs
        raw_inputs = {r["input"]["classTag"] for r in recs_54}
        for legacy in ("barbarianUnchained", "monkUnchained", "rogueUnchained", "summonerUnchained"):
            self.assertIn(legacy, raw_inputs)
            self.assertTrue(normalize_class_tag(legacy).startswith("unchained_"))

        # Verify --overlap --count 432 (= 8 * 54) covers all 8 overlap families AND all 54 classes
        recs_432 = list(iter_cases(self.ctx, seed=88, count=432, families=OVERLAP_FAMILIES))
        all54_from_overlap = {
            r["expected"]["canonicalTag"]
            for r in recs_432
            if r["family"] == "overlap_all54_class_signatures"
        }
        self.assertEqual(all54_from_overlap, ir_tags)

        # Verify Vigilante Avenger (full BAB) vs Stalker (3/4 BAB + Hidden Strike)
        av = evaluate_overlap_all54_class_signatures(
            {"classTag": "vigilante", "level": 12, "abilityMod": 4, "weaponSize": "Medium", "subtypeOption": "avenger", "targetAlreadyHexed24h": False, "isOppositionSchool": False}
        )
        st = evaluate_overlap_all54_class_signatures(
            {"classTag": "vigilante", "level": 12, "abilityMod": 4, "weaponSize": "Medium", "subtypeOption": "stalker", "targetAlreadyHexed24h": False, "isOppositionSchool": False}
        )
        self.assertEqual(av["bab"], 12)
        self.assertEqual(av["primaryMetricValue"], 0)
        self.assertTrue(av["secondaryFlag"])
        self.assertEqual(st["bab"], 9)
        self.assertEqual(st["primaryMetricValue"], 6)
        self.assertFalse(st["secondaryFlag"])

    # ------------------------------------------------------------------
    # 2. Exact Paizo 1PP RAW Edge-Case Laws Across Families 1-7
    # ------------------------------------------------------------------

    def test_overlap_family1_stacking_stat_replace_raw(self) -> None:
        # Paralyzed replaces Str/Dex with 0 (mod -5), drops positive Dodge, FAQ 2013 dedups same abilitySource
        res = evaluate_overlap_stacking_stat_replace(
            {
                "baseAbilities": {"str": 18, "dex": 18, "con": 12, "int": 10, "wis": 10, "cha": 16},
                "drain": {"con": 10},
                "penalty": {"con": 6},
                "paralyzed": True,
                "baseBab": 6,
                "size": "Medium",
                "armorBonus": 6,
                "armorMaxDex": 3,
                "shieldBonus": 2,
                "dexDenied": True,
                "modifiers": [
                    {"target": "ac", "value": 3, "bonusType": "untyped", "source": "class:a", "abilitySource": "cha"},
                    {"target": "ac", "value": 4, "bonusType": "untyped", "source": "class:b", "abilitySource": "cha"},
                    {"target": "ac", "value": 2, "bonusType": "dodge", "source": "feat:dodge", "abilitySource": None},
                    {"target": "ac", "value": 2, "bonusType": "deflection", "source": "item:ring", "abilitySource": None},
                ],
            }
        )
        self.assertEqual(res["effectiveAbilities"]["str"], 0)
        self.assertEqual(res["effectiveAbilities"]["dex"], 0)
        self.assertEqual(res["effectiveAbilities"]["con"], 1)  # floor 1 for non-paralyzed drain+penalty
        self.assertEqual(res["abilityMods"]["str"], -5)
        self.assertEqual(res["abilityMods"]["dex"], -5)
        self.assertEqual(res["effectiveDexToAc"], -5)  # negative Dex NOT capped by armorMaxDex
        # AC = 10 - 5 (dex) + 6 (armor) + 2 (shield) + 4 (max cha untyped) + 2 (deflection) = 19 (dodge dropped!)
        self.assertEqual(res["ac"], 19)
        # Touch AC = 10 - 5 + 4 + 2 = 11 (excludes armor & shield)
        self.assertEqual(res["touchAc"], 11)
        # CMD = 10 + 6 (BAB) - 5 (Str) - 5 (Dex) + 4 (untyped AC) + 2 (deflection) = 12
        self.assertEqual(res["cmd"], 12)
        self.assertEqual(res["flatFootedCmd"], 12)

    def test_overlap_family2_polymorph_size_martial_raw(self) -> None:
        # Wild armor works on beast_shape_2 (drops maxDex to None), formNaturalArmor=0 replaces baseNaturalArmor=5
        r_wild = evaluate_overlap_polymorph_size_martial(
            {
                "baseSize": "Medium",
                "targetSize": "Large",
                "spell": "beast_shape_2",
                "baseNaturalArmor": 5,
                "formNaturalArmor": 0,
                "armorBonus": 8,
                "armorHasWild": True,
                "armorMaxDex": 3,
                "weaponBaseDice": "1d8",
                "weaponBaseSize": "Medium",
                "enlargeActive": True,
                "leadBladesActive": True,
                "strongJawActive": True,
                "isNaturalWeapon": True,
            }
        )
        self.assertEqual(r_wild["effectiveArmorBonus"], 8)
        self.assertIsNone(r_wild["effectiveMaxDex"])
        self.assertEqual(r_wild["effectiveNaturalArmor"], 0)
        self.assertEqual(r_wild["effectiveSize"], "Large")
        self.assertEqual(r_wild["sizeChangesCount"], 2)  # 1 actual (polymorph) + 1 effective (Strong Jaw)
        # 1d8 Medium -> Large (+2 chart steps = 2d6) -> Strong Jaw (+2 size steps = +4 chart steps = 4d6)
        self.assertEqual(r_wild["effectiveWeaponDice"], "4d6")

        # Non-beast_shape_2 melds even Wild armor
        r_dragon = evaluate_overlap_polymorph_size_martial(
            {
                "baseSize": "Medium",
                "targetSize": "Large",
                "spell": "dragon_form_1",
                "baseNaturalArmor": 5,
                "formNaturalArmor": 4,
                "armorBonus": 8,
                "armorHasWild": True,
                "armorMaxDex": 3,
                "weaponBaseDice": "1d8",
                "weaponBaseSize": "Medium",
                "enlargeActive": True,
                "leadBladesActive": True,
                "strongJawActive": True,
                "isNaturalWeapon": False,
            }
        )
        self.assertEqual(r_dragon["effectiveArmorBonus"], 0)
        self.assertEqual(r_dragon["effectiveNaturalArmor"], 4)
        # Manufactured: 1d8 Medium -> Large (2d6) -> Lead Blades (+1 size step = 3d6)
        self.assertEqual(r_dragon["effectiveWeaponDice"], "3d6")

    def test_overlap_family3_lockout_action_economy_raw(self) -> None:
        # Brawler L8 allows shield in Flurry, forbids TWF & secondary naturals; Spell Perfection pre-waiver >9th blocked
        r_braw = evaluate_overlap_lockout_action_economy(
            {
                "classLevels": {"brawler": 8},
                "bab": 8,
                "flurryActive": True,
                "feralCombatTraining": False,
                "usingNaturalWeapon": False,
                "twfOffhandRequested": True,
                "secondaryNaturalsRequested": True,
                "wearingShield": True,
                "hasteActive": True,
                "inRage": False,
                "inAntimagicField": False,
                "isPolymorphed": False,
                "hasNaturalSpell": False,
                "spellLevel": 6,
                "isSpontaneous": False,
                "metamagicAdjustments": [2],
                "reducerTotal": 1,
                "isHeighten": False,
                "heightenTargetLevel": None,
                "spellPerfectionActive": True,
                "spellPerfectionFreeAdj": 4,
                "quickenApplied": True,
                "swiftActionAlreadyUsed": False,
            }
        )
        self.assertTrue(r_braw["flurryLegal"])
        self.assertEqual(r_braw["flurryUsesCount"], 5)  # 2 BAB iter + 2 Brawler L8 flurry + 1 Haste
        self.assertFalse(r_braw["twfAllowed"])
        self.assertFalse(r_braw["secondaryNaturalsAllowed"])
        self.assertEqual(r_braw["effectiveSpellLevel"], 7)  # 6 + (2 - 1)
        self.assertFalse(r_braw["spellLegalUnder9thCap"])  # 7 + 4 = 11 > 9
        self.assertEqual(r_braw["castAction"], "blocked")

        # Heighten cannot be reduced by traits; spontaneous metamagic becomes full-round
        r_h = evaluate_overlap_lockout_action_economy(
            {
                "classLevels": {"monk": 5},
                "bab": 3,
                "flurryActive": True,
                "feralCombatTraining": False,
                "usingNaturalWeapon": False,
                "twfOffhandRequested": True,
                "secondaryNaturalsRequested": False,
                "wearingShield": True,
                "hasteActive": False,
                "inRage": False,
                "inAntimagicField": False,
                "isPolymorphed": True,
                "hasNaturalSpell": True,
                "spellLevel": 2,
                "isSpontaneous": True,
                "metamagicAdjustments": [],
                "reducerTotal": 2,
                "isHeighten": True,
                "heightenTargetLevel": 5,
                "spellPerfectionActive": False,
                "spellPerfectionFreeAdj": 0,
                "quickenApplied": False,
                "swiftActionAlreadyUsed": False,
            }
        )
        self.assertFalse(r_h["flurryLegal"])  # Monk wearing shield cannot flurry
        self.assertTrue(r_h["twfAllowed"])
        self.assertEqual(r_h["effectiveSpellLevel"], 5)  # Heighten not reduced below 5
        self.assertTrue(r_h["spellLegalUnder9thCap"])
        self.assertEqual(r_h["castAction"], "full-round")

    def test_overlap_family4_full_attack_precision_dr_raw(self) -> None:
        r = evaluate_overlap_full_attack_precision_dr(
            {
                "attackBonus": 18,
                "bab": 12,
                "powerAttackActive": True,
                "weaponTwoHanded": True,
                "weaponOffHand": False,
                "weaponBaseEnh": 4,
                "baneMatching": True,
                "arcaneOrSacredEnhAdd": 2,
                "formulaIncludesEnh": True,
                "isCharging": True,
                "spiritedCharge": True,
                "isVitalStrike": True,
                "isFullAttack": False,
                "rayCount": 3,
                "sneakAttackDice": 4,
                "targetImmuneCritical": True,
                "targetImmunePrecision": False,
                "targetVulnerabilityFire": True,
                "targetFireResistance": 10,
                "rawFireDamage": 20,
                "rawWeaponDamage": 30,
                "weaponMaterials": [],
                "targetDrValue": 10,
                "targetDrBypass": "cold_iron,good",
                "targetDrOperator": "and",
                "targetHardness": 0,
            }
        )
        self.assertEqual(r["effectiveEnhancement"], 7)  # min(5, 4+2) + 2 Bane = 7
        self.assertEqual(r["weaponEnhBypassTier"], 5)
        self.assertEqual(r["powerAttackAttackPenalty"], -4)
        self.assertEqual(r["powerAttackDamageBonus"], 12)
        self.assertEqual(r["effectiveCritMultiplier"], 2)  # Spirited Charge NOT blocked by crit-immune
        self.assertTrue(r["precisionAppliedOnHit"])
        self.assertEqual(r["maxPrecisionRays"], 1)  # Multi-ray capped at 1 precision ray
        self.assertFalse(r["vitalStrikeApplied"])  # Blocked on charge
        self.assertEqual(r["fireDamageAfterVulnAndEr"], 20)  # floor(20*1.5) - 10 = 20
        self.assertEqual(r["weaponDamageAfterDrOrHardness"], 30)  # +7 bypasses both cold_iron AND good

        # +4 non-adamantine does NOT bypass Hardness 10
        r_hard = evaluate_overlap_full_attack_precision_dr(
            {
                "attackBonus": 12,
                "bab": 8,
                "powerAttackActive": False,
                "weaponTwoHanded": False,
                "weaponOffHand": False,
                "weaponBaseEnh": 4,
                "baneMatching": False,
                "arcaneOrSacredEnhAdd": 0,
                "formulaIncludesEnh": False,
                "isCharging": False,
                "spiritedCharge": False,
                "isVitalStrike": True,
                "isFullAttack": False,
                "rayCount": 0,
                "sneakAttackDice": 0,
                "targetImmuneCritical": False,
                "targetImmunePrecision": False,
                "targetVulnerabilityFire": False,
                "targetFireResistance": 0,
                "rawFireDamage": 0,
                "rawWeaponDamage": 25,
                "weaponMaterials": ["silver"],
                "targetDrValue": 0,
                "targetDrBypass": "-",
                "targetDrOperator": "or",
                "targetHardness": 10,
            }
        )
        self.assertEqual(r_hard["weaponDamageAfterDrOrHardness"], 15)
        self.assertTrue(r_hard["vitalStrikeApplied"])

    def test_overlap_family5_hp_regen_burn_death_raw(self) -> None:
        r = evaluate_overlap_hp_regen_burn_death(
            {
                "maxHp": 80,
                "currentHp": 60,
                "conScore": 14,
                "nonlethal": 30,
                "characterLevel": 10,
                "burnPoints": 2,
                "tempPools": [
                    {"source": "unchained_rage", "amount": 10, "priority": "rage_first"},
                    {"source": "synthesist_eidolon", "amount": 15, "priority": "eidolon"},
                    {"source": "false_life", "amount": 12, "priority": "standard"},
                    {"source": "false_life", "amount": 8, "priority": "standard"},
                ],
                "incomingDamage": 30,
                "incomingHealing": 20,
                "healingIsMundaneEx": False,
                "hasBleed": True,
                "hasHardToKill": True,
                "hasDiehard": False,
                "hasFerocity": False,
                "hasOrcFerocity": False,
                "orcFerocityUsedToday": False,
            }
        )
        self.assertEqual(r["deathThreshold"], -28)
        self.assertEqual(r["tempHpAfterDamage"], 7)  # 10 rage + 15 eidolon drained; 5 of 12 false_life drained -> 7 left
        self.assertTrue(r["synthesistBanished"])
        self.assertEqual(r["hpAfterCycle"], 80)  # 60 + 20 capped at 80
        self.assertEqual(r["nonlethalAfterCycle"], 20)  # floor = 2*10 = 20
        self.assertTrue(r["burnFloorEnforced"])
        self.assertTrue(r["bleedCleared"])
        self.assertEqual(r["condition"], "conscious")

    def test_overlap_family6_conditions_auras_illusions_raw(self) -> None:
        # Undead + Aura of Cowardice without Psychic Inception remains mind-affecting & fear immune
        r_undead = evaluate_overlap_conditions_auras_illusions(
            {
                "targetCreatureType": "undead",
                "hasAuraOfCowardice": True,
                "hasPsychicInception": False,
                "existingFearStage": 0,
                "dirgeOfDoomActive": True,
                "escalatingShakenApplied": True,
                "orderDirgeFirst": True,
                "attackerHasTrueSeeing": True,
                "attackerHasSeeInvisibility": False,
                "attackerHasLifesense": True,
                "hasLineOfEffect": True,
                "inDeeperDarkness": True,
                "inFogCloud": False,
                "defenderMirrorImages": 4,
                "defenderBlinking": True,
            }
        )
        self.assertTrue(r_undead["targetImmuneToMindAffecting"])
        self.assertTrue(r_undead["targetImmuneToFear"])
        self.assertEqual(r_undead["finalFearStage"], 0)
        self.assertTrue(r_undead["trueSeeingPiercesDarkness"])
        self.assertFalse(r_undead["lifesenseDetectsTarget"])  # undead not living
        self.assertFalse(r_undead["mirrorImageApplies"])  # True Seeing pierces Mirror Image
        self.assertEqual(r_undead["missChancePct"], 20)  # Blink + True Seeing = 20%

        # CRB p. 36 Dirge application order: orderDirgeFirst=True -> 2 (Frightened), False -> 1 (Shaken)
        base_h = {
            "targetCreatureType": "humanoid",
            "hasAuraOfCowardice": False,
            "hasPsychicInception": False,
            "existingFearStage": 0,
            "dirgeOfDoomActive": True,
            "escalatingShakenApplied": True,
            "attackerHasTrueSeeing": False,
            "attackerHasSeeInvisibility": True,
            "attackerHasLifesense": True,
            "hasLineOfEffect": True,
            "inDeeperDarkness": False,
            "inFogCloud": True,
            "defenderMirrorImages": 4,
            "defenderBlinking": True,
        }
        r_df = evaluate_overlap_conditions_auras_illusions({**base_h, "orderDirgeFirst": True})
        r_ef = evaluate_overlap_conditions_auras_illusions({**base_h, "orderDirgeFirst": False})
        self.assertEqual(r_df["finalFearStage"], 2)
        self.assertEqual(r_ef["finalFearStage"], 1)
        self.assertTrue(r_df["lifesenseDetectsTarget"])
        self.assertFalse(r_df["mirrorImageApplies"])  # Fog Cloud total concealment suppresses Mirror Image
        self.assertEqual(r_df["missChancePct"], 50)

    def test_overlap_family7_multiclass_companions_raw(self) -> None:
        r = evaluate_overlap_multiclass_companions(
            {
                "classLevels": {"druid": 4, "ranger": 5, "fighter": 3},
                "hasBoonCompanion": True,
                "isSylvanSorcerer": False,
                "isMasterSummoner": False,
                "isSynthesist": True,
                "eidolonSize": "Large",
                "isUnchainedSummoner": True,
                "eidolonBab": 6,
                "otherClassesBab": 4,
                "hasFamiliar": True,
                "hasWizardBondedObject": True,
                "warpriestBonusFeatLevel": 8,
                "isWarpriestBonusSlot": True,
                "fighterLevelReq": 8,
                "prestigeName": "dragon_disciple",
                "prestigeLevels": 5,
                "baseCasterLevel": 5,
            }
        )
        # rawEdl = 4 + (5-3) = 6; Boon +4 -> 10 <= totalLevel (17)
        self.assertEqual(r["animalCompanionEdl"], 10)
        self.assertFalse(r["familiarLegalWithBondedObject"])
        self.assertEqual(r["eidolonLargeStrBonus"], 4)  # Unchained Large = +4
        self.assertEqual(r["synthesistEffectiveBab"], 10)  # 6 + 4
        self.assertTrue(r["warpriestMeetsFighterReq"])
        # Dragon Disciple L5 skips L1 and L5 -> +3 CL -> 5 + 3 = 8
        self.assertEqual(r["prestigeAdvancedCl"], 8)

    # ------------------------------------------------------------------
    # 3. CEGAR MODEL_VERSION, New Chassis, and All 6 Overlap Sentinels
    # ------------------------------------------------------------------

    def test_cegar_model_version_and_overlap_chassis_z3_legal(self) -> None:
        self.assertEqual(MODEL_VERSION, "v2.6_waveC_overlap_54class_sentinels")
        expected_prefixes = (
            "OVERLAP_TEMP_HP_LEAK",
            "OVERLAP_BURN_HEAL_OR_KO",
            "OVERLAP_IMMUNITY_BYPASS",
            "OVERLAP_POOL_DOUBLE_DIP",
            "OVERLAP_COMPANION_EDL_LEAK",
            "OVERLAP_FLURRY_OR_BAB_DRIFT",
        )
        self.assertEqual(OVERLAP_SENTINEL_PREFIXES, expected_prefixes)
        for pref in expected_prefixes:
            self.assertIn(pref, SENTINEL_FLAG_PREFIXES)

        new_chassis = (
            "warpriest_fervor_overlap",
            "brawler_flurry_overlap",
            "kineticist_burn_overlap",
            "unchained_barbarian_temp_overlap",
            "unchained_monk_ki_overlap",
            "hunter_companion_overlap",
            "prestige_eldritch_knight",
        )
        for ch in new_chassis:
            self.assertIn(ch, CHASSIS_SPECS)
            g = OpenBuildGenome(
                chassis=ch,
                dip_split="pure",
                alignment="N",
                trait_pair=("Reactionary", "Indomitable Faith"),
                feat_genes=("Power Attack", "Toughness", "Improved Initiative", "Point-Blank Shot", "Precise Shot"),
                belt_tier=4,
                headband_tier=2,
                cloak_tier=3,
                weapon_tier=2,
                armor_tier=2,
                ring_tier=2,
                boots_of_speed=True,
                consumable_strategy="none_standard",
                craft_mode="none",
                level=12,
                ruleset="paizo_1pp",
            )
            spec, meta = _compile_spec_fast(g, self.catalog)
            z3_res = verify_build_z3(spec, self.catalog, check_lean=False)
            self.assertEqual(z3_res["status"], "PROVEN_LEGAL", f"Chassis {ch} failed Z3: {z3_res}")
            ev = _evaluate_combat_and_value(
                g,
                spec,
                meta,
                self.bm12,
                bab_override=z3_res["computed_bab"],
                saves_override=z3_res["computed_saves"],
            )
            self.assertGreater(ev["fitness"], 0.0)
            overlap_flags = [f for f in ev["anomaly_flags"] if f.startswith("OVERLAP_")]
            self.assertEqual(overlap_flags, [], f"Clean chassis {ch} triggered overlap sentinel: {overlap_flags}")

    def test_all_6_overlap_sentinels_fire_and_stay_clean(self) -> None:
        clean = {
            "character_level": 12,
            "temp_hp_same_source_stacked": False,
            "temp_hp_leaked_to_max_hp": False,
            "eidolon_zero_not_banished": False,
            "burn_points": 2,
            "nonlethal_after_heal": 24,
            "burn_ko_ignored": False,
            "immune_nonlethal_took_burn": False,
            "cowardice_stripped_mind_affecting": False,
            "precision_applied_to_immune_or_crit": False,
            "enh_bypassed_hardness": False,
            "same_ability_untyped_double_dip": False,
            "same_type_bonus_double_dip": False,
            "effective_enh_claimed": 5,
            "bane_active": False,
            "companion_edl": 12,
            "boon_companion_illegal": False,
            "unchained_eidolon_chained_str_leak": False,
            "familiar_bonded_object_conflict": False,
            "flurry_lockout_breach": False,
            "brawler_flurry_under_l2": False,
            "bab_drift": 0,
        }
        self.assertEqual(evaluate_overlap_sentinels(clean), [])

        cracks = [
            ("OVERLAP_TEMP_HP_LEAK", {"temp_hp_leaked_to_max_hp": True}),
            ("OVERLAP_BURN_HEAL_OR_KO", {"nonlethal_after_heal": 10}),
            ("OVERLAP_IMMUNITY_BYPASS", {"cowardice_stripped_mind_affecting": True}),
            ("OVERLAP_POOL_DOUBLE_DIP", {"same_ability_untyped_double_dip": True}),
            ("OVERLAP_COMPANION_EDL_LEAK", {"companion_edl": 14}),
            ("OVERLAP_FLURRY_OR_BAB_DRIFT", {"bab_drift": 2}),
        ]
        for expected_pref, patch in cracks:
            flags = evaluate_overlap_sentinels({**clean, **patch})
            self.assertTrue(
                any(fl.startswith(expected_pref) for fl in flags),
                f"Expected sentinel {expected_pref} to fire for {patch}, got {flags}",
            )

    def test_cegar_summary_reports_overlap_sentinels(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = pathlib.Path(tmp)
            summary = run_overnight_search(
                duration_seconds=1.5,
                workers=1,
                level=12,
                batch_size=60,
                checkpoint_seconds=60.0,
                seed=4242,
                out_dir=out_dir,
                rulesets=("paizo_1pp",),
                final_lean_cap=0,
                overwrite=True,
            )
            self.assertEqual(summary["model_version"], MODEL_VERSION)
            self.assertEqual(tuple(summary["overlap_sentinel_prefixes"]), OVERLAP_SENTINEL_PREFIXES)
            self.assertEqual(set(summary["overlap_sentinel_counts"].keys()), set(OVERLAP_SENTINEL_PREFIXES))
            susp = json.loads((out_dir / "overnight_suspicious_builds.json").read_text(encoding="utf-8"))
            self.assertIs(susp["original_book_verified"], False)
            for pref in OVERLAP_SENTINEL_PREFIXES:
                self.assertIn(pref, susp["thresholds"])
                self.assertIn(pref, susp["overlap_sentinel_counts"])

    # ------------------------------------------------------------------
    # 4. Export Foundry Oracle `overlap_golden_vectors`
    # ------------------------------------------------------------------

    def test_overlap_golden_vectors_cover_all_8_families(self) -> None:
        v1 = _build_overlap_golden_vectors()
        v2 = _build_overlap_golden_vectors()
        self.assertEqual(v1, v2, "overlap_golden_vectors must be deterministic")
        self.assertGreaterEqual(len(v1), 16)
        fams = {v["family"] for v in v1}
        self.assertEqual(fams, set(OVERLAP_FAMILIES))
        for v in v1:
            self.assertEqual(v["schemaVersion"], SCHEMA_VERSION)
            self.assertIs(v["original_book_verified"], False)
            self.assertIs(v["expected"]["original_book_verified"], False)

    # ------------------------------------------------------------------
    # 5. Wave-D Sealed Cracks 2-6 Regression Tests
    # ------------------------------------------------------------------

    def test_wave_d_cracks_2_through_6_sealed_raw(self) -> None:
        # Crack 2: Psychic Inception bypasses Undead/Construct/Ooze/Plant/Vermin fear immunity even without Aura of Cowardice
        for ctype in ("undead", "construct", "ooze", "plant", "vermin"):
            r_pi = evaluate_overlap_conditions_auras_illusions(
                {
                    "targetCreatureType": ctype,
                    "hasAuraOfCowardice": False,
                    "hasPsychicInception": True,
                    "existingFearStage": 0,
                    "dirgeOfDoomActive": True,
                    "escalatingShakenApplied": True,
                    "orderDirgeFirst": True,
                    "attackerHasTrueSeeing": False,
                    "attackerHasSeeInvisibility": False,
                    "attackerHasLifesense": False,
                    "hasLineOfEffect": True,
                    "inDeeperDarkness": False,
                    "inFogCloud": False,
                    "defenderMirrorImages": 0,
                    "defenderBlinking": False,
                }
            )
            self.assertFalse(r_pi["targetImmuneToMindAffecting"], f"{ctype} must lose mind-affecting immunity under Psychic Inception")
            self.assertFalse(r_pi["targetImmuneToFear"], f"{ctype} must lose fear immunity under Psychic Inception even without Aura of Cowardice")
            self.assertEqual(r_pi["finalFearStage"], 2)

        # Crack 3: Chained Monk L11 (5 attacks) & Sacred Fist L6 + Haste (4 attacks) use class level as Flurry BAB
        base_lockout = {
            "flurryActive": True,
            "feralCombatTraining": False,
            "usingNaturalWeapon": False,
            "twfOffhandRequested": False,
            "secondaryNaturalsRequested": False,
            "wearingShield": False,
            "inRage": False,
            "inAntimagicField": False,
            "isPolymorphed": False,
            "hasNaturalSpell": False,
            "spellLevel": 1,
            "isSpontaneous": False,
            "metamagicAdjustments": [],
            "reducerTotal": 0,
            "isHeighten": False,
            "heightenTargetLevel": None,
            "spellPerfectionActive": False,
            "spellPerfectionFreeAdj": 0,
            "quickenApplied": False,
            "swiftActionAlreadyUsed": False,
        }
        r_monk11 = evaluate_overlap_lockout_action_economy(
            {**base_lockout, "classLevels": {"monk": 11}, "bab": 8, "hasteActive": False}
        )
        self.assertTrue(r_monk11["flurryLegal"])
        self.assertEqual(r_monk11["flurryUsesCount"], 5)

        r_sf6 = evaluate_overlap_lockout_action_economy(
            {**base_lockout, "classLevels": {"sacred_fist": 6}, "bab": 4, "hasteActive": True}
        )
        self.assertTrue(r_sf6["flurryLegal"])
        self.assertEqual(r_sf6["flurryUsesCount"], 4)

        # Crack 4: Spell Perfection + Heighten + Reducer pre-perfection 9th-level cap
        r_sp_ok = evaluate_overlap_lockout_action_economy(
            {
                **base_lockout,
                "classLevels": {"fighter": 1},
                "bab": 1,
                "flurryActive": False,
                "hasteActive": False,
                "spellLevel": 6,
                "isHeighten": True,
                "heightenTargetLevel": 8,
                "metamagicAdjustments": [],
                "spellPerfectionActive": True,
                "spellPerfectionFreeAdj": 2,
                "reducerTotal": 1,
            }
        )
        self.assertTrue(r_sp_ok["spellLegalUnder9thCap"])
        self.assertEqual(r_sp_ok["effectiveSpellLevel"], 8)

        r_sp_over = evaluate_overlap_lockout_action_economy(
            {
                **base_lockout,
                "classLevels": {"fighter": 1},
                "bab": 1,
                "flurryActive": False,
                "hasteActive": False,
                "spellLevel": 6,
                "isHeighten": True,
                "heightenTargetLevel": 8,
                "metamagicAdjustments": [],
                "spellPerfectionActive": True,
                "spellPerfectionFreeAdj": 3,
                "reducerTotal": 1,
            }
        )
        self.assertFalse(r_sp_over["spellLegalUnder9thCap"])
        self.assertEqual(r_sp_over["effectiveSpellLevel"], 8)
        self.assertEqual(r_sp_over["castAction"], "blocked")

        # Crack 5: Paizo May 2015 FAQ Net Size Steps in overlap_polymorph_size_martial
        poly_base = {
            "spell": "beast_shape_2",
            "baseNaturalArmor": 0,
            "formNaturalArmor": 0,
            "armorBonus": 0,
            "armorHasWild": False,
            "armorMaxDex": None,
            "enlargeActive": False,
        }
        r_net_1d10 = evaluate_overlap_polymorph_size_martial(
            {
                **poly_base,
                "baseSize": "Large",
                "targetSize": "Medium",
                "weaponBaseDice": "1d10",
                "weaponBaseSize": "Large",
                "leadBladesActive": True,
                "strongJawActive": False,
                "isNaturalWeapon": False,
            }
        )
        self.assertEqual(r_net_1d10["effectiveWeaponDice"], "1d10")

        r_net_7d8 = evaluate_overlap_polymorph_size_martial(
            {
                **poly_base,
                "baseSize": "Huge",
                "targetSize": "Medium",
                "weaponBaseDice": "7d8",
                "weaponBaseSize": "Huge",
                "leadBladesActive": False,
                "strongJawActive": True,
                "isNaturalWeapon": True,
            }
        )
        self.assertEqual(r_net_7d8["effectiveWeaponDice"], "7d8")

        r_net_2d10 = evaluate_overlap_polymorph_size_martial(
            {
                **poly_base,
                "baseSize": "Colossal",
                "targetSize": "Huge",
                "weaponBaseDice": "2d10",
                "weaponBaseSize": "Colossal",
                "leadBladesActive": False,
                "strongJawActive": True,
                "isNaturalWeapon": True,
            }
        )
        self.assertEqual(r_net_2d10["effectiveWeaponDice"], "2d10")

        # Crack 6: Instant death before healing (CRB p. 189) + Orc Ferocity gating
        r_dead = evaluate_overlap_hp_regen_burn_death(
            {
                "maxHp": 40,
                "currentHp": 10,
                "conScore": 12,
                "nonlethal": 15,
                "characterLevel": 5,
                "burnPoints": 0,
                "tempPools": [],
                "incomingDamage": 25,  # 10 - 25 = -15 <= -12 -> DEAD immediately
                "incomingHealing": 30,
                "healingIsMundaneEx": False,
                "hasBleed": True,
                "hasHardToKill": False,
                "hasDiehard": False,
                "hasFerocity": False,
                "hasOrcFerocity": True,
                "orcFerocityUsedToday": False,
            }
        )
        self.assertEqual(r_dead["deathThreshold"], -12)
        self.assertEqual(r_dead["hpAfterCycle"], -15)
        self.assertEqual(r_dead["nonlethalAfterCycle"], 15)
        self.assertFalse(r_dead["bleedCleared"])
        self.assertEqual(r_dead["condition"], "dead")

        r_orc = evaluate_overlap_hp_regen_burn_death(
            {
                "maxHp": 40,
                "currentHp": 5,
                "conScore": 14,
                "nonlethal": 0,
                "characterLevel": 5,
                "burnPoints": 0,
                "tempPools": [],
                "incomingDamage": 15,  # 5 - 15 = -10 > -14 (alive)
                "incomingHealing": 5,  # -10 + 5 = -5 < 0
                "healingIsMundaneEx": False,
                "hasBleed": False,
                "hasHardToKill": False,
                "hasDiehard": False,
                "hasFerocity": False,
                "hasOrcFerocity": True,
                "orcFerocityUsedToday": False,
            }
        )
        self.assertEqual(r_orc["hpAfterCycle"], -5)
        self.assertEqual(r_orc["condition"], "staggered")


if __name__ == "__main__":
    unittest.main(verbosity=2)
