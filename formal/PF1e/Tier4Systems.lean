import PF1e.Tier3Systems
import PF1e.AbilityTypes

namespace PF1e

/-! # Tier 4: Occult Psychic Casting, Kineticist Burn, Mythic Tiers, Firearms & Rage Cycling

Machine-checked formalization of Tier 4 PF1e rules (`0 sorryAx`):
1. Psychic emotion components blocked by fear/negative emotion, immune to Silence & ASF (`OA` pp. 144-145).
2. Psychic thought components add `+10` Concentration DC unless centered (`OA` pp. 144-145).
3. Kineticist per-round burn cap (`1..7`) and daily burn cap (`3 + conMod`) (`OA` p. 11).
4. Kineticist nonlethal burn damage scales linearly (`lvl * burn`) and strictly in burn for `lvl >= 1`.
5. Kineticist Infusion Specialization and Gather Power net burn bounds & monotonicity (`OA` pp. 11-12).
6. Mythic power pool exact scaling (`3 + 2 * tier`) and strict monotonicity (`MA` p. 11).
7. Mythic surge die (`d6/d8/d10/d12`) monotonicity across tiers (`MA` p. 11).
8. Amazing Initiative grants an extra standard action at tier >= 2 & >= 1 mythic power, forbidding spellcasting (`MA` p. 12).
9. Mythic Hard to Kill doubles death threshold (`2 * con > con` for `con > 0`) (`MA` p. 11).
10. Early (`<= 1` increment) vs Advanced (`<= 5` increments) firearm Touch AC targeting and `touchAC <= fullAC` (`UC` pp. 136-137).
11. Broken firearm misfire threshold expands by `+4` and explodes on misfire (`UC` p. 137).
12. Rage cycling while fatigued (`fatigueRemaining > 0`) requires fatigue immunity (`CRB` p. 33).
-/

/-! ### 1-2. Psychic Emotion & Thought Spell Components -/

/-- Occult Adventures pp. 144-145: Psychic spells have no verbal or somatic components,
    so `Silence` and arcane spell failure percentage do not block them.
    Spells with an emotion component fail if the caster suffers from fear or negative emotion. -/
def psychicCastSucceeds
    (hasEmotion hasFearOrNegativeEmotion _silenced : Bool)
    (_arcaneSpellFailurePct : Nat) : Bool :=
  !hasEmotion || !hasFearOrNegativeEmotion

theorem psychic_emotion_component_blocked_by_fear
    (hasEmotion silenced1 silenced2 : Bool) (asf1 asf2 : Nat) :
    psychicCastSucceeds true true silenced1 asf1 = false ∧
    psychicCastSucceeds hasEmotion false silenced1 asf1 = true ∧
    psychicCastSucceeds hasEmotion false silenced1 asf1 =
      psychicCastSucceeds hasEmotion false silenced2 asf2 := by
  simp [psychicCastSucceeds]

/-- Occult Adventures pp. 144-145: Thought components increase Concentration DC by `+10`
    unless the caster spends a move action to center their mind. -/
def psychicConcentrationDC (baseDC : Nat) (hasThought centered : Bool) : Nat :=
  baseDC + (if hasThought && !centered then 10 else 0)

theorem psychic_thought_component_adds_10_dc_unless_centered
    (baseDC : Nat) (hasThought : Bool) :
    psychicConcentrationDC baseDC true false = baseDC + 10 ∧
    psychicConcentrationDC baseDC true true = baseDC ∧
    psychicConcentrationDC baseDC false false = baseDC ∧
    psychicConcentrationDC baseDC hasThought true = baseDC := by
  simp [psychicConcentrationDC]

/-! ### 3-5. Kineticist Burn Caps, Nonlethal Damage & Gather Power -/

/-- Occult Adventures p. 11 Table 1-1: Max burn accepted per round
    (L1-5=1, L6-8=2, L9-11=3, L12-14=4, L15-17=5, L18-19=6, L20=7). -/
