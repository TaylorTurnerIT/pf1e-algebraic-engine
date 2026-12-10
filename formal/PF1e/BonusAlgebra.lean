import PF1e.Citations

namespace PF1e

/-- Explicit PF1e statistic target (CRB p. 208, p. 459-468): bonuses apply only to their named target. -/
inductive StatTarget where
  | ac | attack | damage | fort | ref | will | init | cmb | cmd
  | str | dex | con | int | wis | cha | skill
  deriving Repr, DecidableEq

def isAbilityTarget : StatTarget → Bool
  | .str | .dex | .con | .int | .wis | .cha => true
  | _ => false

/-- Complete PF1e bonus type enumeration including armor/shield/natural-armor enhancement distinctions. -/
inductive BonusType where
  | dodge
  | untyped
  | circumstance
  | racial
  | enhancement
  | armorEnhancement
  | shieldEnhancement
  | naturalArmorEnhancement
  | deflection
  | naturalArmor
  | armor
  | shield
  | resistance
  | morale
  | luck
  | sacred
  | profane
  | insight
  | competence
  | alchemical
  | size
  | trait
  | inherent
  deriving Repr, DecidableEq

/-- CRB p. 208 & p. 211: only Dodge, Untyped, Circumstance, and Racial stack across distinct sources. -/
def stacksWithSameType : BonusType → Bool
  | .dodge => true
  | .untyped => true
  | .circumstance => true
  | .racial => true
  | _ => false

/-- Injective canonical rank on `BonusType` for commutative/associative same-source merging. -/
def bonusTypeRank : BonusType → Nat
  | .dodge => 0
  | .untyped => 1
  | .circumstance => 2
  | .racial => 3
  | .enhancement => 4
  | .armorEnhancement => 5
  | .shieldEnhancement => 6
  | .naturalArmorEnhancement => 7
  | .deflection => 8
  | .naturalArmor => 9
  | .armor => 10
  | .shield => 11
  | .resistance => 12
  | .morale => 13
  | .luck => 14
  | .sacred => 15
  | .profane => 16
  | .insight => 17
  | .competence => 18
  | .alchemical => 19
  | .size => 20
  | .trait => 21
  | .inherent => 22

