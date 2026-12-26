import PF1e.Citations
import PF1e.BonusAlgebra
import PF1e.FeatSchedule

namespace PF1e

/-! # Optional Variant Module: Automatic Bonus Progression (Pathfinder Unchained pp. 156-159)

**IMPORTANT PROVENANCE NOTICE**: This module formalizes the OPTIONAL *Pathfinder Unchained*
Automatic Bonus Progression (ABP) ruleset (Table 5-2, effective levels 1..22 covering both
`standard` and `no_magic_items` +2-level progression) together with modular community fixes.
All 1PP defaults remain 100% preserved and untouched unless `useAbp = true`.
`originalBookVerified := false` until verified against printed Paizo sourcebooks.
-/

/-- Provenance citation for the optional Pathfinder Unchained ABP ruleset. -/
def citeAbpOptional : RuleCitation :=
  { axiomId := "OPT_UNCHAINED_ABP"
    sourceBook := "Pathfinder Unchained"
    pageRef := "pp. 156-159 (Table 5-2)"
    errataSummary := "Optional Automatic Bonus Progression variant replacing Big Six flat bonuses with level-scaled innate progression and Legendary Gifts; includes modular community fixes."
    originalBookVerified := false }

/-- Weapon/armor special-ability tax handling mode under ABP. -/
inductive SpecialAbilityTaxMode where
  | rawSubtract
  | separateBudget
  | noWeaponArmorAbp
  deriving Repr, DecidableEq, BEq

/-- Configuration controlling optional ABP progression and community parity fixes. -/
structure AbpConfig where
  useAbp : Bool := false
  noMagicItems : Bool := false
  specialAbilityTaxMode : SpecialAbilityTaxMode := .rawSubtract
  shieldFullParity : Bool := false
  twfFullParity : Bool := false
  deriving Repr, DecidableEq

/-- One row of Pathfinder Unchained Table 5-2 (effective levels 0..22).
    `mentalProwessSlots` and `physicalProwessSlots` count `+2` enhancement picks
    (`totalBonus = 2 * slots`), bounded per-ability by `mentalProwessCap` / `physicalProwessCap`. -/
structure AbpTableRow where
  resistance : Nat
  armorAttunementSingle : Nat
  armorAttunementSplit : Nat
  weaponAttunementSingle : Nat
  weaponAttunementSplit : Nat
  deflection : Nat
  toughening : Nat
  mentalProwessSlots : Nat
  mentalProwessCap : Nat
  physicalProwessSlots : Nat
  physicalProwessCap : Nat
  legendaryGiftsTotal : Nat
  deriving Repr, DecidableEq

/-- Zero row returned when ABP is disabled or level is 0. -/
def zeroAbpRow : AbpTableRow :=
  { resistance := 0
    armorAttunementSingle := 0
    armorAttunementSplit := 0
    weaponAttunementSingle := 0
    weaponAttunementSplit := 0
    deflection := 0
    toughening := 0
    mentalProwessSlots := 0
    mentalProwessCap := 0
    physicalProwessSlots := 0
    physicalProwessCap := 0
    legendaryGiftsTotal := 0 }

/-- Cumulative Legendary Gift budget by effective ABP level (`1..22`):
    3 at L19, 8 at L20, 10 at L21, 12 at L22 (Pathfinder Unchained pp. 158-159). -/
def legendaryGiftBudget : Nat → Nat
  | 19 => 3
  | 20 => 8
  | 21 => 10
  | n => if n ≥ 22 then 12 else 0

/-- Exact Pathfinder Unchained Table 5-2 for effective levels `0..22`
    (levels `21..22` occur under `noMagicItems = true` at character levels 19..20). -/