def maxBurnPerRound (lvl : Nat) : Nat :=
  if lvl < 6 then 1
  else if lvl ≥ 20 then 7
  else min 6 (2 + (lvl - 6) / 3)

/-- Occult Adventures p. 11: Daily burn capacity `3 + Con modifier`. -/
def dailyBurnCap (conMod : Nat) : Nat :=
  3 + conMod

def kineticistTurnLegal (lvl conMod priorBurn burnThisRound : Nat) : Bool :=
  (lvl ≥ 1) &&
  (burnThisRound ≤ maxBurnPerRound lvl) &&
  (priorBurn + burnThisRound ≤ dailyBurnCap conMod)

theorem kineticist_burn_round_and_daily_caps
    (lvl conMod priorBurn burnThisRound : Nat)
    (hlegal : kineticistTurnLegal lvl conMod priorBurn burnThisRound = true) :
    burnThisRound ≤ maxBurnPerRound lvl ∧
    priorBurn + burnThisRound ≤ dailyBurnCap conMod ∧
    1 ≤ maxBurnPerRound lvl ∧
    maxBurnPerRound lvl ≤ 7 ∧
    maxBurnPerRound 20 = 7 := by
  unfold kineticistTurnLegal at hlegal
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hlegal
  refine ⟨hlegal.1.2, hlegal.2, ?_, ?_, by decide⟩
  · unfold maxBurnPerRound
    split
    · omega
    · split <;> omega
  · unfold maxBurnPerRound
    split
    · omega
    · split <;> omega

/-- CRACK-05 fix: Exact OA Table 1-1 Level 20 kineticist burn cap is 7 per round. -/
theorem maxBurnPerRound_20_eq_7 : maxBurnPerRound 20 = 7 := by
  decide

/-- Occult Adventures p. 11: Each point of burn inflicts `1` nonlethal damage per kineticist level. -/
def kineticistNonlethal (lvl burn : Nat) : Nat :=
  lvl * burn

theorem kineticist_burn_nonlethal_scales_linearly
    (lvl b1 b2 l1 l2 burn : Nat) :
    (lvl ≥ 1 → b1 < b2 → kineticistNonlethal lvl b1 < kineticistNonlethal lvl b2) ∧
    (l1 ≤ l2 → kineticistNonlethal l1 burn ≤ kineticistNonlethal l2 burn) := by
  constructor
  · intro hlvl hb
    unfold kineticistNonlethal
    exact Nat.mul_lt_mul_of_pos_left hb hlvl
  · intro hle
    unfold kineticistNonlethal
    exact Nat.mul_le_mul_right burn hle

/-- Occult Adventures p. 11: Gather Power action modes requiring both hands free (`max -3`). -/
inductive GatherMode where
  | none | move | fullRound | fullPlusMove
  deriving Repr, DecidableEq

def gatherPowerMaxReduction (mode : GatherMode) (hasBothHandsFree : Bool) : Nat :=
  if !hasBothHandsFree then 0
  else match mode with
  | .none => 0
  | .move => 1
  | .fullRound => 2
  | .fullPlusMove => 3

/-- Occult Adventures pp. 11-12: Infusion Specialization reduces infusion burn (`>= 0`),
    then Gather Power reduces total remaining burn (`>= 0`). -/
def kineticistInfusionNet (rawInfusion infusionSpec : Nat) : Nat :=
  rawInfusion - infusionSpec

def kineticistTotalNetBurn (rawInfusion infusionSpec extraBurn gatherReduction : Nat) : Nat :=
  (kineticistInfusionNet rawInfusion infusionSpec + extraBurn) - gatherReduction

