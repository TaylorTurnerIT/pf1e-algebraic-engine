import PF1e.Citations
import PF1e.BonusAlgebra
import PF1e.CharacterLegality
import PF1e.CombatRules
import PF1e.Tier3Systems
import PF1e.Tier4Systems

namespace PF1e

/-! # PF1e Cross-Rule Overlap & Edge-Case Laws (10 Formal Laws, Zero `sorry`)

Machine-checked Lean 4 theorems formalizing 10 high-risk PF1e 1PP RAW overlap laws:
  (a) Energy Vulnerability (+50%) strictly before Energy Resistance
  (b) Paizo June 2013 FAQ Cha stacking + same-source collapse across ALL bonus types
  (c) Kineticist unhealable Burn floor + Temp-HP inclusion in nonlethal KO
  (d) Diehard / Hard-to-Kill (`-2*Con` + auto-stabilize) / Regeneration death lattice
  (e) `Ex` healing (Fast Healing / Regeneration) preserves active bleed vs magical / DC 15 Heal
  (f) Antipaladin `Aura of Cowardice` strips fear immunity only, preserving mind-affecting immunity
  (g) `Dirge of Doom` asymmetric fear escalation
  (h) Unchained Eidolon half-size stat scaling & Synthesist multiclass BAB preservation
  (i) Kineticist L11+ Supercharge (`full_plus_move = 5`) & Internal Buffer `<= 1` per wild talent
  (j) Spontaneous `Quicken + non-Quicken` standard-action cast resolves to swift action
-/

/-! ### Law (a): Energy Vulnerability (+50%) Strictly Before Energy Resistance -/

/-- Bestiary p. 305 & CRB p. 563: Vulnerability adds +50% damage BEFORE Energy Resistance subtracts. -/
def energyDamageVulnBeforeER (raw er : Nat) (vulnerable : Bool) : Nat :=
  let afterVuln := if vulnerable then (raw * 3) / 2 else raw
  afterVuln - er

/-- Signed integer form `max(0, (raw * 3) / 2 - er)` when vulnerable. -/
def energyDamageVulnBeforeERInt (raw er : Nat) (vulnerable : Bool) : Int :=
  let afterVuln : Int := if vulnerable then ((raw : Int) * 3) / 2 else (raw : Int)
  max 0 (afterVuln - (er : Int))

/-- Buggy ER-first model (incorrectly applies Energy Resistance before Vulnerability). -/
def buggyEnergyDamageERFirst (raw er : Nat) (vulnerable : Bool) : Nat :=
  let afterEr := raw - er
  if vulnerable then (afterEr * 3) / 2 else afterEr

/-- Law (a.1): Vulnerability-first matches `max(0, (raw * 3) / 2 - er)` and always dominates ER-first. -/
theorem law_a_vuln_before_er_dominates_er_first (raw er : Nat) :
    energyDamageVulnBeforeER raw er true = (raw * 3) / 2 - er ∧
    (energyDamageVulnBeforeER raw er true : Int) = energyDamageVulnBeforeERInt raw er true ∧
    buggyEnergyDamageERFirst raw er true ≤ energyDamageVulnBeforeER raw er true := by
  unfold energyDamageVulnBeforeER energyDamageVulnBeforeERInt buggyEnergyDamageERFirst
  dsimp only
  simp only [↓reduceIte]
  refine ⟨trivial, ?_, ?_⟩ <;> omega

/-- Law (a.2): Concrete counterexample separation from ER-first (`raw=10, er=10 -> 5 != 0`;
    `raw=20, er=10 -> 20 != 15`). -/
theorem law_a_vuln_before_er_counterexamples :
    energyDamageVulnBeforeER 10 10 true = 5 ∧
    buggyEnergyDamageERFirst 10 10 true = 0 ∧
    energyDamageVulnBeforeER 10 10 true ≠ buggyEnergyDamageERFirst 10 10 true ∧
    energyDamageVulnBeforeER 20 10 true = 20 ∧
    buggyEnergyDamageERFirst 20 10 true = 15 ∧
    energyDamageVulnBeforeER 20 10 true ≠ buggyEnergyDamageERFirst 20 10 true := by
  decide

/-! ### Law (b): Paizo June 2013 FAQ Cha Stacking + Same-Source Collapse Across ALL Bonus Types -/

