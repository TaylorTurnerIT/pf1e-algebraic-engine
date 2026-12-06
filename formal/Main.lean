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

def main : IO Unit := do
  IO.println s!"PF1e Lean 4 Formal Kernel v1.0.0 (150 Machine-Checked Theorems, 0 sorryAx)"
  IO.println s!"Cited core axioms: {allCitations.length}"
  IO.println s!"Witness Qinggong+ZenArcher (disjoint swap) legal: {buildCertificateLegal sampleLegalQinggongZenArcher}"
  IO.println s!"Witness Vivisectionist+Bombchucker legal: {buildCertificateLegal sampleIllegalVivisectionistBombchucker}"
  IO.println s!"Witness Qinggong+ZenArcher (conflicting swap) legal: {buildCertificateLegal sampleIllegalQinggongConflictSwap}"
  IO.println s!"Witness Spoofed Wizard Smite Evil legal: {buildCertificateLegal sampleSpoofedWizardSmite}"
