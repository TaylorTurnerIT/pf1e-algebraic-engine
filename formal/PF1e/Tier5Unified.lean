import PF1e.Tier2Systems
import PF1e.Tier4Systems
import PF1e.AutomaticBonusProgression

namespace PF1e

/-! # Tier 5: Unified Corpus Coverage, Combat Hit-Window, Kineticist KO, Shadow Reality, Psychic Centering, Firearm Dominance, Mythic Conservation, 4-PC Party Shapley & Campaign Prior Bounds

Machine-checked formalization of Tier 5 PF1e rules (`0 sorryAx`):
1. Merged corpus union coverage monotonicity and deduplicated list length lower bound.
2. d20 Touch AC vs Full AC hit-count monotonicity in 5% increments (`hitCount20`).
3. Mythic reactive surge strictly improves roll and converts near-misses into hits.
4. Kineticist nonlethal burn KO threshold (`lvl * burn >= hp` causes unconsciousness until burn cleared).
5. Shadow `Solid Shadows` (`+20%` reality capped at `100%`) dominates base `shadowEV` (strictly for `r < 100, p > 0, V > 0`).
6. Psychic centering reduces Thought concentration DC by exactly `10` (`OA` pp. 144-145).
7. Early vs Advanced firearm Touch AC dominance across `(rangeInc, 5 * rangeInc]` (`UC` pp. 136-137).
8. Mythic power conservation across rounds (`spendPerRound * rounds <= 3 + 2 * tier`) and `tier = 1` counterexample.
9. Exact 4-player Tier 4 party Shapley efficiency (`24 * (v 15 - v 0)`).
10. Campaign prior convex EV bounds preservation under positive integer encounter weights.
-/

/-! ### 1. Corpus Union Coverage Monotonicity -/

/-- Merged corpus record count after adding `delta` new records to `base`. -/
def mergedCorpusCount (base delta : Nat) : Nat :=
  base + delta

/-- Deduplicated list union appending only unseen elements from `extra` to `base`. -/
def dedupUnion {α : Type} [BEq α] (base extra : List α) : List α :=
  base ++ extra.filter (fun x => !base.contains x)

theorem corpus_union_coverage_monotone
    {α : Type} [BEq α] (baseCount deltaCount : Nat) (base extra : List α) :
    mergedCorpusCount baseCount deltaCount ≥ baseCount ∧
    (deltaCount > 0 → mergedCorpusCount baseCount deltaCount > baseCount) ∧
    (dedupUnion base extra).length ≥ base.length := by
  refine ⟨?_, ?_, ?_⟩
  · unfold mergedCorpusCount
    omega
  · intro hpos
    unfold mergedCorpusCount
    omega
  · simp [dedupUnion]

/-! ### 2. d20 Touch AC Hit-Count Monotonicity -/

/-- Number of d20 outcomes (in 1..19, i.e. 5% increments excluding natural 1 miss / natural 20 hit)
    that hit `ac` given attack bonus `atk`. -/
def hitCount20 (atk ac : Int) : Int :=
  max 1 (min 19 (21 + atk - ac))

theorem touch_ac_gap_nonneg_implies_hit_prob_monotone
    (atk touchAC fullAC : Int) (hle : touchAC ≤ fullAC) :
    1 ≤ hitCount20 atk fullAC ∧
    hitCount20 atk fullAC ≤ hitCount20 atk touchAC ∧
    hitCount20 atk touchAC ≤ 19 := by
  unfold hitCount20
  omega

/-! ### 3. Mythic Reactive Surge Miss-Window Conversion -/

/-- CRACK-13 fix: Natural 1 is an automatic miss that NEVER converts via Mythic Reactive Surge. -/
def reactiveSurgeLegal (baseRoll : Nat) : Bool :=
  baseRoll ≥ 2

/-- Effective roll after adding mythic surge value `s` to `base` (no change on Natural 1). -/
def effectiveRoll (base s : Nat) : Nat :=
  if reactiveSurgeLegal base then base + s else base