/-- Collapse same-source positive bonuses across ALL 23 bonus types before ledger resolution
    (CRB p. 208: bonuses from the same named source never stack, regardless of bonus type). -/
def collapseSameSourceAllTypes (tgt : StatTarget) (entries : List BonusEntry) : List BonusEntry :=
  let rec go (seen : List (String × BonusEntry)) : List BonusEntry → List (String × BonusEntry)
    | [] => seen
    | e :: rest =>
        if e.target == tgt && e.value > 0 then
          let rec upsert : List (String × BonusEntry) → List (String × BonusEntry)
            | [] => [(e.source, e)]
            | (s, prev) :: tl =>
                if s = e.source then
                  let winner := if clampEntryValue e > clampEntryValue prev then e else prev
                  (s, winner) :: tl
                else (s, prev) :: upsert tl
          go (upsert seen) rest
        else go seen rest
  (go [] entries).map Prod.snd

/-- Law (b.1): Paizo June 2013 FAQ (#v5748eaic9sgk) — Deflection Cha + Untyped Cha stacks legally,
    while Untyped Cha + Untyped Cha collapses to max (never sums). -/
theorem law_b_cha_faq_deflection_stacks_untyped_collapses
    (tgt : StatTarget) (s1 s2 : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s1, derivation := .typedFromAbility "cha", btype := .deflection, value := a }
      , { target := tgt, source := s2, derivation := .untypedAbilityMod "cha", btype := .untyped, value := b } ] = b + a ∧
    resolveLedger tgt
      [ { target := tgt, source := s1, derivation := .untypedAbilityMod "cha", btype := .untyped, value := a }
      , { target := tgt, source := s2, derivation := .untypedAbilityMod "cha", btype := .untyped, value := b } ] = max b a :=
  ⟨ deflection_cha_and_untyped_cha_stack tgt s1 s2 "cha" a b ha hb
  , same_ability_untyped_never_stacks tgt s1 s2 "cha" a b ha hb ⟩

/-- Law (b.2): Same-source `dodge + untyped` collapses directly inside `BonusAlgebra.resolveLedger` to `max b a`,
    never `a + b`. -/
theorem law_b_same_source_dodge_and_untyped_collapses_in_ledger
    (tgt : StatTarget) (s : String) (a b : Int) (ha : a > 0) (hb : b > 0) :
    resolveLedger tgt
      [ { target := tgt, source := s, btype := .dodge, value := a }
      , { target := tgt, source := s, btype := .untyped, value := b } ] = max b a ∧
    resolveLedger tgt
      [ { target := tgt, source := s, btype := .dodge, value := a }
      , { target := tgt, source := s, btype := .untyped, value := b } ] < a + b := by
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have han : ¬ a < 0 := by omega
  have hbn : ¬ b < 0 := by omega
  have hEq :
      resolveLedger tgt
        [ { target := tgt, source := s, btype := .dodge, value := a }
        , { target := tgt, source := s, btype := .untyped, value := b } ] = max b a := by
    simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
          collapseStackSources, sumPenaltiesFor, negativeBucketsFor, clampEntryValue,
          stacksWithSameType, entryOptAbility, mergeStackSource, mergeOptAbility,
          pickStackBonusType, ha0, hb0, han, hbn, insertMax, insertCombine, sumValues]
  exact ⟨hEq, by omega⟩

/-- Law (b.3): Universal same-source collapse across ALL 23 `BonusType` pairs (even mixed typed + untyped
    like `morale + untyped` or `dodge + untyped`): two positive entries from the same source collapse to
    a single entry carrying `max (clampEntryValue e1) (clampEntryValue e2)`. -/