theorem kineticist_gather_power_infusion_net_burn_floor
    (rawInfusion infusionSpec extraBurn g1 g2 : Nat) :
    kineticistTotalNetBurn rawInfusion infusionSpec extraBurn g1 ≤ rawInfusion + extraBurn ∧
    (g1 ≤ g2 →
      kineticistTotalNetBurn rawInfusion infusionSpec extraBurn g2 ≤
      kineticistTotalNetBurn rawInfusion infusionSpec extraBurn g1) := by
  unfold kineticistTotalNetBurn kineticistInfusionNet
  constructor
  · omega
  · intro hg
    omega

/-! ### 6-9. Mythic Power Pool, Surge Die, Amazing Initiative & Hard to Kill -/

/-- Mythic Adventures p. 11: Daily mythic power uses `3 + 2 * tier`. -/
def mythicPowerPool (tier : Nat) : Nat :=
  3 + 2 * tier

theorem mythic_power_pool_exact_scaling (t1 t2 : Nat) :
    mythicPowerPool 1 = 5 ∧
    mythicPowerPool 10 = 23 ∧
    (t1 < t2 → mythicPowerPool t1 < mythicPowerPool t2) := by
  refine ⟨rfl, rfl, ?_⟩
  intro hlt
  unfold mythicPowerPool
  omega

/-- Mythic Adventures p. 11: Maximum value on the mythic surge die by tier (`6, 8, 10, 12`). -/
def mythicSurgeMax (tier : Nat) : Nat :=
  if tier = 0 then 0
  else if tier ≤ 3 then 6
  else if tier ≤ 6 then 8
  else if tier ≤ 9 then 10
  else 12

theorem mythic_surge_die_monotone (t1 t2 : Nat) (hle : t1 ≤ t2) :
    mythicSurgeMax t1 ≤ mythicSurgeMax t2 := by
  unfold mythicSurgeMax
  split <;> split <;> try omega
  all_goals (repeat (first | split | omega))

/-- Mythic Adventures p. 12 & CRACK-14 fix: Amazing Initiative requires tier >= 2, >= 1 mythic power,
    at most once per round, and cannot cast spells (or SLAs under `.strictBlockSpellAndSLA`). -/
def amazingInitiativeActionLegal
    (mythicTier mythicPowerAvailable : Nat)
    (isSpellCast : Bool)
    (isSlaCast : Bool := false)
    (usedThisRound : Bool := false)
    (policy : AmazingInitPolicy := .strictBlockSpellAndSLA) : Bool :=
  (mythicTier ≥ 2) &&
  (mythicPowerAvailable ≥ 1) &&
  !usedThisRound &&
  !isSpellCast &&
  (match policy with
   | .strictBlockSpellAndSLA => !isSlaCast
   | .literalRawSpellOnly => true)

