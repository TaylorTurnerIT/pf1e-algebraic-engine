import PF1e.Citations
import PF1e.RuleOverride

namespace PF1e

/-! # PF1e Special Ability-Type Lattice (`Spell` vs `Sp` vs `Su` vs `Ex` vs `Na`)

Formalizes the *Core Rulebook* Table: Special Abilities (p. 221-222), *Occult Adventures*
psychic spellcasting (p. 144), Paizo's 2015 Spell-Like Ability Prerequisite FAQ, Tier 0
specific-overrides-general overrides (e.g., Physical Kinetic Blast vs Spell Resistance),
and Mythic *Amazing Initiative* policy variants.
-/

/-- Seven-way PF1e ability classification distinguishing spell traditions, SLAs, Su, Ex, and Na. -/
inductive AbilityKind where
  | spellArcane
  | spellDivine
  | spellPsychic
  | spellLike
  | supernatural
  | extraordinary
  | natural
  deriving DecidableEq, Repr

/-- Whether an ability can be dispelled (CRB Table: Special Abilities). -/
def subjectToDispel : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic | .spellLike => true
  | .supernatural | .extraordinary | .natural => false

/-- Whether an ability is normally subject to Spell Resistance (CRB Table: Special Abilities). -/
def subjectToSR : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic | .spellLike => true
  | .supernatural | .extraordinary | .natural => false

/-- Whether an ability is suppressed inside an *antimagic field* (CRB Table: Special Abilities). -/
def suppressedByAMF : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic | .spellLike | .supernatural => true
  | .extraordinary | .natural => false

/-- Whether activating an ability normally provokes an attack of opportunity (CRB Table: Special Abilities). -/
def provokesAoO : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic | .spellLike => true
  | .supernatural | .extraordinary | .natural => false

/-- Whether an ability is magical (all Spells, SLAs, and Supernatural abilities). -/
def isMagical : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic | .spellLike | .supernatural => true
  | .extraordinary | .natural => false

/-- Whether an ability can be counterspelled (SLAs cannot counterspell or be counterspelled, CRB p. 221). -/
def canBeCounterspelled : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic => true
  | .spellLike | .supernatural | .extraordinary | .natural => false

/-- Whether standard metamagic feats apply (SLAs require monster metamagic feats instead). -/
def canUseStandardMetamagic : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic => true
  | .spellLike | .supernatural | .extraordinary | .natural => false

/-- Whether Arcane Spell Failure applies (arcane spells with somatic components only; SLAs/psychic ignore ASF). -/
def subjectToASF : AbilityKind → Bool
  | .spellArcane => true
  | .spellDivine | .spellPsychic | .spellLike | .supernatural | .extraordinary | .natural => false

/-- Component-sensitive ASF check (CRB p. 151): applies iff arcane spell has a somatic component
    and is not modified by Still Spell. -/
def subjectToASFWithComponents (k : AbilityKind) (hasSomatic isStill : Bool) : Bool :=
  subjectToASF k && hasSomatic && !isStill

/-- Whether *silence* blocks casting due to verbal components (SLAs and psychic spells have no verbal components). -/
def blockedBySilence : AbilityKind → Bool
  | .spellArcane | .spellDivine => true
  | .spellPsychic | .spellLike | .supernatural | .extraordinary | .natural => false

/-- Component-sensitive Silence check (CRB p. 343): blocks iff arcane/divine spell has a verbal
    component and is not modified by Silent Spell. -/
def blockedBySilenceWithComponents (k : AbilityKind) (hasVerbal isSilent : Bool) : Bool :=
  blockedBySilence k && hasVerbal && !isSilent

/-- Effect-aware Antimagic Field check (CRB p. 242): exempt effects (Wall of Force, instantaneous
    conjurations, artifacts) are not suppressed even when their base kind is magical. -/
def suppressedByAMFWithException (k : AbilityKind) (amfExempt : Bool) : Bool :=
  suppressedByAMF k && !amfExempt

/-- Paizo 2015 SLA Prerequisite FAQ: SLAs satisfy *specific named spell* prerequisites (e.g. crafting),
    but not generic spell-level/tradition category prerequisites. -/
def satisfiesNamedSpellPrereq : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic | .spellLike => true
  | .supernatural | .extraordinary | .natural => false

