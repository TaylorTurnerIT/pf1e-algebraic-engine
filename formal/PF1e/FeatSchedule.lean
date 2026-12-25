import PF1e.Citations

namespace PF1e

/-- Pure ASCII character lowering (avoids `String.toLower` so `by decide` stays fast). -/
def asciiCharLower (c : Char) : Char :=
  if 'A' ≤ c && c ≤ 'Z' then Char.ofNat (c.toNat + 32) else c

/-- Pure ASCII string lowering for case-normalized ability and class comparisons. -/
def asciiLower (s : String) : String :=
  String.ofList (s.toList.map asciiCharLower)

/-- Case-normalized fail-closed ability lookup returning `none` when an ability key is omitted. -/
def lookupAbilityOpt (abilities : List (String × Nat)) (ab : String) : Option Nat :=
  let key := asciiLower ab
  match abilities.find? (fun p => asciiLower p.1 == key) with
  | some (_, v) => some v
  | none => none

/-- Case-normalized ability lookup; defaults missing ability keys to `10` for legacy callers. -/
def lookupAbility (abilities : List (String × Nat)) (ab : String) : Nat :=
  match lookupAbilityOpt abilities ab with
  | some v => v
  | none => 10

/-- One scheduled feat acquisition in a PF1e level 1..20 progression with explicit total selection order. -/
structure ScheduledFeat where
  id : String
  takenLevel : Nat
  selectionOrder : Nat := 0
  repeatable : Bool := false
  parameterized : Bool := false
  choiceGroup : String := ""
  firstLevelOnly : Bool := false
  prereqIds : List String := []
  requiredBab : Nat := 0
  requiredBaseAbility : Nat := 0
  requiredAbilities : List (String × Nat) := []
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

/-- FEAT-01 + Round-6 + Round-7 fix: Reject duplicate non-repeatable feat IDs, reject duplicate
    `(id, choiceGroup)` pairs on parameterized repeatable feats, AND reject duplicate empty
    choices when `f.parameterized = true` (mirroring Z3's `A_FEAT_02` distinct-selection rule). -/
def noDuplicateNonRepeatable : List ScheduledFeat → Bool
  | [] => true
  | f :: rest =>
      let conflict := rest.any (fun r =>
        r.id == f.id &&
        (!f.repeatable ||
         (f.parameterized && (f.choiceGroup == "" || r.choiceGroup == "" || asciiLower r.choiceGroup == asciiLower f.choiceGroup)) ||
         (f.choiceGroup != "" && asciiLower r.choiceGroup == asciiLower f.choiceGroup)))
      !conflict && noDuplicateNonRepeatable rest

/-- FEAT-01 fix: Cumulative feat count taken at or before level `k`. -/
def featsTakenByLevel (schedule : List ScheduledFeat) (k : Nat) : Nat :=
  schedule.foldl (fun acc f => if f.takenLevel ≤ k then acc + 1 else acc) 0

/-- Check per-ability feat prerequisites against `baseAbilities` plus level-up advancement bumps (`level / 4`).
    Round-3 + Round-6 soundness fix: uses `lookupAbilityOpt` so BOTH empty AND partial `baseAbilities`
    omitting a required prerequisite stat fail closed (never defaulting silently to 10). -/
def featAbilityPrereqsMet
    (baseAbilities : List (String × Nat))
    (level : Nat)
    (reqAbilities : List (String × Nat)) : Bool :=
  reqAbilities.isEmpty ||
  reqAbilities.all (fun (ab, reqVal) =>
    match lookupAbilityOpt baseAbilities ab with
    | some baseVal => baseVal + level / 4 ≥ reqVal
    | none => false)

/-- Wave-4A soundness fix (CRB p. 17): Shared level-4/8/12/16/20 advancement bump budget across ALL abilities.
    At every character level `L` in `1..20`, the sum of per-ability bump deficits needed by all feats
    scheduled at or before level `L` must not exceed `L / 4` (prevents independently adding `L / 4` to multiple stats!). -/
def maxDeficitForAbilityByLevel
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat)
    (ab : String)
    (lvl : Nat) : Nat :=
  let key := asciiLower ab
  let baseVal := match lookupAbilityOpt baseAbilities key with
    | some v => v
    | none => 0
  schedule.foldl (fun acc f =>
    if f.takenLevel ≤ lvl then
      f.requiredAbilities.foldl (fun acc2 (rab, reqVal) =>
        if asciiLower rab == key then max acc2 (reqVal - baseVal) else acc2) acc
    else acc) 0