def abpTable (effLevel : Nat) : AbpTableRow :=
  let lv := min 22 effLevel
  { resistance :=
      if lv ≥ 14 then 5
      else if lv ≥ 13 then 4
      else if lv ≥ 10 then 3
      else if lv ≥ 8 then 2
      else if lv ≥ 3 then 1
      else 0
    armorAttunementSingle :=
      if lv ≥ 17 then 5
      else if lv ≥ 15 then 4
      else if lv ≥ 14 then 3
      else if lv ≥ 9 then 2
      else if lv ≥ 4 then 1
      else 0
    armorAttunementSplit :=
      if lv ≥ 17 then 4
      else if lv ≥ 15 then 3
      else if lv ≥ 14 then 2
      else if lv ≥ 8 then 1
      else 0
    weaponAttunementSingle :=
      if lv ≥ 17 then 5
      else if lv ≥ 15 then 4
      else if lv ≥ 14 then 3
      else if lv ≥ 9 then 2
      else if lv ≥ 4 then 1
      else 0
    weaponAttunementSplit :=
      if lv ≥ 17 then 4
      else if lv ≥ 15 then 3
      else if lv ≥ 14 then 2
      else if lv ≥ 8 then 1
      else 0
    deflection :=
      if lv ≥ 18 then 5
      else if lv ≥ 17 then 4
      else if lv ≥ 16 then 3
      else if lv ≥ 10 then 2
      else if lv ≥ 5 then 1
      else 0
    toughening :=
      if lv ≥ 18 then 5
      else if lv ≥ 16 then 4
      else if lv ≥ 15 then 3
      else if lv ≥ 13 then 2
      else if lv ≥ 8 then 1
      else 0
    mentalProwessSlots :=
      if lv ≥ 18 then 5
      else if lv ≥ 16 then 4
      else if lv ≥ 13 then 3
      else if lv ≥ 11 then 2
      else if lv ≥ 6 then 1
      else 0
    mentalProwessCap :=
      if lv ≥ 16 then 6
      else if lv ≥ 11 then 4
      else if lv ≥ 6 then 2
      else 0
    physicalProwessSlots :=
      if lv ≥ 18 then 5
      else if lv ≥ 17 then 4
      else if lv ≥ 13 then 3
      else if lv ≥ 12 then 2
      else if lv ≥ 7 then 1
      else 0
    physicalProwessCap :=
      if lv ≥ 17 then 6
      else if lv ≥ 12 then 4
      else if lv ≥ 7 then 2
      else 0
    legendaryGiftsTotal := legendaryGiftBudget lv }

/-- Effective ABP progression level: 0 when disabled or level 0, `min 22 (charLevel + 2)` under
    `noMagicItems`, and `min 20 charLevel` under standard ABP. -/
def resolveAbpEffectiveLevel (cfg : AbpConfig) (charLevel : Nat) : Nat :=
  if !cfg.useAbp || charLevel == 0 then 0
  else if cfg.noMagicItems then min 22 (charLevel + 2)
  else min 20 charLevel

/-- Applied Table 5-2 row respecting `useAbp` and `noWeaponArmorAbp`. -/
def abpAppliedRow (cfg : AbpConfig) (charLevel : Nat) : AbpTableRow :=
  if !cfg.useAbp then zeroAbpRow
  else
    let row := abpTable (resolveAbpEffectiveLevel cfg charLevel)
    match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp =>
        { row with
          armorAttunementSingle := 0
          armorAttunementSplit := 0
          weaponAttunementSingle := 0
          weaponAttunementSplit := 0 }
    | _ => row

/-- Raw weapon attunement budget before special-ability tax subtraction, capped at `+10` total
    equivalent (including `legendary_weapon` / `legendary_twin_weapons` bonus). -/
def rawWeaponAttunement
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool) (legendaryBonus : Nat := 0) : Nat :=
  if !cfg.useAbp then 0
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => 0
    | _ =>
      let eff := resolveAbpEffectiveLevel cfg charLevel
      let row := abpTable eff
      let base :=
        if isSplit then
          if cfg.twfFullParity && eff ≥ 8 then row.weaponAttunementSingle
          else row.weaponAttunementSplit
        else row.weaponAttunementSingle
      min 10 (base + legendaryBonus)

/-- Effective flat weapon enhancement bonus under `AbpConfig`, always capped at `+5`.
    When `useAbp = false` or `noWeaponArmorAbp`, preserves standard 1PP `min 5 itemBaseEnh`. -/