theorem mythic_reactive_surge_strictly_improves_miss_window
    (base target s : Nat) (hbase : base ≥ 2) (hs : s ≥ 1) :
    reactiveSurgeLegal base = true ∧
    reactiveSurgeLegal 1 = false ∧
    effectiveRoll 1 s = 1 ∧
    base ≤ effectiveRoll base s ∧
    base < effectiveRoll base s ∧
    (base < target → target ≤ base + s → effectiveRoll base s ≥ target) := by
  have heff : effectiveRoll base s = base + s := by
    simp [effectiveRoll, reactiveSurgeLegal, hbase]
  have h1 : effectiveRoll 1 s = 1 := by
    simp [effectiveRoll, reactiveSurgeLegal]
  have hleg : reactiveSurgeLegal base = true := by
    simp [reactiveSurgeLegal, hbase]
  refine ⟨hleg, by decide, h1, ?_, ?_, ?_⟩ <;> omega

/-! ### 4. Kineticist Nonlethal Staggered vs Unconscious Threshold (CRB p. 191) -/

/-- CRB p. 191 (CRACK-17 fix): Nonlethal damage EQUAL to current HP renders the creature *staggered*. -/
def isStaggeredNonlethal (hp nl : Nat) : Bool :=
  nl == hp

/-- CRB p. 191 (CRACK-17 fix): Nonlethal damage STRICTLY EXCEEDING current HP renders the creature *unconscious*. -/
def isUnconsciousNonlethal (hp nl : Nat) : Bool :=
  nl > hp

/-- Backwards-compatible alias fixed to CRB p. 191 RAW (`nl > hp`). -/
def isUnconscious (hp nl : Nat) : Bool :=
  isUnconsciousNonlethal hp nl

theorem kineticist_nonlethal_ko_threshold
    (lvl burn hp : Nat) (hlvl : lvl ≥ 1) (hhp : hp > 0)
    (hko : kineticistNonlethal lvl burn > hp) :
    isUnconsciousNonlethal hp (kineticistNonlethal lvl burn) = true ∧
    isStaggeredNonlethal hp hp = true ∧
    isUnconsciousNonlethal hp hp = false ∧
    isUnconsciousNonlethal hp (kineticistNonlethal lvl 0) = false ∧
    (burn ≥ 1 → kineticistNonlethal lvl burn ≥ 1) := by
  unfold isUnconsciousNonlethal isStaggeredNonlethal kineticistNonlethal at *
  refine ⟨?_, by simp, by simp, ?_, ?_⟩
  · simp [hko]
  · simp only [Nat.mul_zero, decide_eq_false_iff_not]; omega
  · intro hburn
    exact Nat.mul_pos hlvl hburn

/-! ### 5. Shadow Solid Shadows Reality Dominance -/

/-- Solid Shadows metamagic/feat boost: `+20%` reality capped at `100%`. -/
def solidReality (r : Nat) : Nat :=
  min 100 (r + 20)

theorem shadow_solid_shadows_dominates_base_reality
    (V r p : Nat) (hr : r ≤ 100) :
    shadowEV V r p ≤ shadowEV V (solidReality r) p ∧
    (r < 100 → p > 0 → V > 0 → shadowEV V r p < shadowEV V (solidReality r) p) := by
  have hle : r ≤ solidReality r := by
    unfold solidReality
    omega
  constructor
  · unfold shadowEV
    have hm1 : p * r ≤ p * solidReality r := Nat.mul_le_mul_left p hle
    have hm2 : p * r * V ≤ p * solidReality r * V := Nat.mul_le_mul_right V hm1
    exact Nat.add_le_add_left hm2 ((100 - p) * 100 * V)
  · intro hlt hp hV
    have hltR : r < solidReality r := by
      unfold solidReality
      omega
    unfold shadowEV
    have hm1 : p * r < p * solidReality r := Nat.mul_lt_mul_of_pos_left hltR hp
    have hm2 : p * r * V < p * solidReality r * V := Nat.mul_lt_mul_of_pos_right hm1 hV
    exact Nat.add_lt_add_left hm2 ((100 - p) * 100 * V)

/-- Round-4 hardening: Shadow EV boundedness holds strictly on the valid probability domain `r ≤ 100, p ≤ 100`,
    whereas invalid `p = 101` exceeds `10000 * V` under Nat subtraction. -/
