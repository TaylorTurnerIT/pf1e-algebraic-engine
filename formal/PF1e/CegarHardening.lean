import PF1e.BonusAlgebra
import PF1e.MultiBody
import PF1e.CombatRules
import PF1e.Tier4Systems

namespace PF1e

/-! # CEGAR Round-1 Soundness Hardening (`v1.1.0`, 10 Machine-Checked Theorems)

Closes remaining formal soundness invariants across ability caps, AC stacking,
Monk AC gates, armor Max Dex caps, metamagic slot floors/bounds, Summoner concurrency,
tri-body WBL conservation, firearm cartridge/reload economy, natural attack 1.5x Str,
and nauseated/staggered action restrictions (`0 sorryAx`, zero Mathlib).
-/

/-! ### 1. Base Ability, Gear Enhancement (+6), and Inherent (+5) Cap Bounds -/

def abilityScoreCapsLegal (base enh inh levelBumps : Nat) : Bool :=
  base ≤ 20 && enh ≤ 6 && inh ≤ 5 && levelBumps ≤ 5

def totalAbilityScore (base enh inh levelBumps : Nat) : Nat :=
  base + enh + inh + levelBumps

private theorem clamp_inherent_le_five (tgt : StatTarget) (hab : isAbilityTarget tgt = true)
    (e : BonusEntry) (hinh : e.btype = .inherent) (htgt : e.target = tgt) :
    clampEntryValue e ≤ 5 := by
  unfold clampEntryValue
  rw [hinh, htgt]
  simp only [beq_self_eq_true, hab, ↓reduceIte]
  split <;> omega

private theorem nonStack_all_inherent_bound (tgt : StatTarget) (hab : isAbilityTarget tgt = true)
    (entries : List BonusEntry) (hall : ∀ e ∈ entries, e.btype = .inherent) :
    ∀ kv ∈ nonStackBucketsFor tgt entries, kv.1 = .typed .inherent ∧ kv.2 ≤ 5 := by
  induction entries with
  | nil => simp [nonStackBucketsFor]
  | cons e rest ih =>
      have hhead : e.btype = .inherent := hall e List.mem_cons_self
      have htail : ∀ x ∈ rest, x.btype = .inherent := fun x hx => hall x (List.mem_cons_of_mem _ hx)
      have ih' := ih htail
      simp only [nonStackBucketsFor]
      split
      · rename_i hcond
        simp only [Bool.and_eq_true, beq_iff_eq] at hcond
        have htgt : e.target = tgt := hcond.1.1
        have hcle : clampEntryValue e ≤ 5 := clamp_inherent_le_five tgt hab e hhead htgt
        intro kv hmem
        suffices ∀ acc : List (BonusBucket × Int),
            (∀ p ∈ acc, p.1 = .typed .inherent ∧ p.2 ≤ 5) →
            ∀ p ∈ insertMax (.typed .inherent) (clampEntryValue e) acc,
              p.1 = .typed .inherent ∧ p.2 ≤ 5 by
          exact this (nonStackBucketsFor tgt rest) ih' kv (by simpa [hhead] using hmem)
        intro acc hacc p hp
        induction acc with
        | nil =>
            simp only [insertMax, insertCombine, List.mem_singleton] at hp
            rcases hp with rfl
            exact ⟨rfl, hcle⟩
        | cons hd tl iha =>
            rcases hd with ⟨k', v'⟩
            have hhd := hacc (k', v') List.mem_cons_self
            have htl : ∀ q ∈ tl, q.1 = .typed .inherent ∧ q.2 ≤ 5 :=
              fun q hq => hacc q (List.mem_cons_of_mem _ hq)
            simp only [insertMax, insertCombine] at hp
            split at hp
            · rename_i heq
              simp only [List.mem_cons] at hp
              rcases hp with rfl | hmemtl
              · refine ⟨hhd.1, ?_⟩; omega
              · exact htl p hmemtl
            · simp only [List.mem_cons] at hp
              rcases hp with rfl | hmemtl
              · exact hhd
              · exact iha htl hmemtl
      · exact ih'

private theorem stackSource_all_inherent_empty (tgt : StatTarget)
    (entries : List BonusEntry) (hall : ∀ e ∈ entries, e.btype = .inherent) :
    stackSourceBucketsFor tgt entries = [] := by
  induction entries with
  | nil => rfl
  | cons e rest ih =>
      have hhead : e.btype = .inherent := hall e List.mem_cons_self
      have htail : ∀ x ∈ rest, x.btype = .inherent := fun x hx => hall x (List.mem_cons_of_mem _ hx)
      simp [stackSourceBucketsFor, hhead, stacksWithSameType, ih htail]

private theorem sum_single_bucket_le_five (l : List (BonusBucket × Int))
    (huniq : l.length ≤ 1) (hbound : ∀ kv ∈ l, kv.2 ≤ 5) :
    sumValues l ≤ 5 := by
  cases l with
  | nil => simp [sumValues]
  | cons hd tl =>
      cases tl with
      | nil =>
          have hhd := hbound hd List.mem_cons_self
          simp [sumValues]; exact hhd
      | cons _ _ => simp at huniq