def effectiveWeaponEnhancement
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv : Nat) (itemBaseEnh : Nat := 0) (legendaryBonus : Nat := 0) : Nat :=
  if !cfg.useAbp then min 5 itemBaseEnh
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => min 5 itemBaseEnh
    | .rawSubtract =>
      let att := rawWeaponAttunement cfg charLevel isSplit legendaryBonus
      if specialEquiv > att then 0 else min 5 (att - specialEquiv)
    | .separateBudget =>
      min 5 (rawWeaponAttunement cfg charLevel isSplit legendaryBonus)

/-- Whether weapon special abilities remain active under `AbpConfig`.
    Under `rawSubtract`, special abilities whose equivalent exceeds attunement are suppressed. -/
def weaponSpecialAbilitiesActive
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv : Nat) (legendaryBonus : Nat := 0) : Bool :=
  if !cfg.useAbp then true
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => true
    | .rawSubtract => specialEquiv ≤ rawWeaponAttunement cfg charLevel isSplit legendaryBonus
    | .separateBudget =>
      min 5 (rawWeaponAttunement cfg charLevel isSplit legendaryBonus) + specialEquiv ≤ 10

/-- Total effective weapon equivalent (`flat enhancement + active special abilities`), capped at `+10`. -/
def effectiveWeaponTotalEquiv
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv : Nat) (itemBaseEnh : Nat := 0) (legendaryBonus : Nat := 0) : Nat :=
  let flat := effectiveWeaponEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus
  if !cfg.useAbp then min 10 (flat + specialEquiv)
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => min 10 (flat + specialEquiv)
    | .rawSubtract =>
      if specialEquiv > rawWeaponAttunement cfg charLevel isSplit legendaryBonus then 0
      else min 10 (flat + specialEquiv)
    | .separateBudget => min 10 (flat + specialEquiv)

/-- Raw armor/shield attunement budget before special-ability tax subtraction, capped at `+10`. -/
def rawArmorAttunement
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool) (legendaryBonus : Nat := 0) : Nat :=
  if !cfg.useAbp then 0
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => 0
    | _ =>
      let eff := resolveAbpEffectiveLevel cfg charLevel
      let row := abpTable eff
      let base :=
        if isSplit then
          if cfg.shieldFullParity && eff ≥ 8 then row.armorAttunementSingle
          else row.armorAttunementSplit
        else row.armorAttunementSingle
      min 10 (base + legendaryBonus)

/-- Effective flat armor/shield enhancement bonus under `AbpConfig`, always capped at `+5`. -/
def effectiveArmorEnhancement
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv : Nat) (itemBaseEnh : Nat := 0) (legendaryBonus : Nat := 0) : Nat :=
  if !cfg.useAbp then min 5 itemBaseEnh
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => min 5 itemBaseEnh
    | .rawSubtract =>
      let att := rawArmorAttunement cfg charLevel isSplit legendaryBonus
      if specialEquiv > att then 0 else min 5 (att - specialEquiv)
    | .separateBudget =>
      min 5 (rawArmorAttunement cfg charLevel isSplit legendaryBonus)

/-- Total effective armor/shield equivalent, capped at `+10`. -/
def effectiveArmorTotalEquiv
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv : Nat) (itemBaseEnh : Nat := 0) (legendaryBonus : Nat := 0) : Nat :=
  let flat := effectiveArmorEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus
  if !cfg.useAbp then min 10 (flat + specialEquiv)
  else match cfg.specialAbilityTaxMode with
    | .noWeaponArmorAbp => min 10 (flat + specialEquiv)
    | .rawSubtract =>
      if specialEquiv > rawArmorAttunement cfg charLevel isSplit legendaryBonus then 0
      else min 10 (flat + specialEquiv)
    | .separateBudget => min 10 (flat + specialEquiv)

/-- Prowess ability enhancement allocation across all six PF1e abilities. -/
structure ProwessAllocation where
  str : Nat := 0
  dex : Nat := 0
  con : Nat := 0
  int : Nat := 0
  wis : Nat := 0
  cha : Nat := 0
  deriving Repr, DecidableEq

def physicalProwessSpent (p : ProwessAllocation) : Nat :=
  p.str + p.dex + p.con