/-- Typed ability derivation flag (Paizo FAQ #v5748eaic9sgk):
    distinguishes an untyped/direct ability-modifier addition from a typed bonus equal to an ability. -/
inductive AbilityDerivation where
  | none
  | untypedAbilityMod (ability : String)
  | typedFromAbility (ability : String)
  deriving Repr, DecidableEq, BEq

/-- One modifier entry in a PF1e stat ledger with explicit target and ability derivation. -/
structure BonusEntry where
  target : StatTarget
  source : String
  derivation : AbilityDerivation := .none
  btype : BonusType
  value : Int
  deriving Repr, DecidableEq

/-- Canonical deduplication bucket for positive bonuses on a fixed target. -/
inductive BonusBucket where
  | typed (btype : BonusType)
  | untypedAbility (ability : String)
  | stackingSource (btype : BonusType) (source : String)
  deriving Repr, DecidableEq, BEq

def bonusBucketOf (e : BonusEntry) : BonusBucket :=
  if stacksWithSameType e.btype then
    match e.derivation with
    | .untypedAbilityMod ab => .untypedAbility ab
    | _ => .stackingSource e.btype e.source
  else
    .typed e.btype

/-- CRB p. 15, p. 208 & p. 537: Inherent bonuses apply ONLY to ability scores (capped at +5);
    positive inherent bonuses on non-ability targets (e.g., AC or saves) are illegal and zeroed. -/
def clampEntryValue (e : BonusEntry) : Int :=
  if e.btype == .inherent then
    if isAbilityTarget e.target then
      if e.value > 5 then 5 else e.value
    else
      if e.value > 0 then 0 else e.value
  else e.value

/-- Generic order-independent associative/commutative bucket insertion helper. -/
def insertCombine [DecidableEq α] (f : β → β → β) (k : α) (v : β) : List (α × β) → List (α × β)
  | [] => [(k, v)]
  | (k', v') :: rest =>
      if k = k' then (k', f v' v) :: rest
      else (k', v') :: insertCombine f k v rest

abbrev insertMax [DecidableEq α] (k : α) (v : Int) (acc : List (α × Int)) : List (α × Int) :=
  insertCombine max k v acc

abbrev insertMin [DecidableEq α] (k : α) (v : Int) (acc : List (α × Int)) : List (α × Int) :=
  insertCombine min k v acc

def pickStackBonusType (a b : BonusType) : BonusType :=
  if bonusTypeRank a ≤ bonusTypeRank b then a else b

def mergeOptAbility (a b : Option String) : Option String :=
  match a, b with
  | none, x => x
  | x, none => x
  | some sa, some sb => some (if sa ≤ sb then sa else sb)

/-- Stage-1 per-source payload for stacking bonus types, preventing same-source double-stacking
    even when one entry carries `.untypedAbilityMod` and another carries `.none` (CRACK-07). -/
structure StackSourceVal where
  btype : BonusType
  abMod : Option String
  val : Int
  deriving Repr, DecidableEq

def mergeStackSource (x y : StackSourceVal) : StackSourceVal :=
  { btype := pickStackBonusType x.btype y.btype
    abMod := mergeOptAbility x.abMod y.abMod
    val := max x.val y.val }

def entryOptAbility (e : BonusEntry) : Option String :=
  match e.derivation with
  | .untypedAbilityMod ab => some ab
  | _ => none

def stackSourceBucketsFor (tgt : StatTarget) : List BonusEntry → List (String × StackSourceVal)
  | [] => []
  | e :: rest =>
      let acc := stackSourceBucketsFor tgt rest
      if e.target == tgt && e.value > 0 && stacksWithSameType e.btype then
        insertCombine mergeStackSource e.source
          { btype := e.btype, abMod := entryOptAbility e, val := clampEntryValue e } acc
      else acc

def nonStackBucketsFor (tgt : StatTarget) : List BonusEntry → List (BonusBucket × Int)
  | [] => []
  | e :: rest =>
      let acc := nonStackBucketsFor tgt rest
      if e.target == tgt && e.value > 0 && !stacksWithSameType e.btype then
        insertMax (.typed e.btype) (clampEntryValue e) acc
      else acc

def collapseStackSources : List (String × StackSourceVal) → List (BonusBucket × Int)
  | [] => []
  | (src, sv) :: rest =>
      let bucket := match sv.abMod with
        | some ab => BonusBucket.untypedAbility ab
        | none => BonusBucket.stackingSource sv.btype src
      insertMax bucket sv.val (collapseStackSources rest)

/-- Positive bonus buckets for one specific target (CRB p. 208, p. 15, FAQ #v5748eaic9sgk).
    Deduplicates same-source stacking entries first (preventing `.untypedAbilityMod` + `.none`
    double-stacking from the same source), then deduplicates by `BonusBucket`. -/
def positiveBucketsFor (tgt : StatTarget) (entries : List BonusEntry) : List (BonusBucket × Int) :=
  nonStackBucketsFor tgt entries ++ collapseStackSources (stackSourceBucketsFor tgt entries)

/-- CRACK-06 fix (CRB p. 208): Penalties (value < 0) from the SAME source do NOT stack (take worst/min);
    penalties from DISTINCT sources stack additively. Matches Python `BonusLedger`. -/
def negativeBucketsFor (tgt : StatTarget) : List BonusEntry → List (String × Int)
  | [] => []
  | e :: rest =>
      let acc := negativeBucketsFor tgt rest
      if e.target == tgt && e.value < 0 then
        insertMin e.source e.value acc
      else acc

def sumValues {α : Type} : List (α × Int) → Int
  | [] => 0
  | (_, v) :: rest => v + sumValues rest

def sumPenaltiesFor (tgt : StatTarget) (entries : List BonusEntry) : Int :=
  sumValues (negativeBucketsFor tgt entries)

/-- Exact target-scoped PF1e bonus ledger resolution (CRB p. 208, p. 211, p. 15/537; FAQ #v5748eaic9sgk). -/
def resolveLedger (tgt : StatTarget) (entries : List BonusEntry) : Int :=
  sumValues (positiveBucketsFor tgt entries) + sumPenaltiesFor tgt entries

/-- Critical threat range expansion (CRB p. 127, p. 469): Keen and Improved Critical never stack. -/
def effectiveThreatRange (baseRange : Nat) (hasKeen : Bool) (hasImprovedCrit : Bool) : Nat :=
  if hasKeen || hasImprovedCrit then 2 * baseRange else baseRange

/-- Polymorph vs size-altering suppression (CRB p. 212): size spells add 0 while polymorphed. -/
def effectiveSizeDelta (polymorphActive : Bool) (polymorphDelta : Int) (sizeSpellDelta : Int) : Int :=
  if polymorphActive then polymorphDelta else sizeSpellDelta

/-! ### Machine-Checked PF1e Bonus Algebra Theorems (Zero `sorry`) -/

/-- BONUS-01 fix: Entries for any other stat target never affect `resolveLedger tgt`. -/
theorem other_target_entry_irrelevant
    (tgt : StatTarget) (e : BonusEntry) (rest : List BonusEntry)
    (hdiff : e.target ≠ tgt) :
    resolveLedger tgt (e :: rest) = resolveLedger tgt rest := by
  have hbeq : (e.target == tgt) = false := beq_false_of_ne hdiff
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        sumPenaltiesFor, negativeBucketsFor, hbeq]

/-- CRB p. 208: Two non-stacking typed bonuses of the same non-inherent type take max, never sum. -/
theorem typed_bonus_takes_max
    (tgt : StatTarget) (t : BonusType)
    (ht : stacksWithSameType t = false) (hni : t ≠ .inherent)
    (s1 s2 : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, btype := t, value := a }
      , { target := tgt, source := s2, btype := t, value := b } ] = max b a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  have hni_b : (t == .inherent) = false := beq_false_of_ne hni
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        ht, hni_b, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]

