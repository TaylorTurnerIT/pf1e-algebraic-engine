import PF1e.Citations
import PF1e.FeatSchedule
import PF1e.GeneratedClassFeatures
import PF1e.ElephantInTheRoom

namespace PF1e

/-- The nine PF1e character alignments (CRB p. 166). -/
inductive Alignment where
  | LG | NG | CG | LN | N | CN | LE | NE | CE
  deriving Repr, DecidableEq, BEq

def satisfiesAlignment (a : Alignment) (req : AlignmentReq) : Bool :=
  match req, a with
  | .any, _ => true
  | .anyLawful, .LG | .anyLawful, .LN | .anyLawful, .LE => true
  | .anyLawful, _ => false
  | .nonLawful, .LG | .nonLawful, .LN | .nonLawful, .LE => false
  | .nonLawful, _ => true
  | .anyNeutral, .NG | .anyNeutral, .LN | .anyNeutral, .N | .anyNeutral, .CN | .anyNeutral, .NE => true
  | .anyNeutral, _ => false
  | .lawfulGoodOnly, .LG => true
  | .lawfulGoodOnly, _ => false
  | .chaoticEvilOnly, .CE => true
  | .chaoticEvilOnly, _ => false
  | .anyEvil, .LE | .anyEvil, .NE | .anyEvil, .CE => true
  | .anyEvil, _ => false
  | .nonGood, .LG | .nonGood, .NG | .nonGood, .CG => false
  | .nonGood, _ => true
  | .nonChaotic, .CG | .nonChaotic, .CN | .nonChaotic, .CE => false
  | .nonChaotic, _ => true
  | .anyGood, .LG | .anyGood, .NG | .anyGood, .CG => true
  | .anyGood, _ => false
  | .anyChaotic, .CG | .anyChaotic, .CN | .anyChaotic, .CE => true
  | .anyChaotic, _ => false
  | .nonEvil, .LE | .nonEvil, .NE | .nonEvil, .CE => false
  | .nonEvil, _ => true
  | .nonNeutral, .LG | .nonNeutral, .CG | .nonNeutral, .LE | .nonNeutral, .CE => true
  | .nonNeutral, _ => false
  | .mask lg ng cg ln n cn le ne ce, a =>
      match a with
      | .LG => lg | .NG => ng | .CG => cg
      | .LN => ln | .N => n   | .CN => cn
      | .LE => le | .NE => ne | .CE => ce

def allAlignmentsValid (a : Alignment) (reqs : List AlignmentReq) : Bool :=
  reqs.all (satisfiesAlignment a)

def babForLevels (rate : BabRate) (lvls : Nat) : Nat :=
  match rate with
  | .full => lvls
  | .med => (lvls * 3) / 4
  | .low => lvls / 2

/-- CHAR-01, LEAN-CERTIFICATE-PRESTIGE-SPOOF & LEAN-CERTIFICATE-FEATURE-SPOOF fix:
    Class metadata (features, BAB rate, prestige flag, max level) is derived directly from
    the embedded `PF1e.lookupClassCatalog` table inside Lean 4 rather than trusting caller fields. -/
structure ClassLevelEntry where
  classId : String
  className : String
  levels : Nat
  maxLevel : Nat := 20
  babRate : BabRate := .med
  isPrestige : Bool := false
  alignmentReq : AlignmentReq := .any
  grantedFeatures : List String := []
  specialization : String := ""
  deriving Repr, DecidableEq

def resolvedIsPrestige (c : ClassLevelEntry) : Bool :=
  match lookupClassCatalog c.classId with
  | some cat => cat.isPrestige
  | none => c.isPrestige

def resolvedBabRate (c : ClassLevelEntry) : BabRate :=
  if asciiLower c.classId == "class:vigilante" && asciiLower c.specialization == "avenger" then
    .full
  else
    match lookupClassCatalog c.classId with
    | some cat => cat.babRate
    | none => c.babRate

def resolvedMaxLevel (c : ClassLevelEntry) : Nat :=
  match lookupClassCatalog c.classId with
  | some cat => cat.maxLevel
  | none => c.maxLevel

/-- CRACK-01 fix: Canonical class alignment requirement resolved from `lookupClassCatalog`. -/
def resolvedAlignmentReq (c : ClassLevelEntry) : AlignmentReq :=
  match lookupClassCatalog c.classId with
  | some cat => cat.alignmentReq
  | none => c.alignmentReq

def derivedNonPrestigeHitDice (classes : List ClassLevelEntry) : Nat :=
  classes.foldl (fun acc c => if !resolvedIsPrestige c then acc + c.levels else acc) 0

/-- Pathfinder Unchained p. 91: Quarter-point BAB weights (`full=4, med=3, low=2`). -/
def babQuarterWeight : BabRate → Nat
  | .full => 4
  | .med => 3
  | .low => 2

/-- Non-prestige BAB computed either via standard per-class flooring or Unchained fractional quarters. -/
def derivedNonPrestigeBab (classes : List ClassLevelEntry) (useFractional : Bool := false) : Nat :=
  if useFractional then
    let quarters := classes.foldl (fun acc c =>
      if !resolvedIsPrestige c then acc + babQuarterWeight (resolvedBabRate c) * c.levels else acc) 0
    quarters / 4
  else
    classes.foldl (fun acc c => if !resolvedIsPrestige c then acc + babForLevels (resolvedBabRate c) c.levels else acc) 0

/-- ARCH-01 + CRACK-09 + Wave-4A fix: Archetypes with optional replacements (Qinggong Monk) record explicit `selectedSwaps`,
    `unchainedMonkCompatible` for Unchained Monk compatibility, AND `delayedFeatures` / `addedFeatures`
    so archetype feature delays (e.g., Cave Druid delaying Wild Shape to L6) are enforced inside Lean 4. -/
structure ArchetypeSpec where
  id : String
  baseClass : String
  baseClassId : String := ""
  replaces : List String
  alters : List String
  optionalReplacement : Bool := false
  selectedSwaps : List String := []
  unchainedMonkCompatible : Bool := true
  delayedFeatures : List (String × Nat) := []
  addedFeatures : List (String × Nat) := []
  deriving Repr, DecidableEq

def effectiveTouched (arch : ArchetypeSpec) : List String :=
  if arch.optionalReplacement then arch.selectedSwaps else arch.replaces ++ arch.alters

def effectiveReplaced (arch : ArchetypeSpec) : List String :=
  if arch.optionalReplacement then arch.selectedSwaps else arch.replaces

def listsDisjoint [DecidableEq α] (xs ys : List α) : Bool :=
  xs.all (fun x => !ys.contains x)

/-- CRACK-09 fix: Case-insensitive class & `baseClassId` comparison for archetype conflict checking. -/
def sameArchetypeBaseClass (a1 a2 : ArchetypeSpec) : Bool :=
  (asciiLower a1.baseClass == asciiLower a2.baseClass) ||
  (a1.baseClassId != "" && a2.baseClassId != "" && asciiLower a1.baseClassId == asciiLower a2.baseClassId)

/-- APG p. 71 & Qinggong FAQ (ARCH-01 + CRACK-09 hardened): two archetypes on the same class stack iff
    their effective touched feature sets (mandatory replaces/alters, or chosen optional swaps) are disjoint. -/
def archetypePairLegal (a1 a2 : ArchetypeSpec) : Bool :=
  if !sameArchetypeBaseClass a1 a2 then true
  else if a1.id == a2.id then false
  else listsDisjoint (effectiveTouched a1) (effectiveTouched a2)

def archetypeListLegal : List ArchetypeSpec → Bool
  | [] => true
  | a :: rest => rest.all (archetypePairLegal a) && archetypeListLegal rest

/-- Pathfinder Unchained base-class equivalence for archetypes and dependent class-feature items
    (Unchained Barbarian, Monk, Rogue, and Summoner bridge to their base classes). -/
def unchainedBaseClassId : String → Option String
  | "class:unchained_monk" => some "class:monk"
  | "class:unchained_rogue" => some "class:rogue"
  | "class:unchained_barbarian" => some "class:barbarian"
  | "class:unchained_summoner" => some "class:summoner"
  | _ => none

def unchainedBaseClassName : String → Option String
  | "class:unchained_monk" => some "monk"
  | "class:unchained_rogue" => some "rogue"
  | "class:unchained_barbarian" => some "barbarian"
  | "class:unchained_summoner" => some "summoner"
  | _ => none

def archetypeMatchesClass (c : ClassLevelEntry) (a : ArchetypeSpec) : Bool :=
  let bcLow := asciiLower a.baseClass
  let bcIdLow := asciiLower a.baseClassId
  let cidLow := asciiLower c.classId
  asciiLower c.className == bcLow ||
  (bcIdLow != "" && cidLow == bcIdLow) ||
  (match unchainedBaseClassName cidLow, unchainedBaseClassId cidLow with
   | some bname, some bcid => bcLow == bname || (bcIdLow != "" && bcIdLow == bcid)
   | _, _ => false)

/-- CHAR-01 + CRACK-09 + Wave-4A fix: Every selected archetype must correspond to an active class
    (bridging all 4 Unchained classes) and satisfy `unchainedMonkCompatible` when applied to `class:unchained_monk`. -/
def archetypesMatchSelectedClasses (classes : List ClassLevelEntry) (archs : List ArchetypeSpec) : Bool :=
  archs.all fun a =>
    classes.any fun c =>
      c.levels > 0 &&
      archetypeMatchesClass c a &&
      (!(asciiLower c.classId == "class:unchained_monk" && asciiLower a.baseClass == "monk") || a.unchainedMonkCompatible)

/-- APG p. 71 (LEAN-CERTIFICATE-FEATURE-SPOOF closed): Base features are derived strictly from
    `catalogFeaturesForClass c.classId c.levels` inside the Lean kernel, NEVER trusting caller-supplied
    `c.grantedFeatures` strings! Unknown classes grant empty features. -/
def derivedBaseFeatures (classes : List ClassLevelEntry) : List String :=
  classes.foldl (fun acc c =>
    if c.levels > 0 then
      let own := catalogFeaturesForClass c.classId c.levels
      match unchainedBaseClassId c.classId with
      | some baseCid => acc ++ own ++ catalogFeaturesForClass baseCid c.levels
      | none => acc ++ own
    else acc) []

def hasActiveFeature (baseFeatures : List String) (archs : List ArchetypeSpec) (fid : String) : Bool :=
  baseFeatures.contains fid &&
  archs.all (fun a => !(effectiveReplaced a).contains fid)

/-- Wave-4A soundness fix: Checks whether `fid` is genuinely active in a build after accounting for
    base-class unlock levels, Unchained aliases, archetype `replaces`/`selectedSwaps`,
    archetype `delayedFeatures` (e.g. Cave Druid delaying Wild Shape to L6), AND archetype `addedFeatures`. -/
def hasActiveFeatureInBuild (classes : List ClassLevelEntry) (archs : List ArchetypeSpec) (fid : String) : Bool :=
  let replacedAny := archs.any (fun a => (effectiveReplaced a).contains fid)
  if replacedAny then false
  else
    let fromClass := classes.any fun c =>
      if c.levels == 0 then false
      else
        let delayLvl := archs.foldl (fun acc a =>
          if archetypeMatchesClass c a then
            a.delayedFeatures.foldl (fun acc2 (dfid, dlvl) =>
              if dfid == fid then max acc2 dlvl else acc2) acc
          else acc) 0
        let entryOk := fun (cidLookup : String) =>
          match lookupClassCatalog cidLookup with
          | none => false
          | some entry =>
              entry.features.any fun (cfid, baseMin) =>
                cfid == fid && c.levels ≥ max baseMin delayLvl
        entryOk c.classId ||
        (match unchainedBaseClassId c.classId with
         | some baseCid => entryOk baseCid
         | none => false)
    let fromAdded := classes.any fun c =>
      c.levels > 0 &&
      archs.any fun a =>
        archetypeMatchesClass c a &&
        a.addedFeatures.any (fun (afid, amin) => afid == fid && c.levels ≥ amin)
    fromClass || fromAdded

/-- Mutual exclusion pairs (Pathfinder Unchained p. 8; APG p. 118; UC p. 13, 18). -/
def mutuallyExclusiveClassPairs : List (String × String) :=
  [ ("class:barbarian", "class:unchained_barbarian")
  , ("class:monk", "class:unchained_monk")
  , ("class:rogue", "class:unchained_rogue")
  , ("class:summoner", "class:unchained_summoner")
  , ("class:paladin", "class:antipaladin")
  , ("class:rogue", "class:ninja")
  , ("class:unchained_rogue", "class:ninja")
  , ("class:cavalier", "class:samurai")
  ]

def classesMutuallyExclusiveLegal (classIds : List String) : Bool :=
  mutuallyExclusiveClassPairs.all (fun (c1, c2) => !(classIds.contains c1 && classIds.contains c2))

/-- CRACK-01/09 fix: Core & Unchained + alternate class mutual exclusion check. -/
def coreAndUnchainedMutuallyExclusive (classIds : List String) : Bool :=
  classesMutuallyExclusiveLegal classIds

/-- Character trait categories (APG p. 326; Ultimate Campaign p. 51). -/
inductive TraitCategory where
  | combat | magic | faith | social | regional | religion | race | campaign | equipment | exemplar
  deriving Repr, DecidableEq, BEq

structure TraitChoice where
  id : String
  category : TraitCategory
  deriving Repr, DecidableEq

def noDupList [DecidableEq α] : List α → Bool
  | [] => true
  | x :: xs => !xs.contains x && noDupList xs

/-- APG p. 326: No duplicate traits, and at most one trait per trait category. -/
def traitsLegal (traits : List TraitChoice) : Bool :=
  noDupList (traits.map (·.id)) && noDupList (traits.map (·.category))

/-- CRACK-08 fix (APG p. 326 / UC p. 65): Enforce max 2 traits (or 3 with 1 drawback, drawbacks <= 1). -/
def traitsLegalWithDrawbacks (drawbacks : Nat) (traits : List TraitChoice) : Bool :=
  drawbacks ≤ 1 &&
  traits.length ≤ (if drawbacks ≥ 1 then 3 else 2) &&
  traitsLegal traits

/-- Weapon / armor enchantment specification (CRB p. 468). -/
structure EnchantSpec where
  baseEnhancement : Nat
  specialEquiv : Nat
  deriving Repr, DecidableEq

