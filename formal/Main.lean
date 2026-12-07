import PF1e

open PF1e

/-- Ground kernel witness tests verified via `decide` directly inside Lean 4. -/
def sampleLegalQinggongZenArcher : BuildCertificate :=
  { alignment := .LN
    classLevels :=
      [ { classId := "class:monk"
          className := "Monk"
          levels := 12
          alignmentReq := .anyLawful
          grantedFeatures := ["class_feature:monk:unarmed_strike", "class_feature:monk:ki_pool", "class_feature:monk:flurry_of_blows", "class_feature:monk:slow_fall"]
        } ]
    archetypes :=
      [ { id := "archetype:monk:zen-archer", baseClass := "Monk", baseClassId := "class:monk", replaces := ["class_feature:monk:flurry_of_blows"], alters := ["class_feature:monk:unarmed_strike"], optionalReplacement := false }
      , { id := "archetype:monk:qinggong-monk", baseClass := "Monk", baseClassId := "class:monk", replaces := [], alters := [], optionalReplacement := true, selectedSwaps := ["class_feature:monk:slow_fall"] }
      ]
    requiredFeatures := ["class_feature:monk:ki_pool"]
    scheduledFeats :=
      [ { id := "feat:point_blank_shot", takenLevel := 1, selectionOrder := 0 }
      , { id := "feat:precise_shot", takenLevel := 1, selectionOrder := 1, prereqIds := ["feat:point_blank_shot"] }
      ]
    traits := [{ id := "trait:reactionary", category := .combat }, { id := "trait:magical-lineage", category := .magic }]
    equippedSlots := [.belt, .headband, .shoulders, .ring, .ring, .slotless, .slotless]
    enchants := [{ baseEnhancement := 5, specialEquiv := 5 }]
    prestigeEntries := []
    totalGoldSpent := 140000
    wblCap := 185000
  }

def sampleIllegalVivisectionistBombchucker : BuildCertificate :=
  { alignment := .N
    classLevels :=
      [ { classId := "class:alchemist"
          className := "Alchemist"
          levels := 10
          alignmentReq := .any
          grantedFeatures := ["class_feature:alchemist:bombs", "class_feature:alchemist:mutagen"]
        } ]
    archetypes :=
      [ { id := "archetype:alchemist:vivisectionist", baseClass := "Alchemist", baseClassId := "class:alchemist", replaces := ["class_feature:alchemist:bombs"], alters := [], optionalReplacement := false } ]
    requiredFeatures := ["class_feature:alchemist:bombs"]
    traits := [{ id := "trait:reactionary", category := .combat }]
    equippedSlots := [.belt]
    enchants := [{ baseEnhancement := 1, specialEquiv := 1 }]
    prestigeEntries := []
    totalGoldSpent := 10000
    wblCap := 108000
  }

/-- ARCH-01 witness: Qinggong selecting a swap on `flurry_of_blows` (already replaced by Zen Archer) IS REJECTED! -/
def sampleIllegalQinggongConflictSwap : BuildCertificate :=
  { sampleLegalQinggongZenArcher with
    archetypes :=
      [ { id := "archetype:monk:zen-archer", baseClass := "Monk", baseClassId := "class:monk", replaces := ["class_feature:monk:flurry_of_blows"], alters := ["class_feature:monk:unarmed_strike"], optionalReplacement := false }
      , { id := "archetype:monk:qinggong-monk", baseClass := "Monk", baseClassId := "class:monk", replaces := [], alters := [], optionalReplacement := true, selectedSwaps := ["class_feature:monk:flurry_of_blows"] }
      ]
  }

theorem witness_qinggong_zen_archer_legal :
    buildCertificateLegal sampleLegalQinggongZenArcher = true := by
  decide

theorem witness_vivisectionist_bombchucker_illegal :
    buildCertificateLegal sampleIllegalVivisectionistBombchucker = false := by
  decide

theorem witness_qinggong_conflicting_swap_illegal :
    buildCertificateLegal sampleIllegalQinggongConflictSwap = false := by
  decide