theorem shadow_ev_bounded_respects_probability_domain
    (V r p : Nat) (hr : r ≤ 100) (hp : p ≤ 100) :
    shadowEV V r p ≤ 10000 * V ∧ shadowEV 1 100 101 = 10100 := by
  constructor
  · unfold shadowEV
    have h1 : p * r ≤ p * 100 := Nat.mul_le_mul_left p hr
    have h2 : (100 - p) * 100 + p * r ≤ (100 - p) * 100 + p * 100 := Nat.add_le_add_left h1 _
    have h3 : (100 - p) * 100 + p * 100 = 10000 := by omega
    have h4 : (100 - p) * 100 + p * r ≤ 10000 := h3 ▸ h2
    have h5 : ((100 - p) * 100 + p * r) * V ≤ 10000 * V := Nat.mul_le_mul_right V h4
    have hdist : (100 - p) * 100 * V + p * r * V = ((100 - p) * 100 + p * r) * V :=
      (Nat.add_mul ((100 - p) * 100) (p * r) V).symm
    omega
  · decide

/-! ### 6. Psychic Center Self DC Reduction -/

theorem psychic_center_self_reduces_dc_by_10 (baseDC : Nat) :
    psychicConcentrationDC baseDC true true + 10 =
    psychicConcentrationDC baseDC true false := by
  simp [psychicConcentrationDC]

/-! ### 7. Early vs Advanced Firearm Range Dominance -/

theorem firearm_early_vs_advanced_range_dominance
    (rangeInc dist : Nat) (hrange : rangeInc > 0) :
    rangeInc < 5 * rangeInc ∧
    (rangeInc < dist → dist ≤ 5 * rangeInc →
      targetsTouchAC true dist rangeInc = true ∧
      targetsTouchAC false dist rangeInc = false) := by
  refine ⟨?_, ?_⟩
  · omega
  · intro hgt hle
    simp only [targetsTouchAC, ↓reduceIte, Bool.false_eq_true, decide_eq_true_eq,
      decide_eq_false_iff_not]
    constructor <;> omega

/-! ### 8. Mythic Power Conservation Across Rounds -/

/-- Sustainability check for spending `spendPerRound` mythic power over `rounds` rounds. -/
def mythicSpendSustainable (tier spendPerRound rounds : Nat) : Bool :=
  spendPerRound * rounds ≤ mythicPowerPool tier

theorem mythic_power_conservation_across_rounds
    (tier spendPerRound rounds : Nat) :
    (mythicSpendSustainable tier spendPerRound rounds = true ↔
      spendPerRound * rounds ≤ 3 + 2 * tier) ∧
    mythicSpendSustainable 1 2 3 = false := by
  unfold mythicSpendSustainable mythicPowerPool
  constructor
  · simp
  · decide

/-! ### 9. Exact 4-Player Tier 4 Party Shapley Efficiency -/

/-- 24x-scaled Shapley allocation for a 4-member Tier 4 party indexed by 4-bit coalition masks `0..15`
    (bits 1, 2, 4, 8 for Gunslinger, Kineticist, Psychic, Shadow Wizard). -/
def tier4PartyShapley24 (v : Nat → Int) : Int × Int × Int × Int :=
  shapley4_scaled24
    (v 0) (v 1) (v 2) (v 4) (v 8)
    (v 3) (v 5) (v 9) (v 6) (v 10) (v 12)
    (v 7) (v 11) (v 13) (v 14)
    (v 15)

theorem shapley4_efficiency_preserves_tier4_party_total (v : Nat → Int) :
    let (phi0, phi1, phi2, phi3) := tier4PartyShapley24 v
    phi0 + phi1 + phi2 + phi3 = 24 * (v 15 - v 0) := by
  exact shapley4_efficiency
    (v 0) (v 1) (v 2) (v 4) (v 8)
    (v 3) (v 5) (v 9) (v 6) (v 10) (v 12)
    (v 7) (v 11) (v 13) (v 14)
    (v 15)

/-! ### 10. Campaign Prior Convex EV Bounds -/