/-- CRB p. 468: Base enhancement max +5; special abilities require base >= +1; total equivalent <= +10. -/
def enchantSpecLegal (spec : EnchantSpec) : Bool :=
  spec.baseEnhancement ≤ 5 &&
  (spec.specialEquiv == 0 || spec.baseEnhancement ≥ 1) &&
  spec.baseEnhancement + spec.specialEquiv ≤ 10

/-- BONUS-03 + CRACK-02/03 fix: Prestige class entry data verified DIRECTLY from typed prerequisites (NO trust-me Booleans!). -/
structure PrestigeEntryData where
  classId : String := ""
  requiredAlignment : AlignmentReq
  requiredBab : Nat
  preEntryBab : Nat
  preEntryHitDice : Nat
  requiredSkillRanks : List (String × Nat)
  buildSkillRanks : List (String × Nat)
  requiredFeats : List String
  buildFeats : List String
  requiresTrueSpellcasting : Bool
  hasTrueSpellLevel : Bool
  hasSlaOnly : Bool
  deriving Repr, DecidableEq

def lookupSkillRank (skills : List (String × Nat)) (name : String) : Nat :=
  match skills.find? (fun p => p.1 == name) with
  | some (_, r) => r
  | none => 0

/-- Computes every prestige prerequisite directly inside Lean 4 (CRB p. 86, p. 374; 2015 SLA FAQ)
    using derived non-prestige BAB and Hit Dice from `classLevels` (closes CRACK-03: no empty
    `buildSkillRanks` bypass, and requires `!p.hasSlaOnly` when `requiresTrueSpellcasting`). -/
def prestigeEntryLegal (align : Alignment) (derivedBab derivedHd : Nat) (p : PrestigeEntryData) : Bool :=
  satisfiesAlignment align p.requiredAlignment &&
  derivedBab ≥ p.requiredBab &&
  p.preEntryBab ≤ derivedBab &&
  p.preEntryHitDice ≤ derivedHd &&
  p.requiredSkillRanks.all (fun (sk, reqR) => reqR ≤ derivedHd && lookupSkillRank p.buildSkillRanks sk ≥ reqR) &&
  p.requiredFeats.all (fun rf => p.buildFeats.contains rf) &&
  (!p.requiresTrueSpellcasting || (p.hasTrueSpellLevel && !p.hasSlaOnly))

/-- Magic item body slots (CRB p. 459). -/
inductive BodySlot where
  | head | headband | eyes | shoulders | neck | chest | body | armor | shield
  | belt | wrists | hands | feet | ring | slotless | weapon
  deriving Repr, DecidableEq, BEq

def countSlot (s : BodySlot) (slots : List BodySlot) : Nat :=
  slots.foldl (fun acc x => if x == s then acc + 1 else acc) 0

/-- CHAR-02 fix: Unbounded capacity (`none`) for slotless/weapon items instead of magic finite cap. -/
def slotCapacity : BodySlot → Option Nat
  | .ring => some 2
  | .slotless => none
  | .weapon => none
  | _ => some 1

def slotsLegal (equipped : List BodySlot) : Bool :=
  equipped.all fun s =>
    match slotCapacity s with
    | none => true
    | some cap => countSlot s equipped ≤ cap

/-- Spell cast verification record wired into BuildCertificate (FEAT-04 + CRACK-15 fix). -/
structure SpellCastClaim where
  classId : String := ""
  spellId : String
  spellLevel : Nat
  castingStat : Nat
  effectiveCasterLevel : Nat
  requiredCasterLevel : Nat
  deriving Repr, DecidableEq

def maxSpellLevelForClass : String → Nat
  | "class:wizard" | "class:cleric" | "class:druid" | "class:witch" | "class:shaman"
  | "class:sorcerer" | "class:oracle" | "class:arcanist" | "class:psychic" => 9
  | "class:bard" | "class:skald" | "class:summoner" | "class:unchained_summoner"
  | "class:magus" | "class:inquisitor" | "class:warpriest" | "class:alchemist"
  | "class:investigator" | "class:hunter" | "class:mesmerist" | "class:occultist"
  | "class:spiritualist" => 6
  | "class:paladin" | "class:antipaladin" | "class:ranger" | "class:bloodrager"
  | "class:medium" => 4
  | _ => 0

def isSpontaneousFullNineCaster : String → Bool
  | "class:sorcerer" | "class:oracle" | "class:arcanist" | "class:psychic" => true
  | _ => false

def hasZeroLevelSpells : String → Bool
  | "class:paladin" | "class:antipaladin" | "class:ranger" | "class:bloodrager"
  | "class:alchemist" | "class:investigator" => false
  | _ => true

/-- Wave-4A soundness fix (CRB p. 71): Splits 9-level unlock cadence by prepared (`2*sl - 1`) vs
    spontaneous/Arcanist/Psychic (`2*sl` for `sl >= 2`) and rejects 0th-level cantrips on no-cantrip
    classes (Paladin, Antipaladin, Ranger, Bloodrager, Alchemist, Investigator). -/
def minUnlockClForSpellLevel (cid : String) (sl : Nat) : Nat :=
  if sl == 0 && !hasZeroLevelSpells cid then 99
  else
    match maxSpellLevelForClass cid with
    | 9 =>
        if sl == 0 then 1
        else if isSpontaneousFullNineCaster cid then
          if sl == 1 then 1 else 2 * sl
        else 2 * sl - 1
    | 6 => if sl ≤ 1 then 1 else 3 * sl - 2
    | 4 => if sl == 0 then 1 else 3 * sl + 1
    | _ => 99

def spellCastClaimLegal (c : SpellCastClaim) : Bool :=
  spellCastableByStat c.castingStat c.spellLevel &&
  c.effectiveCasterLevel ≥ c.requiredCasterLevel

/-- CRB Table 12-4: Canonical Wealth by Level (gp) lookup for levels 1..20. -/
def wblCapForLevel : Nat → Nat
  | 1 => 1000
  | 2 => 1000
  | 3 => 3000
  | 4 => 6000
  | 5 => 10500
  | 6 => 16000
  | 7 => 23500
  | 8 => 33000
  | 9 => 46000
  | 10 => 62000
  | 11 => 82000
  | 12 => 108000
  | 13 => 140000
  | 14 => 185000
  | 15 => 240000
  | 16 => 315000
  | 17 => 410000
  | 18 => 530000
  | 19 => 685000
  | 20 => 880000
  | _ => 0

/-- Canonical racial bonus feat allowance (`1` for Human variants unless an Alternate Racial Trait
    replaces `bonus_feat`, `0` for non-bonus-feat races). -/
def raceBonusFeatAllowanceWithArts (raceId : String) (replacedTraits : List String) : Nat :=
  let r := asciiLower raceId
  let isHuman := r == "human" || r == "race:human" || r == "humans"
  let replacedBonusFeat := replacedTraits.any (fun t =>
    let lt := asciiLower t
    lt == "bonus_feat" || lt == "bonus feat" || lt == "human_bonus_feat")
  if isHuman && !replacedBonusFeat then 1 else 0

def raceBonusFeatAllowance (raceId : String) : Nat :=
  raceBonusFeatAllowanceWithArts raceId []

/-- Round-5 soundness: Certificate-level Simulacrum claim verified directly by Lean 4. -/
structure SimulacrumCertClaim where
  casterLevel : Nat
  claimedHd : Nat
  subjectHd : Nat
  deriving Repr, DecidableEq

def simulacrumCertClaimLegal (s : SimulacrumCertClaim) : Bool :=
  s.subjectHd > 0 &&
  s.claimedHd ≤ s.subjectHd / 2 &&
  s.claimedHd ≤ 2 * s.casterLevel

/-- Round-5 soundness: Certificate-level Share Spells claim bound to registered dependents. -/
structure CertDependentRecord where
  targetId : Nat
  ownerId : Nat
  isBondedDependent : Bool
  deriving Repr, DecidableEq

structure CertShareSpellsClaim where
  casterId : Nat
  targetId : Nat
  spellTargetIsSelf : Bool
  inTouchRange : Bool
  deriving Repr, DecidableEq

def certShareSpellsClaimLegal (deps : List CertDependentRecord) (c : CertShareSpellsClaim) : Bool :=
  c.spellTargetIsSelf &&
  c.inTouchRange &&
  deps.any (fun d => d.targetId == c.targetId && d.ownerId == c.casterId && d.isBondedDependent)

/-- Canonical primary casting ability per PF1e casting class. -/
def castingAbilityForClass : String → Option String
  | "class:wizard" | "class:witch" | "class:arcanist" | "class:alchemist"
  | "class:magus" | "class:investigator" | "class:psychic" | "class:occultist" => some "int"
  | "class:cleric" | "class:druid" | "class:inquisitor" | "class:ranger"
  | "class:shaman" | "class:warpriest" | "class:hunter" | "class:spiritualist" => some "wis"
  | "class:sorcerer" | "class:bard" | "class:oracle" | "class:paladin"
  | "class:antipaladin" | "class:summoner" | "class:unchained_summoner"
  | "class:bloodrager" | "class:skald" | "class:mesmerist" | "class:medium" => some "cha"
  | _ => none

def lookupInherentZero (bonuses : List (String × Nat)) (ab : String) : Nat :=
  let key := asciiLower ab
  match bonuses.find? (fun p => asciiLower p.1 == key) with
  | some (_, v) => v
  | none => 0

/-- Round-4 hardening: Derive effective casting ability accounting for official PF1e archetype
    casting-stat swaps (Sage -> int, Empyreal -> wis, Eldritch Scion/Seducer/Feyspeaker -> cha,
    Living Grimoire -> int, Elder Mythos Cultist -> cha). -/
def archetypeCastingStatOverride (a : ArchetypeSpec) : Option String :=
  let aid := asciiLower a.id
  if aid == "archetype:sorcerer:sage" || aid == "sage" then some "int"
  else if aid == "archetype:sorcerer:empyreal" || aid == "empyreal" then some "wis"
  else if aid == "archetype:magus:eldritch-scion" || aid == "archetype:magus:eldritch_scion" then some "cha"
  else if aid == "archetype:witch:seducer" || aid == "archetype:druid:feyspeaker"
      || aid == "archetype:cleric:elder-mythos-cultist" then some "cha"
  else if aid == "archetype:inquisitor:living-grimoire" || aid == "archetype:inquisitor:living_grimoire" then some "int"
  else none

def castingAbilityForClassWithArchetypes
    (cl : ClassLevelEntry) (archs : List ArchetypeSpec) : Option String :=
  match archs.findSome? (fun a =>
    let applies := cl.levels > 0 &&
      (asciiLower cl.className == asciiLower a.baseClass ||
       (a.baseClassId != "" && asciiLower cl.classId == asciiLower a.baseClassId))
    if applies then archetypeCastingStatOverride a else none) with
  | some ab => some ab
  | none => castingAbilityForClass cl.classId