/-- Paizo 2015 SLA Prerequisite FAQ: Only true spellcasting satisfies generic category prerequisites
    such as "ability to cast 2nd-level arcane or divine spells" for Prestige Classes. -/
def satisfiesCategorySpellPrereq : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic => true
  | .spellLike | .supernatural | .extraordinary | .natural => false

/-- Class-feature specificity tier alias in the Tier 0 `RuleOverride` lattice. -/
def classFeatureSpecific : SpecificityTier := .classFeature

/-- General CRB rule: spell-like abilities are subject to Spell Resistance. -/
def generalSlaSrRule : ScopedRule Bool :=
  { ruleId := "CRB_SLA_GENERAL_SR"
    tier := .coreGeneral
    applies := true
    value := subjectToSR .spellLike }

/-- Occult Adventures class feature exception: Physical Kinetic Blasts do not allow Spell Resistance. -/
def physicalKineticBlastSrOverride (isPhysicalBlast : Bool) : ScopedRule Bool :=
  { ruleId := "OA_PHYSICAL_KINETIC_BLAST_NO_SR"
    tier := classFeatureSpecific
    applies := isPhysicalBlast
    value := false }

/-- General CRB rule: spell-like abilities provoke attacks of opportunity. -/
def generalSlaAooRule : ScopedRule Bool :=
  { ruleId := "CRB_SLA_GENERAL_AOO"
    tier := .coreGeneral
    applies := true
    value := provokesAoO .spellLike }

/-- Physical Kinetic Blast's SR exemption does not waive provoking AoOs. -/
def physicalKineticBlastAooNonOverride : ScopedRule Bool :=
  { ruleId := "OA_PHYSICAL_KINETIC_BLAST_AOO_UNCHANGED"
    tier := classFeatureSpecific
    applies := false
    value := false }

/-- General CRB rule: spell-like abilities are suppressed in an *antimagic field*. -/
def generalSlaAmfRule : ScopedRule Bool :=
  { ruleId := "CRB_SLA_GENERAL_AMF"
    tier := .coreGeneral
    applies := true
    value := suppressedByAMF .spellLike }

/-- Physical Kinetic Blast's SR exemption does not waive suppression by an *antimagic field*. -/
def physicalKineticBlastAmfNonOverride : ScopedRule Bool :=
  { ruleId := "OA_PHYSICAL_KINETIC_BLAST_AMF_UNCHANGED"
    tier := classFeatureSpecific
    applies := false
    value := false }

/-- Policy options for Mythic *Amazing Initiative*'s extra standard action restriction. -/
inductive AmazingInitPolicy where
  | strictBlockSpellAndSLA
  | literalRawSpellOnly
  deriving DecidableEq, Repr

/-- Whether an ability kind is a true spell (arcane, divine, or psychic). -/
def isSpellKind : AbilityKind → Bool
  | .spellArcane | .spellDivine | .spellPsychic => true
  | _ => false

/-- Whether *Amazing Initiative*'s bonus standard action permits activating `k` under `policy`. -/
def amazingInitiativeAllowsKind (policy : AmazingInitPolicy) (k : AbilityKind) : Bool :=
  match policy with
  | .strictBlockSpellAndSLA => !(isSpellKind k || k == .spellLike)
  | .literalRawSpellOnly => !(isSpellKind k)

/-! ### Machine-Checked Special Ability-Type Theorems (Zero `sorry`) -/

/-- 1. Exact CRB Table: Special Abilities witness for Extraordinary, Supernatural, and Spell-Like abilities. -/
theorem crb_special_ability_table_verified :
    (subjectToDispel .extraordinary = false ∧
      subjectToSR .extraordinary = false ∧
      suppressedByAMF .extraordinary = false ∧
      provokesAoO .extraordinary = false) ∧
    (subjectToDispel .supernatural = false ∧
      subjectToSR .supernatural = false ∧
      suppressedByAMF .supernatural = true ∧
      provokesAoO .supernatural = false) ∧
    (subjectToDispel .spellLike = true ∧
      subjectToSR .spellLike = true ∧
      suppressedByAMF .spellLike = true ∧
      provokesAoO .spellLike = true) := by
  decide

