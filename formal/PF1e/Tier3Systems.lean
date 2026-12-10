import PF1e.MultiBody

namespace PF1e

/-! # Tier 3: Eidolon Size/Pools, Synthesist, Sacred Summons, Traits, Fractional Progression, Paragon Surge, Exploit Bounds & Shadow Disbelief

Machine-checked formalization of Tier 3 PF1e rules (`0 sorryAx`):
1. Eidolon `Large` (summoner level >= 8, 4 EP) and `Huge` (summoner level >= 13 + `Large`, +6 EP, >= 10 EP total).
2. APG Table 2-9 (`3..26`) vs Unchained Table 1-6 (`lvl - lvl / 4`, `1..15`) evolution pool dominance (`1 <= lvl <= 20`).
3. Synthesist fused ability resolution (`Str/Dex/Con` from Eidolon, `Int/Wis/Cha` from PC).
4. Sacred Summons standard-action gate (`creatureSubtypes = casterAura`; Celestial/Fiendish template alone insufficient).
5. Drawbacks grant at most 1 extra character trait (`2` with `0` drawbacks, `3` with `>= 1` drawbacks, never `>= 4`).
6. Alternate racial trait replacement disjointness (shared replaced base trait ID rejected).
7. Fractional BAB in quarters (`full=4, med=3, low=2`) >= standard multiclass BAB (`a/4 + b/4 <= (a+b)/4`).
8. Fractional saving throws prevent good-save `+2` dip stacking (`2 < 2 * k` for `k >= 2` classes).
9. Paragon Surge errata daily feat lock (`distinctFeatsPerDay <= 1` rejects `>= 2` feats).
10. Exploit loop bounds: Blood Money permanent crafting, Simulacrum recursion/HD cap, Army Across Time coven CL cap.
11. Shadow Conjuration/Evocation/Shades expected output basis-point bounds (`r*100*V <= EV <= 100*100*V`) and reality monotonicity.
-/

/-! ### 1-2. Eidolon Large & Huge Size Evolution Prerequisites -/

/-- Eidolon size evolution selection (`APG` p. 62: Large costs 4 EP at lvl >= 8; Huge costs +6 EP at lvl >= 13 requiring Large). -/
structure EidolonSizeSelection where
  summonerLevel : Nat
  hasLarge : Bool
  hasHuge : Bool
  deriving Repr, DecidableEq

def eidolonSizeEvolutionCost (s : EidolonSizeSelection) : Nat :=
  (if s.hasLarge then 4 else 0) + (if s.hasHuge then 6 else 0)

def eidolonSizeEvolutionValid (s : EidolonSizeSelection) : Bool :=
  (!s.hasLarge || s.summonerLevel ≥ 8) &&
  (!s.hasHuge || (s.summonerLevel ≥ 13 && s.hasLarge))

theorem large_evolution_requires_level_8 (s : EidolonSizeSelection)
    (hvalid : eidolonSizeEvolutionValid s = true)
    (hlarge : s.hasLarge = true) :
    s.summonerLevel ≥ 8 := by
  unfold eidolonSizeEvolutionValid at hvalid
  simp only [hlarge, Bool.not_true, Bool.false_or, Bool.and_eq_true, decide_eq_true_eq] at hvalid
  exact hvalid.1

theorem huge_evolution_requires_level_13_and_large (s : EidolonSizeSelection)
    (hvalid : eidolonSizeEvolutionValid s = true)
    (hhuge : s.hasHuge = true) :
    s.summonerLevel ≥ 13 ∧ s.hasLarge = true ∧ eidolonSizeEvolutionCost s ≥ 10 := by
  unfold eidolonSizeEvolutionValid at hvalid
  simp only [hhuge, Bool.not_true, Bool.false_or, Bool.and_eq_true, decide_eq_true_eq] at hvalid
  have h13 : s.summonerLevel ≥ 13 := hvalid.2.1
  have hlarge : s.hasLarge = true := hvalid.2.2
  have hcost : eidolonSizeEvolutionCost s ≥ 10 := by
    simp [eidolonSizeEvolutionCost, hlarge, hhuge]
  exact ⟨h13, hlarge, hcost⟩

