import PF1e.Tier2Systems
import PF1e.Tier4Systems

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

/-- Effective roll after adding mythic surge value `s` to `base`. -/
def effectiveRoll (base s : Nat) : Nat :=
  base + s

theorem mythic_reactive_surge_strictly_improves_miss_window
    (base target s : Nat) (hs : s ≥ 1) :
    base ≤ effectiveRoll base s ∧
    base < effectiveRoll base s ∧
    (base < target → target ≤ base + s → effectiveRoll base s ≥ target) := by
  unfold effectiveRoll
  refine ⟨?_, ?_, ?_⟩ <;> omega

/-! ### 4. Kineticist Nonlethal KO Threshold -/

/-- Unconsciousness predicate when nonlethal damage meets or exceeds current HP. -/
def isUnconscious (hp nl : Nat) : Bool :=
  nl ≥ hp

theorem kineticist_nonlethal_ko_threshold
    (lvl burn hp : Nat) (hlvl : lvl ≥ 1) (hhp : hp > 0)
    (hko : kineticistNonlethal lvl burn ≥ hp) :
    isUnconscious hp (kineticistNonlethal lvl burn) = true ∧
    isUnconscious hp (kineticistNonlethal lvl 0) = false := by
  have _ := hlvl
  unfold isUnconscious kineticistNonlethal at *
  simp only [Nat.mul_zero, decide_eq_true_eq, decide_eq_false_iff_not]
  constructor <;> omega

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
    (w1 : Int) * v1 + (w2 : Int) * v2 ≤ ((w1 : Int) + (w2 : Int)) * hi := by
  have _ := hpos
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
  constructor <;> omega

end PF1e