/-- CRB p. 208: Two identical non-stacking typed bonuses are idempotent. -/
theorem typed_bonus_idempotent
    (tgt : StatTarget) (t : BonusType)
    (ht : stacksWithSameType t = false) (hni : t ≠ .inherent)
    (s1 s2 : String) (v : Int) (hv : v > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, btype := t, value := v }
      , { target := tgt, source := s2, btype := t, value := v } ] = v := by
  have h := typed_bonus_takes_max tgt t ht hni s1 s2 v v hv hv
  omega

/-- BONUS-04 fix (CRB p. 15 & p. 537): Any single inherent bonus to an ability score is capped at +5. -/
theorem inherent_ability_bonus_capped_at_five
    (tgt : StatTarget) (hab : isAbilityTarget tgt = true)
    (src : String) (v : Int) (hv : v > 0) :
    resolveLedger tgt [{ target := tgt, source := src, btype := .inherent, value := v }] ≤ 5 := by
  have hv0 : 0 < v := hv
  have hvn : ¬ v < 0 := by omega
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        stacksWithSameType, hab, hv0, hvn, insertMax, insertCombine, sumValues]
  split <;> omega

/-- CRB p. 208: Positive Dodge bonuses from distinct sources stack additively. -/
theorem dodge_different_sources_stack
    (tgt : StatTarget) (s1 s2 : String) (hneq : s1 ≠ s2) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, btype := .dodge, value := a }
      , { target := tgt, source := s2, btype := .dodge, value := b } ] = b + a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  have hneq' : s2 ≠ s1 := Ne.symm hneq
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        stacksWithSameType, entryOptAbility, ha0, hb0, han, hbn,
        insertMax, insertCombine, sumValues, hneq, hneq']
  omega

/-- CRB p. 211: Positive Racial bonuses from distinct sources stack additively. -/
theorem racial_different_sources_stack
    (tgt : StatTarget) (s1 s2 : String) (hneq : s1 ≠ s2) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, btype := .racial, value := a }
      , { target := tgt, source := s2, btype := .racial, value := b } ] = b + a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  have hneq' : s2 ≠ s1 := Ne.symm hneq
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        stacksWithSameType, entryOptAbility, ha0, hb0, han, hbn,
        insertMax, insertCombine, sumValues, hneq, hneq']
  omega

/-- CRB p. 208: Natural armor bonus and enhancement bonus to natural armor (e.g., Barkskin) stack. -/
theorem natural_armor_and_enhancement_stack
    (s1 s2 : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger .ac
      [ { target := .ac, source := s1, btype := .naturalArmor, value := a }
      , { target := .ac, source := s2, btype := .naturalArmorEnhancement, value := b } ] = b + a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]

/-- CRB p. 208: Even Dodge bonuses from the same named source never stack. -/
theorem same_source_dodge_never_stacks
    (tgt : StatTarget) (s : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s, btype := .dodge, value := a }
      , { target := tgt, source := s, btype := .dodge, value := b } ] = max b a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        stacksWithSameType, entryOptAbility, mergeStackSource, mergeOptAbility,
        pickStackBonusType, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]

private theorem stacking_ne_inherent {t : BonusType} (h : stacksWithSameType t = true) :
    t ≠ .inherent := by
  cases t <;> simp_all [stacksWithSameType]

/-- Paizo FAQ #v5748eaic9sgk (BONUS-05 hardened): Two stacking bonuses adding the same untyped ability
    modifier (even across different sources OR untyped vs dodge with `.untypedAbilityMod ab`) never stack. -/
theorem same_ability_untyped_never_stacks
    (tgt : StatTarget) (s1 s2 ab : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, derivation := .untypedAbilityMod ab, btype := .untyped, value := a }
      , { target := tgt, source := s2, derivation := .untypedAbilityMod ab, btype := .untyped, value := b } ] = max b a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  by_cases hs : s1 = s2
  · subst hs
    simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
          collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
          stacksWithSameType, entryOptAbility, mergeStackSource, mergeOptAbility,
          pickStackBonusType, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]
  · simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
          collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
          stacksWithSameType, entryOptAbility, hs, ha0, hb0, han, hbn,
          insertMax, insertCombine, sumValues]
    omega