theorem amazing_initiative_forbids_spellcasting
    (mythicTier mythicPowerAvailable : Nat) (isSpellCast : Bool) :
    amazingInitiativeActionLegal mythicTier mythicPowerAvailable true = false ∧
    (amazingInitiativeActionLegal mythicTier mythicPowerAvailable isSpellCast = true →
      mythicTier ≥ 2 ∧ mythicPowerAvailable ≥ 1 ∧ isSpellCast = false) := by
  unfold amazingInitiativeActionLegal
  constructor
  · simp
  · intro hlegal
    simp only [Bool.not_false, Bool.and_true, Bool.and_eq_true, decide_eq_true_eq,
      Bool.not_eq_true'] at hlegal
    exact ⟨hlegal.1.1, hlegal.1.2, hlegal.2⟩

/-- Mythic Adventures p. 11: Hard to Kill doubles the negative-HP death threshold (`con -> 2 * con`). -/
def standardDeathThreshold (con : Nat) : Nat :=
  con

def mythicDeathThreshold (con : Nat) : Nat :=
  2 * con

theorem mythic_hard_to_kill_doubles_death_threshold
    (con : Nat) (hcon : con > 0) :
    standardDeathThreshold con < mythicDeathThreshold con ∧
    mythicDeathThreshold con = 2 * standardDeathThreshold con := by
  unfold standardDeathThreshold mythicDeathThreshold
  constructor <;> omega

/-! ### 10-11. Firearms Touch AC Reach & Broken Misfire Expansion -/

/-- Ultimate Combat pp. 136-137: Early firearms target Touch AC within 1 range increment;
    advanced firearms target Touch AC within 5 range increments. -/
def targetsTouchAC (isAdvanced : Bool) (dist rangeInc : Nat) : Bool :=
  if isAdvanced then dist ≤ 5 * rangeInc else dist ≤ rangeInc

/-- Ultimate Combat pp. 136-137: Maximum firearm range (`5x` early, `10x` advanced). -/
def firearmMaxRangeLegal (isAdvanced : Bool) (dist rangeInc : Nat) : Bool :=
  dist ≤ (if isAdvanced then 10 else 5) * rangeInc

def firearmTouchAC (baseTouchAC : Nat) : Nat :=
  baseTouchAC

def firearmFullAC (baseTouchAC armorBonus shieldBonus naturalArmorBonus : Nat) : Nat :=
  baseTouchAC + armorBonus + shieldBonus + naturalArmorBonus

theorem early_firearm_touch_ac_within_first_increment
    (dist rangeInc baseTouchAC armorBonus shieldBonus naturalArmorBonus : Nat) :
    (targetsTouchAC false dist rangeInc = true ↔ dist ≤ rangeInc) ∧
    (rangeInc > 0 →
      (targetsTouchAC false dist rangeInc = true → targetsTouchAC true dist rangeInc = true) ∧
      targetsTouchAC false (2 * rangeInc) rangeInc = false ∧
      targetsTouchAC true (2 * rangeInc) rangeInc = true) ∧
    firearmTouchAC baseTouchAC ≤
      firearmFullAC baseTouchAC armorBonus shieldBonus naturalArmorBonus := by
  refine ⟨?_, ?_, ?_⟩
  · simp [targetsTouchAC]
  · intro hrange
    refine ⟨?_, ?_, ?_⟩
    · intro hEarly
      simp only [targetsTouchAC, Bool.false_eq_true, ↓reduceIte, decide_eq_true_eq] at hEarly ⊢
      omega
    · simp only [targetsTouchAC, Bool.false_eq_true, ↓reduceIte, decide_eq_false_iff_not]
      omega
    · simp only [targetsTouchAC, ↓reduceIte, decide_eq_true_eq]
      omega
  · unfold firearmTouchAC firearmFullAC
    omega

/-- Ultimate Combat p. 137: A broken firearm increases its misfire value by 4 and explodes on misfire. -/
def effectiveMisfireRange (base : Nat) (broken : Bool) : Nat :=
  base + (if broken then 4 else 0)

def misfireExplodes (broken : Bool) : Bool :=
  broken

theorem broken_firearm_misfire_expands_by_4_and_explodes (base : Nat) :
    effectiveMisfireRange base true = effectiveMisfireRange base false + 4 ∧
    misfireExplodes true = true ∧
    misfireExplodes false = false := by
  simp [effectiveMisfireRange, misfireExplodes]

/-! ### 12. Rage Cycling Fatigue Immunity Gate -/

/-- CRB p. 33: Fatigued characters (`fatigueRemaining > 0`) cannot enter Rage unless immune to fatigue. -/
def canEnterRage (fatigueRemaining : Nat) (fatigueImmune : Bool) : Bool :=
  fatigueImmune || (fatigueRemaining == 0)

theorem rage_cycling_requires_fatigue_immunity
    (fatigueRemaining : Nat) (fatigueImmune : Bool)
    (hfatigued : fatigueRemaining > 0) :
    canEnterRage fatigueRemaining fatigueImmune = true ↔ fatigueImmune = true := by
  unfold canEnterRage
  have hne : (fatigueRemaining == 0) = false := beq_false_of_ne (Nat.ne_of_gt hfatigued)
  simp [hne]

end PF1e
