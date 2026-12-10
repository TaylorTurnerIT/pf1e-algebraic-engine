namespace PF1e

/-- Exact integer-scaled 2-player Shapley values (`2 * phi_i`) over coalitions {empty, PC, Comp, PC+Comp}.
    Using 2x integer arithmetic avoids floating-point rounding inside Lean 4's trusted kernel. -/
def shapley2PcX2 (vEmpty vPc vComp vJoint : Int) : Int :=
  (vPc - vEmpty) + (vJoint - vComp)

def shapley2CompX2 (vEmpty vPc vComp vJoint : Int) : Int :=
  (vComp - vEmpty) + (vJoint - vPc)

/-- Exact 2-body superadditive synergy interaction: I_12 = v(12) - v(1) - v(2) + v(empty). -/
def pairInteraction (vEmpty vPc vComp vJoint : Int) : Int :=
  vJoint - vPc - vComp + vEmpty

/-- Exact integer-scaled 3-player Shapley value (`6 * phi_1`) over all 8 coalitions {PC, Comp, Summons}. -/
def shapley3FirstX6 (v0 v1 v2 v3 v12 v13 v23 v123 : Int) : Int :=
  2 * (v1 - v0) + (v12 - v2) + (v13 - v3) + 2 * (v123 - v23)

def shapley3SecondX6 (v0 v1 v2 v3 v12 v13 v23 v123 : Int) : Int :=
  2 * (v2 - v0) + (v12 - v1) + (v23 - v3) + 2 * (v123 - v13)

def shapley3ThirdX6 (v0 v1 v2 v3 v12 v13 v23 v123 : Int) : Int :=
  2 * (v3 - v0) + (v13 - v1) + (v23 - v2) + 2 * (v123 - v12)

/-! ### Machine-Checked Multi-Body Power Quantification Axioms (Zero `sorry`) -/

/-- Shapley Efficiency Axiom (2-body): PC attribution + Companion attribution ALWAYS equals exact joint gain. -/
theorem shapley2_efficiency (v0 v1 v2 v12 : Int) :
    shapley2PcX2 v0 v1 v2 v12 + shapley2CompX2 v0 v1 v2 v12 = 2 * (v12 - v0) := by
  unfold shapley2PcX2 shapley2CompX2
  omega

/-- Shapley Symmetry Axiom (2-body): Equal standalone contributions imply equal Shapley attribution. -/
theorem shapley2_symmetry (v0 v1 v2 v12 : Int) (heq : v1 = v2) :
    shapley2PcX2 v0 v1 v2 v12 = shapley2CompX2 v0 v1 v2 v12 := by
  unfold shapley2PcX2 shapley2CompX2
  omega

/-- Shapley Null-Player Axiom (2-body): A companion adding zero value alone or jointly receives strictly 0 attribution. -/
theorem shapley2_null_companion (v0 v1 v2 v12 : Int) (h1 : v2 = v0) (h2 : v12 = v1) :
    shapley2CompX2 v0 v1 v2 v12 = 0 := by
  unfold shapley2CompX2
  omega

/-- Exact Synergy Conservation: Joint gain = standalone PC + standalone Companion + exact Pair Interaction I_12. -/
theorem pair_interaction_exact_decomposition (v0 v1 v2 v12 : Int) :
    v12 - v0 = (v1 - v0) + (v2 - v0) + pairInteraction v0 v1 v2 v12 := by
  unfold pairInteraction
  omega

/-- Shapley Efficiency Axiom (3-body: PC + Companion + Summons): all 3 attributions sum to exact 6*(v123 - v0). -/
theorem shapley3_efficiency (v0 v1 v2 v3 v12 v13 v23 v123 : Int) :
    shapley3FirstX6 v0 v1 v2 v3 v12 v13 v23 v123 +
    shapley3SecondX6 v0 v1 v2 v3 v12 v13 v23 v123 +
    shapley3ThirdX6 v0 v1 v2 v3 v12 v13 v23 v123 = 6 * (v123 - v0) := by
  unfold shapley3FirstX6 shapley3SecondX6 shapley3ThirdX6
  omega

/-- Jensen's Inequality (2-encounter, 2-summon toolbox): Adaptive Summon Monster toolbox option value is ALWAYS >= 0. -/
theorem jensen_toolbox_option_value_nonneg (a1 b1 a2 b2 : Int) :
    (max a1 b1 + max a2 b2) - max (a1 + a2) (b1 + b2) ≥ 0 := by
  omega

/-! ### Conditional & Situational Spell Decision-Theory Theorems (Protection from Evil, Freedom of Movement, etc.) -/

