import PF1e.Citations
import PF1e.CharacterLegality

namespace PF1e

/-- APG Table 2-9 (p. 55): Maximum natural attacks allowed for an Eidolon by Summoner class level. -/
def eidolonMaxNaturalAttacks (summonerLevel : Nat) : Nat :=
  if summonerLevel ≤ 3 then 3
  else if summonerLevel ≤ 8 then 4
  else if summonerLevel ≤ 13 then 5
  else if summonerLevel ≤ 18 then 6
  else 7

/-- APG Table 2-9 (p. 55): Eidolon Evolution Pool by Summoner class level. -/
def eidolonApgEvolutionPool (summonerLevel : Nat) : Nat :=
  match summonerLevel with
  | 0 => 0 | 1 => 3 | 2 => 4 | 3 => 5 | 4 => 7 | 5 => 8
  | 6 => 9 | 7 => 10 | 8 => 11 | 9 => 13 | 10 => 14
  | 11 => 15 | 12 => 16 | 13 => 17 | 14 => 19 | 15 => 20
  | 16 => 21 | 17 => 22 | 18 => 23 | 19 => 25 | _ => 26

/-- Pathfinder Unchained Table 1-6 (p. 26): Unchained Eidolon Evolution Pool by Summoner level (`lvl - lvl / 4`, 1..15). -/
def eidolonUnchainedEvolutionPool (summonerLevel : Nat) : Nat :=
  match summonerLevel with
  | 0 => 0 | 1 => 1 | 2 => 2 | 3 => 3 | 4 => 3 | 5 => 4
  | 6 => 5 | 7 => 6 | 8 => 6 | 9 => 7 | 10 => 8
  | 11 => 9 | 12 => 9 | 13 => 10 | 14 => 11 | 15 => 12
  | 16 => 12 | 17 => 13 | 18 => 14 | 19 => 15 | _ => 15

inductive EidolonBaseForm where
  | biped | quadruped | serpentine | aquatic | tauric
  deriving Repr, DecidableEq

/-- Coupled multi-body shared WBL check (Experimental Fairness Policy grounded in CRB p. 399). -/
def sharedWblLegal (pcGold companionGold wblCap : Nat) : Bool :=
  pcGold + companionGold ≤ wblCap

/-- Paizo Summoner/Eidolon Shared Slots FAQ: Summoner and Eidolon share one combined set of body slots. -/
def summonerEidolonSlotsLegal (pcSlots eidolonSlots : List BodySlot) : Bool :=
  slotsLegal (pcSlots ++ eidolonSlots)

/-- APG p. 57 & UM p. 80: Standard Summoner cannot run Eidolon + Summon Monster SLA simultaneously;
    Master Summoner may run Lesser Eidolon + at most 1 SLA concurrently. -/
def summonerConcurrencyLegal
    (isMasterSummoner : Bool)
    (eidolonActive : Bool)
    (activeSlaSummons : Nat) : Bool :=
  if !eidolonActive then true
  else if isMasterSummoner then activeSlaSummons ≤ 1
  else activeSlaSummons == 0

/-- Eidolon build legality (APG Table 2-9 + Unchained Table 1-6 + Master Summoner half-level + Pounce restriction). -/
structure EidolonBuild where
  summonerLevel : Nat
  baseForm : EidolonBaseForm
  naturalAttackCount : Nat
  evolutionPointsSpent : Nat
  hasPounceEvolution : Bool
  isUnchained : Bool := false
  isMasterSummoner : Bool := false
  deriving Repr, DecidableEq

def eidolonEffectiveLevel (e : EidolonBuild) : Nat :=
  if e.isMasterSummoner then max 1 (e.summonerLevel / 2) else e.summonerLevel

def eidolonEvolutionPoolFor (e : EidolonBuild) : Nat :=
  let effLvl := eidolonEffectiveLevel e
  if e.isUnchained then eidolonUnchainedEvolutionPool effLvl
  else eidolonApgEvolutionPool effLvl