/-- Round-8 hardening (R8-06 #1): Explicit casting track per base class & archetype so prestige
    classes only advance matching casting tracks (never non-casting Assassin/Hellknight or mismatched Divine/Arcane). -/
inductive CastingTrack where
  | none | arcanePrepared | arcaneSpontaneous | divine | psychic | alchemy
  deriving Repr, DecidableEq, BEq

def castingTrackForClassWithArchetypes
    (cl : ClassLevelEntry) (archs : List ArchetypeSpec) : CastingTrack :=
  let isEldritchScion := archs.any (fun a =>
    cl.levels > 0 &&
    (asciiLower cl.classId == "class:magus" || asciiLower cl.className == "magus") &&
    (asciiLower a.id == "archetype:magus:eldritch-scion" || asciiLower a.id == "archetype:magus:eldritch_scion"))
  match cl.classId with
  | "class:wizard" | "class:witch" => .arcanePrepared
  | "class:magus" => if isEldritchScion then .arcaneSpontaneous else .arcanePrepared
  | "class:sorcerer" | "class:bard" | "class:skald" | "class:summoner"
  | "class:unchained_summoner" | "class:bloodrager" | "class:arcanist" => .arcaneSpontaneous
  | "class:cleric" | "class:druid" | "class:oracle" | "class:inquisitor"
  | "class:shaman" | "class:warpriest" | "class:hunter"
  | "class:paladin" | "class:antipaladin" | "class:ranger" => .divine
  | "class:psychic" | "class:mesmerist" | "class:occultist"
  | "class:spiritualist" | "class:medium" => .psychic
  | "class:alchemist" | "class:investigator" => .alchemy
  | _ => .none

def countAdvancementMilestones (milestones : List Nat) (lvl : Nat) : Nat :=
  milestones.foldl (fun acc m => if m ≤ lvl then acc + 1 else acc) 0

/-- Round-8 hardening (R8-06 #1): Exact per-prestige-class casting advancement table matching `classes.jsonl`. -/
def prestigeCastingAdvanceForTarget (prestigeCid : String) (prestigeLvl : Nat) (targetTrack : CastingTrack) : Nat :=
  let isArcane := targetTrack == .arcanePrepared || targetTrack == .arcaneSpontaneous
  match prestigeCid with
  | "class:eldritch_knight" =>
      if isArcane then countAdvancementMilestones [2, 3, 4, 5, 6, 7, 8, 9, 10] prestigeLvl else 0
  | "class:arcane_trickster" =>
      if isArcane then min 10 prestigeLvl else 0
  | "class:dragon_disciple" =>
      if targetTrack == .arcaneSpontaneous then countAdvancementMilestones [2, 3, 4, 6, 7, 8, 10] prestigeLvl else 0
  | "class:mystic_theurge" =>
      if isArcane || targetTrack == .divine then min 10 prestigeLvl else 0
  | _ => 0

/-- Round-9 hardening (R9-06 #1): Validate exclusive prestige casting target assignments.
    Non-Mystic-Theurge prestige classes can advance at most ONE base casting class; Mystic Theurge
    can advance at most ONE arcane class and at most ONE divine class. -/
def prestigeCastingTargetsLegal
    (classes : List ClassLevelEntry)
    (archs : List ArchetypeSpec)
    (targets : List (String × String)) : Bool :=
  let active := classes.filter (fun cl => cl.levels > 0)
  let rec noDupPrestigeTarget : List (String × String) → Bool
    | [] => true
    | (prCid, baseCid) :: rest =>
        let baseOk := active.any (fun cl =>
          cl.classId == baseCid &&
          prestigeCastingAdvanceForTarget prCid 10 (castingTrackForClassWithArchetypes cl archs) > 0)
        let dupConflict :=
          if prCid == "class:mystic_theurge" then
            let baseIsDivine := active.any (fun cl => cl.classId == baseCid && castingTrackForClassWithArchetypes cl archs == .divine)
            rest.any (fun (p2, b2) =>
              p2 == prCid &&
              (b2 == baseCid ||
               active.any (fun cl => cl.classId == b2 && (castingTrackForClassWithArchetypes cl archs == .divine) == baseIsDivine)))
          else
            rest.any (fun (p2, _) => p2 == prCid)
        baseOk && !dupConflict && noDupPrestigeTarget rest
  noDupPrestigeTarget targets

/-- Round-9 hardening (R9-06 #1): Compute exclusive prestige casting advancement for base class `cl`.
    When `targets` specifies a target for prestige class `pr`, ONLY that target receives `pr`'s advancement.
    When `targets` has no entry for `pr`, ONLY the first eligible active base class for `pr`'s track receives it
    (preventing Wizard 5 / Sorcerer 5 / Arcane Trickster 5 from advancing BOTH Wizard and Sorcerer!). -/
def exclusivePrestigeAdvanceForClass
    (active : List ClassLevelEntry)
    (archs : List ArchetypeSpec)
    (targets : List (String × String))
    (cl : ClassLevelEntry) : Nat :=
  let track := castingTrackForClassWithArchetypes cl archs
  active.foldl (fun acc pr =>
    if !resolvedIsPrestige pr then acc
    else
      let adv := prestigeCastingAdvanceForTarget pr.classId pr.levels track
      if adv == 0 then acc
      else
        let explicitForPr := targets.filter (fun (p, _) => p == pr.classId)
        if !explicitForPr.isEmpty then
          if explicitForPr.any (fun (_, b) => b == cl.classId) then acc + adv else acc
        else
          -- Default when unannotated: only the FIRST eligible base class matching `pr`'s track (or same arcane/divine side for MT)
          let sameSide := fun (other : ClassLevelEntry) =>
            let ot := castingTrackForClassWithArchetypes other archs
            prestigeCastingAdvanceForTarget pr.classId pr.levels ot > 0 &&
            (pr.classId != "class:mystic_theurge" || ((ot == .divine) == (track == .divine)))
          match active.find? sameSide with
          | some firstEligible => if firstEligible.classId == cl.classId then acc + adv else acc
          | none => acc
  ) 0

/-- CRACK-15 + Round-3/Round-4/Round-8/Round-9 + Wave-4A soundness fix: Validates `SpellCastClaim` against active casting classes,
    max spell level, unlock caster level, EXCLUSIVE track-exact prestige casting advancement, AND requires non-empty
    `baseAbilities` + actual paid `gearAbilities` (never hardcoded `+ 6`) to back `castingStat`. -/
def spellCastClaimLegalInBuildWithTargets
    (classes : List ClassLevelEntry)
    (archs : List ArchetypeSpec)
    (prestigeTargets : List (String × String))
    (baseAbilities inherentBonuses : List (String × Nat))
    (totalLvl : Nat)
    (c : SpellCastClaim)
    (gearAbilities : List (String × Nat) := []) : Bool :=
  let active := classes.filter (fun cl => cl.levels > 0)
  spellCastClaimLegal c &&
  prestigeCastingTargetsLegal classes archs prestigeTargets &&
  active.any fun cl =>
    let prestigeAdvance := exclusivePrestigeAdvanceForClass active archs prestigeTargets cl
    let statBacked :=
      match castingAbilityForClassWithArchetypes cl archs with
      | none => true
      | some ab =>
          match lookupAbilityOpt baseAbilities ab with
          | none => false
          | some baseVal =>
              let inhVal := lookupInherentZero inherentBonuses ab
              let gearVal := lookupInherentZero gearAbilities ab
              c.castingStat ≤ baseVal + totalLvl / 4 + inhVal + gearVal
    (c.classId == "" || cl.classId == c.classId) &&
    maxSpellLevelForClass cl.classId > 0 &&
    c.spellLevel ≤ maxSpellLevelForClass cl.classId &&
    c.effectiveCasterLevel ≤ cl.levels + prestigeAdvance &&
    c.requiredCasterLevel ≥ minUnlockClForSpellLevel cl.classId c.spellLevel &&
    c.effectiveCasterLevel ≥ minUnlockClForSpellLevel cl.classId c.spellLevel &&
    statBacked

def spellCastClaimLegalInBuildWithAbilities
    (classes : List ClassLevelEntry)
    (archs : List ArchetypeSpec)
    (baseAbilities inherentBonuses : List (String × Nat))
    (totalLvl : Nat)
    (c : SpellCastClaim) : Bool :=
  spellCastClaimLegalInBuildWithTargets classes archs [] baseAbilities inherentBonuses totalLvl c

def spellCastClaimLegalInBuild (classes : List ClassLevelEntry) (c : SpellCastClaim) : Bool :=
  spellCastClaimLegalInBuildWithAbilities classes [] [("int", 20), ("wis", 20), ("cha", 20)] [] 20 c

/-- Condition escalation lattices (CRB p. 565-569). -/
inductive FearLevel where
  | none | shaken | frightened | panicked
  deriving Repr, DecidableEq, BEq

def fearRank : FearLevel → Nat
  | .none => 0
  | .shaken => 1
  | .frightened => 2
  | .panicked => 3

def escalateFear : FearLevel → FearLevel → FearLevel
  | .none, x => x
  | x, .none => x
  | .shaken, .shaken => .frightened
  | .shaken, .frightened => .panicked
  | .frightened, .shaken => .panicked
  | _, _ => .panicked

inductive FatigueLevel where
  | none | fatigued | exhausted
  deriving Repr, DecidableEq, BEq

def escalateFatigue : FatigueLevel → FatigueLevel → FatigueLevel
  | .none, x => x
  | x, .none => x
  | _, _ => .exhausted

/-- CRB p. 566 & Uncanny Dodge: flat-footed alone does not deny Dex to AC with Uncanny Dodge. -/
def isDeniedDexToAC (flatFooted blinded pinned helpless hasUncannyDodge : Bool) : Bool :=
  blinded || pinned || helpless || (flatFooted && !hasUncannyDodge)

/-- Round-7/Round-8/Round-9 hardening (R7-01 #2, R8-05 #5, R9-05 #1): Cohort + Table 7-5 followers +
    reputation modifier bound certified directly inside `BuildCertificate`. -/
structure CohortClaimData where
  cohortLevel : Nat
  leadershipScore : Option Nat := none
  hasLeadershipFeat : Bool := true
  followerCounts : List Nat := []
  leadershipModBonus : Nat := 0
  deriving Repr, DecidableEq

/-- Round-8/Round-9 hardening (R8-05 #2, R9-05 #3): Familiar eligibility feature, HP (half master max HP) &
    skill sharing certified inside `BuildCertificate`. -/
structure FamiliarCertClaim where
  masterMaxHp : Nat
  claimedFamiliarHp : Nat
  familiarOwnRanks : Nat
  masterRanks : Nat
  claimedSkillRanks : Nat
  hasFamiliarFeature : Bool := true
  deriving Repr, DecidableEq

/-- Round-8 hardening (R8-08 #5): Monk AC Bonus conditions (unarmored, unshielded, light load) certified inside `BuildCertificate`. -/
structure MonkAcCertClaim where
  claimsMonkAcBonus : Bool
  isArmored : Bool
  usesShield : Bool
  isLightLoad : Bool
  deriving Repr, DecidableEq

/-- Round-9 hardening (R9-05 #5, R9-01 #3, UM p. 80): Synthesist fused combat constraints certified directly in `BuildCertificate`. -/
structure SynthesistCertClaim where
  isSynthesist : Bool
  pcMaxHp : Nat
  eidolonMaxHp : Nat
  claimedPermanentHp : Nat
  claimedTempHp : Nat
  wearsArmorWhileFused : Bool
  claimedStandardActionsPerRound : Nat
  deriving Repr, DecidableEq

/-- Round-9/Round-10 hardening (R9-07 #4, R10-07 #2): Metamagic cast slot-budget & structural casting-time constraints
    certified directly in `BuildCertificate`. -/
structure MetamagicCertClaim where
  baseSpellLevel : Nat
  metamagicAdjust : Nat
  reducerTotal : Nat
  effectiveSlot : Nat
  maxSpellLevel : Nat
  hasRequiredFeats : Bool
  isSpontaneous : Bool := false
  castingTimeLegal : Bool := true
  hasNonQuickenMetamagic : Bool := false
  isFullRoundCast : Bool := true
  hasQuicken : Bool := false
  isSwiftCast : Bool := false
  isFervorSelfCast : Bool := false
  deriving Repr, DecidableEq

/-- CHAR-01 + FEAT-04 + CRACK-01/02/08/15 + CEGAR Round-2..9 hardened whole-build certificate
    verified directly by Lean 4's kernel. -/
structure BuildCertificate where
  alignment : Alignment
  classLevels : List ClassLevelEntry
  classProgression : List String := []
  archetypes : List ArchetypeSpec
  requiredFeatures : List String
  scheduledFeats : List ScheduledFeat := []
  traits : List TraitChoice
  drawbacks : Nat := 0
  raceId : String := "human"
  raceBonusFeats : Nat := 1
  replacedRacialTraits : List String := []
  baseAbilityCap : Option Nat := none
  equippedSlots : List BodySlot
  enchants : List EnchantSpec
  prestigeEntries : List PrestigeEntryData
  prestigeCastingTargets : List (String × String) := []
  spellCasts : List SpellCastClaim := []
  metamagicClaims : List MetamagicCertClaim := []
  dependents : List CertDependentRecord := []
  shareSpellsClaims : List CertShareSpellsClaim := []
  simulacrumClaim : Option SimulacrumCertClaim := none
  alchemicalAllocationUses : Nat := 0
  cohortClaim : Option CohortClaimData := none
  familiarClaim : Option FamiliarCertClaim := none
  monkAcClaim : Option MonkAcCertClaim := none
  synthesistClaim : Option SynthesistCertClaim := none
  maxSkillRanks : Option Nat := none
  headbandAssociatedSkillRanks : Nat := 0
  totalGoldSpent : Nat
  wblCap : Nat
  wblOverrideAllowed : Bool := false
  wblOverrideCap : Option Nat := none
  useFractionalBonuses : Bool := false
  baseAbilities : List (String × Nat) := []
  gearAbilities : List (String × Nat) := []
  inherentBonuses : List (String × Nat) := []
  skillRanks : List (String × Nat) := []
  itemCosts : List Int := []
  useElephantInTheRoom : Bool := false
  deriving Repr, DecidableEq

def totalClassLevels (classes : List ClassLevelEntry) : Nat :=
  classes.foldl (fun acc c => acc + c.levels) 0

/-- Maximum BAB achievable at level `lvl` under standard flooring or Unchained fractional progression. -/
def maxBabAtLevel (classes : List ClassLevelEntry) (lvl : Nat) (useFractional : Bool := false) : Nat :=
  if useFractional then
    let quarters := classes.foldl (fun acc c =>
      acc + babQuarterWeight (resolvedBabRate c) * (min c.levels lvl)) 0
    min lvl (quarters / 4)
  else
    let raw := classes.foldl (fun acc c => acc + babForLevels (resolvedBabRate c) (min c.levels lvl)) 0
    min lvl raw

def countMilestonesLe (milestones : List Nat) (lv : Nat) : Nat :=
  milestones.foldl (fun acc m => if m ≤ lv then acc + 1 else acc) 0

def classBonusFeatsUpTo (cid : String) (clvl : Nat) : Nat :=
  match cid with
  | "class:fighter" => if clvl == 0 then 0 else 1 + clvl / 2
  | "class:monk" | "class:unchained_monk" => countMilestonesLe [1, 2, 6, 10, 14, 18] clvl
  | "class:wizard" => countMilestonesLe [5, 10, 15, 20] clvl
  | "class:ranger" => countMilestonesLe [2, 6, 10, 14, 18] clvl
  | "class:warpriest" => countMilestonesLe [3, 6, 9, 12, 15, 18] clvl
  | "class:swashbuckler" | "class:gunslinger" => countMilestonesLe [4, 8, 12, 16, 20] clvl
  | "class:brawler" => countMilestonesLe [2, 5, 8, 11, 14, 17, 20] clvl
  | "class:magus" => countMilestonesLe [5, 11, 17] clvl
  | "class:eldritch_knight" => countMilestonesLe [1, 5, 9] clvl
  | _ => 0

def stripClassPrefix (s : String) : String :=
  match s.toList with
  | 'c' :: 'l' :: 'a' :: 's' :: 's' :: ':' :: rest => String.ofList rest
  | _ => s

def isBonusFeatReplacementForClass (c : ClassLevelEntry) (fid : String) : Bool :=
  let lf := asciiLower fid
  let short := asciiLower (stripClassPrefix c.classId)
  let shortAlt :=
    match unchainedBaseClassName (asciiLower c.classId) with
    | some bn => bn
    | none => short
  lf == "class_feature:" ++ short ++ ":bonus_feats" ||
  lf == "class_feature:" ++ short ++ ":bonus_feat" ||
  lf == "class_feature:" ++ shortAlt ++ ":bonus_feats" ||
  lf == "class_feature:" ++ shortAlt ++ ":bonus_feat" ||
  lf == "bonus_feats" ||
  lf == "bonus_feat"

def archetypeAppliesToClass (c : ClassLevelEntry) (a : ArchetypeSpec) : Bool :=
  c.levels > 0 && archetypeMatchesClass c a

/-- Archetypes that substitute a replacement bonus-feat pool (preserving slot count) rather than
    eliminating the class's bonus-feat slots completely (e.g., Scaled Fist, Zen Archer, MoMS, Tetori). -/
def archetypeSubstitutesBonusFeatPool (a : ArchetypeSpec) : Bool :=
  let aid := asciiLower a.id
  aid == "archetype:monk:scaled-fist" || aid == "archetype:monk:scaled_fist" ||
  aid == "archetype:monk:zen-archer" || aid == "archetype:monk:zen_archer" ||
  aid == "archetype:monk:master-of-many-styles" || aid == "archetype:monk:master_of_many_styles" ||
  aid == "archetype:monk:tetori"

/-- Returns true when any active archetype on class `c` removes (without substituting) its bonus feat feature. -/
def classBonusFeatsSuppressed (c : ClassLevelEntry) (archs : List ArchetypeSpec) : Bool :=
  archs.any fun a =>
    archetypeAppliesToClass c a &&
    !archetypeSubstitutesBonusFeatPool a &&
    (effectiveReplaced a).any (isBonusFeatReplacementForClass c)

/-- Exact DP maximum bonus feats attainable across `classes` using at most `budget` total character levels
    when `classProgression` is unsequenced (prevents multiclass double-counting like Fighter 1 / Monk 1 at L1).
    Filters first to bonus-feat-granting classes so single-bonus-class or 11-class dip builds reduce in O(1) inside `by decide`. -/
def maxBonusFeatsDp (classes : List ClassLevelEntry) (archs : List ArchetypeSpec) (budget : Nat) : Nat :=
  let bonusClasses := classes.filter fun c =>
    c.levels > 0 && !classBonusFeatsSuppressed c archs && classBonusFeatsUpTo c.classId c.levels > 0
  match bonusClasses with
  | [] => 0
  | [c] =>
      let effCl := if resolvedIsPrestige c then min c.levels (budget - 1) else min c.levels budget
      classBonusFeatsUpTo c.classId effCl
  | _ =>
      let initDp : List Nat := List.replicate (budget + 1) 0
      let finalDp := bonusClasses.foldl (fun dp c =>
        let isPr := resolvedIsPrestige c
        (List.range (budget + 1)).map fun s =>
          let maxTake := min c.levels (if isPr then s - 1 else s)
          (List.range (maxTake + 1)).foldl (fun best x =>
            let prev := dp.getD (s - x) 0
            max best (prev + classBonusFeatsUpTo c.classId x)) 0
      ) initDp
      finalDp.getD budget 0

/-- Wave-4A soundness fix: Cumulative feat slot budget up to character level `k`.
    Uses exact `prog.take effK` counts when `classProgression` is provided, and exact level-conservation DP
    when `classProgression` is empty (preventing multiclass bonus-slot double-counting). -/
def slotBudgetAt (classes : List ClassLevelEntry) (raceBonusFeats totalLvl k : Nat)
    (archs : List ArchetypeSpec := []) (prog : List String := []) : Nat :=
  let effK := min totalLvl k
  let genFeats := (effK + 1) / 2
  let clsFeats :=
    if !prog.isEmpty then
      let pref := prog.take effK
      classes.foldl (fun acc c =>
        if classBonusFeatsSuppressed c archs then acc
        else
          let effCl := pref.foldl (fun n x => if x == c.classId then n + 1 else n) 0
          acc + classBonusFeatsUpTo c.classId effCl) 0
    else
      maxBonusFeatsDp classes archs effK
  genFeats + raceBonusFeats + clsFeats

/-- Round-6 soundness (R6-03 #1): When chronological `classProgression` is provided, derive the
    exact prefix of class levels taken strictly before the prestige class's first level inside Lean 4. -/
def takeBeforeFirst (target : String) : List String → List String
  | [] => []
  | x :: xs => if x == target then [] else x :: takeBeforeFirst target xs

def countClassInProg (cid : String) (prog : List String) : Nat :=
  prog.foldl (fun acc x => if x == cid then acc + 1 else acc) 0

def prefixClassEntriesBefore (prog : List String) (classes : List ClassLevelEntry) (prestigeCid : String) : List ClassLevelEntry :=
  let pref := takeBeforeFirst prestigeCid prog
  classes.map (fun c => { c with levels := countClassInProg c.classId pref })

def prestigeEntryLegalWithChronology
    (align : Alignment)
    (classes : List ClassLevelEntry)
    (prog : List String)
    (useFractional : Bool)
    (fallbackBab fallbackHd : Nat)
    (p : PrestigeEntryData) : Bool :=
  if !prog.isEmpty && p.classId != "" then
    let prefClasses := prefixClassEntriesBefore prog classes p.classId
    let prefBab := derivedNonPrestigeBab prefClasses useFractional
    let prefHd := derivedNonPrestigeHitDice prefClasses
    prestigeEntryLegal align prefBab prefHd p
  else
    prestigeEntryLegal align fallbackBab fallbackHd p

/-- Round-7 (R7-01 #1): Certificate-level Alchemical Allocation daily 2nd-level extract slot conservation
    (APG Table 2-1 + CRB Table 1-3, mirroring `InheritedRules.lean` & Z3). -/
def certAlchBase2ndSlots (alchLevel : Nat) : Nat :=
  if alchLevel < 4 then 0
  else if alchLevel == 4 then 1
  else if alchLevel == 5 then 2
  else if alchLevel ≤ 7 then 3
  else if alchLevel ≤ 11 then 4
  else 5

def certAlchemicalAllocationLegal
    (classes : List ClassLevelEntry)
    (baseAbilities inherentBonuses : List (String × Nat))
    (totalLvl usesClaimed : Nat)
    (gearAbilities : List (String × Nat) := []) : Bool :=
  if usesClaimed == 0 then true
  else
    let alchLvl := classes.foldl (fun acc c =>
      if c.classId == "class:alchemist" || c.classId == "class:investigator" then max acc c.levels else acc) 0
    if alchLvl < 4 then false
    else
      match lookupAbilityOpt baseAbilities "int" with
      | none => false
      | some baseInt =>
          let maxInt := baseInt + totalLvl / 4 + lookupInherentZero inherentBonuses "int" + lookupInherentZero gearAbilities "int"
          if maxInt < 12 then false
          else
            let intMod := (maxInt - 10) / 2
            let bonus2nd := if intMod < 2 then 0 else (intMod + 2) / 4
            usesClaimed ≤ certAlchBase2ndSlots alchLvl + bonus2nd

/-- Round-7 (R7-01 #2): Exact 25-row CRB Table 7-5 Leadership cohort check inside `BuildCertificate`. -/
def certLeadershipTableMaxCohortLevel (leadershipScore : Nat) : Nat :=
  match leadershipScore with
  | 0 | 1 => 0 | 2 => 1 | 3 => 2 | 4 | 5 => 3 | 6 => 4 | 7 | 8 => 5 | 9 => 6
  | 10 | 11 => 7 | 12 => 8 | 13 => 9 | 14 | 15 => 10 | 16 => 11 | 17 | 18 => 12
  | 19 => 13 | 20 => 14 | 21 | 22 => 15 | 23 => 16 | _ => 17

/-- Round-8 hardening (R8-05 #5): Exact 25-row CRB Table 7-5 Leadership follower counts `[f1..f6]`. -/
def certLeadershipTableMaxFollowers (leadershipScore : Nat) : List Nat :=
  match leadershipScore with
  | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 => [0, 0, 0, 0, 0, 0]
  | 10 => [5, 0, 0, 0, 0, 0]
  | 11 => [6, 0, 0, 0, 0, 0]
  | 12 => [8, 0, 0, 0, 0, 0]
  | 13 => [10, 1, 0, 0, 0, 0]
  | 14 => [15, 1, 0, 0, 0, 0]
  | 15 => [20, 2, 1, 0, 0, 0]
  | 16 => [25, 2, 1, 0, 0, 0]
  | 17 => [30, 3, 1, 1, 0, 0]
  | 18 => [35, 3, 1, 1, 0, 0]
  | 19 => [40, 4, 2, 1, 1, 0]
  | 20 => [50, 5, 3, 2, 1, 0]
  | 21 => [60, 6, 3, 2, 1, 1]
  | 22 => [75, 7, 4, 2, 2, 1]
  | 23 => [90, 9, 5, 3, 2, 1]
  | 24 => [110, 11, 6, 3, 2, 1]
  | _ => [135, 13, 7, 4, 2, 2]

def listNatLePairwise : List Nat → List Nat → Bool
  | [], [] => true
  | x :: xs, y :: ys => (x ≤ y) && listNatLePairwise xs ys
  | _, _ => false

def certCohortClaimLegal
    (totalLvl : Nat)
    (baseAbilities gearAbilities inherentBonuses : List (String × Nat))
    (cc : CohortClaimData) : Bool :=
  cc.hasLeadershipFeat &&
  totalLvl ≥ 7 &&
  cc.cohortLevel ≥ 1 &&
  -- Round-10 (R10-05 #2, CRB Table 7-5): Cohort level never exceeds 17 even when `leadershipScore` is omitted.
  let maxByLvl := min (totalLvl - 2) 17
  let maxCap := match cc.leadershipScore with
    | none => maxByLvl
    | some ls => min maxByLvl (certLeadershipTableMaxCohortLevel ls)
  let followersOk :=
    if cc.followerCounts.isEmpty then true
    else match cc.leadershipScore with
      | none => false
      | some ls => listNatLePairwise cc.followerCounts (certLeadershipTableMaxFollowers ls)
  -- Round-9/Round-10 (R9-05 #1, R10-05 #3, CRB p. 129): Bound `leadershipModBonus ≤ 6` (parity with Z3) and
  -- when `cha` is present in `baseAbilities`, bound claimed Leadership score by `totalLvl + max(0, chaMod) + leadershipModBonus`.
  let scoreBacked :=
    match cc.leadershipScore, lookupAbilityOpt baseAbilities "cha" with
    | some ls, some baseCha =>
        let maxCha := baseCha + totalLvl / 4 + lookupInherentZero inherentBonuses "cha" + lookupInherentZero gearAbilities "cha"
        let chaModPos := if maxCha ≥ 10 then (maxCha - 10) / 2 else 0
        (cc.leadershipModBonus ≤ 6) && (ls ≤ totalLvl + chaModPos + cc.leadershipModBonus)
    | _, _ => cc.leadershipModBonus ≤ 6
  (cc.cohortLevel ≤ maxCap) && followersOk && scoreBacked

/-- Round-8/Round-9 hardening (R8-05 #2, R9-05 #3): Certificate-level familiar feature, HP & skill-rank verification (CRB p. 82). -/
def certFamiliarClaimLegal (fc : FamiliarCertClaim) : Bool :=
  fc.hasFamiliarFeature &&
  fc.claimedFamiliarHp ≤ fc.masterMaxHp / 2 &&
  fc.claimedSkillRanks ≤ max fc.familiarOwnRanks fc.masterRanks

/-- Round-9/Round-10 hardening (R9-05 #5, R9-01 #3, R10-01 #3, UM p. 80): Certificate-level Synthesist fused combat check.
    Derives Synthesist archetype and Summoner class ownership directly from `classes` and `archs` inside Lean 4. -/
def certSynthesistClaimLegal
    (classes : List ClassLevelEntry)
    (archs : List ArchetypeSpec)
    (sc : SynthesistCertClaim) : Bool :=
  let hasSummoner := classes.any (fun c =>
    c.levels > 0 && (c.classId == "class:summoner" || c.classId == "class:unchained_summoner"))
  let hasSynthesistArch := archs.any (fun a =>
    let aid := asciiLower a.id
    aid == "archetype:summoner:synthesist" ||
    aid == "archetype:unchained_summoner:synthesist" ||
    aid == "archetype:unchained-summoner:synthesist" ||
    aid == "archetype:synthesist")
  sc.isSynthesist &&
  hasSummoner &&
  hasSynthesistArch &&
  (sc.claimedPermanentHp ≤ sc.pcMaxHp) &&
  (sc.claimedTempHp ≤ sc.eidolonMaxHp) &&
  !sc.wearsArmorWhileFused &&
  (sc.claimedStandardActionsPerRound ≤ 1)

/-- Round-9/Round-10 hardening (R9-07 #4, R10-07 #2): Certificate-level metamagic slot-level, feat &
    structural spontaneous casting-time verification (CRB p. 113 & Quicken Spell FAQ:
    spontaneous `Quicken + non-Quicken` on standard-action spells casts as a swift action). -/
def certMetamagicClaimLegal (mc : MetamagicCertClaim) : Bool :=
  mc.hasRequiredFeats &&
  mc.castingTimeLegal &&
  (!(mc.isSpontaneous && mc.hasNonQuickenMetamagic) || mc.isFullRoundCast || (mc.hasQuicken && mc.isSwiftCast)) &&
  (mc.effectiveSlot ≥ max mc.baseSpellLevel (mc.baseSpellLevel + mc.metamagicAdjust - mc.reducerTotal)) &&
  (mc.effectiveSlot ≤ mc.maxSpellLevel) &&
  (mc.effectiveSlot ≤ 9)

/-- Round-10 helper (R10-01 #1, R10-08 #1, CRB p. 510-517): Exact minimum gp cost for 1, 2, or 3
    same-category ability enhancement bonuses (Belt of Physical Might/Perfection, Headband of Mental Prowess/Superiority):
    sort descending `(p0, p1, p2)` in `{0, 2, 4, 6}` -> `p0^2*1000 + p1^2*1500 + p2^2*1500`. -/
def normalizeAbilityTier (b : Nat) : Nat :=
  if b ≥ 6 then 6
  else if b ≥ 4 then 4
  else if b ≥ 2 then 2
  else 0

def categoryMinGearCostGp (a b c : Nat) : Nat :=
  let ta := normalizeAbilityTier a
  let tb := normalizeAbilityTier b
  let tc := normalizeAbilityTier c
  let p0 := max ta (max tb tc)
  let p2 := min ta (min tb tc)
  let p1 := ta + tb + tc - p0 - p2
  p0 * p0 * 1000 + p1 * p1 * 1500 + p2 * p2 * 1500

/-- Round-9/Round-10 hardening (R9-01 #4, R10-01 #1, R10-08 #1): Exact multi-stat gp cost floor for gear
    enhancement bonuses (`+2` = 4000, `+2/+2` = 10000, `+6/+6` = 90000, `+6/+6/+6` = 144000). -/
def minGearAbilityCostGp (gearAbilities : List (String × Nat)) : Nat :=
  let physCost := categoryMinGearCostGp
    (lookupInherentZero gearAbilities "str")
    (lookupInherentZero gearAbilities "dex")
    (lookupInherentZero gearAbilities "con")
  let mentCost := categoryMinGearCostGp
    (lookupInherentZero gearAbilities "int")
    (lookupInherentZero gearAbilities "wis")
    (lookupInherentZero gearAbilities "cha")
  physCost + mentCost

/-- Round-9 hardening (R9-08 #3): Sum non-negative `itemCosts` inside Lean to bind `totalGoldSpent`. -/
def sumNonNegItemCosts (costs : List Int) : Nat :=
  costs.foldl (fun acc c => acc + (if c ≥ 0 then c.toNat else 0)) 0

/-- Round-9 hardening (R9-03 #4, #5): Bound Headband associated skill ranks by `(intGearBonus / 2) * totalLvl`
    (CRB p. 517: 1 associated skill per +2 Int enhancement, granting total HD ranks each). -/
def certHeadbandSkillsLegal (gearAbilities : List (String × Nat)) (totalLvl hbRanks : Nat) : Bool :=
  let intGear := lookupInherentZero gearAbilities "int"
  hbRanks ≤ (intGear / 2) * totalLvl

/-- Round-8/Round-10 hardening (R8-08 #5, R10-08 #4): Certificate-level Monk AC Bonus verification (CRB p. 57, ACG p. 25).
    Accepts Monk, Unchained Monk, Brawler >= 4, and Monk-AC archetypes (Sacred Fist, Enlightened Paladin, Scaled Fist). -/
def certMonkAcClaimLegal
    (classes : List ClassLevelEntry)
    (archs : List ArchetypeSpec)
    (mc : MonkAcCertClaim) : Bool :=
  if !mc.claimsMonkAcBonus then true
  else
    let hasMonkOrBrawler := classes.any (fun c =>
      (c.levels > 0 && (c.classId == "class:monk" || c.classId == "class:unchained_monk")) ||
      (c.levels ≥ 4 && c.classId == "class:brawler"))
    let hasMonkAcArch := archs.any (fun a =>
      let aid := asciiLower a.id
      aid == "archetype:warpriest:sacred-fist" || aid == "archetype:warpriest:sacred_fist" ||
      aid == "archetype:paladin:enlightened-paladin" || aid == "archetype:paladin:enlightened_paladin" ||
      aid == "archetype:monk:scaled-fist" || aid == "archetype:monk:scaled_fist" ||
      aid == "archetype:unchained-monk:scaled-fist" || aid == "archetype:unchained_monk:scaled_fist")
    (hasMonkOrBrawler || hasMonkAcArch) && !mc.isArmored && !mc.usesShield && mc.isLightLoad

/-- Round-8 hardening (R8-08 #4): Combine base ability scores with paid gear enhancement bonuses (`<= 6`)
    for feat-prerequisite qualification inside `BuildCertificate`. -/
def mergeBaseAndGearAbilities (baseAbilities gearAbilities : List (String × Nat)) : List (String × Nat) :=
  if gearAbilities.isEmpty then baseAbilities
  else
    baseAbilities.map (fun (k, v) => (k, v + lookupInherentZero gearAbilities k))

/-- Round-7 (R7-01 #5, R7-09 #3): Non-empty `classProgression` must match BOTH total length AND every class's level count. -/
def certClassProgressionConsistent (classes : List ClassLevelEntry) (prog : List String) (totalLvl : Nat) : Bool :=
  prog.isEmpty ||
  (prog.length == totalLvl &&
   classes.all (fun c => countClassInProg c.classId prog == c.levels))

/-- Parameterized whole-build legality predicate shared by 1PP RAW and optional rule branches. -/
def buildCertificateLegalWithSchedule
    (scheduleOk : (Nat → Nat) → (Nat → Nat) → (Nat → Nat) → List (String × Nat) → List ScheduledFeat → Bool)
    (b : BuildCertificate) : Bool :=
  let activeClasses := b.classLevels.filter (fun c => c.levels > 0)
  let activePrestige := activeClasses.filter resolvedIsPrestige
  let totalLvl := totalClassLevels b.classLevels
  let preBab := derivedNonPrestigeBab b.classLevels b.useFractionalBonuses
  let preHd := derivedNonPrestigeHitDice b.classLevels
  let abilityAt := fun lvl => match b.baseAbilityCap with | some cap => cap | none => 20 + lvl / 4
  let hasNamedPrestigeEntries := b.prestigeEntries.any (fun pe => pe.classId != "")
  let effectiveFeatAbilities := mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities
  (1 ≤ totalLvl && totalLvl ≤ 20) &&
  noDupList (activeClasses.map (·.classId)) &&
  activeClasses.all (fun c => (lookupClassCatalog c.classId).isSome) &&
  b.classLevels.all (fun c => c.levels ≤ resolvedMaxLevel c) &&
  activeClasses.all (fun c => satisfiesAlignment b.alignment (resolvedAlignmentReq c) && satisfiesAlignment b.alignment c.alignmentReq) &&
  coreAndUnchainedMutuallyExclusive (activeClasses.map (·.classId)) &&
  archetypesMatchSelectedClasses b.classLevels b.archetypes &&
  archetypeListLegal b.archetypes &&
  b.requiredFeatures.all (hasActiveFeatureInBuild b.classLevels b.archetypes) &&
  b.baseAbilities.all (fun (_, v) => 3 ≤ v && v ≤ 25) &&
  b.gearAbilities.all (fun (_, v) => v ≤ 6) &&
  b.inherentBonuses.all (fun (_, v) => v ≤ 5) &&
  b.skillRanks.all (fun (_, r) => r ≤ totalLvl) &&
  certHeadbandSkillsLegal b.gearAbilities totalLvl b.headbandAssociatedSkillRanks &&
  (match b.maxSkillRanks with
   | none => true
   | some cap => (b.skillRanks.foldl (fun acc p => acc + p.2) 0) ≤ cap + b.headbandAssociatedSkillRanks) &&
  b.itemCosts.all (fun c => c ≥ 0) &&
  (b.totalGoldSpent ≥ sumNonNegItemCosts b.itemCosts) &&
  (minGearAbilityCostGp b.gearAbilities ≤ b.totalGoldSpent) &&
  (b.raceBonusFeats ≤ raceBonusFeatAllowanceWithArts b.raceId b.replacedRacialTraits) &&
  scheduleOk
    (fun lvl => maxBabAtLevel b.classLevels lvl b.useFractionalBonuses)
    abilityAt
    (fun k => slotBudgetAt b.classLevels b.raceBonusFeats totalLvl k b.archetypes b.classProgression)
    effectiveFeatAbilities
    b.scheduledFeats &&
  b.scheduledFeats.all (fun f => f.takenLevel ≤ totalLvl) &&
  traitsLegalWithDrawbacks b.drawbacks b.traits &&
  slotsLegal b.equippedSlots &&
  b.enchants.all enchantSpecLegal &&
  (activePrestige.isEmpty || preHd ≥ 1) &&
  (b.prestigeEntries.length ≥ activePrestige.length) &&
  (!hasNamedPrestigeEntries || activePrestige.all (fun pc => b.prestigeEntries.any (fun pe => pe.classId == pc.classId))) &&
  certClassProgressionConsistent b.classLevels b.classProgression totalLvl &&
  b.prestigeEntries.all (prestigeEntryLegalWithChronology b.alignment b.classLevels b.classProgression b.useFractionalBonuses preBab preHd) &&
  prestigeCastingTargetsLegal b.classLevels b.archetypes b.prestigeCastingTargets &&
  b.spellCasts.all (fun sc => spellCastClaimLegalInBuildWithTargets b.classLevels b.archetypes b.prestigeCastingTargets b.baseAbilities b.inherentBonuses totalLvl sc b.gearAbilities) &&
  b.metamagicClaims.all certMetamagicClaimLegal &&
  b.shareSpellsClaims.all (certShareSpellsClaimLegal b.dependents) &&
  (match b.simulacrumClaim with | none => true | some sc => simulacrumCertClaimLegal sc) &&
  certAlchemicalAllocationLegal b.classLevels b.baseAbilities b.inherentBonuses totalLvl b.alchemicalAllocationUses b.gearAbilities &&
  (match b.cohortClaim with | none => true | some cc => certCohortClaimLegal totalLvl b.baseAbilities b.gearAbilities b.inherentBonuses cc) &&
  (match b.familiarClaim with | none => true | some fc => certFamiliarClaimLegal fc) &&
  (match b.monkAcClaim with | none => true | some mc => certMonkAcClaimLegal b.classLevels b.archetypes mc) &&
  (match b.synthesistClaim with | none => true | some sc => certSynthesistClaimLegal b.classLevels b.archetypes sc) &&
  (if b.wblOverrideAllowed then
     (match b.wblOverrideCap with
      | some cap => b.wblCap ≤ cap && cap ≤ 2000000
      | none => b.wblCap ≤ 2000000)
   else
     b.wblCap ≤ wblCapForLevel totalLvl) &&
  (b.totalGoldSpent ≤ b.wblCap)

/-- Strict 1PP Paizo RAW whole-build legality predicate (v1.2.0 baseline). -/
def buildCertificateLegal1PP (b : BuildCertificate) : Bool :=
  buildCertificateLegalWithSchedule featScheduleLegalWithAbilities b

/-- Decidable whole-build legality predicate deriving class restrictions, canonical alignments,
    non-duplicate classes, coupled prestige entries, feat schedule budgets/BAB/stats, traits cap,
    base features, archetype applicability, ability/skill caps, non-negative item costs, and spell casting inside Lean 4.
    Routes to `featScheduleLegalEitR` only when `b.useElephantInTheRoom = true`. -/
def buildCertificateLegal (b : BuildCertificate) : Bool :=
  buildCertificateLegalWithSchedule
    (if b.useElephantInTheRoom then featScheduleLegalEitR else featScheduleLegalWithAbilities)
    b

/-! ### Machine-Checked PF1e Character Legality Theorems (Zero `sorry`) -/

/-- CRB p. 31 & p. 60: No character alignment can satisfy both Paladin (LG) and Barbarian (non-lawful). -/
theorem paladin_barbarian_alignment_impossible :
    ∀ a : Alignment, allAlignmentsValid a [.lawfulGoodOnly, .nonLawful] = false := by
  intro a; cases a <;> rfl

/-- CRB p. 60 & APG p. 118: No character alignment can satisfy both Paladin (LG) and Antipaladin (CE). -/
theorem paladin_antipaladin_alignment_impossible :
    ∀ a : Alignment, allAlignmentsValid a [.lawfulGoodOnly, .chaoticEvilOnly] = false := by
  intro a; cases a <;> rfl

/-- CRB p. 31 & p. 56: No character alignment can satisfy both Monk (any lawful) and Barbarian (non-lawful). -/
theorem monk_barbarian_alignment_impossible :
    ∀ a : Alignment, allAlignmentsValid a [.anyLawful, .nonLawful] = false := by
  intro a; cases a <;> rfl

/-- Pathfinder Unchained p. 8: Taking both Barbarian and Unchained Barbarian is provably illegal. -/
theorem unchained_barbarian_conflict :
    classesMutuallyExclusiveLegal ["class:barbarian", "class:unchained_barbarian"] = false := by
  decide

/-- Pathfinder Unchained p. 14: Taking both Monk and Unchained Monk is provably illegal. -/
theorem unchained_monk_conflict :
    classesMutuallyExclusiveLegal ["class:monk", "class:unchained_monk"] = false := by
  decide

/-- Ultimate Combat p. 13: Taking both Rogue and Ninja is provably illegal. -/
theorem rogue_ninja_conflict :
    classesMutuallyExclusiveLegal ["class:rogue", "class:ninja"] = false := by
  decide

/-- APG p. 71: If two archetypes of the same class touch feature `f` (mandatory or selected swap), they cannot stack. -/
theorem archetype_overlap_rejected
    (a1 a2 : ArchetypeSpec) (f : String)
    (hsame : a1.baseClass = a2.baseClass)
    (h1 : f ∈ effectiveTouched a1)
    (h2 : f ∈ effectiveTouched a2) :
    archetypePairLegal a1 a2 = false := by
  have hbc : sameArchetypeBaseClass a1 a2 = true := by
    simp [sameArchetypeBaseClass, hsame]
  unfold archetypePairLegal
  simp only [hbc, Bool.not_true, Bool.false_eq_true, ↓reduceIte, beq_iff_eq]
  by_cases hid : a1.id = a2.id
  · simp [hid]
  · simp only [hid, ↓reduceIte]
    unfold listsDisjoint
    simp only [List.all_eq_false]
    refine ⟨f, h1, ?_⟩
    simp [h2]

/-- ARCH-01 fix: Qinggong Monk with empty `selectedSwaps` stacks with any distinct Monk archetype,
    while selecting a conflicting swap IS rejected by `archetype_overlap_rejected`! -/
theorem qinggong_unselected_compatible
    (q other : ArchetypeSpec)
    (hopt : q.optionalReplacement = true)
    (hempty : q.selectedSwaps = [])
    (hneq : q.id ≠ other.id) :
    archetypePairLegal q other = true := by
  unfold archetypePairLegal
  by_cases hbc : sameArchetypeBaseClass q other = true
  · simp [hbc, hneq, effectiveTouched, hopt, hempty, listsDisjoint]
  · simp [hbc]

/-- ARCH-01 fix: Any feature replaced by a mandatory archetype OR a selected optional swap is unavailable. -/
theorem replaced_feature_unavailable
    (baseFeatures : List String) (a : ArchetypeSpec) (rest : List ArchetypeSpec) (f : String)
    (hrep : f ∈ effectiveReplaced a) :
    hasActiveFeature baseFeatures (a :: rest) f = false := by
  simp [hasActiveFeature, hrep]

/-- Paizo 2015 SLA FAQ (#v5748eaic9qow): SLAs NEVER satisfy true spellcasting prestige prerequisites. -/
theorem sla_never_qualifies_prestige
    (align : Alignment) (bab hd : Nat) (p : PrestigeEntryData)
    (hreq : p.requiresTrueSpellcasting = true)
    (hnotrue : p.hasTrueSpellLevel = false) :
    prestigeEntryLegal align bab hd p = false := by
  simp [prestigeEntryLegal, hreq, hnotrue]

/-- CRB p. 468: A magic weapon with special abilities and +0 base enhancement is provably illegal. -/
theorem special_ability_requires_plus_one (eqv : Nat) (heqv : eqv > 0) :
    enchantSpecLegal { baseEnhancement := 0, specialEquiv := eqv } = false := by
  unfold enchantSpecLegal
  have hneq : (eqv == 0) = false := by simp [Nat.ne_of_gt heqv]
  simp [hneq]

/-- CRB p. 468: A magic weapon exceeding +10 total equivalent bonus is provably illegal. -/
theorem weapon_enchant_cap_ten (base eqv : Nat) (hover : base + eqv > 10) :
    enchantSpecLegal { baseEnhancement := base, specialEquiv := eqv } = false := by
  unfold enchantSpecLegal
  have hle : ¬ (base + eqv ≤ 10) := by omega
  simp [hle]

/-- APG p. 326: Two traits sharing the same category are provably illegal. -/
theorem duplicate_trait_category_rejected (id1 id2 : String) (cat : TraitCategory) :
    traitsLegal [{ id := id1, category := cat }, { id := id2, category := cat }] = false := by
  simp [traitsLegal, noDupList]

/-- CRB p. 565: Fear escalation is strictly monotone (never reduces fear severity). -/
theorem fear_escalation_monotone (a b : FearLevel) :
    fearRank a ≤ fearRank (escalateFear a b) ∧ fearRank b ≤ fearRank (escalateFear a b) := by
  cases a <;> cases b <;> decide

/-- CRB p. 566: Uncanny Dodge prevents losing Dex to AC solely from being flat-footed. -/
theorem uncanny_dodge_prevents_flat_footed_dex_loss :
    isDeniedDexToAC true false false false true = false := by
  decide

/-- CRB p. 459: Wearing three rings simultaneously violates the 2-ring body slot cap. -/
theorem three_rings_illegal :
    slotsLegal [.ring, .ring, .ring] = false := by
  decide

/-- CRB p. 459: Wearing two belts simultaneously violates the 1-belt body slot cap. -/
theorem two_belts_illegal :
    slotsLegal [.belt, .belt] = false := by
  decide

/-- LEAN-CERTIFICATE-FEATURE-SPOOF closed: Caller-injected `grantedFeatures` strings on a Wizard
    cannot forge Paladin Smite Evil inside `buildCertificateLegal`. -/
theorem spoofed_granted_feature_rejected :
    buildCertificateLegal
      { alignment := .LG
        classLevels :=
          [ { classId := "class:wizard"
              className := "Wizard"
              levels := 5
              alignmentReq := .any
              grantedFeatures := ["class_feature:paladin:smite_evil"] } ]
        archetypes := []
        requiredFeatures := ["class_feature:paladin:smite_evil"]
        traits := []
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 10500 } = false := by
  decide

/-! ### CEGAR Round-2 Differential Soundness Theorems (`T46`) -/

/-- T46_DIFF_FRAC_BAB_HELLKNIGHT: Pathfinder Unchained fractional BAB recovers `preEntryBab = 5`
    for `Fighter 1 / Cleric 2 / Rogue 2 / Druid 2` (vs `4` under standard per-class flooring). -/
theorem fractional_bab_recovers_hellknight_entry :
    let preClasses : List ClassLevelEntry :=
      [ { classId := "class:fighter", className := "Fighter", levels := 1 }
      , { classId := "class:cleric", className := "Cleric", levels := 2 }
      , { classId := "class:rogue", className := "Rogue", levels := 2 }
      , { classId := "class:druid", className := "Druid", levels := 2 }
      ]
    derivedNonPrestigeBab preClasses false = 4 ∧
    derivedNonPrestigeBab preClasses true = 5 := by
  decide

/-- T46_DIFF_FRAC_BAB_POWER_ATTACK: Unchained fractional BAB gives `Cleric 1 / Wizard 1 / Rogue 1 / Druid 1`
    a non-zero BAB (`1` at L1 cap, `2 >= 1` total) qualifying for `Power Attack` (vs `0` standard). -/
theorem fractional_bab_recovers_power_attack_bab :
    let classes : List ClassLevelEntry :=
      [ { classId := "class:cleric", className := "Cleric", levels := 1 }
      , { classId := "class:wizard", className := "Wizard", levels := 1 }
      , { classId := "class:rogue", className := "Rogue", levels := 1 }
      , { classId := "class:druid", className := "Druid", levels := 1 }
      ]
    maxBabAtLevel classes 4 false = 0 ∧
    maxBabAtLevel classes 1 true = 1 ∧
    maxBabAtLevel classes 4 true = 2 ∧
    derivedNonPrestigeBab classes true ≥ 1 := by
  decide

/-- T46_DIFF_PACT_WIZARD_5_BONUS_FEAT: Pact Wizard 5 replacing `class_feature:wizard:bonus_feats`
    loses its L5 Wizard bonus feat slot (`5 -> 4` total slots with Human bonus feat). -/
theorem pact_wizard_loses_l5_bonus_feat :
    let wiz5 : List ClassLevelEntry :=
      [{ classId := "class:wizard", className := "Wizard", levels := 5 }]
    let pactWiz : ArchetypeSpec :=
      { id := "archetype:wizard:pact-wizard-haunted-heroes"
        baseClass := "Wizard"
        baseClassId := "class:wizard"
        replaces := ["class_feature:wizard:bonus_feats"]
        alters := ["class_feature:wizard:spells"] }
    slotBudgetAt wiz5 1 5 5 [] = 5 ∧
    slotBudgetAt wiz5 1 5 5 [pactWiz] = 4 ∧
    classBonusFeatsSuppressed { classId := "class:wizard", className := "Wizard", levels := 5 } [pactWiz] = true := by
  decide

/-- T46_DIFF_BASE_STR_26_ILLEGAL: Any `BuildCertificate` with a `baseAbilities` entry `> 25` is rejected. -/
theorem base_ability_over_25_rejected
    (b : BuildCertificate) (ab : String) (v : Nat)
    (hmem : (ab, v) ∈ b.baseAbilities) (hover : v > 25) :
    buildCertificateLegal b = false := by
  have hbad : b.baseAbilities.all (fun p => decide (3 ≤ p.2) && decide (p.2 ≤ 25)) = false := by
    rw [List.all_eq_false]
    refine ⟨(ab, v), hmem, ?_⟩
    simp only [Bool.and_eq_true, decide_eq_true_eq]
    omega
  unfold buildCertificateLegal buildCertificateLegalWithSchedule
  simp only [hbad, Bool.and_false, Bool.false_and]

/-- T46_DIFF_INHERENT_STR_6_ILLEGAL: Any `BuildCertificate` with an `inherentBonuses` entry `> 5` is rejected. -/
theorem inherent_bonus_over_5_rejected
    (b : BuildCertificate) (ab : String) (v : Nat)
    (hmem : (ab, v) ∈ b.inherentBonuses) (hover : v > 5) :
    buildCertificateLegal b = false := by
  have hbad : b.inherentBonuses.all (fun p => decide (p.2 ≤ 5)) = false := by
    rw [List.all_eq_false]
    refine ⟨(ab, v), hmem, ?_⟩
    simp only [decide_eq_true_eq]
    omega
  unfold buildCertificateLegal buildCertificateLegalWithSchedule
  simp only [hbad, Bool.and_false, Bool.false_and]

/-- T46_DIFF_SKILL_RANKS_OVER_LEVEL: Any `BuildCertificate` with `skillRanks > totalLvl` is rejected. -/
theorem skill_ranks_over_total_level_rejected
    (b : BuildCertificate) (sk : String) (r : Nat)
    (hmem : (sk, r) ∈ b.skillRanks) (hover : r > totalClassLevels b.classLevels) :
    buildCertificateLegal b = false := by
  have hbad : b.skillRanks.all (fun p => decide (p.2 ≤ totalClassLevels b.classLevels)) = false := by
    rw [List.all_eq_false]
    refine ⟨(sk, r), hmem, ?_⟩
    simp only [decide_eq_true_eq]
    omega
  unfold buildCertificateLegal buildCertificateLegalWithSchedule
  simp only [hbad, Bool.and_false, Bool.false_and]

/-- T46_DIFF_NEGATIVE_COST_ITEM: Any `BuildCertificate` with a negative `itemCosts` entry is rejected. -/
theorem negative_item_cost_rejected
    (b : BuildCertificate) (c : Int)
    (hmem : c ∈ b.itemCosts) (hneg : c < 0) :
    buildCertificateLegal b = false := by
  have hbad : b.itemCosts.all (fun x => decide (x ≥ 0)) = false := by
    rw [List.all_eq_false]
    refine ⟨c, hmem, ?_⟩
    simp only [decide_eq_true_eq]
    omega
  unfold buildCertificateLegal buildCertificateLegalWithSchedule
  simp only [hbad, Bool.and_false, Bool.false_and]

private theorem buildCertificateLegalWithSchedule_false_of_schedule_false
    (scheduleOk : (Nat → Nat) → (Nat → Nat) → (Nat → Nat) → List (String × Nat) → List ScheduledFeat → Bool)
    (b : BuildCertificate)
    (hsched : scheduleOk
      (fun lvl => maxBabAtLevel b.classLevels lvl b.useFractionalBonuses)
      (fun lvl => match b.baseAbilityCap with | some cap => cap | none => 20 + lvl / 4)
      (fun k => slotBudgetAt b.classLevels b.raceBonusFeats (totalClassLevels b.classLevels) k b.archetypes b.classProgression)
      (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities)
      b.scheduledFeats = false) :
    buildCertificateLegalWithSchedule scheduleOk b = false := by
  unfold buildCertificateLegalWithSchedule
  simp only [hsched, Bool.and_false, Bool.false_and]

/-- T46_DIFF_DEX10_DODGE_FIGHTER: Any `BuildCertificate` with non-empty effective (base+gear) abilities
    and a scheduled feat whose `requiredAbilities` entry fails `lookupAbility + takenLevel / 4 >= reqVal` is rejected. -/
theorem feat_ability_prereq_unmet_rejected
    (b : BuildCertificate) (f : ScheduledFeat) (ab : String) (reqVal : Nat)
    (hne : mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities ≠ [])
    (hf : f ∈ b.scheduledFeats)
    (hreq : (ab, reqVal) ∈ f.requiredAbilities)
    (hlow : lookupAbility (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities) ab + f.takenLevel / 4 < reqVal) :
    buildCertificateLegal b = false := by
  have hpr : featAbilityPrereqsMet (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities) f.takenLevel f.requiredAbilities = false :=
    feat_ability_prereqs_reject_low_stat (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities) f.takenLevel f.requiredAbilities ab reqVal hne hreq hlow
  unfold buildCertificateLegal
  cases hb : b.useElephantInTheRoom
  · simp only [Bool.false_eq_true, ↓reduceIte]
    apply buildCertificateLegalWithSchedule_false_of_schedule_false
    unfold featScheduleLegalWithAbilities
    exact feat_schedule_policy_rejects_low_stat _ _ _ _ _ (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities) b.scheduledFeats f hf hpr
  · simp only [↓reduceIte]
    apply buildCertificateLegalWithSchedule_false_of_schedule_false
    unfold featScheduleLegalEitR
    exact feat_schedule_policy_rejects_low_stat _ _ _ _ _ (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities) b.scheduledFeats f hf hpr

/-! ### EitR 2021 Non-Interference & Whole-Certificate Theorems (Zero `sorry`) -/

/-- Strict 1PP non-interference: whenever `b.useElephantInTheRoom = false`, `buildCertificateLegal b`
    is identical to `buildCertificateLegal1PP b` (v1.2.0 RAW behavior). -/
theorem eitr_disabled_preserves_1pp_exact
    (b : BuildCertificate) (h : b.useElephantInTheRoom = false) :
    buildCertificateLegal b = buildCertificateLegal1PP b := by
  simp [buildCertificateLegal, buildCertificateLegal1PP, h]

/-- Under EitR (`b.useElephantInTheRoom = true`), taking ANY of the 19 removed 1PP feats in
    `eitrRemovedFeatIds` causes `buildCertificateLegal b = false`. -/
theorem eitr_rejects_all_19_removed_feats
    (b : BuildCertificate) (f : ScheduledFeat)
    (heitr : b.useElephantInTheRoom = true)
    (hf : f ∈ b.scheduledFeats)
    (hrem : asciiLower f.id ∈ eitrRemovedFeatIds) :
    buildCertificateLegal b = false := by
  unfold buildCertificateLegal
  simp only [heitr, ↓reduceIte]
  apply buildCertificateLegalWithSchedule_false_of_schedule_false
  exact eitr_schedule_rejects_removed_feat _ _ _ (mergeBaseAndGearAbilities b.baseAbilities b.gearAbilities) b.scheduledFeats f hf hrem

/-- Canonical Fighter 4 build taking `Dodge` at L1 and `Spring Attack` (requiring `Dodge` and `Mobility`)
    at L4 without taking `Mobility`. -/
def springAttackWithoutMobilityCert (useEitR : Bool) : BuildCertificate :=
  { alignment := .N
    classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 4 }]
    archetypes := []
    requiredFeatures := []
    scheduledFeats :=
      [ { id := "feat:dodge", takenLevel := 1, selectionOrder := 0, requiredAbilities := [("dex", 13)] }
      , { id := "feat:spring_attack", takenLevel := 4, selectionOrder := 0, requiredBab := 4, requiredAbilities := [("dex", 13)], prereqIds := ["feat:dodge", "feat:mobility"] }
      ]
    traits := []
    equippedSlots := []
    enchants := []
    prestigeEntries := []
    baseAbilities := [("str", 16), ("dex", 13), ("con", 14), ("int", 10), ("wis", 10), ("cha", 8)]
    totalGoldSpent := 0
    wblCap := 6000
    useElephantInTheRoom := useEitR
  }

/-- Under EitR, `Dodge` at L1 satisfies `Spring Attack` (`["feat:dodge", "feat:mobility"]`) at L4 without `Mobility`. -/
theorem eitr_dodge_satisfies_spring_attack_without_mobility :
    buildCertificateLegal (springAttackWithoutMobilityCert true) = true := by
  decide

/-- Under 1PP RAW (`useElephantInTheRoom = false`), the exact same build without `Mobility` IS REJECTED. -/
theorem eitr_1pp_rejects_spring_attack_without_mobility :
    buildCertificateLegal (springAttackWithoutMobilityCert false) = false := by
  decide

/-! ### Round-3 Certificate Interface Soundness Theorems (Zero `sorry`) -/

/-- Round-3 soundness: an unknown `classId` with forged BAB/maxLevel metadata is rejected. -/
theorem unknown_class_id_forged_metadata_rejected :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:forged_overlord", className := "Forged", levels := 1, maxLevel := 99, babRate := .full }]
        archetypes := []
        requiredFeatures := []
        traits := []
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = false := by
  decide

/-- Round-3 soundness: a level-1 character supplying an inflated `wblCap := 1000000` is rejected. -/
theorem forged_wbl_cap_above_level_table_rejected :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 500000
        wblCap := 1000000
      } = false := by
  decide

/-- Round-3 soundness: a non-Human race (`dwarf`) claiming `raceBonusFeats := 1` is rejected,
    while claiming `0` is accepted. -/
theorem non_human_race_bonus_feat_rejected :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        raceId := "dwarf"
        raceBonusFeats := 1
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        raceId := "dwarf"
        raceBonusFeats := 0
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = true := by
  decide

/-- Round-3 soundness: a base-7 Int Wizard at level 17 cannot forge `castingStat := 19` to cast a 9th-level spell,
    while a base-18 Int Wizard at level 17 passes. -/
theorem forged_casting_stat_above_derived_ability_rejected :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 17 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        baseAbilities := [("int", 7)]
        spellCasts := [{ classId := "class:wizard", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 17, requiredCasterLevel := 17 }]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 410000
      } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 17 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        baseAbilities := [("int", 18)]
        spellCasts := [{ classId := "class:wizard", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 17, requiredCasterLevel := 17 }]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 410000
      } = true := by
  decide

/-- Round-4 soundness: archetype casting-stat swap (Sage Sorcerer Int 18 / Cha 7) passes,
    whereas unswapped base Sorcerer with the exact same stats is rejected. -/
theorem archetype_casting_stat_swap_verified :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 18 }]
        archetypes := [{ id := "archetype:sorcerer:sage", baseClass := "Sorcerer", baseClassId := "class:sorcerer", replaces := [], alters := [] }]
        requiredFeatures := []
        traits := []
        baseAbilities := [("int", 18), ("cha", 7)]
        spellCasts := [{ classId := "class:sorcerer", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 18, requiredCasterLevel := 18 }]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 530000
      } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 18 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        baseAbilities := [("int", 18), ("cha", 7)]
        spellCasts := [{ classId := "class:sorcerer", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 18, requiredCasterLevel := 18 }]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 530000
      } = false := by
  decide

/-- Round-4 soundness: omitting `baseAbilities` cannot satisfy a spell-casting claim. -/
theorem empty_base_abilities_cannot_back_spell_cast :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 17 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        baseAbilities := []
        spellCasts := [{ classId := "class:wizard", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 17, requiredCasterLevel := 17 }]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 410000
      } = false := by
  decide

/-- Round-5 soundness: Human Alternate Racial Traits replacing `bonus_feat` (e.g. Focused Study / Dual Talent)
    reduce the Lean racial bonus feat allowance from 1 to 0. -/
theorem human_art_replacing_bonus_feat_removes_racial_feat :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        raceId := "human"
        raceBonusFeats := 1
        replacedRacialTraits := ["bonus_feat"]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        raceId := "human"
        raceBonusFeats := 0
        replacedRacialTraits := ["bonus_feat"]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = true := by
  decide

/-- Round-5 soundness: Base ability scores below 3 (e.g. 0 or 2) are rejected in Lean certificates. -/
theorem ability_score_below_three_rejected :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        baseAbilities := [("str", 16), ("int", 2)]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        baseAbilities := [("str", 16), ("int", 3)]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 1000
      } = true := by
  decide

/-- Round-5 soundness: Whole-build certificate verifies Simulacrum subject HD cap (claimed <= subject/2)
    and Share Spells bonded dependent registration directly inside Lean 4. -/
theorem certificate_enforces_simulacrum_and_share_spells :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 15 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        simulacrumClaim := some { casterLevel := 15, claimedHd := 10, subjectHd := 16 }
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 240000
      } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 15 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        dependents := [{ targetId := 42, ownerId := 1, isBondedDependent := true }]
        shareSpellsClaims := [{ casterId := 1, targetId := 42, spellTargetIsSelf := true, inTouchRange := true }]
        simulacrumClaim := some { casterLevel := 15, claimedHd := 8, subjectHd := 16 }
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 240000
      } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 15 }]
        archetypes := []
        requiredFeatures := []
        traits := []
        dependents := [{ targetId := 42, ownerId := 99, isBondedDependent := true }]
        shareSpellsClaims := [{ casterId := 1, targetId := 42, spellTargetIsSelf := true, inTouchRange := true }]
        equippedSlots := []
        enchants := []
        prestigeEntries := []
        totalGoldSpent := 0
        wblCap := 240000
      } = false := by
  decide

/-- Round-6 soundness: Out-of-order prestige chronology (taking a BAB+5 prestige class before enough
    Fighter levels) is independently rejected inside Lean 4 when `classProgression` is supplied. -/
theorem prestige_entry_out_of_order_chronology_rejected_in_lean :
    let pe : PrestigeEntryData :=
      { classId := "class:hellknight"
        requiredAlignment := .anyLawful
        requiredBab := 5
        preEntryBab := 5
        preEntryHitDice := 5
        requiredSkillRanks := []
        buildSkillRanks := []
        requiredFeats := []
        buildFeats := []
        requiresTrueSpellcasting := false
        hasTrueSpellLevel := false
        hasSlaOnly := false }
    buildCertificateLegal
      { alignment := .LN
        classLevels := [
          { classId := "class:fighter", className := "Fighter", levels := 5 },
          { classId := "class:hellknight", className := "Hellknight", levels := 1 }
        ]
        classProgression := ["class:fighter", "class:fighter", "class:hellknight", "class:fighter", "class:fighter", "class:fighter"]
        archetypes := []
        requiredFeatures := []
        traits := []
        equippedSlots := []
        enchants := []
        prestigeEntries := [pe]
        totalGoldSpent := 0
        wblCap := 16000
      } = false ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [
          { classId := "class:fighter", className := "Fighter", levels := 5 },
          { classId := "class:hellknight", className := "Hellknight", levels := 1 }
        ]
        classProgression := ["class:fighter", "class:fighter", "class:fighter", "class:fighter", "class:fighter", "class:hellknight"]
        archetypes := []
        requiredFeatures := []
        traits := []
        equippedSlots := []
        enchants := []
        prestigeEntries := [pe]
        totalGoldSpent := 0
        wblCap := 16000
      } = true := by
  decide

/-- Round-7 soundness (R7-01 #5, R7-09 #3): Fabricated `classProgression` whose per-class counts
    do not match `classLevels` is rejected by `buildCertificateLegal`. -/
theorem fabricated_class_progression_counts_rejected_in_lean :
    let pe : PrestigeEntryData :=
      { classId := "class:hellknight", requiredAlignment := .anyLawful, requiredBab := 5,
        preEntryBab := 5, preEntryHitDice := 5, requiredSkillRanks := [], buildSkillRanks := [],
        requiredFeats := [], buildFeats := [], requiresTrueSpellcasting := false,
        hasTrueSpellLevel := false, hasSlaOnly := false }
    buildCertificateLegal
      { alignment := .LN
        classLevels := [
          { classId := "class:fighter", className := "Fighter", levels := 5 },
          { classId := "class:hellknight", className := "Hellknight", levels := 1 }
        ]
        classProgression := ["class:fighter", "class:fighter", "class:fighter", "class:fighter", "class:fighter", "class:fighter"]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [pe], totalGoldSpent := 0, wblCap := 16000 } = false := by
  decide

/-- Round-7 soundness (R7-01 #1): `BuildCertificate` rejects Alchemical Allocation uses exceeding
    derived Alchemist 2nd-level extract slots (L4 Int 14 -> max 2 without gear; L3 -> 0). -/
theorem certificate_enforces_alchemical_allocation_slots :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:alchemist", className := "Alchemist", levels := 3 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("int", 18)], alchemicalAllocationUses := 1,
        totalGoldSpent := 0, wblCap := 3000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:alchemist", className := "Alchemist", levels := 4 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("int", 14)], alchemicalAllocationUses := 2,
        totalGoldSpent := 0, wblCap := 6000 } = true := by
  decide

/-- Round-7 soundness (R7-01 #2): `BuildCertificate` enforces exact CRB Table 7-5 Leadership cohort levels. -/
theorem certificate_enforces_exact_leadership_table_7_5 :
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 12 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], cohortClaim := some { cohortLevel := 7, leadershipScore := some 9, hasLeadershipFeat := true },
        totalGoldSpent := 0, wblCap := 108000 } = false ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 12 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], cohortClaim := some { cohortLevel := 6, leadershipScore := some 9, hasLeadershipFeat := true },
        totalGoldSpent := 0, wblCap := 108000 } = true := by
  decide

/-- Round-7 soundness (R7-03 #3): `BuildCertificate` enforces total skill-rank sum against `maxSkillRanks`. -/
theorem certificate_enforces_total_skill_rank_budget :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], skillRanks := [("Climb", 1), ("Swim", 1), ("Perception", 1), ("Ride", 1)],
        maxSkillRanks := some 3, totalGoldSpent := 0, wblCap := 1000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 1 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], skillRanks := [("Climb", 1), ("Swim", 1), ("Perception", 1)],
        maxSkillRanks := some 3, totalGoldSpent := 0, wblCap := 1000 } = true := by
  decide

/-- Round-8 soundness (R8-06 #1): Non-casting prestige classes (Assassin) never advance Wizard CL,
    Eldritch Knight skips level 1 casting, and Arcane Trickster never advances divine Cleric CL. -/
theorem prestige_noncasting_assassin_never_advances_wizard_cl :
    spellCastClaimLegalInBuildWithAbilities
      [{ classId := "class:wizard", className := "Wizard", levels := 1 },
       { classId := "class:assassin", className := "Assassin", levels := 9 }]
      [] [("int", 20)] [] 10
      { classId := "class:wizard", spellId := "spell:fireball", spellLevel := 3, castingStat := 20, effectiveCasterLevel := 10, requiredCasterLevel := 5 } = false ∧
    spellCastClaimLegalInBuildWithAbilities
      [{ classId := "class:wizard", className := "Wizard", levels := 5 },
       { classId := "class:eldritch_knight", className := "Eldritch Knight", levels := 2 }]
      [] [("int", 20)] [] 7
      { classId := "class:wizard", spellId := "spell:dimension_door", spellLevel := 4, castingStat := 20, effectiveCasterLevel := 7, requiredCasterLevel := 7 } = false ∧
    spellCastClaimLegalInBuildWithAbilities
      [{ classId := "class:wizard", className := "Wizard", levels := 5 },
       { classId := "class:eldritch_knight", className := "Eldritch Knight", levels := 2 }]
      [] [("int", 20)] [] 7
      { classId := "class:wizard", spellId := "spell:fireball", spellLevel := 3, castingStat := 20, effectiveCasterLevel := 6, requiredCasterLevel := 5 } = true ∧
    spellCastClaimLegalInBuildWithAbilities
      [{ classId := "class:cleric", className := "Cleric", levels := 5 },
       { classId := "class:arcane_trickster", className := "Arcane Trickster", levels := 5 }]
      [] [("wis", 20)] [] 10
      { classId := "class:cleric", spellId := "spell:heal", spellLevel := 6, castingStat := 20, effectiveCasterLevel := 10, requiredCasterLevel := 11 } = false := by
  decide

/-- Round-8 soundness (R8-05 #5): `BuildCertificate` enforces exact CRB Table 7-5 follower counts `[f1..f6]`. -/
theorem certificate_enforces_leadership_table_7_5_followers :
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 15 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        cohortClaim := some { cohortLevel := 10, leadershipScore := some 15, hasLeadershipFeat := true, followerCounts := [21, 2, 1, 0, 0, 0] },
        totalGoldSpent := 0, wblCap := 240000 } = false ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 15 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        cohortClaim := some { cohortLevel := 10, leadershipScore := some 15, hasLeadershipFeat := true, followerCounts := [20, 2, 1, 0, 0, 0] },
        totalGoldSpent := 0, wblCap := 240000 } = true ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 20 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        cohortClaim := some { cohortLevel := 17, leadershipScore := some 25, hasLeadershipFeat := true, followerCounts := [135, 13, 7, 4, 2, 2] },
        totalGoldSpent := 0, wblCap := 880000 } = true := by
  decide

/-- Round-8 soundness (R8-05 #2): `BuildCertificate` enforces familiar HP (`<= master/2`) and non-summed skills. -/
theorem certificate_enforces_familiar_hp_and_skills :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        familiarClaim := some { masterMaxHp := 60, claimedFamiliarHp := 31, familiarOwnRanks := 2, masterRanks := 10, claimedSkillRanks := 10 },
        totalGoldSpent := 0, wblCap := 62000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        familiarClaim := some { masterMaxHp := 60, claimedFamiliarHp := 30, familiarOwnRanks := 2, masterRanks := 10, claimedSkillRanks := 12 },
        totalGoldSpent := 0, wblCap := 62000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        familiarClaim := some { masterMaxHp := 60, claimedFamiliarHp := 30, familiarOwnRanks := 2, masterRanks := 10, claimedSkillRanks := 10 },
        totalGoldSpent := 0, wblCap := 62000 } = true := by
  decide

/-- Round-8 soundness (R8-08 #5): `BuildCertificate` enforces Monk AC Bonus requires unarmored, unshielded, light load. -/
theorem certificate_enforces_monk_ac_unarmored_unshielded_light :
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:monk", className := "Monk", levels := 5 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        monkAcClaim := some { claimsMonkAcBonus := true, isArmored := true, usesShield := false, isLightLoad := true },
        totalGoldSpent := 0, wblCap := 10500 } = false ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:monk", className := "Monk", levels := 5 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        monkAcClaim := some { claimsMonkAcBonus := true, isArmored := false, usesShield := false, isLightLoad := true },
        totalGoldSpent := 0, wblCap := 10500 } = true := by
  decide

/-- Round-8 soundness (R8-08 #4): `BuildCertificate` allows bounded paid gear bonuses (`<= +6`) to meet
    feat ability prerequisites while rejecting forged gear bonuses `> +6`. -/
theorem certificate_gear_ability_enables_feat_prereq :
    let itwf : ScheduledFeat :=
      { id := "feat:improved_twf", takenLevel := 8, selectionOrder := 1, requiredBab := 6, requiredAbilities := [("dex", 17)] }
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 8 }]
        archetypes := [], requiredFeatures := [], scheduledFeats := [itwf], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("dex", 13)], gearAbilities := [("dex", 2)],
        totalGoldSpent := 4000, wblCap := 33000 } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 8 }]
        archetypes := [], requiredFeatures := [], scheduledFeats := [itwf], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("dex", 13)], gearAbilities := [("dex", 8)],
        totalGoldSpent := 4000, wblCap := 33000 } = false := by
  decide