def sampleSpoofedWizardSmite : BuildCertificate :=
  { alignment := .LG
    classLevels :=
      [ { classId := "class:wizard"
          className := "Wizard"
          levels := 10
          babRate := .full
          alignmentReq := .any
          grantedFeatures := ["class_feature:paladin:smite_evil"]
        } ]
    archetypes := []
    requiredFeatures := ["class_feature:paladin:smite_evil"]
    traits := []
    equippedSlots := [.headband]
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 4000
    wblCap := 62000
  }

theorem witness_spoofed_wizard_smite_illegal :
    buildCertificateLegal sampleSpoofedWizardSmite = false := by
  decide

/-! ### CEGAR Round-1 Negative Witnesses (CRACK-01, CRACK-02, CRACK-03, CRACK-08, CRACK-09, CRACK-15) -/

/-- CRACK-01 negative witness: Chaotic Evil Paladin spoofing `alignmentReq := .any` IS REJECTED! -/
def sampleCePaladinSpoof : BuildCertificate :=
  { alignment := .CE
    classLevels :=
      [ { classId := "class:paladin"
          className := "Paladin"
          levels := 5
          alignmentReq := .any
        } ]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 0
    wblCap := 10500
  }

theorem witness_ce_paladin_illegal :
    buildCertificateLegal sampleCePaladinSpoof = false := by
  decide

/-- CRACK-02 negative witness: Duplicate `class:eldritch_knight` rows + empty `prestigeEntries` IS REJECTED! -/
def sampleFakeEk20 : BuildCertificate :=
  { alignment := .N
    classLevels :=
      [ { classId := "class:eldritch_knight", className := "Eldritch Knight", levels := 10 }
      , { classId := "class:eldritch_knight", className := "Eldritch Knight", levels := 10 }
      ]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 0
    wblCap := 880000
  }

theorem witness_fake_ek20_illegal :
    buildCertificateLegal sampleFakeEk20 = false := by
  decide

/-- CRACK-08 negative witness: Level 1 Wizard with 4 high-BAB/high-stat feats and 3 traits (0 drawbacks) IS REJECTED! -/
def sampleTenTraitOverfeatedWiz : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 1 }]
    archetypes := []
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:f1", takenLevel := 1, selectionOrder := 0, requiredBab := 16, requiredBaseAbility := 25 }
      , { id := "feat:f2", takenLevel := 1, selectionOrder := 1, requiredBab := 16, requiredBaseAbility := 25 }
      , { id := "feat:f3", takenLevel := 1, selectionOrder := 2 }
      , { id := "feat:f4", takenLevel := 1, selectionOrder := 3 }
      ]
    traits :=
      [ { id := "t1", category := .combat }
      , { id := "t2", category := .magic }
      , { id := "t3", category := .social }
      ]
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 0
    wblCap := 150
  }

theorem witness_ten_trait_overfeated_wiz_illegal :
    buildCertificateLegal sampleTenTraitOverfeatedWiz = false := by
  decide

/-- CRACK-15 negative witness: Level 1 Fighter claiming 9th-level *Wish* IS REJECTED! -/
def sampleL1FighterWish : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    spellCasts :=
      [ { spellId := "spell:wish", spellLevel := 9, castingStat := 20, effectiveCasterLevel := 17, requiredCasterLevel := 17 } ]
    totalGoldSpent := 0
    wblCap := 150
  }

theorem witness_l1_fighter_wish_illegal :
    buildCertificateLegal sampleL1FighterWish = false := by
  decide

/-- CRACK-01/03/09 negative witnesses: Unchained Rogue + Ninja, empty prestige skill ranks,
    and case-mismatched Monk archetype overlaps ARE ALL REJECTED! -/
def sampleUnchainedRogueNinja : BuildCertificate :=
  { alignment := .N
    classLevels :=
      [ { classId := "class:unchained_rogue", className := "Unchained Rogue", levels := 2 }
      , { classId := "class:ninja", className := "Ninja", levels := 2 }
      ]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 0
    wblCap := 6000
  }