def mentalProwessSpent (p : ProwessAllocation) : Nat :=
  p.int + p.wis + p.cha

/-- Legality predicate for Mental and Physical Prowess allocations under `AbpConfig`. -/
def prowessAllocationLegal (cfg : AbpConfig) (charLevel : Nat) (p : ProwessAllocation) : Bool :=
  if !cfg.useAbp then
    physicalProwessSpent p == 0 && mentalProwessSpent p == 0
  else
    let row := abpTable (resolveAbpEffectiveLevel cfg charLevel)
    let physOk :=
      p.str % 2 == 0 && p.dex % 2 == 0 && p.con % 2 == 0 &&
      p.str ≤ row.physicalProwessCap && p.dex ≤ row.physicalProwessCap && p.con ≤ row.physicalProwessCap &&
      physicalProwessSpent p ≤ 2 * row.physicalProwessSlots
    let mentOk :=
      p.int % 2 == 0 && p.wis % 2 == 0 && p.cha % 2 == 0 &&
      p.int ≤ row.mentalProwessCap && p.wis ≤ row.mentalProwessCap && p.cha ≤ row.mentalProwessCap &&
      mentalProwessSpent p ≤ 2 * row.mentalProwessSlots
    physOk && mentOk

/-- Gift-point cost of each canonical Unchained Legendary Gift (pure ASCII lowercased). -/
def legendaryGiftCost (giftId : String) : Nat :=
  match asciiLower giftId with
  | "legendary_twin_weapons" => 2
  | "legendary_ability"
  | "legendary_armor"
  | "legendary_weapon"
  | "legendary_shieldmaster"
  | "legendary_body"
  | "legendary_body_2"
  | "legendary_mind"
  | "legendary_mind_2" => 1
  | _ => 0

/-- True iff `giftId` is a recognized Pathfinder Unchained Legendary Gift. -/
def isKnownLegendaryGift (giftId : String) : Bool :=
  legendaryGiftCost giftId > 0

/-- Total Legendary Gift points spent across a list of chosen gift IDs. -/
def totalLegendaryGiftCost : List String → Nat
  | [] => 0
  | g :: rest => legendaryGiftCost g + totalLegendaryGiftCost rest

/-- Legality predicate for Legendary Gift selections under `AbpConfig` and `charLevel`. -/
def legendaryGiftsLegal (cfg : AbpConfig) (charLevel : Nat) (gifts : List String) : Bool :=
  if !cfg.useAbp then gifts.isEmpty
  else
    let eff := resolveAbpEffectiveLevel cfg charLevel
    gifts.all isKnownLegendaryGift &&
    totalLegendaryGiftCost gifts ≤ legendaryGiftBudget eff

/-- Inherent ability bonus granted by `count` picks of `legendary_ability`, clamped at `+5` (CRB p. 15/537). -/
def abpInherentBonus (count : Nat) : Nat :=
  min 5 count

/-- Synthetic `BonusEntry` list emitted by ABP passive tracks (empty when `useAbp = false`). -/
def abpPassiveBonusEntries (cfg : AbpConfig) (charLevel : Nat) : List BonusEntry :=
  if !cfg.useAbp then []
  else
    let row := abpTable (resolveAbpEffectiveLevel cfg charLevel)
    [ { target := .fort, source := "abp:resistance", btype := .resistance, value := (row.resistance : Int) }
    , { target := .ref, source := "abp:resistance", btype := .resistance, value := (row.resistance : Int) }
    , { target := .will, source := "abp:resistance", btype := .resistance, value := (row.resistance : Int) }
    , { target := .ac, source := "abp:deflection", btype := .deflection, value := (row.deflection : Int) }
    , { target := .ac, source := "abp:toughening", btype := .naturalArmorEnhancement, value := (row.toughening : Int) }
    ]