/-- 2. SLAs cannot be counterspelled and cannot use standard metamagic feats, unlike true spells. -/
theorem sla_not_counterspellable_and_no_standard_metamagic :
    (canBeCounterspelled .spellLike = false ∧
      canUseStandardMetamagic .spellLike = false) ∧
    (canBeCounterspelled .spellArcane = true ∧
      canUseStandardMetamagic .spellArcane = true) ∧
    (canBeCounterspelled .spellDivine = true ∧
      canUseStandardMetamagic .spellDivine = true) ∧
    (canBeCounterspelled .spellPsychic = true ∧
      canUseStandardMetamagic .spellPsychic = true) := by
  decide

/-- 3. SLAs ignore Arcane Spell Failure and *silence*, whereas arcane spells are subject to both. -/
theorem sla_ignores_silence_and_asf_unlike_arcane_spell :
    (subjectToASF .spellLike = false ∧ blockedBySilence .spellLike = false) ∧
    (subjectToASF .spellArcane = true ∧ blockedBySilence .spellArcane = true) := by
  decide

/-- 4. Paizo 2015 SLA Prerequisite FAQ: SLAs satisfy named-spell prerequisites only, never category prerequisites. -/
theorem sla_satisfies_named_prereq_only_not_category_prereq :
    (satisfiesNamedSpellPrereq .spellLike = true ∧
      satisfiesCategorySpellPrereq .spellLike = false) ∧
    (satisfiesNamedSpellPrereq .spellArcane = true ∧
      satisfiesCategorySpellPrereq .spellArcane = true) ∧
    (satisfiesNamedSpellPrereq .spellDivine = true ∧
      satisfiesCategorySpellPrereq .spellDivine = true) ∧
    (satisfiesNamedSpellPrereq .spellPsychic = true ∧
      satisfiesCategorySpellPrereq .spellPsychic = true) := by
  decide

/-- 5. Every magical ability kind is suppressed by *antimagic field*, while Extraordinary (and Natural) survive. -/
theorem ex_survives_antimagic_while_magical_types_suppressed :
    (∀ k : AbilityKind, suppressedByAMF k = isMagical k) ∧
    suppressedByAMF .extraordinary = false ∧
    suppressedByAMF .natural = false ∧
    suppressedByAMF .spellArcane = true ∧
    suppressedByAMF .spellDivine = true ∧
    suppressedByAMF .spellPsychic = true ∧
    suppressedByAMF .spellLike = true ∧
    suppressedByAMF .supernatural = true := by
  refine ⟨fun k => by cases k <;> rfl, rfl, rfl, rfl, rfl, rfl, rfl, rfl⟩

/-- 6. Tier 0 `RuleOverride`: Physical Kinetic Blast overrides general SLA SR to `false`,
    while leaving `provokesAoO = true` and `suppressedByAMF = true` intact. -/
theorem physical_kinetic_blast_specific_overrides_general_sla_sr :
    subjectToSR .spellLike = true ∧
    resolveRules [generalSlaSrRule, physicalKineticBlastSrOverride true] =
      .resolved classFeatureSpecific false ∧
    resolveRules [physicalKineticBlastSrOverride true, generalSlaSrRule] =
      .resolved classFeatureSpecific false ∧
    resolveRules [generalSlaSrRule, physicalKineticBlastSrOverride false] =
      .resolved .coreGeneral true ∧
    resolveRules [generalSlaAooRule, physicalKineticBlastAooNonOverride] =
      .resolved .coreGeneral true ∧
    resolveRules [generalSlaAmfRule, physicalKineticBlastAmfNonOverride] =
      .resolved .coreGeneral true := by
  have hSr :
      resolveRules [generalSlaSrRule, physicalKineticBlastSrOverride true] =
        .resolved classFeatureSpecific false ∧
      resolveRules [physicalKineticBlastSrOverride true, generalSlaSrRule] =
        .resolved classFeatureSpecific false :=
    specific_overrides_general generalSlaSrRule (physicalKineticBlastSrOverride true) rfl rfl (by decide)
  have hEnergy :
      resolveRules [generalSlaSrRule, physicalKineticBlastSrOverride false] =
        .resolved .coreGeneral true :=
    scoped_override_leaves_unrelated_general_intact generalSlaSrRule (physicalKineticBlastSrOverride false) rfl rfl
  have hAoo :
      resolveRules [generalSlaAooRule, physicalKineticBlastAooNonOverride] =
        .resolved .coreGeneral true :=
    scoped_override_leaves_unrelated_general_intact generalSlaAooRule physicalKineticBlastAooNonOverride rfl rfl
  have hAmf :
      resolveRules [generalSlaAmfRule, physicalKineticBlastAmfNonOverride] =
        .resolved .coreGeneral true :=
    scoped_override_leaves_unrelated_general_intact generalSlaAmfRule physicalKineticBlastAmfNonOverride rfl rfl
  exact ⟨rfl, hSr.1, hSr.2, hEnergy, hAoo, hAmf⟩