theorem law_b_same_source_collapse_all_bonus_types
    (tgt : StatTarget) (s : String) (t1 t2 : BonusType) (a b : Int) (ha : a > 0) (hb : b > 0) :
    let e1 : BonusEntry := { target := tgt, source := s, btype := t1, value := a }
    let e2 : BonusEntry := { target := tgt, source := s, btype := t2, value := b }
    (collapseSameSourceAllTypes tgt [e1, e2]).length = 1 ∧
    resolveLedger tgt (collapseSameSourceAllTypes tgt [e1, e2]) =
      max (clampEntryValue e1) (clampEntryValue e2) := by
  dsimp only
  have ha0 : 0 < a := ha
  have hb0 : 0 < b := hb
  have hSingle : ∀ (t : BonusType) (v : Int), 0 < v →
      resolveLedger tgt [{ target := tgt, source := s, btype := t, value := v }] =
        clampEntryValue { target := tgt, source := s, btype := t, value := v } := by
    intro t v hv
    have hvn : ¬ v < 0 := by omega
    cases hst : stacksWithSameType t
    · simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
            collapseStackSources, sumPenaltiesFor, negativeBucketsFor,
            hst, hv, hvn, insertMax, insertCombine, sumValues]
    · simp [resolveLedger, positiveBucketsFor, nonStackBucketsFor, stackSourceBucketsFor,
            collapseStackSources, sumPenaltiesFor, negativeBucketsFor,
            hst, entryOptAbility, hv, hvn, insertMax, insertCombine, sumValues]
  simp only [collapseSameSourceAllTypes, collapseSameSourceAllTypes.go, collapseSameSourceAllTypes.go.upsert,
             beq_self_eq_true, ha0, hb0, decide_true, Bool.and_self, ↓reduceIte, List.map]
  split
  · rename_i hgt
    refine ⟨rfl, ?_⟩
    rw [hSingle t2 b hb0]
    omega
  · rename_i hle
    refine ⟨rfl, ?_⟩
    rw [hSingle t1 a ha0]
    omega

/-! ### Law (c): Kineticist Unhealable Burn Floor + Temp-HP Inclusion in Nonlethal KO -/

/-- Occult Adventures p. 10: Non-rest healing reduces nonlethal damage, NEVER below `burn * charLevel`. -/
def nonlethalAfterNonRestHealing (nlBefore healAmount burn charLevel : Nat) : Nat :=
  max (burn * charLevel) (nlBefore - healAmount)

/-- CRB p. 191: Nonlethal KO occurs iff total nonlethal damage strictly exceeds `currentHp + tempHp`. -/
def isNonlethalKO (nlTotal currentHp tempHp : Nat) : Bool :=
  nlTotal > currentHp + tempHp

/-- CRB p. 191: Nonlethal staggered occurs when total nonlethal damage equals `currentHp + tempHp`. -/
def isNonlethalStaggered (nlTotal currentHp tempHp : Nat) : Bool :=
  nlTotal == currentHp + tempHp

/-- Law (c.1): Kineticist unhealable Burn floor holds for EVERY non-rest healing amount and matches
    `kineticistNonlethalByCharLevel`. -/
theorem law_c_kineticist_unhealable_burn_floor
    (nlBefore healAmount burn charLevel kinLevel : Nat) :
    nonlethalAfterNonRestHealing nlBefore healAmount burn charLevel ≥ burn * charLevel ∧
    burn * charLevel = kineticistNonlethalByCharLevel charLevel kinLevel burn := by
  unfold nonlethalAfterNonRestHealing kineticistNonlethalByCharLevel
  exact ⟨by omega, Nat.mul_comm burn charLevel⟩

/-- Law (c.2): Temp-HP is included in the nonlethal KO threshold (`ko <-> nl_total > current_hp + temp_hp`),
    preventing false KO when `currentHp < nlTotal <= currentHp + tempHp`. -/
theorem law_c_temp_hp_nonlethal_ko_iff (nlTotal currentHp tempHp : Nat) :
    (isNonlethalKO nlTotal currentHp tempHp = true ↔ nlTotal > currentHp + tempHp) ∧
    isNonlethalKO 25 20 10 = false ∧
    isNonlethalStaggered 30 20 10 = true ∧
    isNonlethalKO 31 20 10 = true := by
  refine ⟨?_, by decide, by decide, by decide⟩
  unfold isNonlethalKO
  simp

/-! ### Law (d): Diehard / Hard-to-Kill / Regeneration Death Lattice -/

/-- Character consciousness/death status lattice (CRB p. 190, p. 121; MA p. 11; Bestiary p. 303). -/
inductive LifeStatus where
  | conscious
  | disabled
  | staggeredDiehard
  | stableUnconscious
  | dying
  | dead
  deriving Repr, DecidableEq, BEq