def eidolonBuildLegal (e : EidolonBuild) : Bool :=
  e.summonerLevel ≥ 1 &&
  e.naturalAttackCount ≤ eidolonMaxNaturalAttacks (eidolonEffectiveLevel e) &&
  e.evolutionPointsSpent ≤ eidolonEvolutionPoolFor e &&
  (!e.hasPounceEvolution || e.isUnchained || e.baseForm == .quadruped)

/-- Paizo Boon Companion FAQ: Effective Druid Level NEVER exceeds Total Character Level (HD). -/
def effectiveDruidLevel (totalCharacterLevel baseContribution boonBonus : Nat) : Nat :=
  min totalCharacterLevel (baseContribution + boonBonus)

/-- CRB p. 53 & Paizo Int-3 Companion FAQ: Int < 3 animal companions can ONLY take feats from Animal Feats list. -/
def companionFeatEligible (companionInt : Nat) (inAnimalFeatsList : Bool) : Bool :=
  companionInt ≥ 3 || inAnimalFeatsList

/-- Animal Archive p. 20: Quadrupeds lack ring, hands, wrists, and feet slots unless Extra Item Slot is taken. -/
def quadrupedSlotAllowed (slot : BodySlot) (hasExtraItemSlot : Bool) : Bool :=
  match slot with
  | .ring | .hands | .wrists | .feet => hasExtraItemSlot
  | _ => true

/-- Round-4 hardening (Animal Archive p. 20): Each Extra Item Slot feat unlocks ONLY the specific
    forbidden slot type chosen for that feat, not all four forbidden quadruped slot types at once. -/
def quadrupedSlotAllowedWithGrants (grantedSlots : List BodySlot) (slot : BodySlot) : Bool :=
  match slot with
  | .ring | .hands | .wrists | .feet => grantedSlots.contains slot
  | _ => true

theorem extra_item_slot_grants_only_selected_slot :
    quadrupedSlotAllowedWithGrants [.hands] .hands = true ∧
    quadrupedSlotAllowedWithGrants [.hands] .feet = false ∧
    quadrupedSlotAllowedWithGrants [.hands] .ring = false ∧
    quadrupedSlotAllowedWithGrants [.hands, .feet] .feet = true := by
  decide

/-- APG p. 167: Superior Summoning adds +1 creature ONLY when the base summoning option summons > 1 creature. -/
def effectiveSummonCount (baseCount : Nat) (hasSuperiorSummoning : Bool) : Nat :=
  if hasSuperiorSummoning && baseCount > 1 then baseCount + 1 else baseCount

/-- PZO1131 p. 25 vs CRB p. 327: Protection from Evil hedges bodily contact only by non-good
    (evil) summoned creatures unless SR is beaten; Eidolons and good summons are not hedged out. -/
def canMeleeAttackWardedTarget
    (isEidolon : Bool)
    (targetHasProtectionFromEvil : Bool)
    (beatSpellResistance : Bool)
    (isEvilSummon : Bool := true) : Bool :=
  !targetHasProtectionFromEvil || isEidolon || !isEvilSummon || beatSpellResistance

/-! ### Machine-Checked PF1e Multi-Body & Summon Theorems (Zero `sorry`) -/

/-- Shared WBL fairness policy: spending PC + Companion gold above WBL is provably rejected. -/
theorem multibody_wbl_cannot_double_budget (pcGold compGold wbl : Nat) (h : pcGold + compGold > wbl) :
    sharedWblLegal pcGold compGold wbl = false := by
  unfold sharedWblLegal
  simp only [decide_eq_false_iff_not]
  omega

/-- Paizo Summoner Shared-Slots FAQ: Summoner wearing a Belt + Eidolon wearing a Belt violates shared slot cap. -/
theorem summoner_eidolon_two_belts_illegal :
    summonerEidolonSlotsLegal [.belt] [.belt] = false := by
  decide