/-- Pointwise order on `AbpTableRow` across all 12 progression tracks. -/
def abpRowLe (a b : AbpTableRow) : Bool :=
  a.resistance ≤ b.resistance &&
  a.armorAttunementSingle ≤ b.armorAttunementSingle &&
  a.armorAttunementSplit ≤ b.armorAttunementSplit &&
  a.weaponAttunementSingle ≤ b.weaponAttunementSingle &&
  a.weaponAttunementSplit ≤ b.weaponAttunementSplit &&
  a.deflection ≤ b.deflection &&
  a.toughening ≤ b.toughening &&
  a.mentalProwessSlots ≤ b.mentalProwessSlots &&
  a.mentalProwessCap ≤ b.mentalProwessCap &&
  a.physicalProwessSlots ≤ b.physicalProwessSlots &&
  a.physicalProwessCap ≤ b.physicalProwessCap &&
  a.legendaryGiftsTotal ≤ b.legendaryGiftsTotal

/-! ### Machine-Checked ABP Theorems (Zero `sorry`) -/

/-- Provenance invariant: ABP citation remains `originalBookVerified = false` until printed verification. -/
theorem abp_citation_provenance_unverified :
    citeAbpOptional.originalBookVerified = false := by
  rfl

/-- Strict 1PP isolation: when `useAbp = false`, effective level is 0, applied row is `zeroAbpRow`,
    no synthetic bonus entries are emitted, and `BonusAlgebra.resolveLedger` has zero delta. -/
theorem abp_disabled_zero_delta
    (cfg : AbpConfig) (hOff : cfg.useAbp = false) (charLevel : Nat)
    (tgt : StatTarget) (base : List BonusEntry) :
    resolveAbpEffectiveLevel cfg charLevel = 0 ∧
    abpAppliedRow cfg charLevel = zeroAbpRow ∧
    abpPassiveBonusEntries cfg charLevel = [] ∧
    resolveLedger tgt (base ++ abpPassiveBonusEntries cfg charLevel) = resolveLedger tgt base := by
  simp [resolveAbpEffectiveLevel, abpAppliedRow, abpPassiveBonusEntries, hOff]

/-- Strict 1PP isolation on weapon and armor enhancement when `useAbp = false`. -/
theorem abp_disabled_preserves_1pp_equipment
    (cfg : AbpConfig) (hOff : cfg.useAbp = false) (charLevel : Nat)
    (isSplit : Bool) (specialEquiv itemBaseEnh legendaryBonus : Nat) :
    effectiveWeaponEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus = min 5 itemBaseEnh ∧
    effectiveArmorEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus = min 5 itemBaseEnh := by
  simp [effectiveWeaponEnhancement, effectiveArmorEnhancement, hOff]

/-- `noMagicItems = true` shifts effective level by `+2` for levels `1..20` (up to effective level 22). -/
theorem abp_no_magic_items_plus_two_levels
    (cfg : AbpConfig) (hOn : cfg.useAbp = true) (hNoMagic : cfg.noMagicItems = true)
    (lvl : Nat) (hlo : 1 ≤ lvl) (hhi : lvl ≤ 20) :
    resolveAbpEffectiveLevel cfg lvl = lvl + 2 := by
  unfold resolveAbpEffectiveLevel
  have hne : (lvl == 0) = false := beq_false_of_ne (by omega)
  simp [hOn, hNoMagic, hne]
  omega

/-- Adjacent-level monotonicity of `abpTable` across all 12 tracks for levels `0..21`. -/
private theorem abp_table_step_monotone :
    (List.range 22).all (fun lv => abpRowLe (abpTable lv) (abpTable (lv + 1))) = true := by
  decide

private theorem abpRowLe_trans {a b c : AbpTableRow}
    (hab : abpRowLe a b = true) (hbc : abpRowLe b c = true) :
    abpRowLe a c = true := by
  unfold abpRowLe at *
  simp only [Bool.and_eq_true, decide_eq_true_eq] at *
  omega

private theorem abpRowLe_refl (a : AbpTableRow) : abpRowLe a a = true := by
  unfold abpRowLe
  simp

private theorem abp_table_step_le (lv : Nat) (hlv : lv < 22) :
    abpRowLe (abpTable lv) (abpTable (lv + 1)) = true := by
  have hmem : lv ∈ List.range 22 := List.mem_range.mpr hlv
  have hall := List.all_eq_true.mp abp_table_step_monotone lv hmem
  exact hall