theorem campaign_prior_convex_ev_bounds
    (w1 w2 : Nat) (v1 v2 lo hi : Int)
    (hpos : w1 + w2 > 0)
    (hv1 : lo ≤ v1 ∧ v1 ≤ hi)
    (hv2 : lo ≤ v2 ∧ v2 ≤ hi) :
    ((w1 : Int) + (w2 : Int)) * lo ≤ (w1 : Int) * v1 + (w2 : Int) * v2 ∧
    (w1 : Int) * v1 + (w2 : Int) * v2 ≤ ((w1 : Int) + (w2 : Int)) * hi ∧
    (lo < hi → ((w1 : Int) + (w2 : Int)) * lo < ((w1 : Int) + (w2 : Int)) * hi) := by
  have hwpos : (0 : Int) < (w1 : Int) + (w2 : Int) := by omega
  have hw1 : (0 : Int) ≤ w1 := Int.natCast_nonneg w1
  have hw2 : (0 : Int) ≤ w2 := Int.natCast_nonneg w2
  have h1lo : (w1 : Int) * lo ≤ (w1 : Int) * v1 := Int.mul_le_mul_of_nonneg_left hv1.1 hw1
  have h2lo : (w2 : Int) * lo ≤ (w2 : Int) * v2 := Int.mul_le_mul_of_nonneg_left hv2.1 hw2
  have h1hi : (w1 : Int) * v1 ≤ (w1 : Int) * hi := Int.mul_le_mul_of_nonneg_left hv1.2 hw1
  have h2hi : (w2 : Int) * v2 ≤ (w2 : Int) * hi := Int.mul_le_mul_of_nonneg_left hv2.2 hw2
  have hmulLo : ((w1 : Int) + (w2 : Int)) * lo = (w1 : Int) * lo + (w2 : Int) * lo :=
    Int.add_mul (w1 : Int) (w2 : Int) lo
  have hmulHi : ((w1 : Int) + (w2 : Int)) * hi = (w1 : Int) * hi + (w2 : Int) * hi :=
    Int.add_mul (w1 : Int) (w2 : Int) hi
  refine ⟨by omega, by omega, ?_⟩
  intro hlt
  exact Int.mul_lt_mul_of_pos_left hlt hwpos

/-- Round-6 hardening: Solid Shadows dominance explicitly restricted to valid probability domain `r ≤ 100, p ≤ 100`. -/
theorem shadow_dominance_valid_probability_domain
    (V r p : Nat) (hr : r ≤ 100) (hp : p ≤ 100) :
    shadowEV V r p ≤ shadowEV V (solidReality r) p ∧
    shadowEV V (solidReality r) p ≤ 10000 * V := by
  refine ⟨(shadow_solid_shadows_dominates_base_reality V r p hr).1, ?_⟩
  have hsr : solidReality r ≤ 100 := by
    unfold solidReality
    omega
  exact (shadow_ev_bounded_respects_probability_domain V (solidReality r) p hsr hp).1