def sharedBumpBudgetOk
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat) : Bool :=
  let canonAbs : List String := ["str", "dex", "con", "int", "wis", "cha"]
  (List.range 20).all fun i =>
    let lvl := i + 1
    let totalNeeded := canonAbs.foldl (fun acc ab =>
      acc + maxDeficitForAbilityByLevel baseAbilities schedule ab lvl) 0
    totalNeeded ≤ lvl / 4

/-- Parameterized whole-schedule feat legality supporting 1PP and optional feat-policy overlays. -/
def featScheduleLegalWithPolicy
    (featAllowed : ScheduledFeat → Bool)
    (prereqsOk : (Nat → Nat) → List ScheduledFeat → ScheduledFeat → Bool)
    (babAt : Nat → Nat)
    (baseAbilityAt : Nat → Nat)
    (slotBudgetAt : Nat → Nat)
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat) : Bool :=
  noDuplicateNonRepeatable schedule &&
  (List.range 20).all (fun i => featsTakenByLevel schedule (i + 1) ≤ slotBudgetAt (i + 1)) &&
  sharedBumpBudgetOk baseAbilities schedule &&
  schedule.all fun f =>
    (1 ≤ f.takenLevel && f.takenLevel ≤ 20) &&
    featAllowed f &&
    firstLevelConstraintOk f &&
    prereqsOk babAt schedule f &&
    (babAt f.takenLevel ≥ f.requiredBab) &&
    (baseAbilityAt f.takenLevel ≥ f.requiredBaseAbility) &&
    featAbilityPrereqsMet baseAbilities f.takenLevel f.requiredAbilities

/-- Whole-schedule feat legality with explicit `baseAbilities` per-stat prerequisite checks. -/
def featScheduleLegalWithAbilities
    (babAt : Nat → Nat)
    (baseAbilityAt : Nat → Nat)
    (slotBudgetAt : Nat → Nat)
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat) : Bool :=
  featScheduleLegalWithPolicy
    (fun _ => true)
    (fun _ sched f => prereqsSatisfiedAtLevel sched f)
    babAt baseAbilityAt slotBudgetAt baseAbilities schedule

/-- Whole-schedule feat legality (FEAT-01 & FEAT-02 hardened):
    no duplicate non-repeatable feats, valid levels 1..20, cumulative slot budget at every level 1..20,
    `first_level_only` at level 1, strictly-earlier DAG precedence (acyclic!), BAB and base-ability thresholds. -/
def featScheduleLegal
    (babAt : Nat → Nat)
    (baseAbilityAt : Nat → Nat)
    (slotBudgetAt : Nat → Nat)
    (schedule : List ScheduledFeat) : Bool :=
  featScheduleLegalWithAbilities babAt baseAbilityAt slotBudgetAt [] schedule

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

/-- Paizo Courageous Weapon FAQ: Courageous increases morale bonuses ONLY on saving throws against fear,
    adding half the weapon's enhancement bonus (minimum +1 for any positive enhancement bonus). -/
def courageousBonusDelta (weaponEnhancement : Nat) (target : MoraleTarget) : Nat :=
  match target with
  | .fearSave => if weaponEnhancement > 0 then max 1 (weaponEnhancement / 2) else 0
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

/-- Round-1 hardening: A +1 Courageous weapon still adds the minimum +1 morale bonus to fear saves,
    while enhancement 0 adds 0 and +4 adds +2. -/
theorem courageous_fear_save_min_one_at_plus_one :
    courageousBonusDelta 0 .fearSave = 0 ∧
    courageousBonusDelta 1 .fearSave = 1 ∧
    courageousBonusDelta 2 .fearSave = 1 ∧
    courageousBonusDelta 4 .fearSave = 2 ∧
    courageousBonusDelta 1 .attackOrDamage = 0 := by
  decide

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

