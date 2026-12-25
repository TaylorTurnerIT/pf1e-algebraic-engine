"""Wave 18 Unit Tests for Extended RAW Differential Fuzz Oracle Families.

Verifies all 4 new opt-in families in `pf1_sys/differential_fuzz_oracle.py`
while preserving 100% backward compatibility with the core 4 families and
`pf1e-next/tools/differential-fuzzer/protocol.ts`:
  1. `concentration_psychic`
  2. `crit_and_immune`
  3. `polymorph_size_ladder`
  4. `kineticist_burn_overflow`

Run with:
  PYTHONPATH=. .venv/bin/python tests/test_wave18_oracle_families.py
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import unittest

from pf1_sys.differential_fuzz_oracle import (
    ALL_CAPABILITY_PROFILES,
    ALL_FAMILIES,
    EXTENDED_FAMILIES,
    PRE_POLYMORPH_SIZE_ADJUSTMENTS,
    SCHEMA_VERSION,
    SUPPORTED_FAMILIES,
    OracleContext,
    iter_cases,
    scale_damage_die_by_size,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestWave18OracleFamilies(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = OracleContext.build()

    def test_backward_compat_constants_and_cli(self) -> None:
        self.assertEqual(
            ALL_FAMILIES,
            ("legality", "derived_sheet", "combat_spell", "stateful_mutation"),
        )
        self.assertEqual(
            EXTENDED_FAMILIES,
            (
                "concentration_psychic",
                "crit_and_immune",
                "polymorph_size_ladder",
                "kineticist_burn_overflow",
            ),
        )
        self.assertEqual(SUPPORTED_FAMILIES[: len(ALL_FAMILIES) + len(EXTENDED_FAMILIES)], ALL_FAMILIES + EXTENDED_FAMILIES)
        self.assertGreaterEqual(len(SUPPORTED_FAMILIES), len(ALL_FAMILIES) + len(EXTENDED_FAMILIES))

        # Default CLI must emit ONLY the core 4 families
        p_def = subprocess.run(
            [sys.executable, "pf1_sys/differential_fuzz_oracle.py", "--seed", "18", "--count", "16"],
            cwd=str(REPO_ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
        default_fams = {json.loads(ln)["family"] for ln in p_def.stdout.splitlines() if ln.strip()}
        self.assertEqual(default_fams, set(ALL_FAMILIES))

        # --include-extended emits all 8 families deterministically
        cmd_ext = [
            sys.executable,
            "pf1_sys/differential_fuzz_oracle.py",
            "--seed",
            "18",
            "--count",
            "24",
            "--include-extended",
        ]
        p1 = subprocess.run(cmd_ext, cwd=str(REPO_ROOT), check=True, capture_output=True)
        p2 = subprocess.run(cmd_ext, cwd=str(REPO_ROOT), check=True, capture_output=True)
        self.assertEqual(p1.stdout, p2.stdout)
        ext_fams = {json.loads(ln)["family"] for ln in p1.stdout.decode("utf-8").splitlines() if ln.strip()}
        self.assertEqual(ext_fams, set(ALL_FAMILIES + EXTENDED_FAMILIES))

        # Selecting extended families explicitly by --families works cleanly
        p_sel = subprocess.run(
            [
                sys.executable,
                "pf1_sys/differential_fuzz_oracle.py",
                "--seed",
                "2026",
                "--count",
                "20",
                "--families",
                ",".join(EXTENDED_FAMILIES),
            ],
            cwd=str(REPO_ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
        sel_recs = [json.loads(ln) for ln in p_sel.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(sel_recs), 20)
        self.assertEqual({r["family"] for r in sel_recs}, set(EXTENDED_FAMILIES))

    def test_concentration_psychic_family_raw_laws(self) -> None:
        recs = list(iter_cases(self.ctx, seed=1801, count=600, families=("concentration_psychic",)))
        triggers_seen = set()
        saw_logical_waives_emotion_keeps_thought = False
        saw_intuitive_waives_thought_blocks_emotion = False
        saw_arcane_silence_block = False
        saw_psychic_ignores_asf_silence = False

        for r in recs:
            self.assertEqual(r["schemaVersion"], SCHEMA_VERSION)
            self.assertIs(r["original_book_verified"], False)
            self.assertTrue(set(r["profiles"]).issubset(ALL_CAPABILITY_PROFILES))
            inp = r["input"]
            exp = r["expected"]
            sl = inp["spellLevel"]
            trig = inp["trigger"]
            triggers_seen.add(trig)

            # Verify exact CRB Table 9-1 base DC
            if trig == "cast_defensively":
                want_base = 15 + 2 * sl
            elif trig == "injury":
                want_base = 10 + inp["damageTaken"] + sl
            elif trig == "continuous_damage":
                want_base = 10 + (inp["damageTaken"] // 2) + sl
            elif trig == "grappled":
                want_base = 10 + inp["grapplerCmb"] + sl
            elif trig == "violent_motion":
                want_base = 15 + sl
            else:
                self.assertEqual(trig, "distracting_spell")
                want_base = inp["distractingSpellSaveDc"] + sl
            self.assertEqual(exp["baseConcentrationDc"], want_base)

            if inp["tradition"] == "psychic":
                self.assertTrue(exp["ignoresAsf"])
                self.assertTrue(exp["ignoresSilence"])
                self.assertEqual(exp["effectiveAsfPct"], 0.0)
                if inp["inSilence"] and inp["armorAsfPct"] > 0 and exp["canCast"]:
                    saw_psychic_ignores_asf_silence = True

                # Thought +10 waived strictly by Intuitive Spell or centered (NOT Logical Spell!)
                want_thought = (
                    10
                    if (inp["hasThoughtComponent"] and (not inp["centered"]) and (not inp["hasIntuitiveSpell"]))
                    else 0
                )
                self.assertEqual(exp["thoughtDcPenalty"], want_thought)

                # Emotion blocked by shaken/frightened/panicked/cowering waived strictly by Logical Spell or immunity (NOT Intuitive Spell!)
                has_fear = bool(set(inp["activeConditions"]) & {"shaken", "frightened", "panicked", "cowering"})
                want_blocked = bool(
                    inp["hasEmotionComponent"]
                    and has_fear
                    and (not inp["hasLogicalSpell"])
                    and (not inp["hasEmotionImmunity"])
                )
                self.assertEqual(exp["canCast"], not want_blocked)
                if exp["canCast"]:
                    self.assertEqual(exp["concentrationDc"], want_base + want_thought)
                    self.assertEqual(
                        exp["concentrationPassed"],
                        (inp["d20Roll"] + exp["concentrationBonus"]) >= exp["concentrationDc"],
                    )
                if (
                    has_fear
                    and inp["hasEmotionComponent"]
                    and inp["hasThoughtComponent"]
                    and (not inp["centered"])
                    and (not inp["hasEmotionImmunity"])
                ):
                    if inp["hasLogicalSpell"] and (not inp["hasIntuitiveSpell"]):
                        saw_logical_waives_emotion_keeps_thought = True
                        self.assertTrue(exp["canCast"])
                        self.assertEqual(exp["thoughtDcPenalty"], 10)
                    if inp["hasIntuitiveSpell"] and (not inp["hasLogicalSpell"]):
                        saw_intuitive_waives_thought_blocks_emotion = True
                        self.assertFalse(exp["canCast"])
                        self.assertEqual(exp["thoughtDcPenalty"], 0)
            else:
                self.assertEqual(exp["thoughtDcPenalty"], 0)
                if inp["inSilence"]:
                    saw_arcane_silence_block = True
                    self.assertFalse(exp["canCast"])
                else:
                    self.assertTrue(exp["canCast"])
                    self.assertEqual(exp["concentrationDc"], want_base)

        self.assertEqual(
            triggers_seen,
            {"cast_defensively", "injury", "continuous_damage", "grappled", "violent_motion", "distracting_spell"},
        )
        self.assertTrue(saw_logical_waives_emotion_keeps_thought)
        self.assertTrue(saw_intuitive_waives_thought_blocks_emotion)
        self.assertTrue(saw_arcane_silence_block)
        self.assertTrue(saw_psychic_ignores_asf_silence)

    def test_crit_and_immune_family_raw_laws(self) -> None:
        recs = list(iter_cases(self.ctx, seed=1802, count=500, families=("crit_and_immune",)))
        seen_kinds = set()
        saw_nat1_miss = False
        saw_nat20_hit = False
        saw_crit_focus_confirm = False
        saw_vs_crit_nonmult = False
        saw_incorp_gt_crit = False
        saw_incorp_nogt_blocked = False

        for r in recs:
            self.assertIs(r["original_book_verified"], False)
            inp = r["input"]
            exp = r["expected"]
            tk = inp["targetKind"]
            seen_kinds.add(tk)

            # Nat 1 auto-miss / Nat 20 auto-hit
            if inp["attackD20"] == 1:
                saw_nat1_miss = True
                self.assertFalse(exp["hits"])
                self.assertEqual(exp["totalDamage"], 0)
            elif inp["attackD20"] == 20:
                saw_nat20_hit = True
                self.assertTrue(exp["hits"])

            # Critical Focus +4 on confirmation roll
            want_conf_bonus = inp["attackBonus"] + (4 if inp["hasCriticalFocus"] else 0) + inp["confirmMiscBonus"]
            self.assertEqual(exp["confirmBonus"], want_conf_bonus)

            # Crit immunity checks
            want_immune = tk in ("elemental", "ooze", "swarm", "incorporeal_no_gt")
            self.assertEqual(exp["targetCritImmune"], want_immune)
            if want_immune:
                self.assertFalse(exp["confirmedCrit"])
            if tk == "incorporeal_no_gt" and exp["threatensCrit"]:
                saw_incorp_nogt_blocked = True
                self.assertFalse(exp["confirmedCrit"])
            if tk == "incorporeal_gt" and exp["confirmedCrit"]:
                saw_incorp_gt_crit = True

            # Vital Strike extra dice NEVER multiply on crit and NEVER multiply static bonus
            if exp["hits"]:
                want_vs_extra = inp["weaponDiceRoll"] * (inp["vitalStrikeMult"] - 1)
                self.assertEqual(exp["vitalStrikeExtraDamage"], want_vs_extra)
                mult = inp["critMult"] if exp["confirmedCrit"] else 1
                want_non_prec = (inp["weaponDiceRoll"] + inp["staticBonus"]) * mult + inp["bonusDiceDamage"] + want_vs_extra
                self.assertEqual(exp["nonPrecisionDamage"], want_non_prec)
                if exp["confirmedCrit"] and inp["vitalStrikeMult"] >= 2:
                    saw_vs_crit_nonmult = True
                if exp["confirmedCrit"] and inp["hasCriticalFocus"]:
                    saw_crit_focus_confirm = True

        self.assertEqual(
            seen_kinds,
            {"humanoid", "elemental", "ooze", "swarm", "incorporeal_no_gt", "incorporeal_gt"},
        )
        self.assertTrue(saw_nat1_miss)
        self.assertTrue(saw_nat20_hit)
        self.assertTrue(saw_crit_focus_confirm)
        self.assertTrue(saw_vs_crit_nonmult)
        self.assertTrue(saw_incorp_gt_crit)
        self.assertTrue(saw_incorp_nogt_blocked)

    def test_polymorph_size_ladder_family_raw_laws(self) -> None:
        # Direct CRB Table 6-5 & May 2015 Size FAQ anchor vectors
        self.assertEqual(scale_damage_die_by_size("1d2", "Medium", 1), "1d3")
        self.assertEqual(scale_damage_die_by_size("1d6", "Medium", 1), "1d8")
        self.assertEqual(scale_damage_die_by_size("1d8", "Medium", 1), "2d6")
        self.assertEqual(scale_damage_die_by_size("1d12", "Medium", 1), "3d6")
        self.assertEqual(scale_damage_die_by_size("2d4", "Medium", 1), "2d6")
        self.assertEqual(scale_damage_die_by_size("2d10", "Medium", 1), "4d8")
        self.assertEqual(scale_damage_die_by_size("2d10", "Medium", -1), "2d8")
        self.assertEqual(scale_damage_die_by_size("2d6", "Medium", 2, is_strong_jaw=True), "4d6")
        self.assertEqual(scale_damage_die_by_size("8d6", "Medium", 2, is_strong_jaw=True), "16d6")
        self.assertEqual(scale_damage_die_by_size("4d8", "Gargantuan", 2, is_strong_jaw=True), "8d8")

        # Verify CRB p. 212 pre-polymorph base-size shifts
        self.assertEqual(PRE_POLYMORPH_SIZE_ADJUSTMENTS["Fine"], {"str": 10, "dex": -8, "con": 0})
        self.assertEqual(PRE_POLYMORPH_SIZE_ADJUSTMENTS["Small"], {"str": 0, "dex": 0, "con": 0})
        self.assertEqual(PRE_POLYMORPH_SIZE_ADJUSTMENTS["Medium"], {"str": 0, "dex": 0, "con": 0})
        self.assertEqual(PRE_POLYMORPH_SIZE_ADJUSTMENTS["Colossal"], {"str": -16, "dex": 4, "con": -8})

        recs = list(iter_cases(self.ctx, seed=1803, count=400, families=("polymorph_size_ladder",)))
        saw_cave_ooze_zero_na = False
        saw_poly_suppresses_enlarge = False
        saw_non_stacking_na_with_amulet = False
        for r in recs:
            self.assertIs(r["original_book_verified"], False)
            inp = r["input"]
            exp = r["expected"]

            # Cave Druid Ooze forms grant 0 NA (APG p. 98)
            if inp["formId"].startswith("cave_druid_ooze"):
                saw_cave_ooze_zero_na = True
                self.assertEqual(inp["formNaturalArmor"], 0)
                self.assertTrue(exp["isCaveDruidOozeZeroNa"])

            # Polymorph suppresses Enlarge Person while preserving Strong Jaw (+2)
            if inp["polymorphActive"] and inp["enlargePersonActive"]:
                saw_poly_suppresses_enlarge = True
                self.assertTrue(exp["enlargePersonSuppressedByPolymorph"])
                if inp["strongJawActive"]:
                    self.assertEqual(exp["effectiveSizeSteps"], 2)

            # CRB p. 212: Polymorph replaces racial natural armor with formNaturalArmor (even when 0), while Amulet of NA enhancement stacks
            want_base_na = inp["formNaturalArmor"] if inp["polymorphActive"] else inp["racialNaturalArmor"]
            self.assertEqual(exp["baseNaturalArmorNonStacking"], want_base_na)
            self.assertEqual(exp["activeNaturalArmor"], want_base_na + inp["amuletNaturalArmorEnhancement"])
            if inp["polymorphActive"] and inp["racialNaturalArmor"] > 0 and inp["formNaturalArmor"] > 0 and inp["amuletNaturalArmorEnhancement"] > 0:
                saw_non_stacking_na_with_amulet = True
            if inp["polymorphActive"]:
                self.assertEqual(exp["activeArmorBonus"], 0)
                self.assertEqual(exp["activeShieldBonus"], 0)
            # Paizo May 2015 FAQ: zero net size steps must preserve baseDie unchanged
            if exp["totalSizeSteps"] == 0:
                self.assertEqual(exp["scaledDieFromBase"], inp["baseDie"])

        # Explicit Wave-D Crack 5 net-0 size-step checks on scale_damage_die_by_size
        self.assertEqual(scale_damage_die_by_size("1d10", "Large", -1 + 1, is_strong_jaw=False), "1d10")
        self.assertEqual(scale_damage_die_by_size("7d8", "Huge", -2 + 2, is_strong_jaw=True), "7d8")
        self.assertEqual(scale_damage_die_by_size("2d10", "Colossal", -2 + 2, is_strong_jaw=True), "2d10")

        self.assertTrue(saw_cave_ooze_zero_na)
        self.assertTrue(saw_poly_suppresses_enlarge)
        self.assertTrue(saw_non_stacking_na_with_amulet)

    def test_kineticist_burn_overflow_family_raw_laws(self) -> None:
        recs = list(iter_cases(self.ctx, seed=1804, count=600, families=("kineticist_burn_overflow",)))
        seen_tiers = set()
        saw_buffer_gt1_rejected = False
        saw_immune_nonlethal_rejected = False
        saw_fortification_nonzero = False

        for r in recs:
            self.assertIs(r["original_book_verified"], False)
            inp = r["input"]
            exp = r["expected"]
            lvl = inp["kineticistLevel"]
            burn_after = exp["totalBurnAfter"]

            # Exact Elemental Overflow tiers [2,2] / [4,2,2] / [6,4,2]
            if lvl >= 16 and burn_after >= 7:
                want_stats = [6, 4, 2]
            elif lvl >= 11 and burn_after >= 5:
                want_stats = [4, 2, 2]
            elif lvl >= 6 and burn_after >= 3:
                want_stats = [2, 2]
            else:
                want_stats = []
            self.assertEqual(exp["overflowStatBonusesAfter"], want_stats)
            if want_stats:
                seen_tiers.add(tuple(want_stats))

            # Exact 5% * burn fortification at L3+ (capped at 100%)
            want_fort = 0 if (lvl < 3 or burn_after <= 0) else min(100, 5 * burn_after)
            self.assertEqual(exp["overflowFortificationChancePct"], want_fort)
            if want_fort > 0:
                saw_fortification_nonzero = True

            # Internal Buffer > 1 per wild talent is ALWAYS rejected (even at L11/L16)
            if inp["internalBufferSpent"] > 1:
                saw_buffer_gt1_rejected = True
                self.assertFalse(exp["canUseBlast"])

            # immuneNonlethal rejects any positive netBurn
            if inp["immuneNonlethal"] and exp["netBurn"] > 0:
                saw_immune_nonlethal_rejected = True
                self.assertFalse(exp["canUseBlast"])

            # Multiclass nonlethal damage uses characterLevel * totalBurnAfter
            self.assertEqual(exp["unhealableNonlethalDamage"], inp["characterLevel"] * burn_after)

        self.assertEqual(seen_tiers, {(2, 2), (4, 2, 2), (6, 4, 2)})
        self.assertTrue(saw_buffer_gt1_rejected)
        self.assertTrue(saw_immune_nonlethal_rejected)
        self.assertTrue(saw_fortification_nonzero)


if __name__ == "__main__":
    unittest.main(verbosity=2)
