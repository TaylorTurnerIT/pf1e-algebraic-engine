import PF1e.Citations

namespace PF1e

/-- Paizo Size-Stacking FAQ (#v5748eaic9t5u):
    At most ONE actual size increase + ONE effective size increase stack.
    Polymorph suppresses non-polymorph actual size spells (CRB p. 212). -/
def maxPosInt : List Int → Int
  | [] => 0
  | x :: xs => max (max x 0) (maxPosInt xs)

def resolveSizeIncreaseSteps
    (polymorphActive : Bool)
    (polymorphSteps : Int)
    (actualSizeSpells : List Int)
    (effectiveSizeEffects : List Int) : Int :=
  let actual := if polymorphActive then max polymorphSteps 0 else maxPosInt actualSizeSpells
  let effective := maxPosInt effectiveSizeEffects
  actual + effective

/-- CRB p. 302: Natural attacks + manufactured weapons + limb exclusivity. -/
inductive AttackKind where
  | manufactured
  | naturalPrimary
  | naturalSecondary
  deriving Repr, DecidableEq

structure RoutineAttack where
  kind : AttackKind
  limbId : String
  deriving Repr, DecidableEq

def hasManufactured (routine : List RoutineAttack) : Bool :=
  routine.any (fun a => a.kind == .manufactured)

/-- CRB p. 302: Mixing any manufactured weapon into a full attack demotes ALL natural attacks to secondary (-5, 0.5x Str). -/
def normalizeAttackKind (routine : List RoutineAttack) (a : RoutineAttack) : AttackKind :=
  match a.kind with
  | .manufactured => .manufactured
  | .naturalPrimary => if hasManufactured routine then .naturalSecondary else .naturalPrimary
  | .naturalSecondary => .naturalSecondary

def manufacturedLimbs (routine : List RoutineAttack) : List String :=
  routine.filterMap fun a => if a.kind == .manufactured then some a.limbId else none

def naturalLimbs (routine : List RoutineAttack) : List String :=
  routine.filterMap fun a => if a.kind == .manufactured then none else some a.limbId

def noDupLimbs : List String → Bool
  | [] => true
  | x :: xs => !xs.contains x && noDupLimbs xs

/-- Round-5/Round-10 hardening (R10-04 #4): Canonicalize common limb aliases (`r_hand`/`right_hand`,
    `l_hand`/`left_hand`, `both_hands`/`two_hands`, uppercase variants) before limb occupancy checks. -/
def asciiLowerLimb (s : String) : String :=
  String.ofList (s.toList.map fun c =>
    if 'A' ≤ c && c ≤ 'Z' then Char.ofNat (c.toNat + 32) else c)

def canonicalLimbIds (raw : String) : List String :=
  match asciiLowerLimb raw with
  | "r_hand" | "right_hand" | "right hand" | "main_hand" | "main hand" => ["right_hand"]
  | "l_hand" | "left_hand" | "left hand" | "off_hand" | "off hand" => ["left_hand"]
  | "both_hands" | "two_hands" | "two hands" | "2h" => ["right_hand", "left_hand"]
  | other => [other]

/-- CRB p. 302 & FAQ (CRACK-12 + Round-10 R10-04 #4 hardened): A limb holding a manufactured weapon
    (from `occupiedLimbs` or `.manufactured` attacks inside `routine`) cannot also make a natural attack,
    and a limb cannot make duplicate natural attacks, evaluated canonically across aliases & case. -/
def limbExclusivityLegal (occupiedLimbs : List String) (routine : List RoutineAttack) : Bool :=
  let effOccupied := (occupiedLimbs ++ manufacturedLimbs routine).flatMap canonicalLimbIds
  let natLimbs := (naturalLimbs routine).flatMap canonicalLimbIds
  natLimbs.all (fun lid => !effOccupied.contains lid) &&
  noDupLimbs natLimbs

/-- CRB Haste FAQ: Haste grants an extra attack ONLY with a manufactured weapon or primary natural attack, NEVER secondary. -/
def hasteExtraAttackEligible (kind : AttackKind) : Bool :=
  match kind with
  | .manufactured | .naturalPrimary => true
  | .naturalSecondary => false

/-- CRB p. 302: A creature with only a single primary natural attack adds 1.5x Str (150% Str). -/
def naturalAttackStrMultPct (totalNaturalAttacks : Nat) (kind : AttackKind) : Nat :=
  match kind with
  | .naturalSecondary => 50
  | .naturalPrimary => if totalNaturalAttacks == 1 then 150 else 100
  | .manufactured => 100

/-- CRB p. 179 & p. 201: PF1e additive multiplier rule (x2 + x2 = x3; x3 + x3 = x5). -/
def combineMultipliers (m1 m2 : Nat) : Nat :=
  if m1 ≥ 1 && m2 ≥ 1 then m1 + m2 - 1 else 1

/-- CRB p. 201: Precision damage (Sneak Attack) and bonus energy/Vital Strike dice NEVER multiply. -/
def computeHitDamage (baseWeaponDmg mult precisionDmg bonusDice : Nat) : Nat :=
  baseWeaponDmg * mult + precisionDmg + bonusDice

/-- CRB p. 562 (fixes ExtremeRT-2 sim bug): Precision damage (Sneak Attack) is subject to Damage Reduction! -/
def physicalDamageAfterDR (weaponDmg sneakDmg dr : Nat) : Nat :=
  (weaponDmg + sneakDmg) - dr

/-- Paizo Vital Strike FAQ: Vital Strike is ONLY legal on the standard Attack action (not Charge, Full Attack, or Spring Attack). -/
inductive AttackActionKind where
  | standardAttack
  | charge
  | fullAttack
  | springAttack
  | attackOfOpportunity
  deriving Repr, DecidableEq

def vitalStrikeLegalOn (act : AttackActionKind) : Bool :=
  act == .standardAttack

/-- Vital Strike legality with an explicit Tier-4 exception permitting Charge and Spring Attack
    (used by optional rules such as EitR 2021 Savage Charge while keeping 1PP strict by default). -/
def vitalStrikeLegalWithException (allowChargeOrSpring : Bool) (act : AttackActionKind) : Bool :=
  match act with
  | .standardAttack => true
  | .charge | .springAttack => allowChargeOrSpring
  | .fullAttack | .attackOfOpportunity => false

/-- CRB p. 188: Characters get 1 swift action per round; an off-turn immediate action consumes NEXT turn's swift action. -/
def swiftBudgetLegal (usedImmediateOffTurn : Bool) (swiftsRequestedThisTurn : Nat) : Bool :=
  let budget := if usedImmediateOffTurn then 0 else 1
  swiftsRequestedThisTurn ≤ budget

/-- UM p. 10 & Magus FAQ: Spell Combat requires one free hand; Spellstrike spell crit multiplier is ALWAYS x2. -/
def spellCombatLegal (hasFreeHand : Bool) : Bool := hasFreeHand
def spellstrikeCritMult (_weaponCritMult : Nat) : Nat := 2

/-! ### Machine-Checked Convoluted PF1e Combat Theorems (Zero `sorry`) -/

/-- Paizo Size FAQ (#v5748eaic9t5u): Two actual size spells (e.g., Enlarge Person + Righteous Might) take max, never sum. -/
theorem actual_size_spells_never_stack (a b : Int) (ha : a ≥ 0) (hb : b ≥ 0) :
    resolveSizeIncreaseSteps false 0 [a, b] [] = max a b := by
  have ha0 : max a 0 = a := by omega
  have hb0 : max b 0 = b := by omega
  simp [resolveSizeIncreaseSteps, maxPosInt, ha0, hb0]

/-- Paizo Size FAQ (#v5748eaic9t5u): Two effective size increases (e.g., Lead Blades + Impact) take max, never sum. -/
theorem effective_size_effects_never_stack (a b : Int) (ha : a ≥ 0) (hb : b ≥ 0) :
    resolveSizeIncreaseSteps false 0 [] [a, b] = max a b := by
  have ha0 : max a 0 = a := by omega
  have hb0 : max b 0 = b := by omega
  simp [resolveSizeIncreaseSteps, maxPosInt, ha0, hb0]

/-- Paizo Size FAQ (#v5748eaic9t5u): One actual size increase + one effective size increase DO stack (+1 + +1 = +2). -/
theorem one_actual_plus_one_effective_stacks (a e : Int) (ha : a ≥ 0) (he : e ≥ 0) :
    resolveSizeIncreaseSteps false 0 [a] [e] = a + e := by
  simp [resolveSizeIncreaseSteps, maxPosInt]
  omega

/-- CRB p. 212: Polymorph suppresses non-polymorph actual size spells while preserving one effective size increase. -/
theorem polymorph_suppresses_actual_keeps_effective (p s e : Int) (hp : p ≥ 0) (he : e ≥ 0) :
    resolveSizeIncreaseSteps true p [s] [e] = p + e := by
  simp [resolveSizeIncreaseSteps, maxPosInt]
  omega

/-- CRB p. 302: Mixing any manufactured weapon demotes every primary natural attack to secondary. -/
theorem mixed_routine_demotes_natural_to_secondary
    (m n : RoutineAttack) (hm : m.kind = .manufactured) (hn : n.kind = .naturalPrimary) :
    normalizeAttackKind [m, n] n = .naturalSecondary := by
  simp [normalizeAttackKind, hasManufactured, hm, hn]

/-- CRB p. 302: A limb wielding a weapon or shield cannot also make a natural attack. -/
theorem occupied_limb_cannot_natural_attack (limb : String) :
    limbExclusivityLegal [limb] [{ kind := .naturalPrimary, limbId := limb }] = false := by
  unfold limbExclusivityLegal manufacturedLimbs naturalLimbs
  have hne : canonicalLimbIds limb ≠ [] := by
    unfold canonicalLimbIds
    split <;> simp
  cases h : canonicalLimbIds limb with
  | nil => exact absurd h hne
  | cons x xs =>
      simp [List.flatMap, h]

/-- CRB Haste FAQ: Haste NEVER grants an extra secondary natural attack. -/
theorem haste_never_adds_secondary_natural :
    hasteExtraAttackEligible .naturalSecondary = false := by
  decide

/-- CRB p. 302: A sole primary natural attack gets 1.5x (150%) Strength to damage. -/
theorem sole_primary_natural_gets_150_str :
    naturalAttackStrMultPct 1 .naturalPrimary = 150 ∧
    naturalAttackStrMultPct 2 .naturalPrimary = 100 ∧
    naturalAttackStrMultPct 1 .naturalSecondary = 50 := by
  decide

/-- CRB p. 179 & p. 201: Additive multiplier rule gives x2+x2=x3 and Lance Spirited Charge x3 + x3 crit = x5 (never x9). -/
theorem pf1e_additive_multipliers :
    combineMultipliers 2 2 = 3 ∧ combineMultipliers 3 3 = 5 := by
  decide

/-- CRB p. 201: Increasing multiplier NEVER multiplies precision (Sneak Attack) or bonus dice. -/
theorem precision_and_bonus_dice_never_multiply (base m prec bonus : Nat) :
    computeHitDamage base m prec bonus - base * m = prec + bonus := by
  unfold computeHitDamage
  omega

/-- CRB p. 562: Sneak Attack does NOT bypass Damage Reduction (if weapon + sneak <= DR, net damage = 0). -/
theorem sneak_attack_subject_to_dr (w s dr : Nat) (h : w + s ≤ dr) :
    physicalDamageAfterDR w s dr = 0 := by
  unfold physicalDamageAfterDR
  omega

/-- Paizo Vital Strike FAQ: Vital Strike is illegal on Charge, Full Attack, Spring Attack, and AoOs. -/
theorem vital_strike_action_restrictions :
    vitalStrikeLegalOn .standardAttack = true ∧
    vitalStrikeLegalOn .charge = false ∧
    vitalStrikeLegalOn .fullAttack = false ∧
    vitalStrikeLegalOn .springAttack = false ∧
    vitalStrikeLegalOn .attackOfOpportunity = false := by
  decide

/-- CRB p. 188: Using an Immediate action off-turn consumes next turn's Swift action (budget becomes 0). -/
theorem immediate_action_consumes_next_turn_swift (req : Nat) (h : req ≥ 1) :
    swiftBudgetLegal true req = false := by
  unfold swiftBudgetLegal
  simp only [↓reduceIte, decide_eq_false_iff_not]
  omega

/-- UM p. 10 & Magus FAQ: Spell Combat requires a free hand, and Spellstrike crit multiplier is always x2. -/
theorem magus_spell_combat_and_spellstrike_crit (wMult : Nat) :
    spellCombatLegal false = false ∧ spellstrikeCritMult wMult = 2 := by
  exact ⟨rfl, rfl⟩

/-- Disabling the Charge/Spring Attack Vital Strike exception recovers strict 1PP Paizo FAQ behavior. -/
theorem vital_strike_exception_false_preserves_1pp (act : AttackActionKind) :
    vitalStrikeLegalWithException false act = vitalStrikeLegalOn act := by
  cases act <;> rfl

/-- CRB p. 202 Table 8-7: Minimum main-hand Two-Weapon Fighting attack penalty based on
    owning the Two-Weapon Fighting feat (or Brawler's Flurry) and light off-hand weapon.
    Characters without TWF may still make 1 off-hand attack, at stricter penalties (-4 light, -6 non-light). -/
def twfMainHandMinPenalty (hasTwfFeat offhandIsLight : Bool) : Int :=
  match hasTwfFeat, offhandIsLight with
  | true, true => -2
  | true, false => -4
  | false, true => -4
  | false, false => -6

/-- Round-3 CRB Table 8-7 verification: Fighting with two weapons without the TWF feat incurs
    stricter main-hand penalties (-4 light / -6 non-light) than with the feat (-2 / -4). -/
theorem twf_without_feat_incurs_stricter_penalties :
    twfMainHandMinPenalty true true = -2 ∧
    twfMainHandMinPenalty true false = -4 ∧
    twfMainHandMinPenalty false true = -4 ∧
    twfMainHandMinPenalty false false = -6 := by
  decide

/-- Round-4 hardening: Whole-routine derived Strength multiplier for natural attacks.
    Automatically normalizes every natural attack against manufactured weapons in the routine
    so mixed manufactured + natural routines NEVER award 1.5x Strength. -/
def routineNaturalAttackStrMultPct (routine : List RoutineAttack) (a : RoutineAttack) : Nat :=
  let normKind := normalizeAttackKind routine a
  let natCount := routine.foldl (fun acc x =>
    match x.kind with
    | .manufactured => acc
    | .naturalPrimary | .naturalSecondary => acc + 1) 0
  naturalAttackStrMultPct natCount normKind

theorem mixed_routine_never_grants_150_str_to_natural_attack :
    let sword : RoutineAttack := { kind := .manufactured, limbId := "right_hand" }
    let bite : RoutineAttack := { kind := .naturalPrimary, limbId := "mouth" }
    routineNaturalAttackStrMultPct [sword, bite] bite = 50 ∧
    routineNaturalAttackStrMultPct [bite] bite = 150 ∧
    routineNaturalAttackStrMultPct [bite, { kind := .naturalPrimary, limbId := "left_hand" }] bite = 100 := by
  decide

/-- Canonical alias wrapper (now equivalent to hardened `limbExclusivityLegal`). -/
def limbExclusivityCanonicalLegal (occupiedLimbs : List String) (routine : List RoutineAttack) : Bool :=
  limbExclusivityLegal occupiedLimbs routine

/-- CRB p. 302 & Bestiary p. 315: Secondary natural attacks suffer -5, reduced to -2 with Multiattack. -/
def secondaryNaturalAttackPenalty (hasMultiattack : Bool) : Int :=
  if hasMultiattack then -2 else -5

theorem limb_alias_collision_detected_canonically :
    limbExclusivityCanonicalLegal ["r_hand"] [{ kind := .naturalPrimary, limbId := "right_hand" }] = false ∧
    limbExclusivityCanonicalLegal ["two_hands"] [{ kind := .naturalPrimary, limbId := "l_hand" }] = false ∧
    limbExclusivityCanonicalLegal ["two_hands"] [{ kind := .naturalPrimary, limbId := "mouth" }] = true := by
  decide

/-- Round-10 hardening (R10-04 #4): `limbExclusivityLegal` itself rejects uppercase and alias collisions. -/
theorem limb_exclusivity_rejects_uppercase_alias :
    limbExclusivityLegal ["RIGHT_HAND"] [{ kind := .naturalPrimary, limbId := "right_hand" }] = false ∧
    limbExclusivityLegal ["R_HAND"] [{ kind := .naturalPrimary, limbId := "MAIN_HAND" }] = false ∧
    limbExclusivityLegal ["RIGHT_HAND"] [{ kind := .naturalPrimary, limbId := "bite" }] = true := by
  decide

theorem multiattack_reduces_secondary_penalty_from_five_to_two :
    secondaryNaturalAttackPenalty false = -5 ∧
    secondaryNaturalAttackPenalty true = -2 := by
  decide

end PF1e