/-- Full monotonicity of Pathfinder Unchained Table 5-2 across every track for `1 ≤ l1 ≤ l2 ≤ 22`
    (subsuming standard levels `1..20` and `no_magic_items` levels `3..22`). -/
theorem abp_table_monotone_all_tracks (l1 l2 : Nat) (_h1 : 1 ≤ l1) (hle : l1 ≤ l2) (h2 : l2 ≤ 22) :
    abpRowLe (abpTable l1) (abpTable l2) = true := by
  have hstep : ∀ d : Nat, l1 + d ≤ 22 → abpRowLe (abpTable l1) (abpTable (l1 + d)) = true := by
    intro d
    induction d with
    | zero => intro _; exact abpRowLe_refl (abpTable l1)
    | succ k ih =>
        intro hk
        have ih' := ih (by omega)
        have hnxt := abp_table_step_le (l1 + k) (by omega)
        exact abpRowLe_trans ih' hnxt
  have heq : l1 + (l2 - l1) = l2 := by omega
  rw [← heq]
  exact hstep (l2 - l1) (by omega)

/-- Key Unchained Table 5-2 milestone witnesses across levels 1..22. -/
theorem abp_table_milestones_exact :
    (abpTable 3).resistance = 1 ∧
    (abpTable 4).armorAttunementSingle = 1 ∧
    (abpTable 4).weaponAttunementSingle = 1 ∧
    (abpTable 5).deflection = 1 ∧
    (abpTable 6).mentalProwessSlots = 1 ∧
    (abpTable 7).physicalProwessSlots = 1 ∧
    (abpTable 8).toughening = 1 ∧
    (abpTable 8).armorAttunementSplit = 1 ∧
    (abpTable 8).weaponAttunementSplit = 1 ∧
    (abpTable 9).weaponAttunementSingle = 2 ∧
    (abpTable 14).resistance = 5 ∧
    (abpTable 17).weaponAttunementSingle = 5 ∧
    (abpTable 17).weaponAttunementSplit = 4 ∧
    (abpTable 18).deflection = 5 ∧
    (abpTable 18).toughening = 5 ∧
    (abpTable 18).mentalProwessSlots = 5 ∧
    (abpTable 18).physicalProwessSlots = 5 ∧
    legendaryGiftBudget 18 = 0 ∧
    legendaryGiftBudget 19 = 3 ∧
    legendaryGiftBudget 20 = 8 ∧
    legendaryGiftBudget 21 = 10 ∧
    legendaryGiftBudget 22 = 12 := by
  decide

/-- `BonusAlgebra` join idempotence with Big Six items:
    combining ABP Resistance/Deflection/Toughening/Prowess/ArmorAttunement with an equal Big Six
    item bonus yields `v` (never `2 * v`), and Toughening (`naturalArmorEnhancement`) stacks with
    base `naturalArmor` while shadowing *Amulet of Natural Armor* / *Barkskin*. -/
theorem abp_big_six_join_idempotent
    (v baseNa : Int) (hv : v > 0) (hna : baseNa > 0) :
    resolveLedger .fort
      [ { target := .fort, source := "abp:resistance", btype := .resistance, value := v }
      , { target := .fort, source := "item:cloak_of_resistance", btype := .resistance, value := v } ] = v ∧
    resolveLedger .ac
      [ { target := .ac, source := "abp:deflection", btype := .deflection, value := v }
      , { target := .ac, source := "item:ring_of_protection", btype := .deflection, value := v } ] = v ∧
    resolveLedger .ac
      [ { target := .ac, source := "abp:toughening", btype := .naturalArmorEnhancement, value := v }
      , { target := .ac, source := "item:amulet_of_natural_armor", btype := .naturalArmorEnhancement, value := v } ] = v ∧
    resolveLedger .str
      [ { target := .str, source := "abp:physical_prowess", btype := .enhancement, value := v }
      , { target := .str, source := "item:belt_of_giant_strength", btype := .enhancement, value := v } ] = v ∧
    resolveLedger .ac
      [ { target := .ac, source := "abp:armor_attunement", btype := .armorEnhancement, value := v }
      , { target := .ac, source := "item:magic_armor", btype := .armorEnhancement, value := v } ] = v ∧
    resolveLedger .ac
      [ { target := .ac, source := "race:natural_armor", btype := .naturalArmor, value := baseNa }
      , { target := .ac, source := "abp:toughening", btype := .naturalArmorEnhancement, value := v } ] = v + baseNa := by
  refine ⟨?_, ?_, ?_, ?_, ?_, ?_⟩
  · exact typed_bonus_idempotent .fort .resistance rfl (by decide) "abp:resistance" "item:cloak_of_resistance" v hv
  · exact typed_bonus_idempotent .ac .deflection rfl (by decide) "abp:deflection" "item:ring_of_protection" v hv
  · exact typed_bonus_idempotent .ac .naturalArmorEnhancement rfl (by decide) "abp:toughening" "item:amulet_of_natural_armor" v hv
  · exact typed_bonus_idempotent .str .enhancement rfl (by decide) "abp:physical_prowess" "item:belt_of_giant_strength" v hv
  · exact typed_bonus_idempotent .ac .armorEnhancement rfl (by decide) "abp:armor_attunement" "item:magic_armor" v hv
  · exact natural_armor_and_enhancement_stack "race:natural_armor" "abp:toughening" baseNa v hna hv

