import PF1e.Citations
import PF1e.RuleOverride

namespace PF1e

/-! # Tier 2: Dependent-Unit Lifecycles, Templates, Maneuvers, UMRs & 4-PC Party Shapley Algebra

Machine-checked formalization of Tier 2 cross-class architectural laws (`0 sorryAx`):
1. Dependent-unit KO lifecycle split (Eidolon banishes on owner KO vs Animal Companion/Familiar/Cohort persistence).
2. Share Spells target-legality gate (`CRB` p. 50).
3. Hunter Tactics / Pack Flanking + Outflank adjacency & shared-feat gate (`ACG` pp. 27, 153).
4. Necromancy `Animate Dead` 4xCL HD control pool (`CRB` p. 241).
5. Bestiary 1 pp. 294-295 `Celestial` / `Fiendish` HD-breakpoint monotonicity.
6. Combat Maneuver `1 + margin / 5` scaling (`CRB` pp. 198-201) & `Freedom of Movement` Grab/Swallow Whole override.
7. Exact 4-Player Party Shapley Efficiency (`φ1 + φ2 + φ3 + φ4 = v(1234) - v(∅)`) & Force-Multiplier Synergy!
-/

inductive DependentKind where
  | eidolon | animalCompanion | familiar | mount | cohort | summon | undead
  deriving Repr, DecidableEq

/-- PZO1131 p. 25 vs CRB pp. 50-53: ONLY Eidolons immediately banish when their owner falls unconscious/KO. -/
def banishesOnOwnerKO : DependentKind → Bool
  | .eidolon => true
  | _ => false

theorem dependent_ko_lifecycle_split :
    banishesOnOwnerKO .eidolon = true ∧
    banishesOnOwnerKO .animalCompanion = false ∧
    banishesOnOwnerKO .familiar = false ∧
    banishesOnOwnerKO .cohort = false ∧
    banishesOnOwnerKO .undead = false := by
  decide

/-- CRB p. 50 Share Spells target legality gate for a 'Target: You' buff. -/
def shareSpellsLegal (casterId targetId ownerId : Nat) (hasShareSpells inTouchRange : Bool) : Bool :=
  (casterId == targetId) || (ownerId == casterId && hasShareSpells && inTouchRange)

/-- Round-2 hardening (CRB p. 50 / APG p. 55): Share Spells requires the target to be an eligible
    bonded dependent (eidolon, animal companion, familiar, or mount) whose owner matches `casterId`. -/
def isShareSpellsEligibleKind : DependentKind → Bool
  | .eidolon | .animalCompanion | .familiar | .mount => true
  | .cohort | .summon | .undead => false

def shareSpellsOwnedLegal
    (casterId targetId targetOwnerId : Nat)
    (depKind : DependentKind)
    (hasShareSpells inTouchRange : Bool) : Bool :=
  (casterId == targetId) ||
  (targetOwnerId == casterId && isShareSpellsEligibleKind depKind && hasShareSpells && inTouchRange)

theorem share_spells_rejects_unrelated_creature :
    shareSpellsOwnedLegal 1 2 99 .animalCompanion true true = false ∧
    shareSpellsOwnedLegal 1 2 1 .cohort true true = false ∧
    shareSpellsOwnedLegal 1 2 1 .summon true true = false ∧
    shareSpellsOwnedLegal 1 2 1 .animalCompanion true true = true ∧
    shareSpellsOwnedLegal 1 2 1 .familiar true true = true := by
  decide

/-- Round-4 hardening: Registered dependent record binding target identity to its authoritative owner and kind. -/
structure DependentRecord where
  targetId : Nat
  ownerId : Nat
  kind : DependentKind
  deriving Repr, DecidableEq

def shareSpellsRegisteredLegal
    (dependents : List DependentRecord)
    (casterId targetId : Nat)
    (hasShareSpells inTouchRange : Bool) : Bool :=
  (casterId == targetId) ||
  (hasShareSpells && inTouchRange &&
    dependents.any fun d =>
      d.targetId == targetId && d.ownerId == casterId && isShareSpellsEligibleKind d.kind)

theorem share_spells_requires_registered_bonded_dependent :
    let deps : List DependentRecord :=
      [ { targetId := 2, ownerId := 1, kind := .animalCompanion }
      , { targetId := 3, ownerId := 9, kind := .familiar }
      , { targetId := 4, ownerId := 1, kind := .summon }
      ]
    shareSpellsRegisteredLegal deps 1 2 true true = true ∧
    shareSpellsRegisteredLegal deps 1 3 true true = false ∧
    shareSpellsRegisteredLegal deps 1 4 true true = false ∧
    shareSpellsRegisteredLegal deps 1 99 true true = false := by
  decide