theorem witness_unchained_rogue_ninja_and_prestige_skills_illegal :
    buildCertificateLegal sampleUnchainedRogueNinja = false ∧
    prestigeEntryLegal .N 5 5
      { requiredAlignment := .any
        requiredBab := 0
        preEntryBab := 5
        preEntryHitDice := 5
        requiredSkillRanks := [("spellcraft", 5)]
        buildSkillRanks := []
        requiredFeats := []
        buildFeats := []
        requiresTrueSpellcasting := false
        hasTrueSpellLevel := false
        hasSlaOnly := false } = false ∧
    archetypePairLegal
      { id := "arch:1", baseClass := "Monk", replaces := ["flurry_of_blows"], alters := [] }
      { id := "arch:2", baseClass := "monk", replaces := ["flurry_of_blows"], alters := [] } = false := by
  decide

/-! ### CEGAR Round-2 Differential Witnesses (All 8 `T46` Z3-vs-Lean Parity Fixes) -/

/-- T46_DIFF_FRAC_BAB_HELLKNIGHT: Fractional BAB unlocks Hellknight at L8 (`preEntryBab = 5`),
    while standard per-class flooring rejects it (`preEntryBab = 4 < 5`). -/
def sampleFracBabHellknight (useFrac : Bool) : BuildCertificate :=
  { alignment := .LN
    classLevels :=
      [ { classId := "class:fighter", className := "Fighter", levels := 1 }
      , { classId := "class:cleric", className := "Cleric", levels := 2 }
      , { classId := "class:rogue", className := "Rogue", levels := 2 }
      , { classId := "class:druid", className := "Druid", levels := 2 }
      , { classId := "class:hellknight", className := "Hellknight", levels := 1 }
      ]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries :=
      [ { classId := "class:hellknight"
          requiredAlignment := .anyLawful
          requiredBab := 5
          preEntryBab := 4
          preEntryHitDice := 7
          requiredSkillRanks := [("Intimidate", 5), ("Knowledge (planes)", 2)]
          buildSkillRanks := [("Intimidate", 5), ("Knowledge (planes)", 2)]
          requiredFeats := []
          buildFeats := []
          requiresTrueSpellcasting := false
          hasTrueSpellLevel := false
          hasSlaOnly := false } ]
    useFractionalBonuses := useFrac
    skillRanks := [("Intimidate", 5), ("Knowledge (planes)", 2)]
    totalGoldSpent := 0
    wblCap := 33000
  }

theorem witness_frac_bab_hellknight_parity :
    buildCertificateLegal (sampleFracBabHellknight true) = true ∧
    buildCertificateLegal (sampleFracBabHellknight false) = false := by
  decide

/-- T46_DIFF_FRAC_BAB_POWER_ATTACK: Fractional BAB unlocks Power Attack (`BAB >= 1`) for
    `Cleric 1 / Wizard 1 / Rogue 1 / Druid 1`, while standard flooring rejects it (`BAB = 0`). -/
def sampleFracBabPowerAttack (useFrac : Bool) : BuildCertificate :=
  { alignment := .N
    classLevels :=
      [ { classId := "class:cleric", className := "Cleric", levels := 1 }
      , { classId := "class:wizard", className := "Wizard", levels := 1 }
      , { classId := "class:rogue", className := "Rogue", levels := 1 }
      , { classId := "class:druid", className := "Druid", levels := 1 }
      ]
    archetypes := []
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:power_attack"
          takenLevel := 3
          selectionOrder := 0
          requiredBab := 1
          requiredBaseAbility := 13
          requiredAbilities := [("str", 13)] } ]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    useFractionalBonuses := useFrac
    baseAbilities := [("str", 14), ("dex", 14), ("con", 14), ("int", 12), ("wis", 12), ("cha", 10)]
    totalGoldSpent := 0
    wblCap := 6000
  }

theorem witness_frac_bab_power_attack_parity :
    buildCertificateLegal (sampleFracBabPowerAttack true) = true ∧
    buildCertificateLegal (sampleFracBabPowerAttack false) = false := by
  decide

/-- T46_DIFF_PACT_WIZARD_5_BONUS_FEAT: Pact Wizard 5 replaces `class_feature:wizard:bonus_feats`,
    so claiming 5 feats at L5 exceeds its 4-slot budget and IS REJECTED! -/