/-- Prowess budget conservation: any legal `ProwessAllocation` never exceeds the level's physical
    or mental slot budgets or per-stat caps (and spends 0 when ABP is disabled). -/
theorem abp_prowess_budget_conserved
    (cfg : AbpConfig) (charLevel : Nat) (p : ProwessAllocation)
    (hLeg : prowessAllocationLegal cfg charLevel p = true) :
    physicalProwessSpent p ≤ 2 * (abpAppliedRow cfg charLevel).physicalProwessSlots ∧
    mentalProwessSpent p ≤ 2 * (abpAppliedRow cfg charLevel).mentalProwessSlots ∧
    p.str ≤ (abpAppliedRow cfg charLevel).physicalProwessCap ∧
    p.int ≤ (abpAppliedRow cfg charLevel).mentalProwessCap := by
  unfold prowessAllocationLegal abpAppliedRow at *
  cases hUse : cfg.useAbp
  · simp [hUse, zeroAbpRow] at hLeg ⊢
    unfold physicalProwessSpent mentalProwessSpent at hLeg ⊢
    omega
  · simp only [hUse, Bool.not_true, Bool.false_eq_true, ↓reduceIte, Bool.and_eq_true,
      decide_eq_true_eq] at hLeg
    cases cfg.specialAbilityTaxMode <;> simp <;> omega

/-- Legendary Gift budget conservation: any legal gift list uses only recognized gifts and never
    exceeds `legendaryGiftBudget (resolveAbpEffectiveLevel cfg charLevel)` (at most 12). -/
theorem abp_legendary_gift_budget_conserved
    (cfg : AbpConfig) (charLevel : Nat) (gifts : List String)
    (hLeg : legendaryGiftsLegal cfg charLevel gifts = true) :
    totalLegendaryGiftCost gifts ≤ legendaryGiftBudget (resolveAbpEffectiveLevel cfg charLevel) ∧
    totalLegendaryGiftCost gifts ≤ 12 := by
  unfold legendaryGiftsLegal at hLeg
  cases hUse : cfg.useAbp
  · simp only [hUse, Bool.not_false, ↓reduceIte] at hLeg
    cases gifts with
    | nil =>
        simp [totalLegendaryGiftCost, resolveAbpEffectiveLevel, hUse, legendaryGiftBudget]
    | cons _ _ =>
        simp at hLeg
  · simp only [hUse, Bool.not_true, Bool.false_eq_true, ↓reduceIte, Bool.and_eq_true,
      decide_eq_true_eq] at hLeg
    have hcap : legendaryGiftBudget (resolveAbpEffectiveLevel cfg charLevel) ≤ 12 := by
      unfold legendaryGiftBudget
      split <;> try omega
      split <;> omega
    exact ⟨hLeg.2, Nat.le_trans hLeg.2 hcap⟩