/-! ### 3. APG vs Unchained Eidolon Evolution Pool Dominance -/

/-- Exact APG Table 2-9 (`3..26` for levels `1..20`). -/
def apgEvolutionPool (lvl : Nat) : Nat :=
  eidolonApgEvolutionPool lvl

/-- Exact Unchained Table 1-6 (`3..15` for levels `1..20`). -/
def unchainedEvolutionPool (lvl : Nat) : Nat :=
  eidolonUnchainedEvolutionPool lvl

def evolutionPoolSpentValid (isUnchained : Bool) (lvl spentEp : Nat) : Bool :=
  let pool := if isUnchained then unchainedEvolutionPool lvl else apgEvolutionPool lvl
  (1 ≤ lvl && lvl ≤ 20) && (spentEp ≤ pool)

theorem apg_pool_ge_unchained_pool (lvl : Nat) (h1 : 1 ≤ lvl) (h2 : lvl ≤ 20) :
    apgEvolutionPool lvl ≥ unchainedEvolutionPool lvl ∧
    (∀ spentEp : Nat, evolutionPoolSpentValid true lvl spentEp = true →
      spentEp ≤ unchainedEvolutionPool lvl ∧
      spentEp ≤ apgEvolutionPool lvl ∧
      evolutionPoolSpentValid false lvl spentEp = true) := by
  have htable : (List.range 21).all (fun l => decide (unchainedEvolutionPool l ≤ apgEvolutionPool l)) = true := by
    decide
  have hmem : lvl ∈ List.range 21 := List.mem_range.mpr (by omega)
  have hge : apgEvolutionPool lvl ≥ unchainedEvolutionPool lvl :=
    of_decide_eq_true (List.all_eq_true.mp htable lvl hmem)
  refine ⟨hge, ?_⟩
  intro spentEp hspent
  unfold evolutionPoolSpentValid at hspent ⊢
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hspent ⊢
  have hleUnch : spentEp ≤ unchainedEvolutionPool lvl := hspent.2
  have hleApg : spentEp ≤ apgEvolutionPool lvl := Nat.le_trans hleUnch hge
  exact ⟨hleUnch, hleApg, ⟨⟨h1, h2⟩, hleApg⟩⟩

/-! ### 4. Synthesist Fused Ability Resolution -/

/-- Six-ability block for Synthesist / Eidolon ability separation (`UM` p. 80). -/
structure AbilityBlock where
  str : Nat
  dex : Nat
  con : Nat
  int : Nat
  wis : Nat
  cha : Nat
  deriving Repr, DecidableEq

/-- Synthesist fused abilities use Eidolon `Str/Dex/Con` and PC `Int/Wis/Cha`. -/
def synthesistFusedAbilities (pc eidolon : AbilityBlock) : AbilityBlock :=
  { str := eidolon.str
    dex := eidolon.dex
    con := eidolon.con
    int := pc.int
    wis := pc.wis
    cha := pc.cha }

theorem synthesist_fused_stats_physical_eidolon_mental_pc
    (pc1 pc2 eid1 eid2 : AbilityBlock)
    (heqEidPhys : eid1.str = eid2.str ∧ eid1.dex = eid2.dex ∧ eid1.con = eid2.con)
    (heqPcMent : pc1.int = pc2.int ∧ pc1.wis = pc2.wis ∧ pc1.cha = pc2.cha) :
    let f1 := synthesistFusedAbilities pc1 eid1
    let f2 := synthesistFusedAbilities pc2 eid2
    (f1.str = eid1.str ∧ f1.dex = eid1.dex ∧ f1.con = eid1.con) ∧
    (f1.int = pc1.int ∧ f1.wis = pc1.wis ∧ f1.cha = pc1.cha) ∧
    (f1.str = f2.str ∧ f1.dex = f2.dex ∧ f1.con = f2.con) ∧
    (f1.int = f2.int ∧ f1.wis = f2.wis ∧ f1.cha = f2.cha) := by
  simp only [synthesistFusedAbilities]
  simp [heqEidPhys, heqPcMent]