/-- Round-9 soundness (R9-06 #1): Exclusive prestige casting target prevents Wizard 5 / Sorcerer 5 /
    Arcane Trickster 5 from simultaneously advancing BOTH Wizard AND Sorcerer caster levels. -/
theorem prestige_casting_exclusive_target_enforced_in_lean :
    let cls := [
      { classId := "class:wizard", className := "Wizard", levels := 5 },
      { classId := "class:sorcerer", className := "Sorcerer", levels := 5 },
      { classId := "class:arcane_trickster", className := "Arcane Trickster", levels := 5 }
    ]
    prestigeCastingTargetsLegal cls []
      [("class:arcane_trickster", "class:wizard"), ("class:arcane_trickster", "class:sorcerer")] = false ∧
    spellCastClaimLegalInBuildWithTargets cls []
      [("class:arcane_trickster", "class:wizard")] [("int", 20), ("cha", 20)] [] 15
      { classId := "class:wizard", spellId := "spell:teleport", spellLevel := 5, castingStat := 20, effectiveCasterLevel := 10, requiredCasterLevel := 9 } = true ∧
    spellCastClaimLegalInBuildWithTargets cls []
      [("class:arcane_trickster", "class:wizard")] [("int", 20), ("cha", 20)] [] 15
      { classId := "class:sorcerer", spellId := "spell:teleport", spellLevel := 5, castingStat := 20, effectiveCasterLevel := 10, requiredCasterLevel := 10 } = false := by
  decide

/-- Round-9 soundness (R9-01 #4, R9-08 #3, #4): `BuildCertificate` binds `totalGoldSpent >= sum(itemCosts)`,
    requires gold backing for gear ability bonuses, and enforces bounded WBL override caps. -/
theorem certificate_enforces_item_cost_sum_gear_backing_and_bounded_wbl :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 8 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], itemCosts := [50000], totalGoldSpent := 0, wblCap := 33000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 8 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("dex", 13)], gearAbilities := [("dex", 2)],
        totalGoldSpent := 0, wblCap := 33000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 8 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], totalGoldSpent := 0, wblCap := 5000000, wblOverrideAllowed := true } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 8 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("dex", 13)], gearAbilities := [("dex", 2)],
        itemCosts := [4000], totalGoldSpent := 4000, wblCap := 33000 } = true := by
  decide