/-- Expected net value (scaled by 1000 for exact integer probability `pPermille ∈ [0, 1000]`)
    of carrying a situational spell with trigger rate `pPermille`, conditional lift `condLift`,
    and acquisition carrying cost `carryCostX1000` (high for Sorcerer spell known, tiny for Scroll/Quick Study). -/
def situationalNetEvX1000 (pPermille condLift carryCostX1000 : Int) : Int :=
  pPermille * condLift - carryCostX1000

/-- A 1% (`pPermille = 10`) silver-bullet spell with massive conditional lift (`condLift = 900`)
    still yields negative net EV on a high-opportunity-cost slot (`carryCostX1000 = 20000`),
    yet yields strictly positive net EV on a low-cost scroll (`carryCostX1000 = 500`). -/
theorem situational_spell_mode_inversion :
    situationalNetEvX1000 10 900 20000 < 0 ∧
    situationalNetEvX1000 10 900 500 > 0 := by
  decide

/-- Tail-risk (worst-case TPK prevention) strictly improves when a situational spell rescues a lethal
    failure (`baseTail = 0 -> baseTail + condLift > 0`) even if unconditional EV is small. -/
theorem situational_spell_rescues_worst_case_tail (baseNormal baseTail condLift : Int)
    (hnorm : baseNormal ≥ baseTail + condLift) (hpos : condLift > 0) :
    min baseNormal (baseTail + condLift) > min baseNormal baseTail := by
  omega

/-- Monotonicity of situational value in empirical Bestiary trigger prevalence `pPermille`. -/
theorem situational_ev_monotone_in_prevalence (p1 p2 lift cost : Int)
    (hp : p1 ≤ p2) (hlift : lift ≥ 0) :
    situationalNetEvX1000 p1 lift cost ≤ situationalNetEvX1000 p2 lift cost := by
  unfold situationalNetEvX1000
  have hmul : p1 * lift ≤ p2 * lift := Int.mul_le_mul_of_nonneg_right hp hlift
  omega

/-- Round-4 hardening: Explicit probability-domain validity guard `pPermille ∈ [0, 1000]`. -/
def situationalPrevalenceValid (pPermille : Int) : Bool :=
  0 ≤ pPermille && pPermille ≤ 1000

theorem situational_ev_bounded_in_valid_prevalence_domain
    (p lift cost : Int)
    (hvalid : situationalPrevalenceValid p = true)
    (hlift : lift ≥ 0) :
    situationalNetEvX1000 p lift cost ≤ 1000 * lift - cost ∧
    situationalPrevalenceValid 1001 = false := by
  unfold situationalPrevalenceValid at hvalid
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hvalid
  constructor
  · unfold situationalNetEvX1000
    have hmul : p * lift ≤ 1000 * lift := Int.mul_le_mul_of_nonneg_right hvalid.2 hlift
    omega
  · rfl

/-- Round-6 hardening: Validated EV boundary returning `none` when prevalence `pPermille ∉ [0, 1000]`. -/
def validatedSituationalNetEvX1000 (pPermille condLift carryCostX1000 : Int) : Option Int :=
  if situationalPrevalenceValid pPermille then
    some (situationalNetEvX1000 pPermille condLift carryCostX1000)
  else
    none

theorem situational_ev_rejects_out_of_domain_prevalence :
    validatedSituationalNetEvX1000 (-1) 500 0 = none ∧
    validatedSituationalNetEvX1000 1001 500 0 = none ∧
    validatedSituationalNetEvX1000 0 500 100 = some (-100) ∧
    validatedSituationalNetEvX1000 1000 500 100 = some 499900 := by
  decide

/-- Round-8 hardening (R8-10 #5): Domain-constrained monotonicity over valid `[0, 1000]` permille prevalence. -/
theorem situational_ev_valid_prevalence_monotonic
    (p1 p2 lift cost : Int)
    (hv1 : situationalPrevalenceValid p1 = true)
    (hv2 : situationalPrevalenceValid p2 = true)
    (hp : p1 ≤ p2) (hlift : lift ≥ 0) :
    validatedSituationalNetEvX1000 p1 lift cost = some (situationalNetEvX1000 p1 lift cost) ∧
    validatedSituationalNetEvX1000 p2 lift cost = some (situationalNetEvX1000 p2 lift cost) ∧
    situationalNetEvX1000 p1 lift cost ≤ situationalNetEvX1000 p2 lift cost := by
  refine ⟨?_, ?_, situational_ev_monotone_in_prevalence p1 p2 lift cost hp hlift⟩
  · simp [validatedSituationalNetEvX1000, hv1]
  · simp [validatedSituationalNetEvX1000, hv2]

end PF1e