def sampleIllegalPactWizard5BonusFeat : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 5 }]
    archetypes :=
      [ { id := "archetype:wizard:pact-wizard-haunted-heroes"
          baseClass := "Wizard"
          baseClassId := "class:wizard"
          replaces := ["class_feature:wizard:bonus_feats"]
          alters := ["class_feature:wizard:spells"] } ]
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:toughness", takenLevel := 1, selectionOrder := 0 }
      , { id := "feat:improved_initiative", takenLevel := 1, selectionOrder := 1 }
      , { id := "feat:combat_casting", takenLevel := 3, selectionOrder := 2 }
      , { id := "feat:dodge", takenLevel := 5, selectionOrder := 3 }
      , { id := "feat:extend_spell", takenLevel := 5, selectionOrder := 4 }
      ]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 0
    wblCap := 10500
  }

theorem witness_pact_wizard_5_bonus_feat_illegal :
    buildCertificateLegal sampleIllegalPactWizard5BonusFeat = false := by
  decide

/-- T46_DIFF_BASE_STR_26_ILLEGAL: Base Strength 26 (`> 25`) IS REJECTED! -/
def sampleIllegalBaseStr26 : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    baseAbilities := [("str", 26), ("dex", 12), ("con", 12), ("int", 10), ("wis", 10), ("cha", 8)]
    totalGoldSpent := 0
    wblCap := 1000
  }

theorem witness_base_str_26_illegal :
    buildCertificateLegal sampleIllegalBaseStr26 = false := by
  decide

/-- T46_DIFF_INHERENT_STR_6_ILLEGAL: Inherent Strength +6 (`> 5`) IS REJECTED! -/
def sampleIllegalInherentStr6 : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 20 }]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    inherentBonuses := [("str", 6)]
    totalGoldSpent := 0
    wblCap := 880000
  }

theorem witness_inherent_str_6_illegal :
    buildCertificateLegal sampleIllegalInherentStr6 = false := by
  decide

/-- T46_DIFF_DEX10_DODGE_FIGHTER: Dex 10 Fighter taking Dodge (`requiredAbilities := [("dex", 13)]`) IS REJECTED! -/
def sampleIllegalDex10DodgeFighter : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
    archetypes := []
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:dodge"
          takenLevel := 1
          selectionOrder := 0
          requiredBaseAbility := 13
          requiredAbilities := [("dex", 13)] } ]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    baseAbilities := [("str", 16), ("dex", 10), ("con", 14), ("int", 10), ("wis", 10), ("cha", 8)]
    totalGoldSpent := 0
    wblCap := 1000
  }

theorem witness_dex10_dodge_fighter_illegal :
    buildCertificateLegal sampleIllegalDex10DodgeFighter = false := by
  decide

/-- T46_DIFF_SKILL_RANKS_OVER_LEVEL: Level 3 Fighter claiming 5 Perception ranks IS REJECTED! -/
def sampleIllegalSkillRanksOverLevel : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 3 }]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    skillRanks := [("Perception", 5)]
    totalGoldSpent := 0
    wblCap := 3000
  }

theorem witness_skill_ranks_over_level_illegal :
    buildCertificateLegal sampleIllegalSkillRanksOverLevel = false := by
  decide

/-- T46_DIFF_NEGATIVE_COST_ITEM: Negative-cost item (`-5000` gp) IS REJECTED! -/
def sampleIllegalNegativeCostItem : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 5 }]
    archetypes := []
    requiredFeatures := []
    traits := []
    equippedSlots := [.ring]
    enchants := []
    prestigeEntries := []
    itemCosts := [-5000]
    totalGoldSpent := 0
    wblCap := 10500
  }

theorem witness_negative_cost_item_illegal :
    buildCertificateLegal sampleIllegalNegativeCostItem = false := by
  decide

/-! ### Optional 3PP EitR 2021 Witnesses (`useElephantInTheRoom := true`) -/

/-- EitR Witness 1: `Dodge` at L1 satisfies `Spring Attack` (`["feat:dodge", "feat:mobility"]`) under EitR,
    while 1PP rejects it without `Mobility`. -/
theorem witness_eitr_spring_attack_without_mobility_parity :
    buildCertificateLegal (springAttackWithoutMobilityCert true) = true ∧
    buildCertificateLegal (springAttackWithoutMobilityCert false) = false := by
  decide