/-- Round-8 hardening (R8-05 #1, UM p. 80): Synthesist fused combat invariant — eidolon HP
    functions strictly as temporary HP (never added to permanent HP), synthesist cannot wear armor
    while fused, and fused summoner + eidolon share one single action pool per round. -/
structure SynthesistFusedCombatClaim where
  isSynthesist : Bool
  pcMaxHp : Nat
  eidolonMaxHp : Nat
  claimedPermanentHp : Nat
  claimedTempHp : Nat
  wearsArmorWhileFused : Bool
  claimedStandardActionsPerRound : Nat
  deriving Repr, DecidableEq

def synthesistFusedCombatLegal (c : SynthesistFusedCombatClaim) : Bool :=
  c.isSynthesist &&
  (c.claimedPermanentHp ≤ c.pcMaxHp) &&
  (c.claimedTempHp ≤ c.eidolonMaxHp) &&
  !c.wearsArmorWhileFused &&
  (c.claimedStandardActionsPerRound ≤ 1)

theorem synthesist_fused_temp_hp_armor_and_action_pool_verified :
    synthesistFusedCombatLegal { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 35, claimedPermanentHp := 75, claimedTempHp := 0, wearsArmorWhileFused := false, claimedStandardActionsPerRound := 1 } = false ∧
    synthesistFusedCombatLegal { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 35, claimedPermanentHp := 40, claimedTempHp := 35, wearsArmorWhileFused := true, claimedStandardActionsPerRound := 1 } = false ∧
    synthesistFusedCombatLegal { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 35, claimedPermanentHp := 40, claimedTempHp := 35, wearsArmorWhileFused := false, claimedStandardActionsPerRound := 2 } = false ∧
    synthesistFusedCombatLegal { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 35, claimedPermanentHp := 40, claimedTempHp := 35, wearsArmorWhileFused := false, claimedStandardActionsPerRound := 1 } = true := by
  decide

/-! ### 5. Sacred Summons Exact Alignment Subtype Gate -/

/-- Alignment subtypes (`UM` p. 156: Sacred Summons requires exact match with aura's alignment subtypes;
    Celestial/Fiendish templates do not add alignment subtypes). -/
structure AlignmentSubtypes where
  lawful : Bool := false
  chaotic : Bool := false
  good : Bool := false
  evil : Bool := false
  deriving Repr, DecidableEq

def sacredSummonsStandardAction
    (casterAura creatureSubtypes : AlignmentSubtypes)
    (_hasCelestialOrFiendishTemplate : Bool) : Bool :=
  casterAura == creatureSubtypes

theorem sacred_summons_requires_exact_subtype_match
    (casterAura creatureSubtypes : AlignmentSubtypes)
    (hasTemplate : Bool) :
    (sacredSummonsStandardAction casterAura creatureSubtypes hasTemplate = true ↔
      creatureSubtypes = casterAura) ∧
    (creatureSubtypes ≠ casterAura →
      sacredSummonsStandardAction casterAura creatureSubtypes true = false) := by
  unfold sacredSummonsStandardAction
  constructor
  · constructor
    · intro h
      exact (beq_iff_eq.mp h).symm
    · intro h
      subst h
      simp
  · intro hne
    exact beq_false_of_ne (Ne.symm hne)

/-! ### 6. Character Traits Drawback Cap -/

/-- `UCa` p. 65: 0 drawbacks allows at most 2 traits; >= 1 drawbacks allows at most 3 traits (1 extra). -/
def maxTraitsAllowed (drawbacks : Nat) : Nat :=
  if drawbacks ≥ 1 then 3 else 2

/-- Round-2 hardening (APG p. 150): Additional Traits feat adds +2 character traits to the base cap. -/
def maxTraitsWithFeats (drawbacks : Nat) (hasAdditionalTraits : Bool) : Nat :=
  maxTraitsAllowed drawbacks + (if hasAdditionalTraits then 2 else 0)

theorem additional_traits_adds_two_to_trait_cap :
    maxTraitsWithFeats 0 false = 2 ∧
    maxTraitsWithFeats 0 true = 4 ∧
    maxTraitsWithFeats 1 true = 5 ∧
    maxTraitsWithFeats 2 true = 5 := by
  decide

theorem drawback_grants_at_most_one_extra_trait (drawbacks : Nat) :
    maxTraitsAllowed 0 = 2 ∧
    (drawbacks ≥ 1 → maxTraitsAllowed drawbacks = 3) ∧
    maxTraitsAllowed drawbacks ≤ 3 := by
  unfold maxTraitsAllowed
  refine ⟨rfl, ?_, ?_⟩
  · intro h
    simp [h]
  · split <;> omega

/-! ### 7. Alternate Racial Trait Disjoint Replacements -/

/-- Alternate racial trait parameterized by the list of replaced base racial trait IDs. -/
structure AlternateRacialTrait where
  id : Nat
  replaces : List Nat
  deriving Repr, DecidableEq

def disjointReplacements (a b : AlternateRacialTrait) : Bool :=
  (a.id != b.id) && !a.replaces.any (fun t => b.replaces.contains t)

theorem alternate_racial_trait_conflict_rejected
    (a b : AlternateRacialTrait) (t : Nat)
    (ha : t ∈ a.replaces) (hb : t ∈ b.replaces) :
    disjointReplacements a b = false := by
  unfold disjointReplacements
  simp only [Bool.and_eq_false_iff, Bool.not_eq_false', List.any_eq_true, List.contains_iff_mem]
  right
  exact ⟨t, ha, hb⟩

/-! ### 8. Fractional BAB Dominance Over Standard Multiclass BAB -/

/-- Pathfinder Unchained p. 91: Fractional BAB tracks quarters (`full=4, med=3, low=2`). -/
def babQuarterRate : BabRate → Nat
  | .full => 4
  | .med => 3
  | .low => 2

theorem fractional_bab_ge_standard_multiclass (a b : Nat) :
    a / 4 + b / 4 ≤ (a + b) / 4 ∧
    (∀ r1 r2 : BabRate, ∀ l1 l2 : Nat,
      babForLevels r1 l1 + babForLevels r2 l2 ≤
        (babQuarterRate r1 * l1 + babQuarterRate r2 * l2) / 4) := by
  constructor
  · omega
  · intro r1 r2 l1 l2
    cases r1 <;> cases r2 <;> simp [babForLevels, babQuarterRate] <;> omega

/-! ### 9. Fractional Saving Throws Prevent Good-Save Dip Stacking -/

/-- Pathfinder Unchained p. 91: Standard multiclassing adds `+2` per good-save class; fractional adds `+2` once. -/
def standardGoodSaveDipBonus (goodSaveClasses : Nat) : Nat :=
  2 * goodSaveClasses

def fractionalGoodSaveDipBonus (goodSaveClasses : Nat) : Nat :=
  if goodSaveClasses ≥ 1 then 2 else 0

theorem fractional_save_prevents_good_save_dip_stacking (k : Nat) (hk : k ≥ 2) :
    fractionalGoodSaveDipBonus k = 2 ∧
    fractionalGoodSaveDipBonus k < standardGoodSaveDipBonus k := by
  unfold fractionalGoodSaveDipBonus standardGoodSaveDipBonus
  split <;> omega

/-! ### 10. Paragon Surge Daily Feat Lock (Errata) -/

/-- ARG p. 146 / Errata: Paragon Surge fixes one feat selection per day (`distinctFeatsPerDay <= 1`). -/
def paragonSurgeDailyValid (distinctFeatsPerDay : Nat) : Bool :=
  distinctFeatsPerDay ≤ 1

/-- Round-1 hardening (ARG p. 146): Paragon Surge requires Half-Elf race eligibility (or Racial Heritage)
    in addition to the daily single-feat lock. -/
def paragonSurgeEligible (isHalfElf : Bool) (distinctFeatsPerDay : Nat) : Bool :=
  isHalfElf && paragonSurgeDailyValid distinctFeatsPerDay

theorem paragon_surge_locks_daily_feat (distinctFeatsPerDay : Nat)
    (hclaim : distinctFeatsPerDay ≥ 2) :
    paragonSurgeDailyValid distinctFeatsPerDay = false := by
  unfold paragonSurgeDailyValid
  simp only [decide_eq_false_iff_not]
  omega

theorem paragon_surge_requires_half_elf_and_single_feat :
    paragonSurgeEligible false 1 = false ∧
    paragonSurgeEligible true 1 = true ∧
    paragonSurgeEligible true 2 = false := by
  decide

/-! ### 11. Exploit Loop Bounds (Blood Money, Simulacrum, Army Across Time Coven) -/

/-- Blood Money components cannot fund permanent crafting or expensive permanent items. -/
def bloodMoneyPermanentCrafting (isPermanentCrafting : Bool) : Bool :=
  !isPermanentCrafting

/-- Simulacrum cannot recursively chain (`recursionDepth = 0`) and is capped at `2 * casterLevel` HD (`CRB` p. 344). -/
def simulacrumValid (recursionDepth targetHD casterLevel : Nat) : Bool :=
  (recursionDepth == 0) && (targetHD ≤ 2 * casterLevel)

/-- Round-1 hardening (CRB p. 343): Simulacrum is capped at BOTH `2 * casterLevel` AND `subjectHD / 2`. -/
def simulacrumValidWithSubject (recursionDepth targetHD subjectHD casterLevel : Nat) : Bool :=
  simulacrumValid recursionDepth targetHD casterLevel && (targetHD ≤ subjectHD / 2)

/-- Army Across Time + Coven CL stacking bounded at `+4` (`<= 4`). -/
def armyAcrossTimeCovenValid (covenCLBonus : Nat) : Bool :=
  covenCLBonus ≤ 4

theorem simulacrum_respects_half_subject_hd_and_2x_cl
    (recursionDepth targetHD subjectHD casterLevel : Nat)
    (hvalid : simulacrumValidWithSubject recursionDepth targetHD subjectHD casterLevel = true) :
    recursionDepth = 0 ∧
    targetHD ≤ 2 * casterLevel ∧
    targetHD ≤ subjectHD / 2 := by
  unfold simulacrumValidWithSubject simulacrumValid at hvalid
  simp only [Bool.and_eq_true, beq_iff_eq, decide_eq_true_eq] at hvalid
  exact ⟨hvalid.1.1, hvalid.1.2, hvalid.2⟩

theorem exploit_loop_bounds_enforced
    (recursionDepth targetHD casterLevel covenCLBonus : Nat) :
    bloodMoneyPermanentCrafting true = false ∧
    (recursionDepth > 0 → simulacrumValid recursionDepth targetHD casterLevel = false) ∧
    (targetHD > 2 * casterLevel → simulacrumValid recursionDepth targetHD casterLevel = false) ∧
    (covenCLBonus > 4 → armyAcrossTimeCovenValid covenCLBonus = false) := by
  refine ⟨rfl, ?_, ?_, ?_⟩
  · intro hrec
    unfold simulacrumValid
    have hne : (recursionDepth == 0) = false := beq_false_of_ne (Nat.ne_of_gt hrec)
    simp [hne]
  · intro hhd
    unfold simulacrumValid
    have hnot : ¬ (targetHD ≤ 2 * casterLevel) := by omega
    simp [hnot]
  · intro hcl
    unfold armyAcrossTimeCovenValid
    simp only [decide_eq_false_iff_not]
    omega

/-! ### 12. Shadow Disbelief Expected Value Bounds & Reality Monotonicity -/

/-- Shadow Conjuration / Evocation / Shades expected output in scaled integer basis points:
    `V` = baseline full effect, `r <= 100` = reality %, `p <= 100` = disbelief probability %. -/
def shadowEV (V r p : Nat) : Nat :=
  (100 - p) * 100 * V + p * r * V

theorem shadow_disbelief_ev_bounds_and_monotone
    (V r p : Nat) (hr : r ≤ 100) (hp : p ≤ 100) :
    (r * 100 * V ≤ shadowEV V r p ∧ shadowEV V r p ≤ 100 * 100 * V) ∧
    (∀ r1 r2 : Nat, r1 ≤ r2 → shadowEV V r1 p ≤ shadowEV V r2 p) := by
  constructor
  · unfold shadowEV
    have hsub : (100 - p) + p = 100 := Nat.sub_add_cancel hp
    have hlow1 : (100 - p) * r ≤ (100 - p) * 100 := Nat.mul_le_mul_left (100 - p) hr
    have hlow2 : (100 - p) * r * V ≤ (100 - p) * 100 * V := Nat.mul_le_mul_right V hlow1
    have hlow3 : (100 - p) * r * V + p * r * V ≤ (100 - p) * 100 * V + p * r * V :=
      Nat.add_le_add_right hlow2 (p * r * V)
    have hlowEq : (100 - p) * r * V + p * r * V = r * 100 * V := by
      calc (100 - p) * r * V + p * r * V
          = ((100 - p) * r + p * r) * V := (Nat.add_mul ((100 - p) * r) (p * r) V).symm
        _ = (((100 - p) + p) * r) * V := by rw [← Nat.add_mul (100 - p) p r]
        _ = (100 * r) * V := by rw [hsub]
        _ = r * 100 * V := by rw [Nat.mul_comm 100 r]
    have hhi1 : p * r ≤ p * 100 := Nat.mul_le_mul_left p hr
    have hhi2 : p * r * V ≤ p * 100 * V := Nat.mul_le_mul_right V hhi1
    have hhi3 : (100 - p) * 100 * V + p * r * V ≤ (100 - p) * 100 * V + p * 100 * V :=
      Nat.add_le_add_left hhi2 ((100 - p) * 100 * V)
    have hhiEq : (100 - p) * 100 * V + p * 100 * V = 100 * 100 * V := by
      calc (100 - p) * 100 * V + p * 100 * V
          = ((100 - p) * 100 + p * 100) * V := (Nat.add_mul ((100 - p) * 100) (p * 100) V).symm
        _ = (((100 - p) + p) * 100) * V := by rw [← Nat.add_mul (100 - p) p 100]
        _ = 100 * 100 * V := by rw [hsub]
    constructor
    · rw [← hlowEq]
      exact hlow3
    · rw [← hhiEq]
      exact hhi3
  · intro r1 r2 hr12
    unfold shadowEV
    have hm1 : p * r1 ≤ p * r2 := Nat.mul_le_mul_left p hr12
    have hm2 : p * r1 * V ≤ p * r2 * V := Nat.mul_le_mul_right V hm1
    exact Nat.add_le_add_left hm2 ((100 - p) * 100 * V)

/-- Round-2 hardening (CRB pp. 340-341): Mimicked spell-level ceilings for all 5 shadow illusion spells. -/
inductive ShadowSpellKind where
  | shadowConjuration
  | shadowEvocation
  | greaterShadowConjuration
  | greaterShadowEvocation
  | shades
  deriving Repr, DecidableEq, BEq

def shadowMaxMimickedLevel : ShadowSpellKind → Nat
  | .shadowConjuration => 3
  | .shadowEvocation => 4
  | .greaterShadowConjuration => 6
  | .greaterShadowEvocation => 7
  | .shades => 8

def shadowMimicLegal (kind : ShadowSpellKind) (mimickedSpellLevel : Nat) : Bool :=
  mimickedSpellLevel ≤ shadowMaxMimickedLevel kind

theorem shadow_spell_mimicked_level_caps_verified :
    shadowMimicLegal .shadowConjuration 3 = true ∧
    shadowMimicLegal .shadowConjuration 4 = false ∧
    shadowMimicLegal .shadowEvocation 4 = true ∧
    shadowMimicLegal .shadowEvocation 5 = false ∧
    shadowMimicLegal .greaterShadowConjuration 6 = true ∧
    shadowMimicLegal .greaterShadowConjuration 7 = false ∧
    shadowMimicLegal .greaterShadowEvocation 7 = true ∧
    shadowMimicLegal .greaterShadowEvocation 8 = false ∧
    shadowMimicLegal .shades 8 = true ∧
    shadowMimicLegal .shades 9 = false := by
  decide

end PF1e