/-- T46 Round-2 fix: Any unmet per-ability prerequisite with non-empty `baseAbilities` causes
    `featAbilityPrereqsMet` to return `false`. -/
theorem feat_ability_prereqs_reject_low_stat
    (baseAbilities : List (String × Nat)) (level : Nat) (reqAbilities : List (String × Nat))
    (ab : String) (reqVal : Nat)
    (_hne : baseAbilities ≠ [])
    (hmem : (ab, reqVal) ∈ reqAbilities)
    (hlow : lookupAbility baseAbilities ab + level / 4 < reqVal) :
    featAbilityPrereqsMet baseAbilities level reqAbilities = false := by
  unfold featAbilityPrereqsMet
  have hreqne : reqAbilities.isEmpty = false := by
    cases reqAbilities with
    | nil => cases hmem
    | cons _ _ => rfl
  simp only [hreqne, Bool.false_or, List.all_eq_false]
  refine ⟨(ab, reqVal), hmem, ?_⟩
  cases hopt : lookupAbilityOpt baseAbilities ab with
  | none => simp
  | some baseVal =>
      simp only [decide_eq_true_eq]
      simp only [lookupAbility, hopt] at hlow
      omega

/-- Round-3 soundness fix: omitting `baseAbilities` (`[]`) can never satisfy a feat with ability prerequisites. -/
theorem empty_base_abilities_cannot_satisfy_ability_prereq
    (level : Nat) (ab : String) (reqVal : Nat) (rest : List (String × Nat)) :
    featAbilityPrereqsMet [] level ((ab, reqVal) :: rest) = false := by
  rfl

/-- Any feat rejected by `featAllowed` causes `featScheduleLegalWithPolicy` to return `false`. -/
theorem feat_schedule_policy_rejects_disallowed_feat
    (featAllowed : ScheduledFeat → Bool)
    (prereqsOk : (Nat → Nat) → List ScheduledFeat → ScheduledFeat → Bool)
    (babAt baseAbilityAt slotBudgetAt : Nat → Nat)
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat)
    (f : ScheduledFeat)
    (hf : f ∈ schedule)
    (hdis : featAllowed f = false) :
    featScheduleLegalWithPolicy featAllowed prereqsOk babAt baseAbilityAt slotBudgetAt baseAbilities schedule = false := by
  unfold featScheduleLegalWithPolicy
  have hall : (schedule.all fun x =>
      (1 ≤ x.takenLevel && x.takenLevel ≤ 20) &&
      featAllowed x &&
      firstLevelConstraintOk x &&
      prereqsOk babAt schedule x &&
      (babAt x.takenLevel ≥ x.requiredBab) &&
      (baseAbilityAt x.takenLevel ≥ x.requiredBaseAbility) &&
      featAbilityPrereqsMet baseAbilities x.takenLevel x.requiredAbilities) = false := by
    rw [List.all_eq_false]
    refine ⟨f, hf, ?_⟩
    simp [hdis]
  simp [hall]

/-- Any unmet per-ability prerequisite rejects `featScheduleLegalWithPolicy` regardless of feat policy. -/
theorem feat_schedule_policy_rejects_low_stat
    (featAllowed : ScheduledFeat → Bool)
    (prereqsOk : (Nat → Nat) → List ScheduledFeat → ScheduledFeat → Bool)
    (babAt baseAbilityAt slotBudgetAt : Nat → Nat)
    (baseAbilities : List (String × Nat))
    (schedule : List ScheduledFeat)
    (f : ScheduledFeat)
    (hf : f ∈ schedule)
    (hpr : featAbilityPrereqsMet baseAbilities f.takenLevel f.requiredAbilities = false) :
    featScheduleLegalWithPolicy featAllowed prereqsOk babAt baseAbilityAt slotBudgetAt baseAbilities schedule = false := by
  unfold featScheduleLegalWithPolicy
  have hall : (schedule.all fun x =>
      (1 ≤ x.takenLevel && x.takenLevel ≤ 20) &&
      featAllowed x &&
      firstLevelConstraintOk x &&
      prereqsOk babAt schedule x &&
      (babAt x.takenLevel ≥ x.requiredBab) &&
      (baseAbilityAt x.takenLevel ≥ x.requiredBaseAbility) &&
      featAbilityPrereqsMet baseAbilities x.takenLevel x.requiredAbilities) = false := by
    rw [List.all_eq_false]
    refine ⟨f, hf, ?_⟩
    simp [hpr]
  simp [hall]

