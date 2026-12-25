import PF1e.Citations
import PF1e.RuleOverride
import PF1e.FeatSchedule
import PF1e.CombatRules

namespace PF1e

/-! # Third-Party Optional Module: The Elephant in the Room (2021)

**IMPORTANT PROVENANCE NOTICE**: This module formalizes the OPTIONAL third-party house-rule
supplement *The Elephant in the Room: Feat Taxes in Pathfinder (2021)* (Third printing, v2.2,
April 2021, by Mathew Iantorno and Michael Iantorno, OGL v1.0a). It is **NOT** 1PP Paizo RAW.

All 1PP defaults remain 100% preserved and untouched unless `useElephantInTheRoom = true`.
All string normalization uses pure ASCII lowering (`asciiLower`) to keep `by decide` fast.
-/

/-- Provenance citation for the optional EitR 2021 ruleset (never included in 1PP `allCitations`). -/
def citeEitR2021Optional : RuleCitation :=
  { axiomId := "OPT_3PP_EITR_2021"
    sourceBook := "The Elephant in the Room: Feat Taxes in Pathfinder (2021, v2.2)"
    pageRef := "pp. 5-37 (Appendix I-V)"
    errataSummary := "Optional 3PP feat-tax ruleset replacing 19 1PP feats with universal options, consolidated feats, and Fighter weapon-group scoping."
    originalBookVerified := false }

/-- All 19 Appendix I removed 1PP feat IDs (normalized lowercase; EitR 2021 PDF pp. 33-34). -/
def eitrRemovedFeatIds : List String :=
  [ "feat:combat_expertise"
  , "feat:deadly_aim"
  , "feat:exotic_weapon_proficiency"
  , "feat:improved_bull_rush"
  , "feat:improved_disarm"
  , "feat:improved_feint"
  , "feat:improved_grapple"
  , "feat:improved_overrun"
  , "feat:improved_sunder"
  , "feat:improved_trip"
  , "feat:improved_two_weapon_fighting"
  , "feat:improved_unarmed_strike"
  , "feat:martial_weapon_proficiency"
  , "feat:mobility"
  , "feat:power_attack"
  , "feat:scorpion_style"
  , "feat:stand_still"
  , "feat:throw_anything"
  , "feat:weapon_finesse"
  ]

/-- True iff `fid` (after pure ASCII lowercasing) is one of the 19 removed 1PP feats under EitR 2021. -/
def isEitrRemovedFeat (fid : String) : Bool :=
  eitrRemovedFeatIds.contains (asciiLower fid)

/-- Maps EitR 2021 feats to the 1PP prerequisite feat IDs they satisfy (PDF pp. 7-34). -/
def eitrFeatAliases (fid : String) : List String :=
  let key := asciiLower fid
  match key with
  | "feat:dodge" =>
      ["feat:dodge", "feat:mobility"]
  | "feat:deft_maneuvers" =>
      ["feat:deft_maneuvers", "feat:improved_disarm", "feat:improved_trip", "feat:improved_feint",
       "feat:improved_dirty_trick", "feat:improved_reposition", "feat:improved_steal", "feat:combat_expertise"]
  | "feat:powerful_maneuvers" =>
      ["feat:powerful_maneuvers", "feat:improved_bull_rush", "feat:improved_overrun", "feat:improved_sunder",
       "feat:improved_drag", "feat:power_attack"]
  | "feat:unarmed_combatant" =>
      ["feat:unarmed_combatant", "feat:improved_unarmed_strike", "feat:improved_grapple"]
  | "feat:greater_two_weapon_fighting" =>
      ["feat:greater_two_weapon_fighting", "feat:improved_two_weapon_fighting"]
  | "feat:weapon_proficiency" =>
      ["feat:weapon_proficiency", "feat:martial_weapon_proficiency", "feat:exotic_weapon_proficiency"]
  | "feat:catch_off_guard" =>
      ["feat:catch_off_guard", "feat:throw_anything"]
  | "feat:scorpion_stance" =>
      ["feat:scorpion_stance", "feat:scorpion_style"]
  | "feat:agile_combatant" =>
      ["feat:agile_combatant", "feat:agile_maneuvers"]
  | _ => [key]

/-- Universal combat options satisfying 1PP feat prerequisites without spending a feat slot (PDF pp. 5, 34, 36-37). -/
def eitrUniversalPrereqsSatisfied (bab : Nat) (fid : String) : Bool :=
  match asciiLower fid with
  | "feat:weapon_finesse" => true
  | "feat:power_attack" | "feat:deadly_aim" | "feat:combat_expertise" => bab ≥ 1
  | _ => false

/-- Risky Strike universal combat option requires BAB >= 1 (PDF p. 34). -/
def eitrRiskyStrikeEligible (bab : Nat) : Bool :=
  bab ≥ 1