/-- EitR Witness 2: Taking removed 1PP feats (`feat:power_attack` or `feat:mobility`) under EitR IS REJECTED. -/
def sampleEitrRemovedPowerAttack : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
    archetypes := []
    requiredFeatures := []
    scheduledFeats := [{ id := "feat:power_attack", takenLevel := 1, selectionOrder := 0, requiredBab := 1 }]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    totalGoldSpent := 0
    wblCap := 1000
    useElephantInTheRoom := true
  }

def sampleEitrRemovedMobility : BuildCertificate :=
  { sampleEitrRemovedPowerAttack with
    scheduledFeats := [{ id := "feat:mobility", takenLevel := 1, selectionOrder := 0 }]
  }

theorem witness_eitr_rejects_removed_power_attack_and_mobility :
    buildCertificateLegal sampleEitrRemovedPowerAttack = false ∧
    buildCertificateLegal sampleEitrRemovedMobility = false := by
  decide

/-- EitR Witness 3: `Furious Focus` (`prereqIds := ["feat:power_attack"]`) is legal for Fighter 1 (BAB 1)
    under EitR via Risky Strike without taking `Power Attack`, rejected under 1PP, and rejected for
    Wizard 1 (BAB 0) even under EitR. -/
def sampleEitrFuriousFocus (cid cname : String) (useEitR : Bool) : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := cid, className := cname, levels := 1 }]
    archetypes := []
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:furious_focus"
          takenLevel := 1
          selectionOrder := 0
          prereqIds := ["feat:power_attack"]
          requiredAbilities := [("str", 13)] } ]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    baseAbilities := [("str", 14), ("dex", 12), ("con", 12), ("int", 10), ("wis", 10), ("cha", 8)]
    totalGoldSpent := 0
    wblCap := 1000
    useElephantInTheRoom := useEitR
  }

theorem witness_eitr_furious_focus_risky_strike_bab1 :
    buildCertificateLegal (sampleEitrFuriousFocus "class:fighter" "Fighter" true) = true ∧
    buildCertificateLegal (sampleEitrFuriousFocus "class:fighter" "Fighter" false) = false ∧
    buildCertificateLegal (sampleEitrFuriousFocus "class:wizard" "Wizard" true) = false := by
  decide

/-- EitR Witness 4: `Deft Maneuvers`, `Powerful Maneuvers`, and `Unarmed Combatant` unlock
    `Greater Trip`, `Greater Bull Rush`, and `Stunning Fist` in a Fighter 6 build under EitR. -/
def sampleEitrManeuverFighter (useEitR : Bool) : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 6 }]
    archetypes := []
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:deft_maneuvers", takenLevel := 1, selectionOrder := 0, requiredAbilities := [("dex", 13)] }
      , { id := "feat:powerful_maneuvers", takenLevel := 1, selectionOrder := 1, requiredBab := 1, requiredAbilities := [("str", 13)] }
      , { id := "feat:unarmed_combatant", takenLevel := 2, selectionOrder := 0, requiredAbilities := [("dex", 13)] }
      , { id := "feat:greater_trip", takenLevel := 6, selectionOrder := 0, requiredBab := 6, prereqIds := ["feat:improved_trip", "feat:combat_expertise"] }
      , { id := "feat:greater_bull_rush", takenLevel := 6, selectionOrder := 1, requiredBab := 6, prereqIds := ["feat:improved_bull_rush", "feat:power_attack"] }
      , { id := "feat:stunning_fist", takenLevel := 6, selectionOrder := 2, requiredAbilities := [("dex", 13), ("wis", 13)], prereqIds := ["feat:improved_unarmed_strike"] }
      ]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    baseAbilities := [("str", 16), ("dex", 14), ("con", 14), ("int", 10), ("wis", 13), ("cha", 8)]
    totalGoldSpent := 0
    wblCap := 16000
    useElephantInTheRoom := useEitR
  }

theorem witness_eitr_maneuver_chains_and_unarmed_combatant :
    buildCertificateLegal (sampleEitrManeuverFighter true) = true ∧
    buildCertificateLegal (sampleEitrManeuverFighter false) = false := by
  decide