/-- Round-6 soundness: Parameterized repeatable feats allow distinct choices (Longsword + Dagger)
    and reject identical choice duplicates (Longsword twice). -/
theorem parameterized_feat_distinct_choices_allowed_same_choice_rejected :
    noDuplicateNonRepeatable [
      { id := "feat:weapon_focus", takenLevel := 1, repeatable := true, choiceGroup := "longsword" },
      { id := "feat:weapon_focus", takenLevel := 3, repeatable := true, choiceGroup := "dagger" }
    ] = true ∧
    noDuplicateNonRepeatable [
      { id := "feat:weapon_focus", takenLevel := 1, repeatable := true, choiceGroup := "longsword" },
      { id := "feat:weapon_focus", takenLevel := 3, repeatable := true, choiceGroup := "Longsword" }
    ] = false := by
  decide

/-- Round-6 soundness: Partial `baseAbilities` omitting a required prerequisite stat fails closed
    instead of defaulting silently to 10. -/
theorem partial_ability_list_missing_prereq_stat_rejected :
    featAbilityPrereqsMet [("str", 18)] 1 [("int", 10)] = false ∧
    featAbilityPrereqsMet [("str", 18), ("int", 10)] 1 [("int", 10)] = true := by
  decide

/-- Round-7 soundness (R7-01 #4): Duplicate parameterized feats with omitted `choiceGroup` (`""`)
    are rejected in Lean just like in Z3, while distinct nonempty choices pass. -/
theorem parameterized_feat_duplicate_empty_choice_rejected :
    noDuplicateNonRepeatable [
      { id := "feat:weapon_focus", takenLevel := 1, repeatable := true, parameterized := true, choiceGroup := "" },
      { id := "feat:weapon_focus", takenLevel := 3, repeatable := true, parameterized := true, choiceGroup := "" }
    ] = false ∧
    noDuplicateNonRepeatable [
      { id := "feat:weapon_focus", takenLevel := 1, repeatable := true, parameterized := true, choiceGroup := "longsword" },
      { id := "feat:weapon_focus", takenLevel := 3, repeatable := true, parameterized := true, choiceGroup := "dagger" }
    ] = true := by
  decide

/-- Wave-4A soundness (CRB p. 17): Level 4 grants only ONE +1 ability bump total, so a Fighter 4
    with base Str 12 and Dex 12 cannot take BOTH Power Attack (Str 13) and Dodge (Dex 13) at level 4,
    whereas taking Power Attack at L4 and Dodge at L8 succeeds. -/
theorem shared_bump_budget_rejects_dual_stat_l4 :
    let baseAbs := [("str", 12), ("dex", 12), ("con", 14), ("int", 10), ("wis", 10), ("cha", 8)]
    let badSched : List ScheduledFeat := [
      { id := "feat:power_attack", takenLevel := 4, selectionOrder := 0, requiredBab := 1, requiredAbilities := [("str", 13)] },
      { id := "feat:dodge", takenLevel := 4, selectionOrder := 1, requiredAbilities := [("dex", 13)] }
    ]
    let okSched : List ScheduledFeat := [
      { id := "feat:power_attack", takenLevel := 4, selectionOrder := 0, requiredBab := 1, requiredAbilities := [("str", 13)] },
      { id := "feat:dodge", takenLevel := 8, selectionOrder := 1, requiredAbilities := [("dex", 13)] }
    ]
    featScheduleLegalWithAbilities (fun l => l) (fun _ => 20) (fun l => l + 2) baseAbs badSched = false ∧
    featScheduleLegalWithAbilities (fun l => l) (fun _ => 20) (fun l => l + 2) baseAbs okSched = true := by
  decide

end PF1e