/-- Defensive Stance universal combat option requires BAB >= 1 (PDF p. 34). -/
def eitrDefensiveStanceEligible (bab : Nat) : Bool :=
  bab ≥ 1

/-- EitR Greater Two-Weapon Fighting scaling (PDF p. 19):
    2 off-hand attacks at BAB 6..10 with TWF+GTWF, auto-scaling to 3 off-hand attacks at BAB >= 11. -/
def eitrGtwfOffhandAttacks (bab : Nat) (hasTwf hasGtwf : Bool) : Nat :=
  if !hasTwf then 0
  else if hasGtwf && bab ≥ 11 then 3
  else if hasGtwf && bab ≥ 6 then 2
  else 1

/-- Dodge total dodge bonus to AC against movement-provoked AoOs under EitR 2021 (PDF pp. 8, 15). -/
def eitrDodgeAooBonus : Nat := 5

/-- All 13 Fighter Weapon Training weapon-group scoped feats under EitR 2021 (PDF pp. 11-30). -/
def eitrWeaponGroupScopedFeats : List String :=
  [ "feat:weapon_proficiency"
  , "feat:weapon_focus"
  , "feat:greater_weapon_focus"
  , "feat:weapon_specialization"
  , "feat:greater_weapon_specialization"
  , "feat:improved_critical"
  , "feat:dazzling_display"
  , "feat:shatter_defenses"
  , "feat:deadly_stroke"
  , "feat:penetrating_strike"
  , "feat:greater_penetrating_strike"
  , "feat:point_blank_master"
  , "feat:rapid_reload"
  ]

/-- Savage Charge Tier-4 exception for Vital Strike (PDF p. 26):
    When `useEitR = false`, strictly preserves 1PP (`standardAttack` only).
    When `useEitR = true`, permits `charge` and `springAttack` iff `hasSavageCharge = true`. -/
def eitrVitalStrikeLegal (useEitR hasSavageCharge : Bool) (action : AttackActionKind) : Bool :=
  vitalStrikeLegalWithException (useEitR && hasSavageCharge) action

/-- Tier-0 vs Tier-4 `RuleOverride` encoding of EitR Savage Charge over Paizo's Vital Strike FAQ. -/
def eitrVitalStrikeOverrideRules
    (useEitR hasSavageCharge : Bool) (action : AttackActionKind) : List (ScopedRule Bool) :=
  [ { ruleId := "PAIZO_VITAL_STRIKE_FAQ"
      tier := .coreGeneral
      applies := true
      value := vitalStrikeLegalOn action }
  , { ruleId := "EITR_SAVAGE_CHARGE"
      tier := .featOrSpellException
      applies := useEitR && hasSavageCharge && (action == .charge || action == .springAttack)
      value := true }
  ]

/-- EitR prerequisite satisfaction for scheduled feat `f` at `f.takenLevel`:
    satisfied iff each `pid` in `f.prereqIds` is either universally granted at `babAt f.takenLevel`
    or provided (directly or via `eitrFeatAliases`) by a feat acquired strictly earlier. -/
def prereqsSatisfiedAtLevelEitR
    (babAt : Nat → Nat) (schedule : List ScheduledFeat) (f : ScheduledFeat) : Bool :=
  let bab := babAt f.takenLevel
  f.prereqIds.all fun pid =>
    let pidNorm := asciiLower pid
    eitrUniversalPrereqsSatisfied bab pidNorm ||
    schedule.any fun p =>
      acquiredStrictlyBefore p f &&
      (p.id == pid || (eitrFeatAliases p.id).contains pidNorm)

/-- Whole-schedule feat legality under EitR 2021:
    rejects all 19 removed 1PP feats and resolves prerequisites via `prereqsSatisfiedAtLevelEitR`
    while preserving slot budgets, strict acyclicity, level bounds, and ability prerequisites. -/
def featScheduleLegalEitR
    (babAt : Nat → Nat)
    (baseAbilityAt : Nat → Nat)
    (slotBudgetAt : Nat → Nat)
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat) : Bool :=
  featScheduleLegalWithPolicy
    (fun f => !isEitrRemovedFeat f.id)
    prereqsSatisfiedAtLevelEitR
    babAt baseAbilityAt slotBudgetAt baseAbilities schedule

/-! ### Machine-Checked EitR 2021 Theorems (Zero `sorry`) -/

/-- Appendix I lists exactly 19 removed 1PP feat IDs. -/
theorem eitr_removed_feats_count_19 :
    eitrRemovedFeatIds.length = 19 := by
  decide