/-- Paizo Summoner Shared-Slots FAQ: Summoner wearing 2 Rings + Eidolon wearing 1 Ring violates 2-ring shared cap. -/
theorem summoner_eidolon_three_rings_illegal :
    summonerEidolonSlotsLegal [.ring, .ring] [.ring] = false := by
  decide

/-- APG p. 57: Standard Summoner with active Eidolon CANNOT also run Summon Monster SLA. -/
theorem standard_summoner_eidolon_and_sla_exclusive (k : Nat) (hk : k > 0) :
    summonerConcurrencyLegal false true k = false := by
  unfold summonerConcurrencyLegal
  have hne : (k == 0) = false := by simp [Nat.ne_of_gt hk]
  simp [hne]

/-- UM Master Summoner: Master Summoner MAY run Lesser Eidolon + 1 SLA concurrently, but NOT 2 SLAs. -/
theorem master_summoner_eidolon_plus_one_sla_cap :
    summonerConcurrencyLegal true true 1 = true ∧
    summonerConcurrencyLegal true true 2 = false := by
  decide

/-- APG Table 2-9 & UM p. 80: Exceeding Eidolon max natural attacks cap at effective Summoner level is provably illegal. -/
theorem eidolon_exceeding_max_attacks_illegal (e : EidolonBuild)
    (hover : e.naturalAttackCount > eidolonMaxNaturalAttacks (eidolonEffectiveLevel e)) :
    eidolonBuildLegal e = false := by
  unfold eidolonBuildLegal
  have hle : ¬ (e.naturalAttackCount ≤ eidolonMaxNaturalAttacks (eidolonEffectiveLevel e)) := by omega
  simp [hle]

/-- Round-1 hardening: Master Summoner L10 uses effective level 5 (max 4 natural attacks), rejecting 5 attacks. -/
theorem master_summoner_l10_eidolon_max_4_attacks :
    eidolonBuildLegal ({ summonerLevel := 10, baseForm := .quadruped, naturalAttackCount := 5, evolutionPointsSpent := 4, hasPounceEvolution := false, isUnchained := false, isMasterSummoner := true } : EidolonBuild) = false ∧
    eidolonBuildLegal ({ summonerLevel := 10, baseForm := .quadruped, naturalAttackCount := 4, evolutionPointsSpent := 4, hasPounceEvolution := false, isUnchained := false, isMasterSummoner := true } : EidolonBuild) = true := by
  decide

/-- APG p. 62: A non-quadruped APG Eidolon CANNOT take the Pounce evolution. -/
theorem non_quadruped_apg_pounce_illegal (e : EidolonBuild)
    (hpounce : e.hasPounceEvolution = true)
    (hapg : e.isUnchained = false)
    (hform : e.baseForm ≠ .quadruped) :
    eidolonBuildLegal e = false := by
  unfold eidolonBuildLegal
  have hneq : (e.baseForm == .quadruped) = false := by
    cases h : e.baseForm <;> simp_all
  simp [hpounce, hapg, hneq]

/-- Paizo Boon Companion FAQ: Effective Druid Level is ALWAYS bounded by total character level. -/
theorem boon_companion_never_exceeds_hd (hd base boon : Nat) :
    effectiveDruidLevel hd base boon ≤ hd := by
  unfold effectiveDruidLevel
  exact Nat.min_le_left hd (base + boon)

/-- CRB p. 53 & Int-3 FAQ: An animal companion with Int < 3 cannot take non-Animal-Feats (e.g., Outflank). -/
theorem low_int_companion_blocks_non_animal_feat (ci : Nat) (hlow : ci < 3) :
    companionFeatEligible ci false = false := by
  unfold companionFeatEligible
  simp only [Bool.or_false, decide_eq_false_iff_not]
  omega

/-- Animal Archive p. 20: Quadruped companions cannot wear Rings without Extra Item Slot. -/
theorem quadruped_no_ring_without_extra_slot :
    quadrupedSlotAllowed .ring false = false := by
  decide