theorem share_spells_requires_linked_dependent
    (casterId targetId ownerId : Nat) (hdiff : casterId ≠ targetId) :
    shareSpellsLegal casterId targetId ownerId false true = false ∧
    shareSpellsLegal casterId targetId ownerId true false = false ∧
    (ownerId = casterId → shareSpellsLegal casterId targetId ownerId true true = true) := by
  have hne : (casterId == targetId) = false := beq_false_of_ne hdiff
  refine ⟨by simp [shareSpellsLegal, hne], by simp [shareSpellsLegal, hne], ?_⟩
  intro hown
  simp [shareSpellsLegal, hne, hown]

/-- ACG pp. 27, 153: Pack Flanking + Outflank grants +4 flank attack ONLY when both share the feats,
    are adjacent (or standard flanking holds), and both threaten the target. -/
def teamworkFlankAttackBonus (stdFlank adjacent bothThreaten hasPackFlank hasOutflank : Bool) : Nat :=
  let effFlank := stdFlank || (adjacent && bothThreaten && hasPackFlank)
  if effFlank then (if hasOutflank then 4 else 2) else 0

theorem pack_flanking_outflank_bonus :
    teamworkFlankAttackBonus false true true true true = 4 ∧
    teamworkFlankAttackBonus false false true true true = 0 ∧
    teamworkFlankAttackBonus false true true false true = 0 ∧
    teamworkFlankAttackBonus true false false false false = 2 := by
  decide

/-- CRB p. 241: Animate Dead total HD cap (4 * CL) and single-cast cap (2 * CL, or 4 * CL in Desecrate). -/
def animateDeadLegal (cl usedHd newHd : Nat) (desecrate : Bool) : Bool :=
  let singleCap := (if desecrate then 4 else 2) * cl
  let totalCap := 4 * cl
  (newHd ≤ singleCap) && (usedHd + newHd ≤ totalCap)

theorem animate_dead_hd_pool_cap (cl usedHd newHd : Nat) (desecrate : Bool)
    (h : animateDeadLegal cl usedHd newHd desecrate = true) :
    usedHd + newHd ≤ 4 * cl := by
  unfold animateDeadLegal at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact h.2

/-- Round-2 hardening (CRB pp. 241, 260): Animate Dead (`4 * CL`) and Command Undead / Create Undead
    control pools are accounted separately and never share or overflow into each other. -/
def necromancySeparatePoolsLegal
    (cl animateUsedHd animateNewHd separatePoolUsedHd separatePoolCap : Nat)
    (desecrate : Bool) : Bool :=
  animateDeadLegal cl animateUsedHd animateNewHd desecrate &&
  (separatePoolUsedHd ≤ separatePoolCap)

theorem animate_dead_and_create_undead_pools_independent
    (cl aUsed aNew sUsed sCap : Nat) (desecrate : Bool) :
    (necromancySeparatePoolsLegal cl aUsed aNew sUsed sCap desecrate = true →
      aUsed + aNew ≤ 4 * cl ∧ sUsed ≤ sCap) ∧
    necromancySeparatePoolsLegal 10 36 8 4 10 true = false ∧
    necromancySeparatePoolsLegal 10 36 4 10 10 false = true := by
  refine ⟨?_, by decide, by decide⟩
  intro h
  unfold necromancySeparatePoolsLegal animateDeadLegal at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  exact ⟨h.1.2, h.2⟩

/-- Bestiary 1 pp. 294-295: Celestial / Fiendish template DR & Energy Resistance by actual HD. -/
def templateDR (hd : Nat) : Nat :=
  if hd ≤ 4 then 0 else if hd ≤ 10 then 5 else 10

def templateEnergyResist (hd : Nat) : Nat :=
  if hd ≤ 4 then 5 else if hd ≤ 10 then 10 else 15

theorem celestial_fiendish_dr_monotone (hd1 hd2 : Nat) (hle : hd1 ≤ hd2) :
    templateDR hd1 ≤ templateDR hd2 := by
  by_cases h1 : hd1 ≤ 4 <;> by_cases h2 : hd1 ≤ 10 <;> by_cases h3 : hd2 ≤ 4 <;> by_cases h4 : hd2 ≤ 10 <;>
    simp [templateDR, h1, h2, h3, h4] <;> omega