/-- Signed negative-HP death threshold: `-Con` standard, `-2*Con` with Mythic Hard to Kill. -/
def signedDeathThreshold (conScore : Nat) (hasHardToKill : Bool) : Int :=
  if hasHardToKill then -(mythicDeathThreshold conScore : Int)
  else -(standardDeathThreshold conScore : Int)

/-- Combined Diehard / Hard-to-Kill / Regeneration survival lattice resolver. -/
def resolveDeathLattice
    (hp : Int) (conScore : Nat)
    (hasDiehard hasHardToKill hasRegen regenSuppressed isStable : Bool) : LifeStatus :=
  if hp > 0 then .conscious
  else if hp == 0 then .disabled
  else
    let regenActive := hasRegen && !regenSuppressed
    let thresh := signedDeathThreshold conScore hasHardToKill
    if hp ≤ thresh && !regenActive then .dead
    else if hasDiehard then .staggeredDiehard
    else if hasHardToKill || isStable || regenActive then .stableUnconscious
    else .dying

/-- Law (d.1): Unsuppressed Regeneration ALWAYS prevents lethal HP death for ANY negative HP. -/
theorem law_d_unsuppressed_regeneration_overrides_death
    (hp : Int) (conScore : Nat) (hasDiehard hasHardToKill isStable : Bool) :
    resolveDeathLattice hp conScore hasDiehard hasHardToKill true false isStable ≠ .dead := by
  unfold resolveDeathLattice
  split
  · decide
  · split
    · decide
    · dsimp only
      simp only [Bool.not_false, Bool.and_true, Bool.not_true, Bool.and_false,
                 Bool.false_eq_true, ↓reduceIte, Bool.or_true]
      cases hasDiehard <;> decide

/-- Law (d.2): Hard to Kill extends the death threshold to `-2*Con` and auto-stabilizes (never `.dying`),
    while Diehard keeps negative-HP characters above threshold in `.staggeredDiehard`, and suppressed
    Regeneration allows death at `hp <= threshold`. -/
theorem law_d_hard_to_kill_diehard_and_suppressed_regen
    (conScore : Nat) (hcon : conScore > 0) :
    resolveDeathLattice (-(conScore : Int)) conScore false false false false false = .dead ∧
    resolveDeathLattice (-(conScore : Int)) conScore false true false false false = .stableUnconscious ∧
    resolveDeathLattice (-(conScore : Int)) conScore true true false false false = .staggeredDiehard ∧
    resolveDeathLattice (-2 * (conScore : Int)) conScore true true false false false = .dead ∧
    resolveDeathLattice (-2 * (conScore : Int)) conScore true true true true false = .dead ∧
    resolveDeathLattice (-2 * (conScore : Int)) conScore true true true false false = .staggeredDiehard := by
  have h2 : (-(conScore : Int) == 0) = false := by simp; omega
  have h3 : ¬ (-2 * (conScore : Int) > 0) := by omega
  have h4 : (-2 * (conScore : Int) == 0) = false := by simp; omega
  have h5 : ¬ (-(conScore : Int) ≤ -(2 * (conScore : Int))) := by omega
  have h6 : -2 * (conScore : Int) ≤ -(2 * (conScore : Int)) := by omega
  unfold resolveDeathLattice signedDeathThreshold standardDeathThreshold mythicDeathThreshold
  simp [h2, h3, h4, h5, h6]

/-- Law (d.3): With Hard to Kill active, a character NEVER enters `.dying` at any HP. -/
theorem law_d_hard_to_kill_auto_stabilizes
    (hp : Int) (conScore : Nat) (hasDiehard hasRegen regenSuppressed isStable : Bool) :
    resolveDeathLattice hp conScore hasDiehard true hasRegen regenSuppressed isStable ≠ .dying := by
  unfold resolveDeathLattice
  split
  · decide
  · split
    · decide
    · dsimp only
      split
      · decide
      · split
        · decide
        · simp

/-! ### Law (e): `Ex` Healing Preserves Active Bleed vs Magical Healing / DC 15 Heal -/

/-- Healing modalities interacting with ongoing bleed damage (Bestiary p. 298 Bleed UMR; CRB p. 565). -/
inductive BleedHealingMethod where
  | fastHealingEx
  | regenerationEx
  | magicalHealing
  | healCheck (checkResult : Nat)
  deriving Repr, DecidableEq