/-- All 13 Fighter Weapon Training weapon-group scoped feats are cataloged. -/
theorem eitr_weapon_group_scoped_feats_count_13 :
    eitrWeaponGroupScopedFeats.length = 13 := by
  decide

/-- Any feat whose normalized ID is in `eitrRemovedFeatIds` is rejected by `featScheduleLegalEitR`. -/
theorem eitr_schedule_rejects_removed_feat
    (babAt baseAbilityAt slotBudgetAt : Nat → Nat)
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat)
    (f : ScheduledFeat)
    (hf : f ∈ schedule)
    (hrem : asciiLower f.id ∈ eitrRemovedFeatIds) :
    featScheduleLegalEitR babAt baseAbilityAt slotBudgetAt baseAbilities schedule = false := by
  apply feat_schedule_policy_rejects_disallowed_feat
    (fun x => !isEitrRemovedFeat x.id) prereqsSatisfiedAtLevelEitR
    babAt baseAbilityAt slotBudgetAt baseAbilities schedule f hf
  simp [isEitrRemovedFeat, hrem]

/-- Under EitR, `bab >= 1` universally satisfies `feat:power_attack` (Risky Strike), whereas `bab = 0` does not. -/
theorem eitr_risky_strike_satisfies_power_attack_at_bab1 (bab : Nat) (hbab : bab ≥ 1) :
    eitrUniversalPrereqsSatisfied bab "feat:power_attack" = true ∧
    eitrUniversalPrereqsSatisfied 0 "feat:power_attack" = false := by
  constructor
  · unfold eitrUniversalPrereqsSatisfied
    have hlow : asciiLower "feat:power_attack" = "feat:power_attack" := by decide
    rw [hlow]
    simp only [decide_eq_true_eq]
    exact hbab
  · decide

/-- Under EitR, `Weapon Finesse` is always universally satisfied (even at BAB 0), while `Deadly Aim`
    and `Combat Expertise` require BAB >= 1, and `Dodge` movement AoO bonus is +5. -/
theorem eitr_universal_finesse_and_combat_options :
    eitrUniversalPrereqsSatisfied 0 "feat:weapon_finesse" = true ∧
    eitrUniversalPrereqsSatisfied 1 "feat:deadly_aim" = true ∧
    eitrUniversalPrereqsSatisfied 0 "feat:deadly_aim" = false ∧
    eitrUniversalPrereqsSatisfied 1 "feat:combat_expertise" = true ∧
    eitrUniversalPrereqsSatisfied 0 "feat:combat_expertise" = false ∧
    eitrRiskyStrikeEligible 0 = false ∧
    eitrRiskyStrikeEligible 1 = true ∧
    eitrDefensiveStanceEligible 0 = false ∧
    eitrDefensiveStanceEligible 1 = true ∧
    eitrDodgeAooBonus = 5 := by
  decide

/-- Under EitR, `Savage Charge` enables Vital Strike on `Spring Attack` and `Charge` ONLY when
    both `useEitR = true` and `hasSavageCharge = true`; 1PP (`useEitR = false`) ALWAYS forbids them. -/
theorem eitr_savage_charge_enables_vital_strike_spring_attack_only_under_eitr :
    eitrVitalStrikeLegal false true .springAttack = false ∧
    eitrVitalStrikeLegal false true .charge = false ∧
    eitrVitalStrikeLegal true true .springAttack = true ∧
    eitrVitalStrikeLegal true true .charge = true ∧
    eitrVitalStrikeLegal true false .springAttack = false ∧
    eitrVitalStrikeLegal true false .charge = false ∧
    eitrVitalStrikeLegal true true .fullAttack = false ∧
    eitrVitalStrikeLegal true true .attackOfOpportunity = false := by
  decide

/-- Tier-4 `RuleOverride` check: `EITR_SAVAGE_CHARGE` overrides `PAIZO_VITAL_STRIKE_FAQ` on `.springAttack`
    iff `useEitR = true` and `hasSavageCharge = true`, leaving 1PP untouched when `useEitR = false`. -/
theorem eitr_savage_charge_rule_override_tier4 :
    resolveRules (eitrVitalStrikeOverrideRules false true .springAttack) = .resolved .coreGeneral false ∧
    resolveRules (eitrVitalStrikeOverrideRules true false .springAttack) = .resolved .coreGeneral false ∧
    resolveRules (eitrVitalStrikeOverrideRules true true .springAttack) = .resolved .featOrSpellException true := by
  decide