/-- CRACK-07 hardened: Neither same-source `.untypedAbilityMod` + `.none` nor two stacking bonuses
    sharing `.untypedAbilityMod ab` can ever double-stack on the same target. -/
theorem same_ability_mod_never_stacks_twice_on_same_target
    (tgt : StatTarget) (s1 s2 ab : String) (bt1 bt2 : BonusType)
    (ht1 : stacksWithSameType bt1 = true) (ht2 : stacksWithSameType bt2 = true)
    (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, derivation := .untypedAbilityMod ab, btype := bt1, value := a }
      , { target := tgt, source := s2, derivation := .untypedAbilityMod ab, btype := bt2, value := b } ] = max b a ∧
    resolveLedger tgt
      [ { target := tgt, source := s1, derivation := .untypedAbilityMod ab, btype := .untyped, value := a }
      , { target := tgt, source := s1, derivation := .none, btype := .untyped, value := b } ] = max b a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  have hni1 : bt1 ≠ .inherent := stacking_ne_inherent ht1
  have hni2 : bt2 ≠ .inherent := stacking_ne_inherent ht2
  constructor
  · by_cases hs : s1 = s2
    · subst hs
      simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
            collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
            ht1, ht2, hni1, hni2, entryOptAbility, mergeStackSource, mergeOptAbility,
            pickStackBonusType, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]
    · simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
            collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
            ht1, ht2, hni1, hni2, entryOptAbility, hs, ha0, hb0, han, hbn,
            insertMax, insertCombine, sumValues]
      omega
  · simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
          collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
          stacksWithSameType, entryOptAbility, mergeStackSource, mergeOptAbility,
          pickStackBonusType, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]

/-- Paizo FAQ #v5748eaic9sgk (positive half): A typed bonus calculated from an ability modifier
    (`.typedFromAbility`) DOES stack with an untyped bonus from that ability (`.untypedAbilityMod`). -/
theorem deflection_cha_and_untyped_cha_stack
    (tgt : StatTarget) (s1 s2 ab : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, derivation := .typedFromAbility ab, btype := .deflection, value := a }
      , { target := tgt, source := s2, derivation := .untypedAbilityMod ab, btype := .untyped, value := b } ] = b + a := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
        stacksWithSameType, entryOptAbility, ha0, hb0, han, hbn,
        insertMax, insertCombine, sumValues]
  omega

/-- CRACK-06 fix (CRB p. 208): Penalties from the SAME named source do NOT stack (worst/minimum applies). -/
theorem same_source_penalties_do_not_stack
    (tgt : StatTarget) (s : String) (a b : Int) (ha : a < 0) (hb : b < 0) :
    resolveLedger tgt
      [ { target := tgt, source := s, btype := .untyped, value := a }
      , { target := tgt, source := s, btype := .untyped, value := b } ] = min b a := by
  have hap : ¬ 0 < a := by omega
  have hbp : ¬ 0 < b := by omega
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, insertMin,
        insertCombine, sumValues, ha, hb, hap, hbp]

/-- CRACK-06 fix (CRB p. 208): Penalties from DISTINCT named sources stack additively. -/
theorem distinct_source_penalties_stack
    (tgt : StatTarget) (s1 s2 : String) (hneq : s1 ≠ s2) (a b : Int) (ha : a < 0) (hb : b < 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, btype := .untyped, value := a }
      , { target := tgt, source := s2, btype := .untyped, value := b } ] = b + a := by
  have hap : ¬ 0 < a := by omega
  have hbp : ¬ 0 < b := by omega
  simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
        collapseStackSources, sumPenaltiesFor, negativeBucketsFor, insertMin,
        insertCombine, sumValues, hneq, ha, hb, hap, hbp]

/-! ### Full Arbitrary-List Permutation Invariance (`List.Perm`) -/

private def keysUnique {α β : Type} : List (α × β) → Prop
  | [] => True
  | (k, _) :: rest => (∀ kv ∈ rest, kv.1 ≠ k) ∧ keysUnique rest