def stopsBleed : BleedHealingMethod → Bool
  | .fastHealingEx => false
  | .regenerationEx => false
  | .magicalHealing => true
  | .healCheck r => r ≥ 15

def bleedActiveAfter (bleedActive : Bool) (method : BleedHealingMethod) : Bool :=
  bleedActive && !stopsBleed method

/-- Law (e): Fast Healing (Ex) and Regeneration (Ex) preserve active bleed; magical healing always stops
    bleed; Heal skill check stops bleed iff `checkResult >= 15`. -/
theorem law_e_ex_healing_preserves_bleed_magic_and_dc15_stop (r : Nat) :
    bleedActiveAfter true .fastHealingEx = true ∧
    bleedActiveAfter true .regenerationEx = true ∧
    bleedActiveAfter true .magicalHealing = false ∧
    (bleedActiveAfter true (.healCheck r) = false ↔ r ≥ 15) ∧
    bleedActiveAfter true (.healCheck 14) = true ∧
    bleedActiveAfter true (.healCheck 15) = false := by
  refine ⟨by decide, by decide, by decide, ?_, by decide, by decide⟩
  unfold bleedActiveAfter stopsBleed
  simp

/-! ### Law (f): Antipaladin `Aura of Cowardice` Strips Fear Immunity Only -/

/-- Creature immunity classes relevant to Antipaladin Aura of Cowardice (APG p. 120; Paizo FAQ). -/
inductive CowardiceCreatureType where
  | humanoid
  | paladinWithAuraOfCourage
  | undead
  | construct
  | ooze
  | plant
  | mindlessVermin
  deriving Repr, DecidableEq, BEq

def hasBaseFearImmunity : CowardiceCreatureType → Bool
  | .humanoid => false
  | _ => true

def hasMindAffectingImmunity : CowardiceCreatureType → Bool
  | .humanoid | .paladinWithAuraOfCourage => false
  | .undead | .construct | .ooze | .plant | .mindlessVermin => true

def effectiveFearImmunity (ct : CowardiceCreatureType) (inAuraOfCowardice : Bool) : Bool :=
  if inAuraOfCowardice then false else hasBaseFearImmunity ct

def effectiveMindAffectingImmunity (ct : CowardiceCreatureType) (_inAuraOfCowardice : Bool) : Bool :=
  hasMindAffectingImmunity ct

def creatureAffectedByFearEffect
    (ct : CowardiceCreatureType) (inAuraOfCowardice isMindAffecting : Bool) : Bool :=
  !effectiveFearImmunity ct inAuraOfCowardice &&
  !(isMindAffecting && effectiveMindAffectingImmunity ct inAuraOfCowardice)

/-- Law (f): Aura of Cowardice strips fear immunity universally (including Paladin Aura of Courage),
    while preserving mind-affecting immunity on Undead, Construct, Ooze, Plant, and Mindless Vermin. -/
theorem law_f_aura_of_cowardice_strips_fear_preserves_mind_affecting
    (ct : CowardiceCreatureType) :
    effectiveFearImmunity ct true = false ∧
    effectiveMindAffectingImmunity ct true = hasMindAffectingImmunity ct ∧
    creatureAffectedByFearEffect .paladinWithAuraOfCourage false true = false ∧
    creatureAffectedByFearEffect .paladinWithAuraOfCourage true true = true ∧
    creatureAffectedByFearEffect .undead true true = false ∧
    creatureAffectedByFearEffect .construct true true = false ∧
    creatureAffectedByFearEffect .ooze true true = false ∧
    creatureAffectedByFearEffect .plant true true = false ∧
    creatureAffectedByFearEffect .mindlessVermin true true = false ∧
    (hasMindAffectingImmunity ct = true → creatureAffectedByFearEffect ct true false = true) := by
  refine ⟨by cases ct <;> rfl, rfl, by decide, by decide, by decide, by decide, by decide, by decide, by decide, ?_⟩
  cases ct <;> decide

/-! ### Law (g): `Dirge of Doom` Asymmetric Fear Escalation -/

/-- Fear source distinguishing Bard's `Dirge of Doom` (CRB p. 37: cannot cause frightened/panicked)
    from standard escalating fear sources. -/