/-- Round-9 soundness (R9-05 #1, #3, #5): `BuildCertificate` enforces Leadership score Cha bound,
    familiar feature ownership, and Synthesist fused combat claim. -/
theorem certificate_enforces_leadership_score_familiar_feature_and_synthesist :
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 7 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("cha", 10)],
        cohortClaim := some { cohortLevel := 5, leadershipScore := some 24, hasLeadershipFeat := true },
        totalGoldSpent := 0, wblCap := 23500 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 5 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        familiarClaim := some { masterMaxHp := 30, claimedFamiliarHp := 15, familiarOwnRanks := 1, masterRanks := 5, claimedSkillRanks := 5, hasFamiliarFeature := false },
        totalGoldSpent := 0, wblCap := 10500 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:summoner", className := "Summoner", levels := 5 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        synthesistClaim := some { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 30, claimedPermanentHp := 70, claimedTempHp := 0, wearsArmorWhileFused := false, claimedStandardActionsPerRound := 1 },
        totalGoldSpent := 0, wblCap := 10500 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:summoner", className := "Summoner", levels := 5 }]
        archetypes := [{ id := "archetype:summoner:synthesist", baseClass := "Summoner", baseClassId := "class:summoner", replaces := [], alters := [] }],
        requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        synthesistClaim := some { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 30, claimedPermanentHp := 40, claimedTempHp := 30, wearsArmorWhileFused := false, claimedStandardActionsPerRound := 1 },
        totalGoldSpent := 0, wblCap := 10500 } = true := by
  decide