private theorem mem_insertCombine_key [DecidableEq α] (f : β → β → β) (k : α) (v : β)
    (acc : List (α × β)) (kv : α × β) (h : kv ∈ insertCombine f k v acc) :
    kv.1 = k ∨ ∃ kv' ∈ acc, kv'.1 = kv.1 := by
  induction acc with
  | nil =>
      simp [insertCombine] at h
      left; rw [h]
  | cons hd tl ih =>
      rcases hd with ⟨k', v'⟩
      simp only [insertCombine] at h
      split at h
      · rename_i heq
        simp only [List.mem_cons] at h
        rcases h with rfl | htl
        · left; exact heq.symm
        · right; exact ⟨kv, List.mem_cons_of_mem _ htl, rfl⟩
      · simp only [List.mem_cons] at h
        rcases h with rfl | htl
        · right; exact ⟨(k', v'), List.mem_cons_self, rfl⟩
        · rcases ih htl with hk | ⟨kv', hmem, hkeq⟩
          · left; exact hk
          · right; exact ⟨kv', List.mem_cons_of_mem _ hmem, hkeq⟩

private theorem insertCombine_preserves_keysUnique [DecidableEq α] (f : β → β → β) (k : α) (v : β)
    (acc : List (α × β)) (hu : keysUnique acc) :
    keysUnique (insertCombine f k v acc) := by
  induction acc with
  | nil => simp [insertCombine, keysUnique]
  | cons hd tl ih =>
      rcases hd with ⟨k', v'⟩
      rcases hu with ⟨hfresh, hutl⟩
      simp only [insertCombine]
      split
      · exact ⟨hfresh, hutl⟩
      · rename_i hne
        refine ⟨?_, ih hutl⟩
        intro kv hmem
        rcases mem_insertCombine_key f k v tl kv hmem with hk | ⟨kv', htl, hkeq⟩
        · rw [hk]; exact hne
        · rw [← hkeq]; exact hfresh kv' htl

private theorem insertCombine_swap_perm [DecidableEq α] {f : β → β → β}
    (hcomm : ∀ x y, f x y = f y x) (hassoc : ∀ x y z, f (f x y) z = f x (f y z))
    (k1 k2 : α) (v1 v2 : β) (acc : List (α × β)) :
    (insertCombine f k1 v1 (insertCombine f k2 v2 acc)).Perm
      (insertCombine f k2 v2 (insertCombine f k1 v1 acc)) := by
  induction acc with
  | nil =>
      simp only [insertCombine]
      by_cases h : k1 = k2
      · subst h
        simp [hcomm v2 v1]
      · have hne2 : k2 ≠ k1 := Ne.symm h
        simp only [h, hne2, ↓reduceIte]
        exact List.Perm.swap (k1, v1) (k2, v2) []
  | cons hd tl ih =>
      rcases hd with ⟨k', v'⟩
      by_cases h1 : k1 = k' <;> by_cases h2 : k2 = k'
      · subst h1; subst h2
        have hEq : f (f v' v2) v1 = f (f v' v1) v2 := by
          rw [hassoc, hcomm v2 v1, ← hassoc]
        simp [insertCombine, hEq]
      · subst h1
        simp [insertCombine, h2]
      · subst h2
        simp [insertCombine, h1]
      · simp only [insertCombine, h1, h2, ↓reduceIte]
        exact List.Perm.cons (k', v') ih

private theorem keysUnique_perm [DecidableEq α] {l1 l2 : List (α × β)} (hp : l1.Perm l2) :
    keysUnique l1 → keysUnique l2 := by
  induction hp with
  | nil => exact id
  | cons hd hp ih =>
      rcases hd with ⟨k, v⟩
      rintro ⟨hfresh, hu⟩
      refine ⟨?_, ih hu⟩
      intro kv hmem
      exact hfresh kv (hp.symm.subset hmem)
  | swap a b tl =>
      rcases a with ⟨ka, va⟩
      rcases b with ⟨kb, vb⟩
      rintro ⟨hfb, hfa, hu⟩
      refine ⟨?_, ?_, hu⟩
      · intro kv hmem
        simp only [List.mem_cons] at hmem
        rcases hmem with rfl | htl
        · exact Ne.symm (hfb (ka, va) List.mem_cons_self)
        · exact hfa kv htl
      · intro kv hmem
        exact hfb kv (List.mem_cons_of_mem _ hmem)
  | trans _ _ ih1 ih2 => exact fun hu => ih2 (ih1 hu)