/-- EitR `Greater Two-Weapon Fighting` gives 2 off-hand attacks at BAB 6..10 and auto-scales to 3 at BAB >= 11. -/
theorem eitr_gtwf_auto_scales_at_bab11 (bab : Nat) :
    (6 ≤ bab → bab < 11 → eitrGtwfOffhandAttacks bab true true = 2) ∧
    (11 ≤ bab → eitrGtwfOffhandAttacks bab true true = 3) := by
  constructor
  · intro h6 h11
    unfold eitrGtwfOffhandAttacks
    have hge6 : decide (bab ≥ 6) = true := decide_eq_true (by omega)
    have hlt11 : decide (bab ≥ 11) = false := decide_eq_false (by omega)
    simp [hge6, hlt11]
  · intro h11
    unfold eitrGtwfOffhandAttacks
    have hge11 : decide (bab ≥ 11) = true := decide_eq_true (by omega)
    simp [hge11]

/-- `Deft Maneuvers` satisfies Disarm/Trip/Feint/Combat Expertise and `Powerful Maneuvers` satisfies
    Bull Rush/Overrun/Sunder/Power Attack prerequisite chains. -/
theorem eitr_deft_and_powerful_maneuvers_satisfy_improved_chains :
    "feat:improved_disarm" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:improved_trip" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:improved_feint" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:improved_dirty_trick" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:improved_reposition" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:improved_steal" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:combat_expertise" ∈ eitrFeatAliases "feat:deft_maneuvers" ∧
    "feat:improved_bull_rush" ∈ eitrFeatAliases "feat:powerful_maneuvers" ∧
    "feat:improved_overrun" ∈ eitrFeatAliases "feat:powerful_maneuvers" ∧
    "feat:improved_sunder" ∈ eitrFeatAliases "feat:powerful_maneuvers" ∧
    "feat:improved_drag" ∈ eitrFeatAliases "feat:powerful_maneuvers" ∧
    "feat:power_attack" ∈ eitrFeatAliases "feat:powerful_maneuvers" := by
  decide

/-- `Unarmed Combatant` satisfies both `Improved Unarmed Strike` and `Improved Grapple`. -/
theorem eitr_unarmed_combatant_satisfies_ius_and_grapple :
    "feat:improved_unarmed_strike" ∈ eitrFeatAliases "feat:unarmed_combatant" ∧
    "feat:improved_grapple" ∈ eitrFeatAliases "feat:unarmed_combatant" := by
  decide

/-- Remaining EitR consolidated/renamed feat aliases cover GTWF, Weapon Proficiency, Catch Off-Guard,
    Scorpion Stance, and Agile Combatant. -/
theorem eitr_remaining_aliases_complete :
    "feat:improved_two_weapon_fighting" ∈ eitrFeatAliases "feat:greater_two_weapon_fighting" ∧
    "feat:martial_weapon_proficiency" ∈ eitrFeatAliases "feat:weapon_proficiency" ∧
    "feat:exotic_weapon_proficiency" ∈ eitrFeatAliases "feat:weapon_proficiency" ∧
    "feat:throw_anything" ∈ eitrFeatAliases "feat:catch_off_guard" ∧
    "feat:scorpion_style" ∈ eitrFeatAliases "feat:scorpion_stance" ∧
    "feat:agile_maneuvers" ∈ eitrFeatAliases "feat:agile_combatant" := by
  decide

/-- Schedule-level parity: `Deft Maneuvers` unlocks `Greater Trip`, `Powerful Maneuvers` unlocks
    `Greater Bull Rush`, and `Unarmed Combatant` unlocks `Greater Grapple` under `featScheduleLegalEitR`
    without taking any removed 1PP feats, while 1PP `featScheduleLegalWithAbilities` rejects them. -/
theorem eitr_schedule_maneuver_and_unarmed_chains_legal :
    let sched : List ScheduledFeat :=
      [ { id := "feat:deft_maneuvers", takenLevel := 1, selectionOrder := 0 }
      , { id := "feat:powerful_maneuvers", takenLevel := 1, selectionOrder := 1, requiredBab := 1 }
      , { id := "feat:unarmed_combatant", takenLevel := 2, selectionOrder := 0 }
      , { id := "feat:greater_trip", takenLevel := 6, selectionOrder := 0, requiredBab := 6, prereqIds := ["feat:improved_trip", "feat:combat_expertise"] }
      , { id := "feat:greater_bull_rush", takenLevel := 6, selectionOrder := 1, requiredBab := 6, prereqIds := ["feat:improved_bull_rush", "feat:power_attack"] }
      , { id := "feat:greater_grapple", takenLevel := 6, selectionOrder := 2, requiredBab := 6, prereqIds := ["feat:improved_grapple", "feat:improved_unarmed_strike"] }
      ]
    featScheduleLegalEitR (fun lvl => lvl) (fun _ => 20) (fun lvl => lvl + 2) [] sched = true ∧
    featScheduleLegalWithAbilities (fun lvl => lvl) (fun _ => 20) (fun lvl => lvl + 2) [] sched = false := by
  decide

end PF1e