/-- APG p. 167: Superior Summoning NEVER boosts a single-creature summon (`count = 1` stays `1`). -/
theorem superior_summoning_never_boosts_single_creature :
    effectiveSummonCount 1 true = 1 ∧ effectiveSummonCount 2 true = 3 := by
  decide

/-- PZO1131 p. 25 vs CRB p. 327: Eidolon bypasses Protection from Evil; regular evil Summon Monster without SR bypass is hedged out. -/
theorem eidolon_bypasses_pfe_regular_summon_hedged :
    canMeleeAttackWardedTarget true true false = true ∧
    canMeleeAttackWardedTarget false true false = false := by
  decide

/-- Round-1 hardening (CRB p. 327): Protection from Evil hedges bodily contact only from evil
    summoned creatures; good/non-evil summons are not hedged out. -/
theorem good_summon_bypasses_protection_from_evil :
    canMeleeAttackWardedTarget false true false false = true ∧
    canMeleeAttackWardedTarget false true false true = false ∧
    canMeleeAttackWardedTarget false true true true = true := by
  decide

/-- Round-6 hardening (CRB p. 129, Table 7-5 exact 25-row table): Leadership score to maximum cohort level,
    strictly capped by `charLevel - 2` (and `0` below character level 7 or score <= 1). -/
def leadershipTableMaxCohortLevel (score : Nat) : Nat :=
  match score with
  | 0 | 1 => 0
  | 2 => 1
  | 3 => 2
  | 4 | 5 => 3
  | 6 => 4
  | 7 | 8 => 5
  | 9 => 6
  | 10 | 11 => 7
  | 12 => 8
  | 13 => 9
  | 14 | 15 => 10
  | 16 => 11
  | 17 | 18 => 12
  | 19 => 13
  | 20 => 14
  | 21 | 22 => 15
  | 23 => 16
  | _ => 17

def leadershipCohortMaxLevel (charLevel leadershipScore : Nat) : Nat :=
  if charLevel < 7 then 0
  else min (charLevel - 2) (leadershipTableMaxCohortLevel leadershipScore)

theorem leadership_cohort_never_exceeds_table_or_level_minus_two
    (charLevel leadershipScore : Nat) :
    leadershipCohortMaxLevel charLevel leadershipScore ≤ leadershipTableMaxCohortLevel leadershipScore ∧
    (charLevel ≥ 7 → leadershipCohortMaxLevel charLevel leadershipScore ≤ charLevel - 2) ∧
    (charLevel < 7 → leadershipCohortMaxLevel charLevel leadershipScore = 0) := by
  unfold leadershipCohortMaxLevel
  refine ⟨?_, ?_, ?_⟩
  · split
    · exact Nat.zero_le _
    · exact Nat.min_le_right _ _
  · intro hge
    have hnot : ¬ charLevel < 7 := by omega
    simp [hnot]
    exact Nat.min_le_left _ _
  · intro hlt
    simp [hlt]

/-- Round-6 hardening: Exact CRB Table 7-5 Leadership transitions (score 1 -> 0, 9 -> 6, 17 -> 12, 23 -> 16, 24+ -> 17). -/
theorem leadership_table_7_5_exact_transitions_verified :
    leadershipTableMaxCohortLevel 1 = 0 ∧
    leadershipTableMaxCohortLevel 9 = 6 ∧
    leadershipTableMaxCohortLevel 12 = 8 ∧
    leadershipTableMaxCohortLevel 17 = 12 ∧
    leadershipTableMaxCohortLevel 18 = 12 ∧
    leadershipTableMaxCohortLevel 23 = 16 ∧
    leadershipTableMaxCohortLevel 24 = 17 ∧
    leadershipCohortMaxLevel 12 9 = 6 ∧
    leadershipCohortMaxLevel 20 25 = 17 := by
  decide

/-- Round-6 hardening (Animal Archive p. 20): Typed body-form slot matrix covering quadruped, serpentine,
    avian, piscine, vermin, and biped companions with explicit Extra Item Slot grants. -/