private theorem nonStack_all_inherent_len_le_one (tgt : StatTarget) (hab : isAbilityTarget tgt = true)
    (entries : List BonusEntry) (hall : ∀ e ∈ entries, e.btype = .inherent) :
    (nonStackBucketsFor tgt entries).length ≤ 1 := by
  induction entries with
  | nil => simp [nonStackBucketsFor]
  | cons e rest ih =>
      have hhead : e.btype = .inherent := hall e List.mem_cons_self
      have htail : ∀ x ∈ rest, x.btype = .inherent := fun x hx => hall x (List.mem_cons_of_mem _ hx)
      have ih' := ih htail
      have hkeys : ∀ p ∈ nonStackBucketsFor tgt rest, p.1 = .typed .inherent :=
        fun p hp => (nonStack_all_inherent_bound tgt hab rest htail p hp).1
      simp only [nonStackBucketsFor]
      split
      · rw [hhead]
        cases hacc : nonStackBucketsFor tgt rest with
        | nil => simp [insertMax, insertCombine]
        | cons hd tl =>
            rcases hd with ⟨k', v'⟩
            have hk' : k' = .typed .inherent := by
              apply hkeys (k', v')
              rw [hacc]; exact List.mem_cons_self
            simp only [insertMax, insertCombine, hk', ↓reduceIte, List.length_cons]
            rw [hacc] at ih'
            exact ih'
      · exact ih'

private theorem neg_buckets_nonpos (tgt : StatTarget) (entries : List BonusEntry) :
    sumValues (negativeBucketsFor tgt entries) ≤ 0 := by
  suffices ∀ l : List (String × Int), (∀ p ∈ l, p.2 < 0) → sumValues l ≤ 0 by
    apply this
    induction entries with
    | nil => simp [negativeBucketsFor]
    | cons e rest ih =>
        simp only [negativeBucketsFor]
        split
        · rename_i hcond
          simp only [Bool.and_eq_true, decide_eq_true_eq] at hcond
          have hneg : e.value < 0 := hcond.2
          suffices ∀ acc : List (String × Int), (∀ p ∈ acc, p.2 < 0) →
              ∀ p ∈ insertMin e.source e.value acc, p.2 < 0 by
            exact this (negativeBucketsFor tgt rest) ih
          intro acc hacc p hp
          induction acc with
          | nil =>
              simp only [insertMin, insertCombine, List.mem_singleton] at hp
              rcases hp with rfl; exact hneg
          | cons hd tl iha =>
              rcases hd with ⟨k', v'⟩
              have hhd := hacc (k', v') List.mem_cons_self
              have htl : ∀ q ∈ tl, q.2 < 0 := fun q hq => hacc q (List.mem_cons_of_mem _ hq)
              simp only [insertMin, insertCombine] at hp
              split at hp
              · rcases List.mem_cons.mp hp with rfl | htlmem
                · simp; omega
                · exact htl p htlmem
              · rcases List.mem_cons.mp hp with rfl | htlmem
                · exact hhd
                · exact iha htl htlmem
        · exact ih
  intro l hl
  induction l with
  | nil => simp [sumValues]
  | cons hd tl ih =>
      rcases hd with ⟨_, v⟩
      have hv : v < 0 := hl _ List.mem_cons_self
      have htl : sumValues tl ≤ 0 := ih (fun p hp => hl p (List.mem_cons_of_mem _ hp))
      simp [sumValues]; omega

/-- 1. Base ability (<= 20), gear enhancement (<= +6), inherent (<= +5), and level bumps (<= +5)
    bound total ability scores (<= 36), and ANY arbitrary list of inherent bonuses on an ability
    score resolves to <= +5 in `BonusAlgebra.resolveLedger`. -/
theorem base_ability_and_inherent_cap_bounds
    (tgt : StatTarget) (hab : isAbilityTarget tgt = true)
    (entries : List BonusEntry) (hall : ∀ e ∈ entries, e.btype = .inherent)
    (base enh inh levelBumps : Nat)
    (hcaps : abilityScoreCapsLegal base enh inh levelBumps = true) :
    inh ≤ 5 ∧ enh ≤ 6 ∧ totalAbilityScore base enh inh levelBumps ≤ 36 ∧
    resolveLedger tgt entries ≤ 5 := by
  unfold abilityScoreCapsLegal at hcaps
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hcaps
  have hinh : inh ≤ 5 := hcaps.1.2
  have henh : enh ≤ 6 := hcaps.1.1.2
  have htot : totalAbilityScore base enh inh levelBumps ≤ 36 := by
    unfold totalAbilityScore; omega
  have hstack : stackSourceBucketsFor tgt entries = [] := stackSource_all_inherent_empty tgt entries hall
  have hlen : (nonStackBucketsFor tgt entries).length ≤ 1 := nonStack_all_inherent_len_le_one tgt hab entries hall
  have hposb : sumValues (nonStackBucketsFor tgt entries) ≤ 5 :=
    sum_single_bucket_le_five (nonStackBucketsFor tgt entries) hlen
      (fun kv hkv => (nonStack_all_inherent_bound tgt hab entries hall kv hkv).2)
  have hnegb : sumValues (negativeBucketsFor tgt entries) ≤ 0 := neg_buckets_nonpos tgt entries
  have hres : resolveLedger tgt entries ≤ 5 := by
    unfold resolveLedger positiveBucketsFor sumPenaltiesFor
    rw [hstack]
    simp only [collapseStackSources, List.append_nil]
    omega
  exact ⟨hinh, henh, htot, hres⟩

/-! ### 2. Same Ability Modifier Cannot Stack Twice on AC -/

/-- 2. Two stacking bonuses to AC derived as `.untypedAbilityMod ab` (or same-source untyped + `.none`)
    cannot both apply; their combined AC contribution equals `max b a`, strictly below `a + b`. -/
theorem same_ability_mod_cannot_stack_twice_on_ac
    (s1 s2 ab : String) (bt1 bt2 : BonusType)
    (ht1 : stacksWithSameType bt1 = true) (ht2 : stacksWithSameType bt2 = true)
    (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger .ac
      [ { target := .ac, source := s1, derivation := .untypedAbilityMod ab, btype := bt1, value := a }
      , { target := .ac, source := s2, derivation := .untypedAbilityMod ab, btype := bt2, value := b } ] = max b a ∧
    resolveLedger .ac
      [ { target := .ac, source := s1, derivation := .untypedAbilityMod ab, btype := bt1, value := a }
      , { target := .ac, source := s2, derivation := .untypedAbilityMod ab, btype := bt2, value := b } ] < a + b := by
  have h := (same_ability_mod_never_stacks_twice_on_same_target .ac s1 s2 ab bt1 bt2 ht1 ht2 a b ha hb).1
  refine ⟨h, ?_⟩
  omega

/-! ### 3. Monk AC Disabled by Armor, Shield, or Encumbrance -/

/-- CRB p. 57: Monk AC bonus (`Wis + floor(lvl/4)`) is 0 whenever wearing armor, using a shield, or encumbered. -/
def monkAcBonus (wisMod monkLvl : Nat) (wearingArmor usingShield encumbered : Bool) : Nat :=
  if wearingArmor || usingShield || encumbered then 0 else wisMod + monkLvl / 4

/-- 3. Wearing armor, using a shield, or carrying medium/heavy load immediately zeroes Monk AC bonus. -/
theorem monk_ac_disabled_by_armor_or_shield
    (wisMod monkLvl : Nat) (wearingArmor usingShield encumbered : Bool) :
    monkAcBonus wisMod monkLvl true usingShield encumbered = 0 ∧
    monkAcBonus wisMod monkLvl wearingArmor true encumbered = 0 ∧
    monkAcBonus wisMod monkLvl wearingArmor usingShield true = 0 ∧
    (monkAcBonus wisMod monkLvl false false false = wisMod + monkLvl / 4) := by
  simp [monkAcBonus]

/-! ### 4. Armor Max Dex Caps Dexterity Bonus to AC -/

/-- CRB p. 150 & p. 55: Armor Max Dexterity cap (raised by Fighter Armor Training up to +4). -/
def armorTrainingMaxDexBonus (fighterLvl : Nat) : Int :=
  if fighterLvl < 3 then 0 else min 4 (1 + ((fighterLvl : Int) - 3) / 4)

def effectiveDexToAC (dexMod : Int) (maxDexCap : Option Int) : Int :=
  match maxDexCap with
  | none => dexMod
  | some cap => min dexMod cap

/-- 4. Armor's Max Dexterity cap always bounds effective Dex-to-AC (`<= cap`), strictly reducing
    it whenever `dexMod > cap`, while Fighter Armor Training adds between `0` and `+4`. -/
theorem armor_max_dex_caps_dex_to_ac
    (dexMod cap : Int) (fighterLvl : Nat) :
    effectiveDexToAC dexMod (some cap) ≤ cap ∧
    effectiveDexToAC dexMod (some cap) ≤ dexMod ∧
    (dexMod > cap → effectiveDexToAC dexMod (some cap) < dexMod) ∧
    (0 ≤ armorTrainingMaxDexBonus fighterLvl ∧ armorTrainingMaxDexBonus fighterLvl ≤ 4) := by
  refine ⟨?_, ?_, ?_, ?_, ?_⟩
  · simp [effectiveDexToAC]; omega
  · simp [effectiveDexToAC]; omega
  · intro hgt; simp [effectiveDexToAC]; omega
  · unfold armorTrainingMaxDexBonus; split <;> omega
  · unfold armorTrainingMaxDexBonus; split <;> omega

/-! ### 5. Metamagic Effective Slot Bounded and Floored -/

/-- CRB p. 113 & Paizo Metamagic Reduction FAQ: Traits/feats (Magical Lineage, Wayang Spellhunter,
    Arcane Thesis) reduce adjustment cost, NEVER reducing the spell below its original slot. -/
def metamagicEffectiveSlot (origSlot adj reduction : Nat) : Nat :=
  origSlot + (adj - reduction)

def metamagicSlotLegal (origSlot adj reduction maxCastableSlot : Nat) : Bool :=
  metamagicEffectiveSlot origSlot adj reduction ≤ maxCastableSlot && maxCastableSlot ≤ 9

/-- Round-2 hardening (CRB p. 536): A Metamagic Rod covers ONLY its own metamagic adjustment
    (at +0 slot increase, max 3/day) and cannot donate unused reduction to other feats on the same spell. -/
def metamagicSlotWithRod (origSlot nonRodAdj traitReduction : Nat) : Nat :=
  origSlot + (nonRodAdj - traitReduction)

def metamagicRodAndTraitSlotLegal
    (origSlot nonRodAdj traitReduction rodUsesToday rodMaxSpellLevel maxCastableSlot : Nat)
    (usesRod : Bool) : Bool :=
  (!usesRod || (origSlot ≤ rodMaxSpellLevel && rodUsesToday ≤ 3)) &&
  (metamagicSlotWithRod origSlot nonRodAdj traitReduction ≤ maxCastableSlot) &&
  (maxCastableSlot ≤ 9)

theorem metamagic_rod_does_not_reduce_other_feats :
    metamagicSlotWithRod 3 3 0 = 6 ∧
    metamagicRodAndTraitSlotLegal 3 3 0 1 3 5 true = false ∧
    metamagicRodAndTraitSlotLegal 3 3 0 4 3 6 true = false ∧
    metamagicRodAndTraitSlotLegal 3 3 0 3 3 6 true = true ∧
    metamagicRodAndTraitSlotLegal 4 0 0 1 3 9 true = false := by
  decide

/-- 5. Metamagic effective spell slot is always floored at `origSlot` and bounded by `maxCastableSlot <= 9`. -/
theorem metamagic_effective_slot_bounded_and_floored
    (origSlot adj reduction maxCastableSlot : Nat)
    (hlegal : metamagicSlotLegal origSlot adj reduction maxCastableSlot = true) :
    origSlot ≤ metamagicEffectiveSlot origSlot adj reduction ∧
    metamagicEffectiveSlot origSlot adj reduction ≤ maxCastableSlot ∧
    maxCastableSlot ≤ 9 := by
  unfold metamagicSlotLegal metamagicEffectiveSlot at *
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hlegal
  exact ⟨by omega, hlegal.1, hlegal.2⟩

/-! ### 6. Standard Summoner Active Eidolon Excludes Summon Monster SLA -/

/-- 6. Under APG p. 57, a standard Summoner (`isMasterSummoner = false`) with an active Eidolon
    can legally maintain `0` active Summon Monster SLAs (any `activeSla >= 1` is rejected). -/
theorem standard_summoner_eidolon_excludes_sla (activeSla : Nat) :
    (summonerConcurrencyLegal false true activeSla = true → activeSla = 0) ∧
    (activeSla ≥ 1 → summonerConcurrencyLegal false true activeSla = false) ∧
    summonerConcurrencyLegal true true 1 = true := by
  refine ⟨?_, ?_, by decide⟩
  · intro hok
    unfold summonerConcurrencyLegal at hok
    simp only [Bool.not_true, Bool.false_eq_true, ↓reduceIte, beq_iff_eq] at hok
    exact hok
  · intro hge
    exact standard_summoner_eidolon_and_sla_exclusive activeSla hge

/-! ### 7. Combined Multi-Body WBL Bounded by PC WBL -/

/-- Tri-body WBL fairness policy (`pc + eidolon + companion <= wblCap`, all non-negative). -/
def triBodyWblLegal (pcGold eidolonGold companionGold wblCap : Int) : Bool :=
  (0 ≤ pcGold) && (0 ≤ eidolonGold) && (0 ≤ companionGold) &&
  (pcGold + eidolonGold + companionGold ≤ wblCap)

/-- 7. Combined PC + Eidolon + Companion wealth cannot exceed the single PC WBL cap (`>= 0` each). -/
theorem combined_multibody_wbl_le_pc_wbl
    (pc eid comp wbl : Int)
    (hlegal : triBodyWblLegal pc eid comp wbl = true) :
    0 ≤ pc ∧ 0 ≤ eid ∧ 0 ≤ comp ∧
    pc + eid + comp ≤ wbl ∧
    pc ≤ wbl ∧
    eid ≤ wbl ∧
    comp ≤ wbl := by
  unfold triBodyWblLegal at hlegal
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hlegal
  have hpc : 0 ≤ pc := hlegal.1.1.1
  have heid : 0 ≤ eid := hlegal.1.1.2
  have hcomp : 0 ≤ comp := hlegal.1.2
  have hsum : pc + eid + comp ≤ wbl := hlegal.2
  exact ⟨hpc, heid, hcomp, hsum, by omega, by omega, by omega⟩

/-! ### 8. Firearm Alchemical Cartridge Misfire & Reload Action Economy -/

/-- UC pp. 136-141: Alchemical cartridges expand misfire range by +1 (`+4` if broken),
    and non-free reloads bound shots per round by available move-action budget. -/
def cartridgeMisfireRange (base : Nat) (isBroken isAlchemicalCartridge : Bool) : Nat :=
  effectiveMisfireRange base isBroken + (if isAlchemicalCartridge then 1 else 0)

def shotsReloadableInTurn (reloadActionsPerShot availableMoveActions : Nat) : Nat :=
  if reloadActionsPerShot == 0 then availableMoveActions + 1
  else availableMoveActions / reloadActionsPerShot

/-- 8. Alchemical cartridges strictly increase firearm misfire threshold by +1, and reload cost >= 1
    strictly limits shots reloaded within the turn's action budget. -/
theorem firearm_cartridge_increases_misfire_and_reload_limits_shots
    (base reloadCost moveBudget : Nat) (isBroken : Bool) :
    cartridgeMisfireRange base isBroken true = cartridgeMisfireRange base isBroken false + 1 ∧
    cartridgeMisfireRange base true true = effectiveMisfireRange base false + 5 ∧
    (reloadCost ≥ 1 → shotsReloadableInTurn reloadCost moveBudget ≤ moveBudget) ∧
    (reloadCost > moveBudget → shotsReloadableInTurn reloadCost moveBudget = 0) := by
  refine ⟨?_, ?_, ?_, ?_⟩
  · simp [cartridgeMisfireRange]
  · simp [cartridgeMisfireRange, effectiveMisfireRange]
  · intro hrc
    unfold shotsReloadableInTurn
    have hne : (reloadCost == 0) = false := beq_false_of_ne (by omega)
    simp only [hne, Bool.false_eq_true, ↓reduceIte]
    exact Nat.div_le_self moveBudget reloadCost
  · intro hgt
    unfold shotsReloadableInTurn
    have hne : (reloadCost == 0) = false := beq_false_of_ne (by omega)
    simp only [hne, Bool.false_eq_true, ↓reduceIte]
    exact Nat.div_eq_of_lt hgt

/-! ### 9. Single Primary Natural Attack Only Gets 1.5x (150%) Str -/

/-- 9. ONLY a single primary natural attack (`n = 1`) receives 150% Str; `n >= 2` drops to 100%,
    secondary natural attacks always get 50%, and mixing any manufactured weapon demotes
    primary natural attacks to secondary (`50% < 150%`). -/
theorem single_natural_attack_only_gets_150_str
    (n : Nat) (m nat : RoutineAttack) (hm : m.kind = .manufactured) (hn : nat.kind = .naturalPrimary) :
    (naturalAttackStrMultPct n .naturalPrimary = 150 ↔ n = 1) ∧
    (n ≥ 2 → naturalAttackStrMultPct n .naturalPrimary = 100) ∧
    naturalAttackStrMultPct n .naturalSecondary = 50 ∧
    naturalAttackStrMultPct 1 (normalizeAttackKind [m, nat] nat) = 50 := by
  refine ⟨?_, ?_, rfl, ?_⟩
  · unfold naturalAttackStrMultPct
    constructor
    · intro h
      by_cases hn1 : n = 1
      · exact hn1
      · have hbeq : (n == 1) = false := beq_false_of_ne hn1
        simp [hbeq] at h
    · intro hn1; subst hn1; decide
  · intro hge
    unfold naturalAttackStrMultPct
    have hbeq : (n == 1) = false := beq_false_of_ne (by omega)
    simp [hbeq]
  · have hdem : normalizeAttackKind [m, nat] nat = .naturalSecondary :=
      mixed_routine_demotes_natural_to_secondary m nat hm hn
    rw [hdem]; decide

/-! ### 10. Nauseated and Staggered Action Restrictions (CRB pp. 567-568) -/

/-- Action economy claim for one turn under CRB nauseated / staggered conditions. -/
structure TurnActionClaim where
  standardActions : Nat
  moveActions : Nat
  swiftActions : Nat
  isFullRound : Bool
  attacksWithWeaponOrSpell : Bool
  deriving Repr, DecidableEq

def turnActionsLegalUnderCondition (nauseated staggered : Bool) (c : TurnActionClaim) : Bool :=
  if nauseated then
    (c.standardActions == 0) &&
    (c.swiftActions == 0) &&
    !c.isFullRound &&
    !c.attacksWithWeaponOrSpell &&
    (c.moveActions ≤ 1)
  else if staggered then
    !c.isFullRound && (c.standardActions + c.moveActions ≤ 1)
  else
    !c.isFullRound || (c.standardActions == 0 && c.moveActions == 0)

/-- Round-2 hardening (CRB p. 568): Paralyzed creatures cannot take ANY physical actions
    (standard, move, swift, full-round, or physical attacks); only purely mental actions are permitted. -/
def turnActionsLegalWithParalyzed (paralyzed nauseated staggered : Bool) (c : TurnActionClaim) : Bool :=
  if paralyzed then
    (c.standardActions == 0) &&
    (c.moveActions == 0) &&
    (c.swiftActions == 0) &&
    !c.isFullRound &&
    !c.attacksWithWeaponOrSpell
  else
    turnActionsLegalUnderCondition nauseated staggered c

theorem paralyzed_forbids_physical_actions (nauseated staggered : Bool) (c : TurnActionClaim)
    (hlegal : turnActionsLegalWithParalyzed true nauseated staggered c = true) :
    c.standardActions = 0 ∧
    c.moveActions = 0 ∧
    c.swiftActions = 0 ∧
    c.isFullRound = false ∧
    c.attacksWithWeaponOrSpell = false := by
  unfold turnActionsLegalWithParalyzed at hlegal
  simp only [↓reduceIte, Bool.and_eq_true, beq_iff_eq, Bool.not_eq_true'] at hlegal
  exact ⟨hlegal.1.1.1.1, hlegal.1.1.1.2, hlegal.1.1.2, hlegal.1.2, hlegal.2⟩

/-- 10. Nauseated creatures can ONLY take a single move action (`standard = 0`, no attacks/spells/full-round);
    staggered creatures can take at most ONE standard OR move action (`standard + move <= 1`, no full-round). -/
theorem nauseated_and_staggered_action_restrictions
    (staggered : Bool) (c : TurnActionClaim) :
    (turnActionsLegalUnderCondition true staggered c = true →
      c.standardActions = 0 ∧ c.swiftActions = 0 ∧ c.isFullRound = false ∧
      c.attacksWithWeaponOrSpell = false ∧ c.moveActions ≤ 1) ∧
    (turnActionsLegalUnderCondition false true c = true →
      c.isFullRound = false ∧ c.standardActions + c.moveActions ≤ 1) := by
  constructor
  · intro hn
    unfold turnActionsLegalUnderCondition at hn
    simp only [↓reduceIte, Bool.and_eq_true, beq_iff_eq, Bool.not_eq_true',
      decide_eq_true_eq] at hn
    exact ⟨hn.1.1.1.1, hn.1.1.1.2, hn.1.1.2, hn.1.2, hn.2⟩
  · intro hs
    unfold turnActionsLegalUnderCondition at hs
    simp only [Bool.false_eq_true, ↓reduceIte, Bool.and_eq_true, Bool.not_eq_true',
      decide_eq_true_eq] at hs
    exact ⟨hs.1, hs.2⟩

/-! ### CEGAR Round-2 Soundness Hardening (`v1.2.0`, 6 General Rule Theorems) -/

/-! ### 11. Prestige Class Good/Poor Save Progression Bounded Below Base Class -/

/-- CRB / Prestige Class table progression: base good save starts at `+2` (`2 + lvl / 2`),
    whereas prestige good save is `(lvl + 1) / 2` and prestige poor save is `(lvl + 1) / 3`. -/
def baseGoodSave (lvl : Nat) : Nat :=
  2 + lvl / 2

def prestigeGoodSave (lvl : Nat) : Nat :=
  (lvl + 1) / 2

def prestigePoorSave (lvl : Nat) : Nat :=
  (lvl + 1) / 3

/-- 11. Prestige class good (`(lvl + 1) / 2`) and poor (`(lvl + 1) / 3`) save progressions are
    strictly bounded below base class good save (`2 + lvl / 2`) for every level. -/
theorem prestige_saves_strictly_below_base_good_save (lvl : Nat) :
    prestigeGoodSave lvl < baseGoodSave lvl ∧
    prestigePoorSave lvl < baseGoodSave lvl ∧
    prestigePoorSave lvl ≤ prestigeGoodSave lvl ∧
    (lvl = 1 → prestigeGoodSave 1 = 1 ∧ baseGoodSave 1 = 2 ∧ prestigePoorSave 1 = 0) := by
  unfold baseGoodSave prestigeGoodSave prestigePoorSave
  refine ⟨by omega, by omega, by omega, ?_⟩
  intro h1
  subst h1
  decide

/-! ### 12. Compound DR AND-Bypass Requires All Bypass Tags (CRB p. 562) -/

/-- Evaluates whether an attack with `attackTags` bypasses DR (`bypassAll = true` requires ALL tags;
    `bypassAll = false` requires ANY tag). -/
def drBypassed (requiredTags : List String) (bypassAll : Bool) (attackTags : List String) : Bool :=
  if requiredTags.isEmpty then false
  else if bypassAll then requiredTags.all (fun t => attackTags.contains t)
  else requiredTags.any (fun t => attackTags.contains t)

def effectiveDamageAfterCompoundDr
    (rawDmg drAmount : Nat) (requiredTags : List String) (bypassAll : Bool) (attackTags : List String) : Nat :=
  if drBypassed requiredTags bypassAll attackTags then rawDmg else rawDmg - drAmount

/-- 12. Compound DR with AND-bypass (`bypassAll = true`, e.g. `DR 15/cold iron and good`) is NOT
    bypassed if ANY required tag `t` is absent from `attackTags`, reducing damage by `drAmount`. -/
theorem compound_dr_and_requires_all_bypass_tags
    (rawDmg drAmount : Nat) (requiredTags attackTags : List String) (missingTag : String)
    (hreq : missingTag ∈ requiredTags)
    (hmiss : missingTag ∉ attackTags) :
    drBypassed requiredTags true attackTags = false ∧
    effectiveDamageAfterCompoundDr rawDmg drAmount requiredTags true attackTags = rawDmg - drAmount ∧
    (requiredTags.all (fun t => attackTags.contains t) = false) := by
  have hnotempty : requiredTags.isEmpty = false := by
    cases requiredTags with
    | nil => cases hreq
    | cons _ _ => rfl
  have hallfalse : requiredTags.all (fun t => attackTags.contains t) = false := by
    rw [List.all_eq_false]
    refine ⟨missingTag, hreq, ?_⟩
    simp [hmiss]
  have hbypass : drBypassed requiredTags true attackTags = false := by
    unfold drBypassed
    simp only [hnotempty, Bool.false_eq_true, ↓reduceIte, hallfalse]
  refine ⟨hbypass, ?_, hallfalse⟩
  simp [effectiveDamageAfterCompoundDr, hbypass]

/-! ### 13. Single-Movement AoO Cap Per Threatener (CRB p. 137) -/

def addUniqueThreatener (acc : List Nat) (tid : Nat) : List Nat :=
  if acc.contains tid then acc else acc ++ [tid]

def uniqueMovementThreateners (crossedThreateners : List Nat) : List Nat :=
  crossedThreateners.foldl addUniqueThreatener []

def singleMovementAooCount (crossedThreateners : List Nat) : Nat :=
  (uniqueMovementThreateners crossedThreateners).length

private theorem addUniqueThreatener_len_le (acc : List Nat) (tid : Nat) :
    (addUniqueThreatener acc tid).length ≤ acc.length + 1 := by
  unfold addUniqueThreatener
  split <;> simp

private theorem foldl_addUnique_len_le (xs acc : List Nat) :
    (xs.foldl addUniqueThreatener acc).length ≤ acc.length + xs.length := by
  induction xs generalizing acc with
  | nil => simp
  | cons x rest ih =>
      have h1 := ih (addUniqueThreatener acc x)
      have h2 := addUniqueThreatener_len_le acc x
      simp only [List.foldl_cons, List.length_cons]
      omega

private theorem foldl_addUnique_count_le_one (xs acc : List Nat) (tid : Nat)
    (hacc : acc.count tid ≤ 1) :
    (xs.foldl addUniqueThreatener acc).count tid ≤ 1 := by
  induction xs generalizing acc with
  | nil => exact hacc
  | cons x rest ih =>
      apply ih
      unfold addUniqueThreatener
      split
      · exact hacc
      · rename_i hnot
        by_cases htx : x = tid
        · subst htx
          have hnotmem : x ∉ acc := fun hm => hnot (List.contains_iff_mem.mpr hm)
          have hc0 : acc.count x = 0 := List.count_eq_zero.mpr hnotmem
          simp [List.count_append, hc0]
        · have hne : ([x] : List Nat).count tid = 0 := by
            simp [htx]
          simp [List.count_append, hne, hacc]

private theorem foldl_addUnique_replicate_from_singleton (n tid : Nat) :
    (List.replicate n tid).foldl addUniqueThreatener [tid] = [tid] := by
  induction n with
  | zero => rfl
  | succ k ih =>
      simp only [List.replicate_succ, List.foldl_cons, addUniqueThreatener]
      simpa [addUniqueThreatener] using ih

private theorem foldl_addUnique_replicate_singleton (n tid : Nat) :
    (List.replicate (n + 1) tid).foldl addUniqueThreatener [] = [tid] := by
  simp only [List.replicate_succ, List.foldl_cons]
  simpa [addUniqueThreatener] using foldl_addUnique_replicate_from_singleton n tid

/-- 13. Leaving multiple threatened squares of the same opponent in one movement provokes at most 1 AoO
    from that threatener, and total unique AoOs never exceed crossed squares. -/
theorem single_movement_aoo_capped_at_one_per_threatener
    (crossedThreateners : List Nat) (tid n : Nat) :
    (uniqueMovementThreateners crossedThreateners).count tid ≤ 1 ∧
    singleMovementAooCount crossedThreateners ≤ crossedThreateners.length ∧
    singleMovementAooCount (List.replicate n tid) ≤ 1 := by
  refine ⟨?_, ?_, ?_⟩
  · unfold uniqueMovementThreateners
    exact foldl_addUnique_count_le_one crossedThreateners [] tid (by simp)
  · unfold singleMovementAooCount uniqueMovementThreateners
    simpa using foldl_addUnique_len_le crossedThreateners []
  · cases n with
    | zero => simp [singleMovementAooCount, uniqueMovementThreateners]
    | succ k =>
        unfold singleMovementAooCount uniqueMovementThreateners
        rw [foldl_addUnique_replicate_singleton k tid]
        simp

/-! ### 14. Undead Negative / Positive Energy Polarity (CRB p. 189, Bestiary p. 316) -/

inductive EnergyPolarity where
  | positive | negative
  deriving Repr, DecidableEq, BEq

inductive EnergyEffect where
  | damage (amount : Nat)
  | heal (amount : Nat)
  | noEffect
  deriving Repr, DecidableEq

/-- Round-1 hardening: Explicit creature energy affinity separating living, undead,
    living creatures with negative energy affinity (e.g., Dhampir), and immune constructs. -/
inductive CreatureEnergyAffinity where
  | living
  | undead
  | negativeEnergyAffinity
  | constructImmune
  deriving Repr, DecidableEq, BEq

def resolveEnergyOnCreature (isUndead : Bool) (polarity : EnergyPolarity) (amount : Nat) : EnergyEffect :=
  match isUndead, polarity with
  | false, .positive => .heal amount
  | false, .negative => .damage amount
  | true, .negative => .heal amount
  | true, .positive => .damage amount

def resolveEnergyWithAffinity (affinity : CreatureEnergyAffinity) (polarity : EnergyPolarity) (amount : Nat) : EnergyEffect :=
  match affinity, polarity with
  | .living, .positive => .heal amount
  | .living, .negative => .damage amount
  | .undead, .negative => .heal amount
  | .undead, .positive => .damage amount
  | .negativeEnergyAffinity, .negative => .heal amount
  | .negativeEnergyAffinity, .positive => .damage amount
  | .constructImmune, _ => .noEffect

def applyEnergyHp (isUndead : Bool) (polarity : EnergyPolarity) (hp maxHp amount : Nat) : Nat :=
  match resolveEnergyOnCreature isUndead polarity amount with
  | .heal h => min maxHp (hp + h)
  | .damage d => hp - d
  | .noEffect => hp

def applyEnergyHpWithAffinity (affinity : CreatureEnergyAffinity) (polarity : EnergyPolarity) (hp maxHp amount : Nat) : Nat :=
  match resolveEnergyWithAffinity affinity polarity amount with
  | .heal h => min maxHp (hp + h)
  | .damage d => hp - d
  | .noEffect => hp

/-- Round-1 hardening: Living creatures with negative energy affinity (Dhampir) heal from negative
    energy and take damage from positive energy; constructs are unaffected by Cure/Inflict polarity. -/
theorem dhampir_and_construct_energy_polarity_verified (hp maxHp amount : Nat) :
    resolveEnergyWithAffinity .negativeEnergyAffinity .negative amount = .heal amount ∧
    resolveEnergyWithAffinity .negativeEnergyAffinity .positive amount = .damage amount ∧
    resolveEnergyWithAffinity .constructImmune .positive amount = .noEffect ∧
    resolveEnergyWithAffinity .constructImmune .negative amount = .noEffect ∧
    applyEnergyHpWithAffinity .negativeEnergyAffinity .negative 12 20 6 = 18 ∧
    applyEnergyHpWithAffinity .negativeEnergyAffinity .positive 12 20 6 = 6 ∧
    applyEnergyHpWithAffinity .constructImmune .positive hp maxHp amount = hp := by
  refine ⟨rfl, rfl, rfl, rfl, by decide, by decide, rfl⟩

/-- 14. Undead creatures are healed by negative energy and damaged by positive energy
    (exact polarity inversion relative to living creatures). -/
theorem undead_energy_polarity_inverted (hp maxHp amount : Nat) :
    resolveEnergyOnCreature true .negative amount = .heal amount ∧
    resolveEnergyOnCreature true .positive amount = .damage amount ∧
    (hp ≤ maxHp → hp ≤ applyEnergyHp true .negative hp maxHp amount ∧
      applyEnergyHp true .negative hp maxHp amount ≤ maxHp) ∧
    applyEnergyHp true .positive hp maxHp amount ≤ hp ∧
    (hp > 0 → amount > 0 → applyEnergyHp true .positive hp maxHp amount < hp) := by
  refine ⟨rfl, rfl, ?_, ?_, ?_⟩
  · intro hle
    simp only [applyEnergyHp, resolveEnergyOnCreature]
    omega
  · simp only [applyEnergyHp, resolveEnergyOnCreature]
    omega
  · intro hhp hamt
    simp only [applyEnergyHp, resolveEnergyOnCreature]
    omega

/-! ### 15. Total Skill-Rank Budget Conservation (CRB p. 86) -/

def perLevelSkillGain (classPts : Nat) (intMod : Int) (isHuman : Bool) (fcbSkill : Nat) : Nat :=
  let base := max 1 ((classPts : Int) + intMod).toNat
  base + (if isHuman then 1 else 0) + fcbSkill

def totalSkillRankBudget (levelGains : List Nat) : Nat :=
  levelGains.foldl (· + ·) 0

def totalSkillRanksSpent (ranks : List (String × Nat)) : Nat :=
  ranks.foldl (fun acc (_, r) => acc + r) 0

def skillRankBudgetLegal (totalLvl : Nat) (levelGains : List Nat) (ranks : List (String × Nat)) : Bool :=
  ranks.all (fun (_, r) => r ≤ totalLvl) &&
  totalSkillRanksSpent ranks ≤ totalSkillRankBudget levelGains

/-- Round-2 hardening (CRB p. 86): Derives the complete skill-rank budget directly from per-level
    class skill points, signed Intelligence modifier (floored at 1 base rank per level), Human bonus,
    and favored-class skill bonuses, tying `perLevelSkillGain` directly to `skillRankBudgetLegal`. -/
def derivedLevelSkillGains (classPtsPerLevel : List Nat) (intMod : Int) (isHuman : Bool) (fcbPerLevel : List Nat) : List Nat :=
  (classPtsPerLevel.zip fcbPerLevel).map (fun (cp, fcb) => perLevelSkillGain cp intMod isHuman fcb)

def derivedSkillRankBudgetLegal
    (classPtsPerLevel : List Nat) (intMod : Int) (isHuman : Bool)
    (fcbPerLevel : List Nat) (ranks : List (String × Nat)) : Bool :=
  skillRankBudgetLegal classPtsPerLevel.length (derivedLevelSkillGains classPtsPerLevel intMod isHuman fcbPerLevel) ranks

theorem derived_skill_budget_matches_per_level_gains :
    derivedLevelSkillGains [2, 2, 2] (-3) false [0, 0, 0] = [1, 1, 1] ∧
    derivedLevelSkillGains [2, 2] (-3) true [1, 0] = [3, 2] ∧
    derivedSkillRankBudgetLegal [2, 2, 2] (-3) false [0, 0, 0] [("Perception", 3)] = true ∧
    derivedSkillRankBudgetLegal [2, 2, 2] (-3) false [0, 0, 0] [("Perception", 3), ("Stealth", 1)] = false := by
  decide

/-- 15. Skill-rank budget conservation bounds both each individual skill (`<= totalLvl`) and
    total allocated ranks (`<= totalSkillRankBudget levelGains`), while guaranteeing `>= 1` per level. -/
theorem total_skill_rank_budget_conserved
    (totalLvl classPts fcbSkill : Nat) (intMod : Int) (isHuman : Bool)
    (levelGains : List Nat) (ranks : List (String × Nat))
    (hlegal : skillRankBudgetLegal totalLvl levelGains ranks = true) :
    totalSkillRanksSpent ranks ≤ totalSkillRankBudget levelGains ∧
    (∀ sk r, (sk, r) ∈ ranks → r ≤ totalLvl) ∧
    perLevelSkillGain classPts intMod isHuman fcbSkill ≥ 1 := by
  unfold skillRankBudgetLegal at hlegal
  simp only [Bool.and_eq_true, decide_eq_true_eq] at hlegal
  refine ⟨hlegal.2, ?_, ?_⟩
  · intro sk r hmem
    have h1 := List.all_eq_true.mp hlegal.1 (sk, r) hmem
    simpa only [decide_eq_true_eq] using h1
  · unfold perLevelSkillGain
    have h1 : 1 ≤ max 1 ((classPts : Int) + intMod).toNat := Nat.le_max_left _ _
    exact Nat.le_trans h1 (Nat.le_trans (Nat.le_add_right _ _) (Nat.le_add_right _ _))

/-! ### 16. Mythic Tier-0 Zero Power and Surge Guard (MA p. 11) -/

/-- Guarded mythic power pool: Tier 0 grants `0` mythic power (fixing unguarded `3 + 2 * 0 = 3`);
    Tier `>= 1` grants `3 + 2 * tier`. -/
def guardedMythicPowerPool (tier : Nat) : Nat :=
  if tier == 0 then 0 else mythicPowerPool tier

def clampedMythicPower (tier claimedRemaining : Nat) : Nat :=
  min claimedRemaining (guardedMythicPowerPool tier)

def mythicActionAllowed (tier remainingPower : Nat) : Bool :=
  tier ≥ 1 && remainingPower ≥ 1 && remainingPower ≤ guardedMythicPowerPool tier

/-- 16. Tier-0 non-mythic characters have `0` mythic power, `0` surge die, `0` clamped runtime power,
    and cannot activate mythic actions. -/
theorem mythic_tier_zero_has_zero_power_and_surge (tier claimedRemaining : Nat) :
    guardedMythicPowerPool 0 = 0 ∧
    mythicSurgeMax 0 = 0 ∧
    clampedMythicPower 0 claimedRemaining = 0 ∧
    mythicActionAllowed 0 claimedRemaining = false ∧
    (tier ≥ 1 → guardedMythicPowerPool tier = 3 + 2 * tier ∧
      clampedMythicPower tier claimedRemaining ≤ 3 + 2 * tier) := by
  refine ⟨rfl, rfl, ?_, ?_, ?_⟩
  · simp [clampedMythicPower, guardedMythicPowerPool]
  · simp [mythicActionAllowed]
  · intro hge
    have hne : (tier == 0) = false := beq_false_of_ne (by omega)
    simp only [guardedMythicPowerPool, clampedMythicPower, hne, Bool.false_eq_true, ↓reduceIte,
      mythicPowerPool]
    exact ⟨trivial, Nat.min_le_right _ _⟩

/-! ### 17. Parameterized Ability Score Cap Domain (Unifying Base-20 Creation & Base-25 Z3 Extended) -/

def abilityScoreCapsLegalForDomain (maxBase base enh inh levelBumps : Nat) : Bool :=
  base ≤ maxBase && enh ≤ 6 && inh ≤ 5 && levelBumps ≤ 5

/-- Round-3 parity theorem: parameterized ability score cap proves `totalAbilityScore ≤ maxBase + 16`
    for any base-score domain (instantiating both creation-time `20 → 36` and Z3 extended `25 → 41`). -/
theorem ability_score_parameterized_bound_verified
    (maxBase base enh inh levelBumps : Nat)
    (h : abilityScoreCapsLegalForDomain maxBase base enh inh levelBumps = true) :
    totalAbilityScore base enh inh levelBumps ≤ maxBase + 16 := by
  unfold abilityScoreCapsLegalForDomain at h
  unfold totalAbilityScore
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  omega

/-- Round-7 parity (R7-08 #2): Production Z3 extended base-25 ability cap predicate aligned with
    `CharacterLegality.lean` (`3 ≤ base ≤ 25`, `+6` enhancement, `+5` inherent, `+5` level bumps -> total ≤ 41). -/
def abilityScoreCapsLegal25 (base enh inh levelBumps : Nat) : Bool :=
  abilityScoreCapsLegalForDomain 25 base enh inh levelBumps

theorem ability_score_caps_25_domain_aligned_with_z3 :
    abilityScoreCapsLegal25 25 6 5 5 = true ∧
    abilityScoreCapsLegal25 26 6 5 5 = false ∧
    (∀ base enh inh levelBumps : Nat,
      abilityScoreCapsLegal25 base enh inh levelBumps = true →
      totalAbilityScore base enh inh levelBumps ≤ 41) := by
  refine ⟨by decide, by decide, ?_⟩
  intro base enh inh levelBumps h
  exact ability_score_parameterized_bound_verified 25 base enh inh levelBumps h

end PF1e
