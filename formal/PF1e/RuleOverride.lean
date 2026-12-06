import PF1e.Citations

namespace PF1e

/-! # Tier 0: Specific-Overrides-General Rule Precedence Lattice

Formalizes PF1e's exception-based defeasible rule hierarchy (inherited from D&D 3.5e
*Rules Compendium*, applied across official Paizo PF1e FAQs, and later codified as
"Specific Overrides General" in Pathfinder 2e *Core Rulebook* / *Player Core*):

  CoreGeneral (0) < SubsystemDefault (1) < ClassFeature (2) < ArchetypeOverride (3)
  < FeatOrSpellException (4) < SpecificItemOrTrait (5) < ExplicitProhibitionOrErrata (6)

Key formal invariants:
1. Strictly higher specificity overrides lower specificity cleanly, independent of rule order.
2. Out-of-scope specific rules never disturb applicable general rules.
3. Conflicting rules tied at the highest applicable specificity tier produce an explicit
   `ambiguousGmRuling` outcome instead of silently choosing by evaluation order.
-/

/-- Seven-tier PF1e rule-specificity lattice (general baseline -> explicit prohibition/errata). -/
inductive SpecificityTier where
  | coreGeneral
  | subsystemDefault
  | classFeature
  | archetypeOverride
  | featOrSpellException
  | specificItemOrTrait
  | explicitProhibitionOrErrata
  deriving Repr, DecidableEq

def tierRank : SpecificityTier → Nat
  | .coreGeneral => 0
  | .subsystemDefault => 1
  | .classFeature => 2
  | .archetypeOverride => 3
  | .featOrSpellException => 4
  | .specificItemOrTrait => 5
  | .explicitProhibitionOrErrata => 6

/-- A single scoped rule claim evaluated against a concrete game/build predicate. -/
structure ScopedRule (α : Type) where
  ruleId : String
  tier : SpecificityTier
  applies : Bool
  value : α
  deriving Repr, DecidableEq

/-- Result of resolving a set of scoped rules under Specific-Overrides-General semantics. -/
inductive OverrideOutcome (α : Type) where
  | resolved (tier : SpecificityTier) (value : α)
  | ambiguousGmRuling (tier : SpecificityTier) (tiedIds : List String)
  | noApplicableRule
  deriving Repr, DecidableEq

def maxTierRank {α : Type} (rules : List (ScopedRule α)) : Nat :=
  rules.foldl (fun acc r => max acc (tierRank r.tier)) 0

/-- Decidable defeasible rule resolver:
    1. Retain only rules whose scope predicate holds (`applies = true`).
    2. Keep only rules achieving the maximum `tierRank`.
    3. If all top-rank rules agree on `value`, return `resolved`; otherwise flag `ambiguousGmRuling`. -/
def resolveRules [DecidableEq α] (rules : List (ScopedRule α)) : OverrideOutcome α :=
  let active := rules.filter (·.applies)
  match active with
  | [] => .noApplicableRule
  | _ =>
      let topRank := maxTierRank active
      let top := active.filter (fun r => tierRank r.tier == topRank)
      match top with
      | [] => .noApplicableRule
      | first :: rest =>
          if rest.all (fun r => r.value == first.value) then
            .resolved first.tier first.value
          else
            .ambiguousGmRuling first.tier (top.map (·.ruleId))

/-! ### Machine-Checked Tier 0 Precedence Theorems (Zero `sorry`) -/

/-- Specific overrides general regardless of whether the specific rule is listed second or first. -/
theorem specific_overrides_general [DecidableEq α]
    (g s : ScopedRule α)
    (hg : g.applies = true) (hs : s.applies = true)
    (hgt : tierRank g.tier < tierRank s.tier) :
    resolveRules [g, s] = .resolved s.tier s.value ∧
    resolveRules [s, g] = .resolved s.tier s.value := by
  have hmax1 : max (tierRank g.tier) (tierRank s.tier) = tierRank s.tier := by omega
  have hmax2 : max (tierRank s.tier) (tierRank g.tier) = tierRank s.tier := by omega
  have hne : (tierRank g.tier == tierRank s.tier) = false := by
    apply beq_false_of_ne; omega
  constructor
  · simp [resolveRules, maxTierRank, hg, hs, hmax1, hne]
  · simp [resolveRules, maxTierRank, hg, hs, hmax2, hne]

/-- A specific rule whose scope does not match leaves the applicable general rule untouched. -/
theorem scoped_override_leaves_unrelated_general_intact [DecidableEq α]
    (g s : ScopedRule α)
    (hg : g.applies = true) (hs : s.applies = false) :
    resolveRules [g, s] = .resolved g.tier g.value := by
  simp [resolveRules, maxTierRank, hg, hs]