inductive FearSource where
  | dirgeOfDoom
  | escalating (level : FearLevel)
  deriving Repr, DecidableEq, BEq

def applyFearSource (current : FearLevel) : FearSource → FearLevel
  | .dirgeOfDoom => if current == .none then .shaken else current
  | .escalating lvl => escalateFear current lvl

def applyFearSequence (start : FearLevel) (sources : List FearSource) : FearLevel :=
  sources.foldl applyFearSource start

/-- Law (g.1): Asymmetric Dirge of Doom escalation (`Dirge + escalating shaken -> frightened`,
    `escalating shaken + Dirge -> shaken`), while Dirge alone never downgrades or escalates past shaken. -/
theorem law_g_dirge_of_doom_asymmetric_fear_escalation :
    applyFearSequence .none [.dirgeOfDoom, .escalating .shaken] = .frightened ∧
    applyFearSequence .none [.escalating .shaken, .dirgeOfDoom] = .shaken ∧
    applyFearSequence .none [.dirgeOfDoom, .dirgeOfDoom] = .shaken ∧
    applyFearSequence .frightened [.dirgeOfDoom] = .frightened ∧
    applyFearSequence .panicked [.dirgeOfDoom] = .panicked := by
  decide

/-- Law (g.2): Standard escalating fear sources commute in any order, whereas Dirge of Doom is strictly
    non-escalating above `.shaken` and never reduces fear rank. -/
theorem law_g_escalating_fear_commutes_and_dirge_never_escalates (cur a b : FearLevel) :
    applyFearSequence cur [.escalating a, .escalating b] =
      applyFearSequence cur [.escalating b, .escalating a] ∧
    (cur ≠ .none → applyFearSource cur .dirgeOfDoom = cur) ∧
    fearRank cur ≤ fearRank (applyFearSource cur .dirgeOfDoom) := by
  cases cur <;> cases a <;> cases b <;> decide

/-! ### Law (h): Unchained Eidolon Half-Size Stat Scaling & Synthesist Multiclass BAB Preservation -/

/-- Eidolon size tiers for Large (4 EP, L8) and Huge (6 EP, L13) evolutions (APG p. 62 vs PU p. 36). -/
inductive EidolonSizeTier where
  | medium | large | huge
  deriving Repr, DecidableEq

def eidolonSizeStrBonus (isUnchained : Bool) : EidolonSizeTier → Nat
  | .medium => 0
  | .large => if isUnchained then 4 else 8
  | .huge => if isUnchained then 8 else 16

def eidolonSizeConBonus (isUnchained : Bool) : EidolonSizeTier → Nat
  | .medium => 0
  | .large => if isUnchained then 2 else 4
  | .huge => if isUnchained then 4 else 8

/-- Law (h.1): Unchained Eidolon size evolutions grant EXACTLY half the Str and Con bonuses of Chained
    (`+4/+8 Str, +2/+4 Con` vs `+8/+16 Str, +4/+8 Con`). -/
theorem law_h_unchained_eidolon_half_size_stat_scaling (sz : EidolonSizeTier) :
    2 * eidolonSizeStrBonus true sz = eidolonSizeStrBonus false sz ∧
    2 * eidolonSizeConBonus true sz = eidolonSizeConBonus false sz ∧
    eidolonSizeStrBonus true .large = 4 ∧ eidolonSizeStrBonus true .huge = 8 ∧
    eidolonSizeConBonus true .large = 2 ∧ eidolonSizeConBonus true .huge = 4 ∧
    eidolonSizeStrBonus false .large = 8 ∧ eidolonSizeStrBonus false .huge = 16 ∧
    eidolonSizeConBonus false .large = 4 ∧ eidolonSizeConBonus false .huge = 8 := by
  cases sz <;> decide

/-- UM p. 80 & Paizo Synthesist FAQ: When fused, a Synthesist replaces ONLY Summoner class BAB with
    the eidolon's BAB, preserving BAB from all other classes (e.g. Fighter). -/
def isSummonerClassId (cid : String) : Bool :=
  cid == "class:summoner" || cid == "class:unchained_summoner"

def nonSummonerBabSum (classes : List ClassLevelEntry) : Nat :=
  classes.foldl (fun acc c =>
    if isSummonerClassId c.classId then acc else acc + babForLevels (resolvedBabRate c) c.levels) 0