/-- 7. Mythic *Amazing Initiative* policy comparison: strict RAI blocks both spells and SLAs,
    whereas literal RAW blocks only spells and allows SLAs; both allow Su and Ex. -/
theorem amazing_initiative_policy_blocks_sla_under_strict_rai :
    (amazingInitiativeAllowsKind .strictBlockSpellAndSLA .spellArcane = false ∧
      amazingInitiativeAllowsKind .strictBlockSpellAndSLA .spellDivine = false ∧
      amazingInitiativeAllowsKind .strictBlockSpellAndSLA .spellPsychic = false ∧
      amazingInitiativeAllowsKind .strictBlockSpellAndSLA .spellLike = false ∧
      amazingInitiativeAllowsKind .strictBlockSpellAndSLA .supernatural = true ∧
      amazingInitiativeAllowsKind .strictBlockSpellAndSLA .extraordinary = true ∧
      amazingInitiativeAllowsKind .strictBlockSpellAndSLA .natural = true) ∧
    (amazingInitiativeAllowsKind .literalRawSpellOnly .spellArcane = false ∧
      amazingInitiativeAllowsKind .literalRawSpellOnly .spellDivine = false ∧
      amazingInitiativeAllowsKind .literalRawSpellOnly .spellPsychic = false ∧
      amazingInitiativeAllowsKind .literalRawSpellOnly .spellLike = true ∧
      amazingInitiativeAllowsKind .literalRawSpellOnly .supernatural = true ∧
      amazingInitiativeAllowsKind .literalRawSpellOnly .extraordinary = true ∧
      amazingInitiativeAllowsKind .literalRawSpellOnly .natural = true) := by
  decide

/-- 8. Supernatural abilities bypass Spell Resistance, AoOs, and dispelling, while remaining suppressed by AMF. -/
theorem supernatural_bypasses_sr_aoo_and_dispel :
    subjectToSR .supernatural = false ∧
    provokesAoO .supernatural = false ∧
    subjectToDispel .supernatural = false ∧
    suppressedByAMF .supernatural = true := by
  decide

/-- 9. Round-1 hardening: ASF requires an arcane spell with somatic components not removed by Still Spell. -/
theorem asf_requires_arcane_somatic_without_still :
    subjectToASFWithComponents .spellArcane true false = true ∧
    subjectToASFWithComponents .spellArcane false false = false ∧
    subjectToASFWithComponents .spellArcane true true = false ∧
    subjectToASFWithComponents .spellDivine true false = false ∧
    subjectToASFWithComponents .spellPsychic true false = false ∧
    subjectToASFWithComponents .spellLike true false = false := by
  decide

/-- 10. Round-1 hardening: Silence blocks casting only when an arcane or divine spell requires
    a verbal component not removed by Silent Spell. -/
theorem silence_requires_verbal_without_silent_spell :
    blockedBySilenceWithComponents .spellArcane true false = true ∧
    blockedBySilenceWithComponents .spellDivine true false = true ∧
    blockedBySilenceWithComponents .spellArcane false false = false ∧
    blockedBySilenceWithComponents .spellDivine true true = false ∧
    blockedBySilenceWithComponents .spellPsychic true false = false ∧
    blockedBySilenceWithComponents .spellLike true false = false := by
  decide

/-- 11. Round-1 hardening: Explicit AMF exceptions (Wall of Force, instantaneous conjurations, artifacts)
    survive an Antimagic Field while non-exempt magical abilities remain suppressed. -/
theorem amf_exception_preserves_exempt_effects (k : AbilityKind) :
    suppressedByAMFWithException k true = false ∧
    suppressedByAMFWithException k false = suppressedByAMF k := by
  cases k <;> decide

end PF1e