/-- EitR Witness 5: Concrete `Savage Charge` Vital Strike and `GTWF` BAB +11 auto-scaling checks. -/
theorem witness_eitr_gtwf_and_savage_charge_combat_parity :
    eitrVitalStrikeLegal false true .springAttack = false ∧
    eitrVitalStrikeLegal true true .springAttack = true ∧
    eitrGtwfOffhandAttacks 6 true true = 2 ∧
    eitrGtwfOffhandAttacks 11 true true = 3 := by
  decide

def main : IO Unit := do
  IO.println s!"PF1e Lean 4 Formal Kernel v1.3.0 (215 Machine-Checked Theorems, 0 sorryAx)"
  IO.println s!"Cited core axioms: {allCitations.length}"
  IO.println s!"Witness Qinggong+ZenArcher (disjoint swap) legal: {buildCertificateLegal sampleLegalQinggongZenArcher}"
  IO.println s!"Witness Vivisectionist+Bombchucker legal: {buildCertificateLegal sampleIllegalVivisectionistBombchucker}"
  IO.println s!"Witness Qinggong+ZenArcher (conflicting swap) legal: {buildCertificateLegal sampleIllegalQinggongConflictSwap}"
  IO.println s!"Witness Spoofed Wizard Smite Evil legal: {buildCertificateLegal sampleSpoofedWizardSmite}"
  IO.println s!"Witness CE Paladin alignment spoof legal: {buildCertificateLegal sampleCePaladinSpoof}"
  IO.println s!"Witness Fake EK20 duplicate/uncoupled prestige legal: {buildCertificateLegal sampleFakeEk20}"
  IO.println s!"Witness Overfeated 3-trait L1 Wizard legal: {buildCertificateLegal sampleTenTraitOverfeatedWiz}"
  IO.println s!"Witness L1 Fighter Wish legal: {buildCertificateLegal sampleL1FighterWish}"
  IO.println s!"Witness Unchained Rogue + Ninja legal: {buildCertificateLegal sampleUnchainedRogueNinja}"
  IO.println s!"Witness Fractional BAB Hellknight (true/false): {buildCertificateLegal (sampleFracBabHellknight true)} / {buildCertificateLegal (sampleFracBabHellknight false)}"
  IO.println s!"Witness Fractional BAB Power Attack (true/false): {buildCertificateLegal (sampleFracBabPowerAttack true)} / {buildCertificateLegal (sampleFracBabPowerAttack false)}"
  IO.println s!"Witness Pact Wizard 5 extra feat legal: {buildCertificateLegal sampleIllegalPactWizard5BonusFeat}"
  IO.println s!"Witness Base Str 26 legal: {buildCertificateLegal sampleIllegalBaseStr26}"
  IO.println s!"Witness Inherent Str +6 legal: {buildCertificateLegal sampleIllegalInherentStr6}"
  IO.println s!"Witness Dex 10 Dodge Fighter legal: {buildCertificateLegal sampleIllegalDex10DodgeFighter}"
  IO.println s!"Witness Skill Ranks > Level legal: {buildCertificateLegal sampleIllegalSkillRanksOverLevel}"
  IO.println s!"Witness Negative Cost Item legal: {buildCertificateLegal sampleIllegalNegativeCostItem}"
  IO.println s!"Witness EitR Spring Attack w/o Mobility (true/false): {buildCertificateLegal (springAttackWithoutMobilityCert true)} / {buildCertificateLegal (springAttackWithoutMobilityCert false)}"
  IO.println s!"Witness EitR Removed Feats (Power Attack / Mobility): {buildCertificateLegal sampleEitrRemovedPowerAttack} / {buildCertificateLegal sampleEitrRemovedMobility}"
  IO.println s!"Witness EitR Furious Focus BAB1/1PP/BAB0: {buildCertificateLegal (sampleEitrFuriousFocus "class:fighter" "Fighter" true)} / {buildCertificateLegal (sampleEitrFuriousFocus "class:fighter" "Fighter" false)} / {buildCertificateLegal (sampleEitrFuriousFocus "class:wizard" "Wizard" true)}"
  IO.println s!"Witness EitR Maneuver & Unarmed Chains (true/false): {buildCertificateLegal (sampleEitrManeuverFighter true)} / {buildCertificateLegal (sampleEitrManeuverFighter false)}"