theorem celestial_fiendish_resist_monotone (hd1 hd2 : Nat) (hle : hd1 ≤ hd2) :
    templateEnergyResist hd1 ≤ templateEnergyResist hd2 := by
  by_cases h1 : hd1 ≤ 4 <;> by_cases h2 : hd1 ≤ 10 <;> by_cases h3 : hd2 ≤ 4 <;> by_cases h4 : hd2 ≤ 10 <;>
    simp [templateEnergyResist, h1, h2, h3, h4] <;> omega

/-- CRB pp. 198-201: Bull Rush squares & Dirty Trick duration scale as `1 + margin / 5` on success. -/
def maneuverMarginSteps (margin : Int) : Int :=
  if margin < 0 then 0 else 1 + margin / 5

theorem maneuver_margin_scaling_exact :
    maneuverMarginSteps (-1) = 0 ∧
    maneuverMarginSteps 0 = 1 ∧
    maneuverMarginSteps 4 = 1 ∧
    maneuverMarginSteps 5 = 2 ∧
    maneuverMarginSteps 10 = 3 := by
  decide

/-- Tier 0 + Tier 2.2: Freedom of Movement overrides Grab, Constrict, and Swallow Whole grappled lockouts. -/
theorem fom_blocks_grab_and_swallow_whole :
    resolveRules
      [ { ruleId := "UMR_GRAB_CONSTRICT", tier := .coreGeneral, applies := true, value := true }
      , { ruleId := "CRB_FOM_IMMUNITY", tier := .featOrSpellException, applies := true, value := false } ]
      = .resolved .featOrSpellException false := by
  decide

/-! ### Exact 4-Player Party Shapley Algebra (Scaled by 24 for Exact Integer Arithmetic) -/

/-- Exact 24x-scaled Shapley values for all 4 slots of a 4-PC PF1e party across all 16 coalitions.
    Weights for player `i` joining coalition `S` of size `|S|`:
      `|S|=0` -> 6 (= 0!*3!), `|S|=1` -> 2 (= 1!*2!), `|S|=2` -> 2 (= 2!*1!), `|S|=3` -> 6 (= 3!*0!). -/
def shapley4_scaled24
    (v0 v1 v2 v3 v4
     v12 v13 v14 v23 v24 v34
     v123 v124 v134 v234
     v1234 : Int) : Int × Int × Int × Int :=
  let phi1 := 6 * (v1 - v0) + 2 * (v12 - v2) + 2 * (v13 - v3) + 2 * (v14 - v4)
            + 2 * (v123 - v23) + 2 * (v124 - v24) + 2 * (v134 - v34) + 6 * (v1234 - v234)
  let phi2 := 6 * (v2 - v0) + 2 * (v12 - v1) + 2 * (v23 - v3) + 2 * (v24 - v4)
            + 2 * (v123 - v13) + 2 * (v124 - v14) + 2 * (v234 - v34) + 6 * (v1234 - v134)
  let phi3 := 6 * (v3 - v0) + 2 * (v13 - v1) + 2 * (v23 - v2) + 2 * (v34 - v4)
            + 2 * (v123 - v12) + 2 * (v134 - v14) + 2 * (v234 - v24) + 6 * (v1234 - v124)
  let phi4 := 6 * (v4 - v0) + 2 * (v14 - v1) + 2 * (v24 - v2) + 2 * (v34 - v3)
            + 2 * (v124 - v12) + 2 * (v134 - v13) + 2 * (v234 - v23) + 6 * (v1234 - v123)
  (phi1, phi2, phi3, phi4)

/-- Exact 4-PC Party Shapley Efficiency: φ1 + φ2 + φ3 + φ4 = v(1234) - v(∅) identically! -/
theorem shapley4_efficiency
    (v0 v1 v2 v3 v4 v12 v13 v14 v23 v24 v34 v123 v124 v134 v234 v1234 : Int) :
    let (p1, p2, p3, p4) := shapley4_scaled24 v0 v1 v2 v3 v4 v12 v13 v14 v23 v24 v34 v123 v124 v134 v234 v1234
    p1 + p2 + p3 + p4 = 24 * (v1234 - v0) := by
  simp only [shapley4_scaled24]
  omega

/-- Party Force-Multiplier Interaction: Total 4-PC party utility decomposes EXACTLY into the sum
    of isolated solo slot utilities plus net party synergy (`I_party`). -/
theorem party_force_multiplier_superadditivity
    (v1 v2 v3 v4 v1234 : Int)
    (hsuper : v1234 > v1 + v2 + v3 + v4) :
    let partySynergy := v1234 - (v1 + v2 + v3 + v4)
    partySynergy > 0 ∧ v1 + v2 + v3 + v4 + partySynergy = v1234 := by
  dsimp only
  omega

end PF1e