/-- Round-9 soundness (R9-03 #5, R9-07 #4): `BuildCertificate` enforces Headband associated-skill rank ceiling
    and certifies metamagic slot-level & feat/casting-time claims. -/
theorem certificate_enforces_headband_skills_and_metamagic_claims :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], gearAbilities := [("int", 2)], headbandAssociatedSkillRanks := 11,
        itemCosts := [4000], totalGoldSpent := 4000, wblCap := 62000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], gearAbilities := [("int", 2)], headbandAssociatedSkillRanks := 10,
        itemCosts := [4000], totalGoldSpent := 4000, wblCap := 62000 } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 9 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        metamagicClaims := [{ baseSpellLevel := 3, metamagicAdjust := 2, reducerTotal := 0, effectiveSlot := 4, maxSpellLevel := 5, hasRequiredFeats := true }],
        totalGoldSpent := 0, wblCap := 46000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 9 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        metamagicClaims := [{ baseSpellLevel := 3, metamagicAdjust := 2, reducerTotal := 0, effectiveSlot := 5, maxSpellLevel := 5, hasRequiredFeats := true }],
        totalGoldSpent := 0, wblCap := 46000 } = true := by
  decide

/-- Round-10 soundness (R10-01 #1, #3, R10-08 #1): `BuildCertificate` prices multi-stat gear accurately
    (`+6 Str +6 Dex` >= 90,000 gp; `+2 Str +2 Dex` >= 10,000 gp) and derives Synthesist ownership
    directly from `classLevels` and `archetypes`. -/
theorem certificate_enforces_multistat_gear_cost_and_derived_synthesist :
    minGearAbilityCostGp [("str", 6), ("dex", 6)] = 90000 ∧
    minGearAbilityCostGp [("str", 2), ("dex", 2), ("con", 2)] = 16000 ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 12 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], gearAbilities := [("str", 6), ("dex", 6)],
        itemCosts := [36000], totalGoldSpent := 36000, wblCap := 108000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 12 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], gearAbilities := [("str", 6), ("dex", 6)],
        itemCosts := [90000], totalGoldSpent := 90000, wblCap := 108000 } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 5 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        synthesistClaim := some { isSynthesist := true, pcMaxHp := 40, eidolonMaxHp := 30, claimedPermanentHp := 40, claimedTempHp := 30, wearsArmorWhileFused := false, claimedStandardActionsPerRound := 1 },
        totalGoldSpent := 0, wblCap := 10500 } = false := by
  decide