/-- Two conflicting rules tied at the same top specificity tier flag `ambiguousGmRuling`
    instead of silently picking whichever rule was evaluated last. -/
theorem same_tier_conflict_flags_ambiguity [DecidableEq α]
    (r1 r2 : ScopedRule α)
    (h1 : r1.applies = true) (h2 : r2.applies = true)
    (htier : r1.tier = r2.tier) (hdiff : r1.value ≠ r2.value) :
    resolveRules [r1, r2] = .ambiguousGmRuling r1.tier [r1.ruleId, r2.ruleId] := by
  have hneq : (r2.value == r1.value) = false := beq_false_of_ne (Ne.symm hdiff)
  simp [resolveRules, maxTierRank, h1, h2, htier, hneq]

/-- Two agreeing rules tied at the same top specificity tier resolve cleanly with no false ambiguity. -/
theorem same_tier_agreement_resolves_cleanly [DecidableEq α]
    (r1 r2 : ScopedRule α)
    (h1 : r1.applies = true) (h2 : r2.applies = true)
    (htier : r1.tier = r2.tier) (heq : r1.value = r2.value) :
    resolveRules [r1, r2] = .resolved r1.tier r1.value := by
  simp [resolveRules, maxTierRank, h1, h2, htier, heq]

/-- Tier 6 explicit prohibitions and Paizo errata beat every lower tier (0..5). -/
theorem explicit_prohibition_beats_lower_tiers [DecidableEq α]
    (low high : ScopedRule α)
    (hlow : low.applies = true) (hhigh : high.applies = true)
    (h6 : high.tier = .explicitProhibitionOrErrata)
    (hnot6 : low.tier ≠ .explicitProhibitionOrErrata) :
    resolveRules [low, high] = .resolved .explicitProhibitionOrErrata high.value := by
  have hlt : tierRank low.tier < tierRank high.tier := by
    rw [h6]
    cases h : low.tier <;> simp_all [tierRank]
  have hres := (specific_overrides_general low high hlow hhigh hlt).1
  simpa [h6] using hres

/-- Concrete PF1e canonical override witnesses verified directly by kernel reduction (`by decide`):
    1. Pounce overrides Charge's 1-attack baseline.
    2. Sacred Summons overrides Summon Monster's 1-round casting time.
    3. Quicken Spell Special overrides spontaneous metamagic full-round conversion.
    4. Eidolon explicit text overrides Protection from Evil summoned-melee hedging.
    5. Master Summoner archetype overrides standard Summoner Eidolon+SLA mutual exclusion.
    6. Keen + Improved Critical explicit prohibition beats any lower-tier stacking claim. -/
theorem pf1e_specific_overrides_witnesses :
    resolveRules
      [ { ruleId := "CRB_CHARGE_SINGLE", tier := .coreGeneral, applies := true, value := "single_attack" }
      , { ruleId := "POUNCE_FULL_ATTACK", tier := .featOrSpellException, applies := true, value := "full_attack" } ]
      = .resolved .featOrSpellException "full_attack"
    ∧
    resolveRules
      [ { ruleId := "CRB_SUMMON_1RND", tier := .coreGeneral, applies := true, value := "1_round" }
      , { ruleId := "SACRED_SUMMONS_STD", tier := .featOrSpellException, applies := true, value := "standard" } ]
      = .resolved .featOrSpellException "standard"
    ∧
    resolveRules
      [ { ruleId := "CRB_SPONT_META_FULL", tier := .subsystemDefault, applies := true, value := "full_round" }
      , { ruleId := "CRB_QUICKEN_SPECIAL", tier := .featOrSpellException, applies := true, value := "swift" } ]
      = .resolved .featOrSpellException "swift"
    ∧
    resolveRules
      [ { ruleId := "CRB_PFE_HEDGE_SUMMON", tier := .subsystemDefault, applies := true, value := true }
      , { ruleId := "PZO1131_EIDOLON_BYPASS_PFE", tier := .classFeature, applies := true, value := false } ]
      = .resolved .classFeature false
    ∧
    resolveRules
      [ { ruleId := "APG_SUMMONER_SLA_EXCL", tier := .classFeature, applies := true, value := 0 }
      , { ruleId := "UM_MASTER_SUMMONER_CAP", tier := .archetypeOverride, applies := true, value := 1 } ]
      = .resolved .archetypeOverride 1
    ∧
    resolveRules
      [ { ruleId := "HYPOTHETICAL_CRIT_STACK", tier := .specificItemOrTrait, applies := true, value := true }
      , { ruleId := "CRB_KEEN_IMPCRIT_PROHIBITION", tier := .explicitProhibitionOrErrata, applies := true, value := false } ]
      = .resolved .explicitProhibitionOrErrata false := by
  decide

end PF1e