/-- Round-10 hardening (R10-10 #2, CRB p. 191 & OA p. 10): Prospective Kineticist burn transition
    matching `engine/occult_kineticist.py`: burn that reaches exact HP completes (leaving staggered),
    while burn strictly exceeding HP blocks/KOs. -/
def kineticistProspectiveBurnCanComplete (curNonlethal burnCost hp : Nat) : Bool :=
  curNonlethal + burnCost ≤ hp

def kineticistPostBurnStaggered (curNonlethal burnCost hp : Nat) : Bool :=
  curNonlethal + burnCost == hp

theorem kineticist_prospective_burn_transition_verified
    (curNonlethal burnCost hp : Nat) :
    (kineticistProspectiveBurnCanComplete curNonlethal burnCost hp = true ↔
      isUnconsciousNonlethal hp (curNonlethal + burnCost) = false) ∧
    (kineticistPostBurnStaggered curNonlethal burnCost hp = true ↔
      isStaggeredNonlethal hp (curNonlethal + burnCost) = true) ∧
    kineticistProspectiveBurnCanComplete 0 40 40 = true ∧
    kineticistPostBurnStaggered 0 40 40 = true ∧
    kineticistProspectiveBurnCanComplete 0 41 40 = false := by
  unfold kineticistProspectiveBurnCanComplete kineticistPostBurnStaggered
    isUnconsciousNonlethal isStaggeredNonlethal
  refine ⟨?_, ?_, by decide, by decide, by decide⟩
  · simp
  · simp

/-- Round-10 hardening (R10-10 #3): Adventuring-day conservation law in basis points (`0..10000`).
    Paid uses never exceed carried stock or demand, and paid uptime fraction never exceeds `10000` bps (100%). -/
def enduranceFundedUses (carriedStock demanded : Nat) : Nat :=
  min carriedStock demanded

def endurancePaidUptimeBps (carriedStock demanded : Nat) : Nat :=
  if demanded == 0 then 10000 else (min carriedStock demanded * 10000) / demanded

theorem endurance_conservation_bounds_spend_and_uptime (carriedStock demanded : Nat) :
    enduranceFundedUses carriedStock demanded ≤ carriedStock ∧
    enduranceFundedUses carriedStock demanded ≤ demanded ∧
    endurancePaidUptimeBps carriedStock demanded ≤ 10000 ∧
    (carriedStock = 0 → demanded > 0 → endurancePaidUptimeBps carriedStock demanded = 0) := by
  refine ⟨?_, ?_, ?_, ?_⟩
  · unfold enduranceFundedUses; omega
  · unfold enduranceFundedUses; omega
  · unfold endurancePaidUptimeBps
    by_cases h0 : demanded = 0
    · simp [h0]
    · have hne : (demanded == 0) = false := beq_false_of_ne h0
      simp only [hne, Bool.false_eq_true, ↓reduceIte]
      have hpos : 0 < demanded := Nat.pos_of_ne_zero h0
      have hmul : min carriedStock demanded * 10000 ≤ 10000 * demanded := by
        have hle : min carriedStock demanded ≤ demanded := Nat.min_le_right carriedStock demanded
        have := Nat.mul_le_mul_right 10000 hle
        omega
      exact (Nat.div_le_iff_le_mul_add_pred hpos).mpr (by omega)
  · intro hc hd
    unfold endurancePaidUptimeBps
    have hne : (demanded == 0) = false := beq_false_of_ne (Nat.ne_of_gt hd)
    simp [hc, hne]

/-! ### 11. Automatic Bonus Progression (Pathfinder Unchained pp. 156-159) Unified Exports -/

/-- Unified Tier-5 ABP invariant witness bundling strict 1PP isolation, Table 5-2 monotonicity,
    Big Six `BonusAlgebra` idempotence, Legendary Gift budgets (L19=3, L20=8, L21=10, L22=12),
    inherent `+5` clamp, and effective `+5` flat / `+10` total weapon/armor caps. -/
theorem tier5_abp_invariants_unified
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv itemBaseEnh legendaryBonus : Nat)
    (v : Int) (hv : v > 0) :
    resolveAbpEffectiveLevel { cfg with useAbp := false } charLevel = 0 ∧
    abpAppliedRow { cfg with useAbp := false } charLevel = zeroAbpRow ∧
    legendaryGiftBudget 19 = 3 ∧
    legendaryGiftBudget 20 = 8 ∧
    legendaryGiftBudget 21 = 10 ∧
    legendaryGiftBudget 22 = 12 ∧
    abpInherentBonus 9 ≤ 5 ∧
    effectiveWeaponEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 5 ∧
    effectiveWeaponTotalEquiv cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 10 ∧
    effectiveArmorEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 5 ∧
    effectiveArmorTotalEquiv cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 10 ∧
    resolveLedger .fort
      [ { target := .fort, source := "abp:resistance", btype := .resistance, value := v }
      , { target := .fort, source := "item:cloak_of_resistance", btype := .resistance, value := v } ] = v := by
  have hCaps := abp_effective_weapon_and_armor_caps cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus
  have hJoin := abp_big_six_join_idempotent v 1 hv (by omega)
  refine ⟨by simp [resolveAbpEffectiveLevel], by simp [abpAppliedRow],
    by decide, by decide, by decide, by decide, by decide,
    hCaps.1, hCaps.2.1, hCaps.2.2.1, hCaps.2.2.2, hJoin.1⟩

end PF1e