private theorem insertCombine_perm_nodup [DecidableEq α] (f : β → β → β)
    {l1 l2 : List (α × β)} (hp : l1.Perm l2) (hu : keysUnique l1) (k : α) (v : β) :
    (insertCombine f k v l1).Perm (insertCombine f k v l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons hd hp ih =>
      rcases hd with ⟨k', v'⟩
      rcases hu with ⟨_, hutl⟩
      simp only [insertCombine]
      split
      · exact List.Perm.cons _ hp
      · exact List.Perm.cons _ (ih hutl)
  | swap a b tl =>
      rcases a with ⟨ka, va⟩
      rcases b with ⟨kb, vb⟩
      rcases hu with ⟨hfb, _, _⟩
      have hkab : ka ≠ kb := hfb (ka, va) List.mem_cons_self
      by_cases hkb : k = kb <;> by_cases hka : k = ka
      · exact absurd (hka.symm.trans hkb) hkab
      · subst hkb
        simp only [insertCombine, hka, ↓reduceIte]
        exact List.Perm.swap _ _ _
      · subst hka
        simp only [insertCombine, hkb, ↓reduceIte]
        exact List.Perm.swap _ _ _
      · simp only [insertCombine, hka, hkb, ↓reduceIte]
        exact List.Perm.swap _ _ _
  | trans hp1 hp2 ih1 ih2 =>
      exact List.Perm.trans (ih1 hu) (ih2 (keysUnique_perm hp1 hu))

private theorem bonusTypeRank_inj (a b : BonusType) (h : bonusTypeRank a = bonusTypeRank b) : a = b := by
  cases a <;> cases b <;> simp [bonusTypeRank] at h <;> rfl

private theorem pickStackBonusType_comm (a b : BonusType) :
    pickStackBonusType a b = pickStackBonusType b a := by
  unfold pickStackBonusType
  by_cases h1 : bonusTypeRank a ≤ bonusTypeRank b <;> by_cases h2 : bonusTypeRank b ≤ bonusTypeRank a
  · have heq : bonusTypeRank a = bonusTypeRank b := Nat.le_antisymm h1 h2
    simp [bonusTypeRank_inj a b heq]
  · simp [h1, h2]
  · simp [h1, h2]
  · omega

private theorem pickStackBonusType_assoc (a b c : BonusType) :
    pickStackBonusType (pickStackBonusType a b) c = pickStackBonusType a (pickStackBonusType b c) := by
  unfold pickStackBonusType
  by_cases hab : bonusTypeRank a ≤ bonusTypeRank b <;>
  by_cases hbc : bonusTypeRank b ≤ bonusTypeRank c <;>
  by_cases hac : bonusTypeRank a ≤ bonusTypeRank c <;>
  simp [hab, hbc, hac] <;> omega

private theorem mergeOptAbility_comm (a b : Option String) :
    mergeOptAbility a b = mergeOptAbility b a := by
  cases a <;> cases b
  · rfl
  · rfl
  · rfl
  · rename_i sa sb
    simp only [mergeOptAbility]
    by_cases h1 : sa ≤ sb <;> by_cases h2 : sb ≤ sa
    · simp [String.le_antisymm h1 h2]
    · simp [h1, h2]
    · simp [h1, h2]
    · rcases String.le_total sa sb with h | h <;> contradiction

private theorem str_min_left {a b : String} (h : a ≤ b) : (if a ≤ b then a else b) = a :=
  if_pos h

private theorem str_min_right {a b : String} (h : b ≤ a) : (if a ≤ b then a else b) = b := by
  by_cases hab : a ≤ b
  · rw [if_pos hab]; exact String.le_antisymm hab h
  · exact if_neg hab

private theorem mergeOptAbility_assoc (a b c : Option String) :
    mergeOptAbility (mergeOptAbility a b) c = mergeOptAbility a (mergeOptAbility b c) := by
  cases a <;> cases b <;> cases c
  all_goals try rfl
  rename_i sa sb sc
  simp only [mergeOptAbility]
  rcases String.le_total sa sb with hab | hba <;>
  rcases String.le_total sb sc with hbc | hcb <;>
  rcases String.le_total sa sc with hac | hca
  · simp only [str_min_left hab, str_min_left hbc, str_min_left hac]
  · have h := String.le_trans hab hbc
    have heq : sa = sc := String.le_antisymm h hca
    subst heq
    simp [str_min_left hab, str_min_left hbc]
  · simp only [str_min_left hab, str_min_right hcb, str_min_left hac]
  · simp only [str_min_left hab, str_min_right hcb, str_min_right hca]
  · simp only [str_min_right hba, str_min_left hbc]
  · simp only [str_min_right hba, str_min_left hbc]
  · have h := String.le_trans hcb hba
    have heq : sc = sa := String.le_antisymm h hac
    subst heq
    simp [str_min_right hba, str_min_right hcb]
  · simp only [str_min_right hba, str_min_right hcb, str_min_right hca]

private theorem mergeStackSource_comm (x y : StackSourceVal) :
    mergeStackSource x y = mergeStackSource y x := by
  unfold mergeStackSource
  have hbt := pickStackBonusType_comm x.btype y.btype
  have hab := mergeOptAbility_comm x.abMod y.abMod
  have hv : max x.val y.val = max y.val x.val := by omega
  rw [hbt, hab, hv]

private theorem mergeStackSource_assoc (x y z : StackSourceVal) :
    mergeStackSource (mergeStackSource x y) z = mergeStackSource x (mergeStackSource y z) := by
  unfold mergeStackSource
  have hbt := pickStackBonusType_assoc x.btype y.btype z.btype
  have hab := mergeOptAbility_assoc x.abMod y.abMod z.abMod
  have hv : max (max x.val y.val) z.val = max x.val (max y.val z.val) := by omega
  rw [hbt, hab, hv]

private theorem max_comm_int (a b : Int) : max a b = max b a := by omega
private theorem max_assoc_int (a b c : Int) : max (max a b) c = max a (max b c) := by omega
private theorem min_comm_int (a b : Int) : min a b = min b a := by omega
private theorem min_assoc_int (a b c : Int) : min (min a b) c = min a (min b c) := by omega

private theorem nonStackBucketsFor_keysUnique (tgt : StatTarget) (l : List BonusEntry) :
    keysUnique (nonStackBucketsFor tgt l) := by
  induction l with
  | nil => simp [nonStackBucketsFor, keysUnique]
  | cons e tl ih =>
      simp only [nonStackBucketsFor]
      split
      · exact insertCombine_preserves_keysUnique _ _ _ _ ih
      · exact ih

private theorem stackSourceBucketsFor_keysUnique (tgt : StatTarget) (l : List BonusEntry) :
    keysUnique (stackSourceBucketsFor tgt l) := by
  induction l with
  | nil => simp [stackSourceBucketsFor, keysUnique]
  | cons e tl ih =>
      simp only [stackSourceBucketsFor]
      split
      · exact insertCombine_preserves_keysUnique _ _ _ _ ih
      · exact ih

private theorem collapseStackSources_keysUnique (l : List (String × StackSourceVal)) :
    keysUnique (collapseStackSources l) := by
  induction l with
  | nil => simp [collapseStackSources, keysUnique]
  | cons hd tl ih =>
      rcases hd with ⟨src, sv⟩
      simp only [collapseStackSources]
      exact insertCombine_preserves_keysUnique _ _ _ _ ih

private theorem negativeBucketsFor_keysUnique (tgt : StatTarget) (l : List BonusEntry) :
    keysUnique (negativeBucketsFor tgt l) := by
  induction l with
  | nil => simp [negativeBucketsFor, keysUnique]
  | cons e tl ih =>
      simp only [negativeBucketsFor]
      split
      · exact insertCombine_preserves_keysUnique _ _ _ _ ih
      · exact ih

private theorem nonStackBucketsFor_perm (tgt : StatTarget) {l1 l2 : List BonusEntry}
    (hp : l1.Perm l2) :
    (nonStackBucketsFor tgt l1).Perm (nonStackBucketsFor tgt l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons e hp ih =>
      simp only [nonStackBucketsFor]
      split
      · exact insertCombine_perm_nodup _ ih (nonStackBucketsFor_keysUnique tgt _) _ _
      · exact ih
  | swap e1 e2 tl =>
      simp only [nonStackBucketsFor]
      split <;> split
      · exact insertCombine_swap_perm max_comm_int max_assoc_int _ _ _ _ _
      · exact List.Perm.refl _
      · exact List.Perm.refl _
      · exact List.Perm.refl _
  | trans _ _ ih1 ih2 => exact List.Perm.trans ih1 ih2

private theorem stackSourceBucketsFor_perm (tgt : StatTarget) {l1 l2 : List BonusEntry}
    (hp : l1.Perm l2) :
    (stackSourceBucketsFor tgt l1).Perm (stackSourceBucketsFor tgt l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons e hp ih =>
      simp only [stackSourceBucketsFor]
      split
      · exact insertCombine_perm_nodup _ ih (stackSourceBucketsFor_keysUnique tgt _) _ _
      · exact ih
  | swap e1 e2 tl =>
      simp only [stackSourceBucketsFor]
      split <;> split
      · exact insertCombine_swap_perm mergeStackSource_comm mergeStackSource_assoc _ _ _ _ _
      · exact List.Perm.refl _
      · exact List.Perm.refl _
      · exact List.Perm.refl _
  | trans _ _ ih1 ih2 => exact List.Perm.trans ih1 ih2

private theorem collapseStackSources_perm {l1 l2 : List (String × StackSourceVal)}
    (hp : l1.Perm l2) :
    (collapseStackSources l1).Perm (collapseStackSources l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons hd hp ih =>
      rcases hd with ⟨src, sv⟩
      simp only [collapseStackSources]
      exact insertCombine_perm_nodup _ ih (collapseStackSources_keysUnique _) _ _
  | swap a b tl =>
      rcases a with ⟨sa, sva⟩
      rcases b with ⟨sb, svb⟩
      simp only [collapseStackSources]
      exact insertCombine_swap_perm max_comm_int max_assoc_int _ _ _ _ _
  | trans _ _ ih1 ih2 => exact List.Perm.trans ih1 ih2

private theorem positiveBucketsFor_perm (tgt : StatTarget) {l1 l2 : List BonusEntry}
    (hp : l1.Perm l2) :
    (positiveBucketsFor tgt l1).Perm (positiveBucketsFor tgt l2) := by
  unfold positiveBucketsFor
  exact List.Perm.append (nonStackBucketsFor_perm tgt hp)
    (collapseStackSources_perm (stackSourceBucketsFor_perm tgt hp))

private theorem negativeBucketsFor_perm (tgt : StatTarget) {l1 l2 : List BonusEntry}
    (hp : l1.Perm l2) :
    (negativeBucketsFor tgt l1).Perm (negativeBucketsFor tgt l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons e hp ih =>
      simp only [negativeBucketsFor]
      split
      · exact insertCombine_perm_nodup _ ih (negativeBucketsFor_keysUnique tgt _) _ _
      · exact ih
  | swap e1 e2 tl =>
      simp only [negativeBucketsFor]
      split <;> split
      · exact insertCombine_swap_perm min_comm_int min_assoc_int _ _ _ _ _
      · exact List.Perm.refl _
      · exact List.Perm.refl _
      · exact List.Perm.refl _
  | trans _ _ ih1 ih2 => exact List.Perm.trans ih1 ih2

private theorem sumValues_perm {α : Type} {l1 l2 : List (α × Int)} (hp : l1.Perm l2) :
    sumValues l1 = sumValues l2 := by
  induction hp with
  | nil => rfl
  | cons hd _ ih => rcases hd with ⟨_, v⟩; simp [sumValues, ih]
  | swap a b _ => rcases a with ⟨_, va⟩; rcases b with ⟨_, vb⟩; simp [sumValues]; omega
  | trans _ _ ih1 ih2 => exact ih1.trans ih2

private theorem sumPenaltiesFor_perm (tgt : StatTarget) {l1 l2 : List BonusEntry}
    (hp : l1.Perm l2) :
    sumPenaltiesFor tgt l1 = sumPenaltiesFor tgt l2 := by
  unfold sumPenaltiesFor
  exact sumValues_perm (negativeBucketsFor_perm tgt hp)

/-- Full arbitrary-list permutation invariance (closes ExtremeRT-3 BonusAlgebra gap):
    resolving any permutation of a finite PF1e bonus ledger yields the exact same integer total. -/
theorem resolveLedger_perm (tgt : StatTarget) {l1 l2 : List BonusEntry} (hp : l1.Perm l2) :
    resolveLedger tgt l1 = resolveLedger tgt l2 := by
  unfold resolveLedger
  rw [sumValues_perm (positiveBucketsFor_perm tgt hp), sumPenaltiesFor_perm tgt hp]

/-- BONUS-07 fix: Pairwise commutativity / order-invariance of `resolveLedger` for any two entries. -/
theorem resolveLedger_comm_pair (tgt : StatTarget) (e1 e2 : BonusEntry) :
    resolveLedger tgt [e1, e2] = resolveLedger tgt [e2, e1] :=
  resolveLedger_perm tgt (List.Perm.swap e2 e1 [])

/-- CRB p. 127 & p. 469: Combining Keen and Improved Critical gives the exact same range as either alone. -/
theorem keen_improved_crit_no_stack (baseRange : Nat) :
    effectiveThreatRange baseRange true true = effectiveThreatRange baseRange true false ∧
    effectiveThreatRange baseRange true true = effectiveThreatRange baseRange false true := by
  simp [effectiveThreatRange]

/-- CRB p. 212: Active polymorph suppresses any size-spell delta (e.g., Enlarge Person). -/
theorem polymorph_suppresses_size_spell (polyDelta sizeSpellDelta : Int) :
    effectiveSizeDelta true polyDelta sizeSpellDelta = polyDelta := by
  rfl

/-- Round-3 soundness fix (CRB p. 208): Positive inherent bonuses on non-ability targets (e.g., AC)
    resolve to `0`, while positive inherent bonuses on ability targets remain legal up to `+5`. -/
theorem inherent_bonus_zeroed_on_non_ability_target :
    resolveLedger .ac [{ source := "wish_ac", btype := .inherent, target := .ac, value := 5 }] = 0 ∧
    resolveLedger .str [{ source := "wish_str", btype := .inherent, target := .str, value := 5 }] = 5 := by
  decide

end PF1e
