import PF1e.Citations

namespace PF1e

/-- One scheduled feat acquisition in a PF1e level 1..20 progression with explicit total selection order. -/
structure ScheduledFeat where
  id : String
  takenLevel : Nat
  selectionOrder : Nat := 0
  repeatable : Bool := false
  firstLevelOnly : Bool := false
  prereqIds : List String := []
  requiredBab : Nat := 0
  requiredBaseAbility : Nat := 0
  deriving Repr, DecidableEq

/-- FEAT-02 fix: Strict acquisition precedence (`p` must be taken at an earlier level OR strictly earlier
    within the same level, eliminating self-cycles and same-level circular dependencies). -/
def acquiredStrictlyBefore (p f : ScheduledFeat) : Bool :=
  p.takenLevel < f.takenLevel || (p.takenLevel == f.takenLevel && p.selectionOrder < f.selectionOrder)

def prereqsSatisfiedAtLevel (schedule : List ScheduledFeat) (f : ScheduledFeat) : Bool :=
  f.prereqIds.all fun pid =>
    schedule.any fun p => p.id == pid && acquiredStrictlyBefore p f

/-- Check `first_level_only` restriction (e.g., Fey Foundling, Noble Scion, Hermean Blood). -/
def firstLevelConstraintOk (f : ScheduledFeat) : Bool :=
  !f.firstLevelOnly || f.takenLevel == 1

/-- FEAT-01 fix: Reject duplicate non-repeatable feat IDs. -/
def noDuplicateNonRepeatable : List ScheduledFeat → Bool
  | [] => true
  | f :: rest =>
      (f.repeatable || !rest.any (fun r => r.id == f.id)) && noDuplicateNonRepeatable rest

/-- FEAT-01 fix: Cumulative feat count taken at or before level `k`. -/
def featsTakenByLevel (schedule : List ScheduledFeat) (k : Nat) : Nat :=
  schedule.foldl (fun acc f => if f.takenLevel ≤ k then acc + 1 else acc) 0

/-- Whole-schedule feat legality (FEAT-01 & FEAT-02 hardened):
    no duplicate non-repeatable feats, valid levels 1..20, cumulative slot budget at every level 1..20,
    `first_level_only` at level 1, strictly-earlier DAG precedence (acyclic!), BAB and base-ability thresholds. -/
def featScheduleLegal
    (babAt : Nat → Nat)
    (baseAbilityAt : Nat → Nat)
    (slotBudgetAt : Nat → Nat)
    (schedule : List ScheduledFeat) : Bool :=
  noDuplicateNonRepeatable schedule &&
  (List.range 20).all (fun i => featsTakenByLevel schedule (i + 1) ≤ slotBudgetAt (i + 1)) &&
  schedule.all fun f =>
    (1 ≤ f.takenLevel && f.takenLevel ≤ 20) &&
    firstLevelConstraintOk f &&
    prereqsSatisfiedAtLevel schedule f &&
    (babAt f.takenLevel ≥ f.requiredBab) &&
    (baseAbilityAt f.takenLevel ≥ f.requiredBaseAbility)

/-- CRB p. 11: Casting a spell of level `spellLevel` requires casting ability score >= 10 + spellLevel. -/
def spellCastableByStat (castingStat spellLevel : Nat) : Bool :=
  castingStat ≥ 10 + spellLevel

/-- Paizo Courageous Weapon FAQ: Courageous increases morale bonuses ONLY on saving throws against fear. -/
inductive MoraleTarget where
  | fearSave
  | nonFearSave
  | attackOrDamage
  | abilityScore
  deriving Repr, DecidableEq, BEq

def courageousBonusDelta (weaponEnhancement : Nat) (target : MoraleTarget) : Nat :=
  match target with
  | .fearSave => weaponEnhancement / 2
  | _ => 0

/-- Paizo Mithral Heavy Armor FAQ: Mithral heavy armor counts as medium for speed/class limits,
    but STILL requires Heavy Armor Proficiency to avoid non-proficiency penalties. -/
inductive ArmorWeight where
  | light | medium | heavy
  deriving Repr, DecidableEq, BEq

def requiredProficiencyWeight (baseWeight : ArmorWeight) (_isMithral : Bool) : ArmorWeight :=
  baseWeight

def effectiveMovementWeight (baseWeight : ArmorWeight) (isMithral : Bool) : ArmorWeight :=
  if isMithral then
    match baseWeight with
    | .heavy => .medium
    | .medium => .light
    | .light => .light
  else baseWeight

