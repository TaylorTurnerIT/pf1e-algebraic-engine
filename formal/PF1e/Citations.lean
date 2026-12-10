namespace PF1e

/-- Provenance metadata linking every formal PF1e axiom to its Paizo source book and errata/FAQ. -/
structure RuleCitation where
  axiomId : String
  sourceBook : String
  pageRef : String
  errataUrl : Option String := none
  errataSummary : String := ""
  originalBookVerified : Bool := false
  deriving Repr, DecidableEq

def citeBonusStacking : RuleCitation :=
  { axiomId := "A_BONUS_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 208"
    errataSummary := "Bonuses of the same type do not stack except Dodge, untyped, most circumstance, and racial; penalties always stack." }

def citeSameSourceNoStack : RuleCitation :=
  { axiomId := "A_BONUS_02"
    sourceBook := "Core Rulebook"
    pageRef := "p. 208"
    errataSummary := "Bonuses from the same source never stack, even if they are dodge or untyped." }

def citeSameAbilityUntyped : RuleCitation :=
  { axiomId := "A_BONUS_03"
    sourceBook := "Core Rulebook"
    pageRef := "p. 208 (FAQ)"
    errataUrl := some "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9sgk"
    errataSummary := "Do not add the same ability modifier twice to the same roll or stat as an untyped bonus." }

def citeRacialStacking : RuleCitation :=
  { axiomId := "A_BONUS_04"
    sourceBook := "Core Rulebook"
    pageRef := "p. 211"
    errataSummary := "Racial bonuses from different sources stack." }

def citePolymorphSize : RuleCitation :=
  { axiomId := "A_POLY_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 212"
    errataSummary := "Polymorph effects do not stack with size-altering effects such as Enlarge Person." }

def citeKeenImprovedCrit : RuleCitation :=
  { axiomId := "A_EQUIP_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 127, p. 469"
    errataSummary := "Multiple effects that expand a weapon's critical threat range (Keen, Improved Critical) do not stack." }

def citeWeaponEnchantCap : RuleCitation :=
  { axiomId := "A_EQUIP_02"
    sourceBook := "Core Rulebook"
    pageRef := "p. 468"
    errataSummary := "Magic weapons and armor require at least a +1 enhancement bonus before adding special abilities, max +5 base enhancement, max +10 total equivalent." }

def citeArchetypeStacking : RuleCitation :=
  { axiomId := "A_ARCH_01"
    sourceBook := "Advanced Player's Guide"
    pageRef := "p. 71 (FAQ)"
    errataUrl := some "https://paizo.com/paizo/faq/v5748nruor1fn#v5748eaic9o4r"
    errataSummary := "A character may take multiple archetypes of the same class only if none replace or alter the same class feature; optional replacements (Qinggong Monk) are excluded unless conflicting swaps are chosen." }

def citeReplacedFeatureUnavailable : RuleCitation :=
  { axiomId := "A_ARCH_02"
    sourceBook := "Advanced Player's Guide"
    pageRef := "p. 71"
    errataSummary := "A class feature replaced by an archetype is lost and cannot satisfy feat, item, or prestige prerequisites." }

def citeUnchainedMutualExclusion : RuleCitation :=
  { axiomId := "A_CLASS_01"
    sourceBook := "Pathfinder Unchained"
    pageRef := "p. 8; APG p. 118; UC p. 13, p. 18"
    errataSummary := "A character cannot take levels in both a base class and its Unchained or Alternate class counterpart." }

def citeAlignmentMatrix : RuleCitation :=
  { axiomId := "A_ALIGN_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 31-70"
    errataSummary := "All class and prestige class alignment restrictions must be simultaneously satisfiable by a single character alignment." }

def citeSlaNotSpellcasting : RuleCitation :=
  { axiomId := "A_PRESTIGE_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 374 (2015 FAQ)"
    errataUrl := some "https://paizo.com/paizo/faq/v5748nruor1fm#v5748eaic9qow"
    errataSummary := "Spell-like abilities do not satisfy generic spellcasting prerequisites (such as ability to cast Nth-level arcane or divine spells) for prestige classes or feats." }

def citeTraitCategoryExclusivity : RuleCitation :=
  { axiomId := "A_TRAIT_01"
    sourceBook := "Advanced Player's Guide"
    pageRef := "p. 326"
    errataSummary := "A character may select at most one character trait from any single trait category, and trait bonuses never stack." }

def citeConditionEscalation : RuleCitation :=
  { axiomId := "A_COND_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 565-569"
    errataSummary := "Fear conditions escalate (Shaken -> Frightened -> Panicked), fatigue escalates (Fatigued -> Exhausted), and Uncanny Dodge prevents losing Dex to AC solely from being flat-footed." }

def citeSlotExclusivity : RuleCitation :=
  { axiomId := "A_SLOT_01"
    sourceBook := "Core Rulebook"
    pageRef := "p. 459"
    errataSummary := "Characters have 1 item per body slot, 2 ring slots, and unbounded slotless items." }

def citeArcaneSpellFailure : RuleCitation :=
  { axiomId := "A_ABILITY_TYPE_ASF"
    sourceBook := "Core Rulebook"
    pageRef := "p. 151, p. 221-222"
    errataSummary := "Arcane Spell Failure applies only to arcane spells with somatic components not removed by Still Spell; divine, psychic, and spell-like abilities ignore ASF." }

def citeSilenceVerbal : RuleCitation :=
  { axiomId := "A_ABILITY_TYPE_SILENCE"
    sourceBook := "Core Rulebook"
    pageRef := "p. 343, p. 221-222"
    errataSummary := "Silence blocks spells with verbal components unless modified by Silent Spell; psychic spells and spell-like abilities have no verbal components." }

def citeAntimagicFieldExceptions : RuleCitation :=
  { axiomId := "A_ABILITY_TYPE_AMF"
    sourceBook := "Core Rulebook"
    pageRef := "p. 242, p. 221-222"
    errataSummary := "Antimagic field suppresses magical abilities except Extraordinary, Natural, and explicitly exempt effects (such as Wall of Force, instantaneous conjurations, and artifacts)." }

def citeKineticistBurn : RuleCitation :=
  { axiomId := "A_OCCULT_01"
    sourceBook := "Occult Adventures"
    pageRef := "p. 11-12"
    errataSummary := "Kineticist daily burn cap is 3 + Con modifier (allowing negative modifiers), nonlethal burn damage equals 1 per character level per burn, and Gather Power requires both hands free." }

def citeFirearmMisfire : RuleCitation :=
  { axiomId := "A_POOL_01"
    sourceBook := "Ultimate Combat"
    pageRef := "p. 136-137"
    errataSummary := "Broken early firearms explode on a second misfire; advanced firearms gain the broken condition on misfire and never explode." }

def allCitations : List RuleCitation :=
  [ citeBonusStacking
  , citeSameSourceNoStack
  , citeSameAbilityUntyped
  , citeRacialStacking
  , citePolymorphSize
  , citeKeenImprovedCrit
  , citeWeaponEnchantCap
  , citeArchetypeStacking
  , citeReplacedFeatureUnavailable
  , citeUnchainedMutualExclusion
  , citeAlignmentMatrix
  , citeSlaNotSpellcasting
  , citeTraitCategoryExclusivity
  , citeConditionEscalation
  , citeSlotExclusivity
  , citeArcaneSpellFailure
  , citeSilenceVerbal
  , citeAntimagicFieldExceptions
  , citeKineticistBurn
  , citeFirearmMisfire
  ]

end PF1e