inductive CompanionBodyForm where
  | biped
  | quadruped
  | serpentine
  | avian
  | piscine
  | vermin
  deriving Repr, DecidableEq

def bodyFormBaseSlotAllowed (form : CompanionBodyForm) (slot : BodySlot) : Bool :=
  match form, slot with
  | .biped, _ => true
  | .quadruped, .ring | .quadruped, .hands | .quadruped, .wrists | .quadruped, .feet
  | .quadruped, .weapon | .quadruped, .shield => false
  | .quadruped, _ => true
  | .serpentine, .armor | .serpentine, .feet | .serpentine, .hands | .serpentine, .ring
  | .serpentine, .wrists | .serpentine, .chest | .serpentine, .weapon | .serpentine, .shield => false
  | .serpentine, _ => true
  | .avian, .hands | .avian, .ring | .avian, .wrists | .avian, .weapon | .avian, .shield => false
  | .avian, _ => true
  | .piscine, .armor | .piscine, .feet | .piscine, .hands | .piscine, .ring
  | .piscine, .wrists | .piscine, .weapon | .piscine, .shield => false
  | .piscine, _ => true
  | .vermin, .armor | .vermin, .belt | .vermin, .chest | .vermin, .eyes
  | .vermin, .feet | .vermin, .hands | .vermin, .head | .vermin, .headband
  | .vermin, .neck | .vermin, .ring | .vermin, .shoulders | .vermin, .wrists
  | .vermin, .weapon | .vermin, .shield => false
  | .vermin, _ => true

def bodyFormSlotAllowedWithGrants
    (form : CompanionBodyForm) (slot : BodySlot) (grantedSlots : List BodySlot) : Bool :=
  -- Round-7 (R7-01 #3): Extra Item Slot cannot grant weapon/shield slots to nonhumanoid body forms!
  if form != .biped && (slot == .weapon || slot == .shield) then false
  else bodyFormBaseSlotAllowed form slot || grantedSlots.contains slot

theorem vermin_and_serpentine_forbidden_slots_enforced :
    bodyFormSlotAllowedWithGrants .vermin .ring [] = false ∧
    bodyFormSlotAllowedWithGrants .vermin .armor [] = false ∧
    bodyFormSlotAllowedWithGrants .vermin .weapon [] = false ∧
    bodyFormSlotAllowedWithGrants .vermin .weapon [.weapon] = false ∧
    bodyFormSlotAllowedWithGrants .biped .weapon [] = true ∧
    bodyFormSlotAllowedWithGrants .vermin .ring [.ring] = true ∧
    bodyFormSlotAllowedWithGrants .serpentine .armor [] = false ∧
    bodyFormSlotAllowedWithGrants .serpentine .headband [] = true ∧
    bodyFormSlotAllowedWithGrants .avian .feet [] = true ∧
    bodyFormSlotAllowedWithGrants .avian .hands [] = false := by
  decide

/-- Round-7 hardening (CRB p. 82 Familiars): A familiar has half its master's total HP (rounded down)
    and uses either its own skill ranks or its master's ranks, whichever is better (never summing). -/
def familiarMaxHp (masterMaxHp : Nat) : Nat :=
  masterMaxHp / 2

def familiarEffectiveSkillRanks (familiarOwnRanks masterRanks : Nat) : Nat :=
  max familiarOwnRanks masterRanks

def familiarClaimLegal
    (masterMaxHp claimedFamiliarHp familiarOwnRanks masterRanks claimedSkillRanks : Nat) : Bool :=
  claimedFamiliarHp ≤ familiarMaxHp masterMaxHp &&
  claimedSkillRanks ≤ familiarEffectiveSkillRanks familiarOwnRanks masterRanks

theorem familiar_hp_half_master_and_skill_sharing_verified :
    familiarClaimLegal 60 30 2 10 10 = true ∧
    familiarClaimLegal 60 31 2 10 10 = false ∧
    familiarClaimLegal 60 30 2 10 11 = false ∧
    familiarClaimLegal 60 30 2 10 12 = false := by
  decide

end PF1e