/-- Inherent `+5` clamp for `legendary_ability` (CRB p. 15, p. 537): both `abpInherentBonus` and
    `BonusAlgebra.resolveLedger` strictly cap inherent ability bonuses at `+5`. -/
theorem abp_legendary_ability_inherent_capped_at_five
    (count : Nat) (tgt : StatTarget) (hab : isAbilityTarget tgt = true) (v : Int) (hv : v > 0) :
    abpInherentBonus count ≤ 5 ∧
    resolveLedger tgt [{ target := tgt, source := "abp:legendary_ability", btype := .inherent, value := v }] ≤ 5 := by
  constructor
  · unfold abpInherentBonus; omega
  · exact inherent_ability_bonus_capped_at_five tgt hab "abp:legendary_ability" v hv

/-- Effective `+5` flat enhancement cap and `+10` total equivalent cap on all weapons and armor
    across every `AbpConfig` mode (`rawSubtract`, `separateBudget`, `noWeaponArmorAbp`, or disabled). -/
theorem abp_effective_weapon_and_armor_caps
    (cfg : AbpConfig) (charLevel : Nat) (isSplit : Bool)
    (specialEquiv itemBaseEnh legendaryBonus : Nat) :
    effectiveWeaponEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 5 ∧
    effectiveWeaponTotalEquiv cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 10 ∧
    effectiveArmorEnhancement cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 5 ∧
    effectiveArmorTotalEquiv cfg charLevel isSplit specialEquiv itemBaseEnh legendaryBonus ≤ 10 := by
  refine ⟨?_, ?_, ?_, ?_⟩
  · unfold effectiveWeaponEnhancement
    cases cfg.useAbp
    · simp; omega
    · cases cfg.specialAbilityTaxMode <;> simp <;> (try split) <;> omega
  · unfold effectiveWeaponTotalEquiv
    cases cfg.useAbp
    · simp; omega
    · cases cfg.specialAbilityTaxMode <;> simp <;> (try split) <;> omega
  · unfold effectiveArmorEnhancement
    cases cfg.useAbp
    · simp; omega
    · cases cfg.specialAbilityTaxMode <;> simp <;> (try split) <;> omega
  · unfold effectiveArmorTotalEquiv
    cases cfg.useAbp
    · simp; omega
    · cases cfg.specialAbilityTaxMode <;> simp <;> (try split) <;> omega

/-- Under `rawSubtract`, special abilities exceeding attunement suppress special abilities and drop
    effective flat enhancement to 0, whereas `separateBudget` preserves full flat attunement. -/
theorem abp_special_tax_mode_contrast :
    let rawCfg : AbpConfig := { useAbp := true, specialAbilityTaxMode := .rawSubtract }
    let sepCfg : AbpConfig := { useAbp := true, specialAbilityTaxMode := .separateBudget }
    effectiveWeaponEnhancement rawCfg 9 false 1 = 1 ∧
    effectiveWeaponEnhancement rawCfg 9 false 3 = 0 ∧
    weaponSpecialAbilitiesActive rawCfg 9 false 3 = false ∧
    effectiveWeaponEnhancement sepCfg 9 false 3 = 2 ∧
    weaponSpecialAbilitiesActive sepCfg 9 false 3 = true := by
  decide

/-- Community parity toggles: `twfFullParity` and `shieldFullParity` eliminate the `-1 / -1` split
    penalty at effective level >= 8, matching single-slot attunement. -/
theorem abp_community_parity_toggles_l8_plus :
    let rawCfg : AbpConfig := { useAbp := true }
    let twfCfg : AbpConfig := { useAbp := true, twfFullParity := true }
    let shdCfg : AbpConfig := { useAbp := true, shieldFullParity := true }
    effectiveWeaponEnhancement rawCfg 9 true 0 = 1 ∧
    effectiveWeaponEnhancement twfCfg 9 true 0 = 2 ∧
    effectiveArmorEnhancement rawCfg 9 true 0 = 1 ∧
    effectiveArmorEnhancement shdCfg 9 true 0 = 2 ∧
    effectiveWeaponEnhancement twfCfg 17 true 0 = 5 ∧
    effectiveArmorEnhancement shdCfg 17 true 0 = 5 := by
  decide

end PF1e