def synthesistFusedBab (classes : List ClassLevelEntry) (eidolonBab : Nat) : Nat :=
  eidolonBab + nonSummonerBabSum classes

private theorem foldl_add_shift (classes : List ClassLevelEntry) (init : Nat) :
    classes.foldl (fun acc c =>
      if isSummonerClassId c.classId then acc else acc + babForLevels (resolvedBabRate c) c.levels) init =
    init + nonSummonerBabSum classes := by
  unfold nonSummonerBabSum
  induction classes generalizing init with
  | nil => simp
  | cons c rest ih =>
      simp only [List.foldl_cons]
      split
      · exact ih init
      · rw [ih (init + babForLevels (resolvedBabRate c) c.levels), ih (0 + babForLevels (resolvedBabRate c) c.levels)]
        omega

/-- Law (h.2): Synthesist fused BAB replaces Summoner BAB with `eidolonBab` while preserving every
    non-Summoner class's BAB (e.g. Summoner 4 / Fighter 4 with eidolon BAB 3 -> fused BAB 7). -/
theorem law_h_synthesist_multiclass_bab_preserves_other_classes
    (c : ClassLevelEntry) (rest : List ClassLevelEntry) (eidolonBab : Nat) :
    (isSummonerClassId c.classId = true →
      synthesistFusedBab (c :: rest) eidolonBab = synthesistFusedBab rest eidolonBab) ∧
    (isSummonerClassId c.classId = false →
      synthesistFusedBab (c :: rest) eidolonBab =
        synthesistFusedBab rest eidolonBab + babForLevels (resolvedBabRate c) c.levels) ∧
    synthesistFusedBab
      [ { classId := "class:summoner", className := "Summoner", levels := 4 }
      , { classId := "class:fighter", className := "Fighter", levels := 4 } ] 3 = 7 := by
  refine ⟨?_, ?_, by decide⟩
  · intro hsum
    unfold synthesistFusedBab nonSummonerBabSum
    simp [hsum]
  · intro hnon
    unfold synthesistFusedBab
    have hstep : nonSummonerBabSum (c :: rest) =
        babForLevels (resolvedBabRate c) c.levels + nonSummonerBabSum rest := by
      conv => lhs; unfold nonSummonerBabSum
      simp only [List.foldl_cons, hnon, Bool.false_eq_true, ↓reduceIte, Nat.zero_add]
      exact foldl_add_shift rest (babForLevels (resolvedBabRate c) c.levels)
    omega

/-! ### Law (i): Kineticist L11+ Supercharge (`full_plus_move = 5`) & Internal Buffer `<= 1` per Talent -/

/-- Law (i.1): At Kineticist L11+, Supercharge gives `fullPlusMove = 5` burn reduction with both hands free
    (vs `3` below L11, and `0` without both hands free). -/
theorem law_i_kineticist_supercharge_l11_full_plus_move_eq_five (kinLvl : Nat) :
    (kinLvl ≥ 11 → gatherPowerReductionWithSupercharge kinLvl .fullPlusMove true = 5) ∧
    (kinLvl < 11 → gatherPowerReductionWithSupercharge kinLvl .fullPlusMove true = 3) ∧
    gatherPowerReductionWithSupercharge kinLvl .fullPlusMove false = 0 := by
  unfold gatherPowerReductionWithSupercharge gatherPowerMaxReduction
  refine ⟨?_, ?_, by simp⟩
  · intro hge
    simp [hge]
  · intro hlt
    have hnot : ¬ (kinLvl ≥ 11) := by omega
    simp [hnot]

/-- Law (i.2): Internal Buffer expenditure is strictly capped at `<= 1` point per wild talent at EVERY
    level (even L11/L16 where `internalBufferCap` is 2 or 3). -/
theorem law_i_kineticist_internal_buffer_at_most_one_per_talent
    (kinLvl : Nat) (conMod : Int) (priorBurn burnThisRound rawInf infSpec extraBurn bufUsed : Nat)
    (mode : GatherMode) (handsFree : Bool) (hgt : bufUsed > 1) :
    kineticistTurnWithBufferLegal kinLvl conMod priorBurn burnThisRound rawInf infSpec extraBurn bufUsed mode handsFree = false ∧
    kineticistTurnExactBurnLegal kinLvl conMod priorBurn burnThisRound rawInf infSpec extraBurn bufUsed mode handsFree = false := by
  have hle : ¬ (bufUsed ≤ 1) := by omega
  unfold kineticistTurnWithBufferLegal kineticistTurnExactBurnLegal
  simp [hle]

