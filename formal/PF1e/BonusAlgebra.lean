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

/-- CRB p. 15 & p. 537: Inherent bonuses to an ability score are capped at +5. -/
def clampEntryValue (e : BonusEntry) : Int :=
  if e.btype == .inherent && isAbilityTarget e.target && e.value > 5 then 5 else e.value

def insertMax [DecidableEq α] (k : α) (v : Int) : List (α × Int) → List (α × Int)
  | [] => [(k, v)]
  | (k', v') :: rest =>
      if k = k' then (k', max v' v) :: rest
      else (k', v') :: insertMax k v rest

/-- Positive bonus buckets for one specific target (CRB p. 208, p. 15, FAQ #v5748eaic9sgk). -/
def positiveBucketsFor (tgt : StatTarget) : List BonusEntry → List (BonusBucket × Int)
  | [] => []
  | e :: rest =>
      let acc := positiveBucketsFor tgt rest
      if e.target == tgt && e.value > 0 then
        insertMax (bonusBucketOf e) (clampEntryValue e) acc
      else acc

/-- CRB p. 208: Penalties (value < 0) ALWAYS stack additively (separate from repeated untyped negative ability mods). -/
def sumPenaltiesFor (tgt : StatTarget) : List BonusEntry → Int
  | [] => 0
  | e :: rest =>
      let tail := sumPenaltiesFor tgt rest
      if e.target == tgt && e.value < 0 then e.value + tail else tail

def sumValues {α : Type} : List (α × Int) → Int
  | [] => 0
  | (_, v) :: rest => v + sumValues rest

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, hbeq]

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        ht, hni_b, ha0, hb0, han, hbn, insertMax, sumValues]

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, clampEntryValue, hab, hv0, hvn, insertMax, sumValues]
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
  have hne : BonusBucket.stackingSource .dodge s1 ≠ BonusBucket.stackingSource .dodge s2 := by
    intro h; cases h; exact hneq rfl
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, sumValues, hne]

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
  have hne : BonusBucket.stackingSource .racial s1 ≠ BonusBucket.stackingSource .racial s2 := by
    intro h; cases h; exact hneq rfl
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, sumValues, hne]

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, sumValues]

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, sumValues]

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, sumValues]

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
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, bonusBucketOf, clampEntryValue,
        stacksWithSameType, ha0, hb0, han, hbn, insertMax, sumValues]

/-- BONUS-02 fix (CRB p. 208): Penalties ALWAYS stack additively, even from the same source. -/
theorem penalties_always_stack
    (tgt : StatTarget) (s1 s2 : String) (a b : Int) (ha : a < 0) (hb : b < 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, btype := .untyped, value := a }
      , { target := tgt, source := s2, btype := .untyped, value := b } ] = a + b := by
  have hap : ¬ 0 < a := by omega
  have hbp : ¬ 0 < b := by omega
  simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, sumValues, ha, hb, hap, hbp]

/-- BONUS-07 fix: Pairwise commutativity / order-invariance of `resolveLedger` for any two entries. -/
theorem resolveLedger_comm_pair (tgt : StatTarget) (e1 e2 : BonusEntry) :
    resolveLedger tgt [e1, e2] = resolveLedger tgt [e2, e1] := by
  by_cases h1t : e1.target = tgt <;> by_cases h2t : e2.target = tgt <;>
  by_cases h1p : 0 < e1.value <;> by_cases h2p : 0 < e2.value <;>
  by_cases h1n : e1.value < 0 <;> by_cases h2n : e2.value < 0
  all_goals
    simp [resolveLedger, positiveBucketsFor, sumPenaltiesFor, insertMax, sumValues,
          h1t, h2t, h1p, h2p, h1n, h2n]
  all_goals
    try (
      by_cases hk : bonusBucketOf e1 = bonusBucketOf e2
      · rw [if_pos hk, if_pos hk.symm]; simp [sumValues]; omega
      · rw [if_neg hk, if_neg (Ne.symm hk)]; simp [sumValues]; omega
    )
  all_goals omega

/-! ### Full Arbitrary-List Permutation Invariance (`List.Perm`) -/

private def keysUnique {α : Type} : List (α × Int) → Prop
  | [] => True
  | (k, _) :: rest => (∀ kv ∈ rest, kv.1 ≠ k) ∧ keysUnique rest

private theorem mem_insertMax_key [DecidableEq α] (k : α) (v : Int) (acc : List (α × Int))
    (kv : α × Int) (h : kv ∈ insertMax k v acc) :
    kv.1 = k ∨ ∃ kv' ∈ acc, kv'.1 = kv.1 := by
  induction acc with
  | nil =>
      simp [insertMax] at h
      left; rw [h]
  | cons hd tl ih =>
      rcases hd with ⟨k', v'⟩
      simp only [insertMax] at h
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

private theorem insertMax_preserves_keysUnique [DecidableEq α] (k : α) (v : Int)
    (acc : List (α × Int)) (hu : keysUnique acc) :
    keysUnique (insertMax k v acc) := by
  induction acc with
  | nil => simp [insertMax, keysUnique]
  | cons hd tl ih =>
      rcases hd with ⟨k', v'⟩
      rcases hu with ⟨hfresh, hutl⟩
      simp only [insertMax]
      split
      · exact ⟨hfresh, hutl⟩
      · rename_i hne
        refine ⟨?_, ih hutl⟩
        intro kv hmem
        rcases mem_insertMax_key k v tl kv hmem with hk | ⟨kv', htl, hkeq⟩
        · rw [hk]; exact hne
        · rw [← hkeq]; exact hfresh kv' htl