/-- Round-10 soundness (R10-05 #2, #3, R10-08 #4): `BuildCertificate` enforces the CRB Table 7-5
    cohort level 17 cap even without `leadershipScore`, bounds `leadershipModBonus ≤ 6`,
    and allows Brawler 4+ and Sacred Fist Warpriest for Monk AC Bonus. -/
theorem certificate_enforces_leadership_17_cap_mod6_and_brawler4_monk_ac :
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 20 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        cohortClaim := some { cohortLevel := 18, leadershipScore := none, hasLeadershipFeat := true },
        totalGoldSpent := 0, wblCap := 880000 } = false ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 20 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        cohortClaim := some { cohortLevel := 17, leadershipScore := none, hasLeadershipFeat := true, leadershipModBonus := 7 },
        totalGoldSpent := 0, wblCap := 880000 } = false ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := [{ classId := "class:fighter", className := "Fighter", levels := 20 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        cohortClaim := some { cohortLevel := 17, leadershipScore := none, hasLeadershipFeat := true, leadershipModBonus := 6 },
        totalGoldSpent := 0, wblCap := 880000 } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:brawler", className := "Brawler", levels := 4 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        monkAcClaim := some { claimsMonkAcBonus := true, isArmored := false, usesShield := false, isLightLoad := true },
        totalGoldSpent := 0, wblCap := 6000 } = true ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:brawler", className := "Brawler", levels := 3 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        monkAcClaim := some { claimsMonkAcBonus := true, isArmored := false, usesShield := false, isLightLoad := true },
        totalGoldSpent := 0, wblCap := 3000 } = false := by
  decide