/-! ### Law (j): Spontaneous `Quicken + non-Quicken` Resolves to Swift Action -/

/-- Casting action resolution for spontaneous metamagic on standard-action spells (CRB p. 113 & Quicken FAQ). -/
inductive SpontaneousCastAction where
  | standard
  | fullRound
  | swift
  deriving Repr, DecidableEq, BEq

def resolveSpontaneousMetamagicAction
    (baseIsStandard hasNonQuicken hasQuicken : Bool) : SpontaneousCastAction :=
  if baseIsStandard && hasQuicken then .swift
  else if baseIsStandard && hasNonQuicken then .fullRound
  else .standard

/-- Law (j.1): Combining Quicken Spell with any non-Quicken metamagic on a standard-action spontaneous spell
    resolves to `.swift`, and is universally accepted by `certMetamagicClaimLegal` when slot bounds hold. -/
theorem law_j_spontaneous_quicken_plus_non_quicken_is_swift
    (mc : MetamagicCertClaim)
    (hfeats : mc.hasRequiredFeats = true)
    (hct : mc.castingTimeLegal = true)
    (hspont : mc.isSpontaneous = true)
    (hnonq : mc.hasNonQuickenMetamagic = true)
    (hq : mc.hasQuicken = true)
    (hswift : mc.isSwiftCast = true)
    (hfloor : mc.effectiveSlot ≥ max mc.baseSpellLevel (mc.baseSpellLevel + mc.metamagicAdjust - mc.reducerTotal))
    (hmax : mc.effectiveSlot ≤ mc.maxSpellLevel)
    (h9 : mc.effectiveSlot ≤ 9) :
    resolveSpontaneousMetamagicAction true true true = .swift ∧
    resolveSpontaneousMetamagicAction true true false = .fullRound ∧
    certMetamagicClaimLegal mc = true := by
  refine ⟨rfl, rfl, ?_⟩
  unfold certMetamagicClaimLegal
  simp [hfeats, hct, hspont, hnonq, hq, hswift, hfloor, hmax, h9]

/-- Law (j.2): Without Quicken, a spontaneous non-Quicken metamagic claim with `isFullRoundCast = false`
    is universally rejected by `certMetamagicClaimLegal`, while a Quickened Empowered spontaneous spell
    passes `buildCertificateLegal` as a swift action. -/
theorem law_j_spontaneous_non_quicken_without_quicken_rejected
    (mc : MetamagicCertClaim)
    (hspont : mc.isSpontaneous = true)
    (hnonq : mc.hasNonQuickenMetamagic = true)
    (hnoFull : mc.isFullRoundCast = false)
    (hnoQ : mc.hasQuicken = false) :
    certMetamagicClaimLegal mc = false := by
  unfold certMetamagicClaimLegal
  simp [hspont, hnonq, hnoFull, hnoQ]

theorem law_j_sorcerer_quickened_empowered_swift_certificate_witness :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 14 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        metamagicClaims :=
          [ { baseSpellLevel := 1, metamagicAdjust := 6, reducerTotal := 0, effectiveSlot := 7,
              maxSpellLevel := 7, hasRequiredFeats := true, isSpontaneous := true,
              castingTimeLegal := true, hasNonQuickenMetamagic := true,
              isFullRoundCast := false, hasQuicken := true, isSwiftCast := true } ],
        totalGoldSpent := 0, wblCap := 185000 } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 14 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        metamagicClaims :=
          [ { baseSpellLevel := 1, metamagicAdjust := 2, reducerTotal := 0, effectiveSlot := 3,
              maxSpellLevel := 7, hasRequiredFeats := true, isSpontaneous := true,
              castingTimeLegal := true, hasNonQuickenMetamagic := true,
              isFullRoundCast := false, hasQuicken := false, isSwiftCast := true } ],
        totalGoldSpent := 0, wblCap := 185000 } = false := by
  decide

end PF1e