/-- FEAT-03 fix (Paizo Wild Armor FAQ): Wild armor preserves armor bonus, ACP, ASF, AND speed reduction! -/
structure WildArmorEffective where
  armorBonus : Nat
  armorCheckPenalty : Int
  arcaneSpellFailure : Nat
  reducesSpeed : Bool
  deriving Repr, DecidableEq

def wildShapeArmorState (baseAc : Nat) (baseAcp : Int) (baseAsf : Nat) (baseReducesSpeed : Bool) (isWild : Bool) : WildArmorEffective :=
  if isWild then
    { armorBonus := baseAc, armorCheckPenalty := baseAcp, arcaneSpellFailure := baseAsf, reducesSpeed := baseReducesSpeed }
  else
    { armorBonus := 0, armorCheckPenalty := 0, arcaneSpellFailure := 0, reducesSpeed := false }

/-! ### Machine-Checked PF1e Progression & Errata Theorems (Zero `sorry`) -/

/-- Any `first_level_only` feat scheduled past level 1 is provably illegal. -/
theorem first_level_only_rejects_later_level
    (f : ScheduledFeat) (hfirst : f.firstLevelOnly = true) (hgt : f.takenLevel > 1) :
    firstLevelConstraintOk f = false := by
  unfold firstLevelConstraintOk
  have hne : (f.takenLevel == 1) = false := by simp [Nat.ne_of_gt hgt]
  simp [hfirst, hne]

/-- FEAT-02 fix: Strict acquisition order is irreflexive (a feat can NEVER satisfy its own prerequisite). -/
theorem acquiredStrictlyBefore_irrefl (f : ScheduledFeat) :
    acquiredStrictlyBefore f f = false := by
  unfold acquiredStrictlyBefore
  simp

/-- FEAT-02 fix: Strict acquisition order is asymmetric (mutual same-level cycles `A ↔ B` are impossible). -/
theorem acquiredStrictlyBefore_asymm (a b : ScheduledFeat)
    (hab : acquiredStrictlyBefore a b = true) :
    acquiredStrictlyBefore b a = false := by
  unfold acquiredStrictlyBefore at *
  simp only [Bool.or_eq_true, Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at hab
  simp only [Bool.or_eq_false_iff, Bool.and_eq_false_iff, decide_eq_false_iff_not, beq_eq_false_iff_ne]
  rcases hab with hlt | ⟨heq, hord⟩
  · constructor
    · omega
    · left; omega
  · constructor
    · omega
    · right; omega

/-- FEAT-01 fix: Duplicate non-repeatable feat IDs are provably rejected. -/
theorem duplicate_non_repeatable_feat_rejected
    (f1 f2 : ScheduledFeat) (hrep : f1.repeatable = false) (hsame : f1.id = f2.id) :
    noDuplicateNonRepeatable [f1, f2] = false := by
  simp [noDuplicateNonRepeatable, hrep, hsame]

/-- CRB p. 11: Casting a spell with ability score strictly below `10 + spellLevel` is provably illegal. -/
theorem low_casting_stat_blocks_spell (stat lvl : Nat) (hlow : stat < 10 + lvl) :
    spellCastableByStat stat lvl = false := by
  unfold spellCastableByStat
  simp only [decide_eq_false_iff_not]
  omega

/-- Paizo Courageous FAQ: Courageous weapon adds ZERO morale bonus to attack, damage, ability scores, or non-fear saves. -/
theorem courageous_never_boosts_non_fear (enh : Nat) (t : MoraleTarget) (h : t ≠ .fearSave) :
    courageousBonusDelta enh t = 0 := by
  cases t with
  | fearSave => exact absurd rfl h
  | nonFearSave => rfl
  | attackOrDamage => rfl
  | abilityScore => rfl

/-- Paizo Mithral FAQ: Mithral Full Plate moves like Medium armor, yet STILL requires Heavy Armor Proficiency. -/
theorem mithral_heavy_still_requires_heavy_proficiency :
    requiredProficiencyWeight .heavy true = .heavy ∧
    effectiveMovementWeight .heavy true = .medium := by
  exact ⟨rfl, rfl⟩

/-- FEAT-03 fix (Paizo Wild Armor FAQ): Wild armor preserves ACP, ASF, AND speed reduction during Wild Shape. -/
theorem wild_armor_retains_acp_asf_and_speed (ac : Nat) (acp : Int) (asf : Nat) (spd : Bool) :
    (wildShapeArmorState ac acp asf spd true).armorCheckPenalty = acp ∧
    (wildShapeArmorState ac acp asf spd true).arcaneSpellFailure = asf ∧
    (wildShapeArmorState ac acp asf spd true).reducesSpeed = spd := by
  exact ⟨rfl, rfl, rfl⟩

end PF1e