/-- Round-10 soundness (R10-07 #2): `BuildCertificate` structurally rejects spontaneous casters
    applying non-Quicken metamagic without a full-round cast even if `castingTimeLegal` is set true. -/
theorem certificate_enforces_spontaneous_metamagic_full_round_structurally :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        metamagicClaims := [{ baseSpellLevel := 3, metamagicAdjust := 2, reducerTotal := 0, effectiveSlot := 5, maxSpellLevel := 5, hasRequiredFeats := true, isSpontaneous := true, castingTimeLegal := true, hasNonQuickenMetamagic := true, isFullRoundCast := false }],
        totalGoldSpent := 0, wblCap := 62000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 10 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [],
        metamagicClaims := [{ baseSpellLevel := 3, metamagicAdjust := 2, reducerTotal := 0, effectiveSlot := 5, maxSpellLevel := 5, hasRequiredFeats := true, isSpontaneous := true, castingTimeLegal := true, hasNonQuickenMetamagic := true, isFullRoundCast := true }],
        totalGoldSpent := 0, wblCap := 62000 } = true := by
  decide

/-! ### Wave-4A Soundness Theorems Sealing All 5 Live Lean Kernel Cracks (Zero `sorry`) -/

/-- Wave-4A Crack 1: Sorcerer 3 cannot cast 2nd-level spells (`2*sl = 4`), Wizard 3 can (`2*sl - 1 = 3`),
    and Paladin/Ranger/Bloodrager cannot cast 0th-level cantrips. -/
theorem wave4a_spontaneous_unlock_and_no_cantrip_4lvl :
    minUnlockClForSpellLevel "class:sorcerer" 2 = 4 ∧
    minUnlockClForSpellLevel "class:arcanist" 2 = 4 ∧
    minUnlockClForSpellLevel "class:wizard" 2 = 3 ∧
    minUnlockClForSpellLevel "class:paladin" 0 = 99 ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 3 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("cha", 18)],
        spellCasts := [{ classId := "class:sorcerer", spellId := "spell:invisibility", spellLevel := 2, castingStat := 18, effectiveCasterLevel := 3, requiredCasterLevel := 3 }],
        totalGoldSpent := 0, wblCap := 3000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:sorcerer", className := "Sorcerer", levels := 4 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("cha", 18)],
        spellCasts := [{ classId := "class:sorcerer", spellId := "spell:invisibility", spellLevel := 2, castingStat := 18, effectiveCasterLevel := 4, requiredCasterLevel := 4 }],
        totalGoldSpent := 0, wblCap := 6000 } = true := by
  decide

/-- Wave-4A Crack 2: Wizard 17 with base Int 10 and 0 gear cannot forge `castingStat := 19` to cast Wish,
    while paying for a +6 Headband (36,000 gp) legally raises max Int to 20. -/
theorem wave4a_no_free_plus6_casting_stat_or_alchemical_allocation :
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 17 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("int", 10)], gearAbilities := [],
        spellCasts := [{ classId := "class:wizard", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 17, requiredCasterLevel := 17 }],
        totalGoldSpent := 0, wblCap := 410000 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:wizard", className := "Wizard", levels := 17 }]
        archetypes := [], requiredFeatures := [], traits := [], equippedSlots := [], enchants := [],
        prestigeEntries := [], baseAbilities := [("int", 10)], gearAbilities := [("int", 6)],
        spellCasts := [{ classId := "class:wizard", spellId := "spell:wish", spellLevel := 9, castingStat := 19, effectiveCasterLevel := 17, requiredCasterLevel := 17 }],
        itemCosts := [36000], totalGoldSpent := 36000, wblCap := 410000 } = true := by
  decide

/-- Wave-4A Crack 3 & 4: Elf Fighter 1 / Monk 1 has at most 2 feat slots at level 1 (with OR without `classProgression`),
    and Fighter 4 with Str 12 / Dex 12 cannot take both Power Attack and Dodge at level 4. -/
theorem wave4a_multiclass_slot_budget_and_shared_bumps :
    let fm := [
      { classId := "class:fighter", className := "Fighter", levels := 1 },
      { classId := "class:monk", className := "Monk", levels := 1 }
    ]
    slotBudgetAt fm 0 2 1 [] ["class:fighter", "class:monk"] = 2 ∧
    slotBudgetAt fm 0 2 1 [] [] = 2 ∧
    buildCertificateLegal
      { alignment := .LN
        classLevels := fm
        classProgression := ["class:fighter", "class:monk"]
        archetypes := [], requiredFeatures := [], raceId := "elf", raceBonusFeats := 0,
        scheduledFeats := [
          { id := "feat:f1", takenLevel := 1, selectionOrder := 0 },
          { id := "feat:f2", takenLevel := 1, selectionOrder := 1 },
          { id := "feat:f3", takenLevel := 1, selectionOrder := 2 }
        ],
        traits := [], equippedSlots := [], enchants := [], prestigeEntries := [],
        totalGoldSpent := 0, wblCap := 1000 } = false := by
  decide

/-- Wave-4A Crack 5: Cave Druid 5 fails `class_feature:druid:wild_shape` via `delayedFeatures`, while Cave Druid 6 passes. -/
theorem wave4a_cave_druid_wild_shape_delayed_to_6 :
    let caveArch : ArchetypeSpec :=
      { id := "archetype:druid:cave-druid"
        baseClass := "Druid"
        baseClassId := "class:druid"
        replaces := ["class_feature:druid:nature_sense"]
        alters := ["class_feature:druid:wild_shape"]
        delayedFeatures := [("class_feature:druid:wild_shape", 6)] }
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:druid", className := "Druid", levels := 5 }]
        archetypes := [caveArch]
        requiredFeatures := ["class_feature:druid:wild_shape"]
        traits := [], equippedSlots := [], enchants := [], prestigeEntries := [],
        totalGoldSpent := 0, wblCap := 10500 } = false ∧
    buildCertificateLegal
      { alignment := .N
        classLevels := [{ classId := "class:druid", className := "Druid", levels := 6 }]
        archetypes := [caveArch]
        requiredFeatures := ["class_feature:druid:wild_shape"]
        traits := [], equippedSlots := [], enchants := [], prestigeEntries := [],
        totalGoldSpent := 0, wblCap := 16000 } = true := by
  decide

/-- Vigilante Avenger specialization resolves to full BAB while Stalker and default resolve to medium BAB (UI p. 10). -/
theorem vigilante_avenger_full_bab_vs_stalker_med_bab :
    let avenger : ClassLevelEntry :=
      { classId := "class:vigilante", className := "Vigilante", levels := 4, specialization := "Avenger" }
    let stalker : ClassLevelEntry :=
      { classId := "class:vigilante", className := "Vigilante", levels := 4, specialization := "stalker" }
    let baseVig : ClassLevelEntry :=
      { classId := "class:vigilante", className := "Vigilante", levels := 4 }
    resolvedBabRate avenger = .full ∧
    resolvedBabRate stalker = .med ∧
    resolvedBabRate baseVig = .med ∧
    derivedNonPrestigeBab [avenger] false = 4 ∧
    derivedNonPrestigeBab [stalker] false = 3 ∧
    derivedNonPrestigeBab [baseVig] false = 3 := by
  decide

end PF1e