private theorem positiveBucketsFor_keysUnique (tgt : StatTarget) (l : List BonusEntry) :
    keysUnique (positiveBucketsFor tgt l) := by
  induction l with
  | nil => simp [positiveBucketsFor, keysUnique]
  | cons e tl ih =>
      simp only [positiveBucketsFor]
      split
      · exact insertMax_preserves_keysUnique _ _ _ ih
      · exact ih

private theorem insertMax_swap_perm [DecidableEq α] (k1 k2 : α) (v1 v2 : Int)
    (acc : List (α × Int)) :
    (insertMax k1 v1 (insertMax k2 v2 acc)).Perm (insertMax k2 v2 (insertMax k1 v1 acc)) := by
  induction acc with
  | nil =>
      simp only [insertMax]
      by_cases h : k1 = k2
      · subst h
        have hmax : max v2 v1 = max v1 v2 := by omega
        simp [hmax]
      · have hne2 : k2 ≠ k1 := Ne.symm h
        simp only [h, hne2, ↓reduceIte]
        exact List.Perm.swap (k1, v1) (k2, v2) []
  | cons hd tl ih =>
      rcases hd with ⟨k', v'⟩
      by_cases h1 : k1 = k' <;> by_cases h2 : k2 = k'
      · subst h1; subst h2
        have hmax : max (max v' v2) v1 = max (max v' v1) v2 := by omega
        simp [insertMax, hmax]
      · subst h1
        simp [insertMax, h2]
      · subst h2
        simp [insertMax, h1]
      · simp only [insertMax, h1, h2, ↓reduceIte]
        exact List.Perm.cons (k', v') ih

private theorem keysUnique_perm [DecidableEq α] {l1 l2 : List (α × Int)} (hp : l1.Perm l2) :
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

private theorem insertMax_perm_nodup [DecidableEq α] {l1 l2 : List (α × Int)}
    (hp : l1.Perm l2) (hu : keysUnique l1) (k : α) (v : Int) :
    (insertMax k v l1).Perm (insertMax k v l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons hd hp ih =>
      rcases hd with ⟨k', v'⟩
      rcases hu with ⟨_, hutl⟩
      simp only [insertMax]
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
        simp only [insertMax, hka, ↓reduceIte]
        exact List.Perm.swap _ _ _
      · subst hka
        simp only [insertMax, hkb, ↓reduceIte]
        exact List.Perm.swap _ _ _
      · simp only [insertMax, hka, hkb, ↓reduceIte]
        exact List.Perm.swap _ _ _
  | trans hp1 hp2 ih1 ih2 =>
      exact List.Perm.trans (ih1 hu) (ih2 (keysUnique_perm hp1 hu))

private theorem positiveBucketsFor_perm (tgt : StatTarget) {l1 l2 : List BonusEntry}
    (hp : l1.Perm l2) :
    (positiveBucketsFor tgt l1).Perm (positiveBucketsFor tgt l2) := by
  induction hp with
  | nil => exact List.Perm.refl _
  | cons e hp ih =>
      simp only [positiveBucketsFor]
      split
      · exact insertMax_perm_nodup ih (positiveBucketsFor_keysUnique tgt _) _ _
      · exact ih
  | swap e1 e2 tl =>
      simp only [positiveBucketsFor]
      split <;> split
      · exact insertMax_swap_perm _ _ _ _ _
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
  induction hp with
  | nil => rfl
  | cons e _ ih => simp only [sumPenaltiesFor]; split <;> omega
  | swap e1 e2 _ => simp only [sumPenaltiesFor]; split <;> split <;> omega
  | trans _ _ ih1 ih2 => exact ih1.trans ih2

/-- Full arbitrary-list permutation invariance (closes ExtremeRT-3 BonusAlgebra gap):
    resolving any permutation of a finite PF1e bonus ledger yields the exact same integer total. -/
theorem resolveLedger_perm (tgt : StatTarget) {l1 l2 : List BonusEntry} (hp : l1.Perm l2) :
    resolveLedger tgt l1 = resolveLedger tgt l2 := by
  unfold resolveLedger
  rw [sumValues_perm (positiveBucketsFor_perm tgt hp), sumPenaltiesFor_perm tgt hp]

/-- CRB p. 127 & p. 469: Combining Keen and Improved Critical gives the exact same range as either alone. -/
theorem keen_improved_crit_no_stack (baseRange : Nat) :
    effectiveThreatRange baseRange true true = effectiveThreatRange baseRange true false ∧
    effectiveThreatRange baseRange true true = effectiveThreatRange baseRange false true := by
  simp [effectiveThreatRange]

/-- CRB p. 212: Active polymorph suppresses any size-spell delta (e.g., Enlarge Person). -/
theorem polymorph_suppresses_size_spell (polyDelta sizeSpellDelta : Int) :
    effectiveSizeDelta true polyDelta sizeSpellDelta = polyDelta := by
  rfl

end PF1e
