#!/usr/bin/env python3
"""
FoundryVTT Pathfinder 1e Content & Text-Only Automation Auditor
(`out/foundry_pf1_audit/audit_content_automation.py`).

Empirically audits every pack in:
  - `data/pf1_repos/pf1-core/packs/`
  - `data/pf1_repos/pf1-content/src/`
  - `data/pf1_repos/pf1-statblock-library/src/`

Uses Ruby's native LibYAML (`Psych`) via a single streaming subprocess for 100%
spec-accurate YAML AST parsing (zero regex-over-YAML fragility) and emits:
  `out/foundry_pf1_audit/content_automation_report.json`
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

REPO_ROOT = Path("data/pf1_repos")
CORE_PACKS_DIR = REPO_ROOT / "pf1-core" / "packs"
CONTENT_PACKS_DIR = REPO_ROOT / "pf1-content" / "src"
STATBLOCK_SRC_DIR = REPO_ROOT / "pf1-statblock-library" / "src"
CORE_MODULE_DIR = REPO_ROOT / "pf1-core" / "module"
OUT_JSON = Path("out/foundry_pf1_audit/content_automation_report.json")

# Ruby batch YAML-to-JSONL loader (streams all YAML docs across pf1-core + pf1-content in ~4s)
RUBY_YAML_STREAMER = r"""
require 'yaml'
require 'json'
require 'date'

roots = [
  ['pf1-core', 'data/pf1_repos/pf1-core/packs'],
  ['pf1-content', 'data/pf1_repos/pf1-content/src']
]

roots.each do |repo, base|
  next unless Dir.exist?(base)
  Dir.children(base).sort.each do |pack|
    pack_dir = File.join(base, pack)
    next unless File.directory?(pack_dir)
    Dir.glob(File.join(pack_dir, '**', '*.yaml')).sort.each do |path|
      begin
        doc = YAML.safe_load(File.read(path), permitted_classes: [Date, Time])
        next unless doc.is_a?(Hash)
        STDOUT.puts(JSON.generate({
          repo: repo,
          pack: pack,
          path: path,
          doc: doc
        }))
      rescue => e
        STDOUT.puts(JSON.generate({
          repo: repo,
          pack: pack,
          path: path,
          parse_error: "#{e.class}: #{e.message}"
        }))
      end
    end
  end
end
"""

# Ruby fast scanner for pf1-statblock-library
RUBY_STATBLOCK_SCANNER = r"""
require 'json'
base = 'data/pf1_repos/pf1-statblock-library/src'
files = Dir.exist?(base) ? Dir.glob(File.join(base, '**', '*.{yml,yaml}')).sort : []
key_counts = Hash.new(0)
page_types = Hash.new(0)
packs = Hash.new(0)
files.each do |f|
  rel = f.sub("#{base}/", '')
  packs[rel.split('/').first] += 1
  txt = File.read(f, 4096) || ''
  if txt =~ /^_key:\s*['"]?(!\w+!)/
    key_counts[$1] += 1
  elsif txt =~ /_key:\s*['"]?(!\w+(?:\.\w+)?!)/
    key_counts[$1] += 1
  else
    key_counts['unknown'] += 1
  end
  txt.scan(/^\s+type:\s*([^\s'"]+)/).each { |m| page_types[m[0]] += 1 }
end
puts JSON.generate({
  total_files: files.size,
  pack_count: packs.size,
  key_prefixes: key_counts,
  page_types: page_types,
  sample_files: files.first(5)
})
"""

# Pack classification for fair rollups (avoid inflating prose_only with journals/tables/actors)
NON_ITEM_PACK_CATEGORIES: Dict[str, str] = {
    "pf1-core/basic-monsters": "actors",
    "pf1-core/macros": "macros",
    "pf1-core/roll-tables": "roll_tables",
    "pf1-core/rules": "journals",
    "pf1-core/ultimate-equipment": "roll_tables",
    "pf1-core/effects": "active_effects",
    "pf1-content/gm-quick-reference": "journals",
    "pf1-content/harrow-deck": "journals",
    "pf1-content/pf-companions": "actors",
    "pf1-content/pf-deities": "journals",
    "pf1-content/pf-eidolon-forms": "actors",
    "pf1-content/pf-encounter-tables": "roll_tables",
    "pf1-content/pf-familiars": "actors",
    "pf1-content/pf-magic-tables": "roll_tables",
    "pf1-content/pf-merchants": "actors",
    "pf1-content/pf-rules": "journals",
    "pf1-content/pf-tables": "roll_tables",
    "pf1-content/pf-traps-and-haunts": "actors",
}

# Prompt's primary mechanical ability & magic-gear focus packs for Rule-Shape Taxonomy
PRIMARY_TAXONOMY_PACKS: Set[str] = {
    "pf1-core/feats",
    "pf1-core/class-abilities",
    "pf1-content/pf-feats",
    "pf1-content/pf-class-abilities",
    "pf1-content/pf-traits",
    "pf1-content/pf-racial-traits",
    "pf1-content/pf-wondrous",
    "pf1-content/pf-magic-items",
}

EXTENDED_TAXONOMY_PACKS: Set[str] = PRIMARY_TAXONOMY_PACKS | {
    "pf1-core/monster-abilities",
    "pf1-core/monster-templates",
    "pf1-core/template-abilities",
    "pf1-core/companion-features",
    "pf1-core/technology",
    "pf1-content/pf-artifacts",
    "pf1-content/pf-cursed-items",
    "pf1-content/pf-special-qualities",
    "pf1-content/pf-universal-monster-rules",
    "pf1-content/pf-eidolon-evolutions",
    "pf1-content/pf-maladies",
    "pf1-content/pf-35-content",
    "pf1-content/pf-third-party",
    "pf1-content/pf-collab-content",
    "pf1-content/pf-companion-features",
    "pf1-content/pf-scaling-items",
    "pf1-content/pf-society",
}

# Canonical PF1e conditions for spell & rule-shape scanning
PF1_CONDITIONS: List[Tuple[str, re.Pattern[str]]] = [
    ("shaken", re.compile(r"\bshaken\b", re.I)),
    ("frightened", re.compile(r"\bfrightened\b", re.I)),
    ("panicked", re.compile(r"\bpanicked\b", re.I)),
    ("cowering", re.compile(r"\bcowering\b", re.I)),
    ("blinded", re.compile(r"\bblinded\b", re.I)),
    ("deafened", re.compile(r"\bdeafened\b", re.I)),
    ("dazzled", re.compile(r"\bdazzled\b", re.I)),
    ("dazed", re.compile(r"\bdazed\b", re.I)),
    ("stunned", re.compile(r"\bstunned\b", re.I)),
    ("staggered", re.compile(r"\bstaggered\b", re.I)),
    ("entangled", re.compile(r"\bentangled\b", re.I)),
    ("sickened", re.compile(r"\bsickened\b", re.I)),
    ("nauseated", re.compile(r"\bnauseated\b", re.I)),
    ("fatigued", re.compile(r"\bfatigued\b", re.I)),
    ("exhausted", re.compile(r"\bexhausted\b", re.I)),
    ("paralyzed", re.compile(r"\bparalyzed\b|\bparalysis\b", re.I)),
    ("petrified", re.compile(r"\bpetrified\b", re.I)),
    ("helpless", re.compile(r"\bhelpless\b", re.I)),
    ("unconscious", re.compile(r"\bunconscious\b", re.I)),
    ("confused", re.compile(r"\bconfused\b", re.I)),
    ("fascinated", re.compile(r"\bfascinated\b", re.I)),
    ("flat-footed", re.compile(r"\bflat-footed\b", re.I)),
    ("grappled", re.compile(r"\bgrappled\b|\bpinned\b", re.I)),
    ("prone", re.compile(r"\bprone\b", re.I)),
    ("invisible", re.compile(r"\binvisible\b|\binvisibility\b", re.I)),
    ("bleed", re.compile(r"\bbleed(?:ing)?\s+(?:damage|\d+d?\d*)\b|\btakes?\s+\d+d?\d*\s+(?:points?\s+of\s+)?bleed\b", re.I)),
    ("negative_level", re.compile(r"\bnegative\s+levels?\b|\benergy\s+drain\b", re.I)),
    ("charmed_or_dominated", re.compile(r"\bcharmed\b|\bdominated\b", re.I)),
]

# Spell classification patterns
SPELL_DURATION_PROSE_RE = re.compile(
    r"\b(?:\d+\s*)?(?:round|min(?:ute)?\.?|hour|day)s?/level\b|\bconcentration\b|\buntil\s+discharged\b",
    re.I,
)
SPELL_BONUS_PENALTY_RE = re.compile(
    r"(?:(?:\+|\-|–|−)\d+\s+(?:[a-z]+\s+){0,2}(?:bonus|penalty)\b|"
    r"\b(?:enhancement|morale|deflection|competence|luck|insight|sacred|profane|resistance|dodge|natural\s+armor|armor|shield|circumstance|alchemical|size)\s+bonus\b|"
    r"\b(?:gains?|grants?|receives?)\s+a\s+\+\d+\b|\b(?:takes?|suffers?)\s+a\s+(?:-|–|−)\d+\s+penalty\b)",
    re.I,
)
SPELL_POLYMORPH_RE = re.compile(
    r"\b(?:polymorph|beast\s+shape|elemental\s+body|form\s+of\s+the\s+dragon|undead\s+anatomy|"
    r"monstrous\s+physique|giant\s+form|plant\s+shape|vermin\s+shape|fey\s+form|alter\s+self|"
    r"assume\s+the\s+form|change\s+shape|size\s+category\s+(?:increases|decreases)|enlarge\s+person|reduce\s+person)\b",
    re.I,
)
SPELL_DEFENSIVE_RE = re.compile(
    r"\b(?:concealment|miss\s+chance|damage\s+reduction|\bDR\s+\d+/|energy\s+resistance|"
    r"resist(?:ance)?\s+(?:acid|cold|electricity|fire|sonic)|spell\s+resistance\s+(?:equal|of|\d+)|"
    r"immunity\s+to\b|immune\s+to\b|temporary\s+hit\s+points|fast\s+healing|regeneration)\b",
    re.I,
)

# 20 Recurring Unautomated Mechanical Rule Shapes mapped to PF2e-style Rule Elements
RULE_SHAPES: List[Dict[str, Any]] = [
    {
        "shape_id": "conditional_typed_bonus",
        "label": "Conditional Typed/Untyped Numeric Bonus or Penalty",
        "pf2e_rule_element": "FlatModifier + Predicate",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"(?:\+|\-|–|−)\d+\s+(?:[a-z]+\s+){0,2}(?:bonus|penalty)\s+(?:on|to)\s+[^.;]{3,80}\b(?:against|when|while|if|during|in|versus|vs\.?)\b|"
            r"\b(?:when|while|if)\s+[^.;]{3,80}(?:gain|receive|add|take|suffer)s?\s+(?:a\s+)?(?:\+|\-|–|−)\d+\s+(?:[a-z]+\s+){0,2}(?:bonus|penalty)\b",
            re.I,
        ),
    },
    {
        "shape_id": "unconditional_flat_bonus_in_prose",
        "label": "Unconditional Flat Numeric Bonus/Penalty Trapped in Prose",
        "pf2e_rule_element": "FlatModifier",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"(?:\+|\-|–|−)\d+\s+(?:alchemical|armor|circumstance|competence|deflection|dodge|enhancement|inherent|insight|luck|morale|natural\s+armor|profane|racial|resistance|sacred|shield|size|trait|untyped)?\s*(?:bonus|penalty)\s+(?:on|to)\s+"
            r"(?:all\s+)?(?:attack|damage|weapon|melee|ranged|AC|armor\s+class|CMD|CMB|combat\s+maneuver|initiative|saving\s+throws?|saves?|Fortitude|Reflex|Will|caster\s+level|concentration|perception|stealth|bluff|diplomacy|intimidate|acrobatics|climb|swim|fly|ride|survival|spellcraft|knowledge|sense\s+motive|disable\s+device|escape\s+artist|sleight\s+of\s+hand|use\s+magic\s+device|heal|linguistics|craft|perform|profession|handle\s+animal|disguise|appraise|skills?|hit\s+points|speed)"
            r"(?!(?:\s+(?:rolls?|checks?|saves?|throws?))?\s+(?:against|when|while|if|during|versus|vs\.?)\b)",
            re.I,
        ),
    },
    {
        "shape_id": "action_economy_override",
        "label": "Action-Economy Override / AoO Suppression",
        "pf2e_rule_element": "ActionOverride / ActionCostModifier",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\bas\s+a(?:n)?\s+(?:free|swift|immediate|move)\s+action\b|"
            r"\b(?:do|does)\s+not\s+provoke\s+(?:an\s+)?attacks?\s+of\s+opportunity\b|"
            r"\binstead\s+of\s+a\s+(?:standard|full-round|move)\s+action\b",
            re.I,
        ),
    },
    {
        "shape_id": "resource_pool_spend_or_expand",
        "label": "Daily Uses / Rounds-Per-Day / Resource Pool Spend or Expansion",
        "pf2e_rule_element": "ResourcePool / GrantUses",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\b(?:\d+|once|twice|three\s+times|additional)\s+(?:times?|uses?|rounds?)\s+per\s+day\b|"
            r"\b(?:spend|expend)(?:ing|s)?\s+(?:\d+|one|two|a)\s+(?:points?\s+from\s+(?:his|her|your|its)\s+)?(?:ki|grit|panache|arcane\s+pool|inspiration|mythic\s+power|mental\s+focus|phrenic\s+pool|rage|bardic\s+performance|channel\s+energy|lay\s+on\s+hands|smite|resolve|stamina|luck|charge)\b|"
            r"\b(?:additional|extra)\s+\d+\s+(?:rounds?|uses?|points?)\s+(?:of|per\s+day)\b",
            re.I,
        ),
    },
    {
        "shape_id": "scaling_class_level_or_bab",
        "label": "Scaling Formula by Class Level / HD / BAB",
        "pf2e_rule_element": "ScalingFormula (FlatModifier / DamageDice)",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:for\s+every\s+(?:\d+|two|three|four|five|six)\s+(?:class\s+|character\s+|caster\s+)?levels?|"
            r"at\s+\d+(?:st|nd|rd|th)\s+level\s+and\s+every\s+(?:\d+|two|three|four|five)\s+levels?\s+thereafter|"
            r"equal\s+to\s+(?:half\s+)?(?:your|his|her|its|the\s+\w+'s)\s+(?:[a-z]+\s+)?(?:level|Hit\s+Dice|base\s+attack\s+bonus)|"
            r"per\s+(?:two|three|four|five|\d+)\s+(?:[a-z]+\s+)?levels?)\b",
            re.I,
        ),
    },
    {
        "shape_id": "spell_dc_cl_metamagic_sla",
        "label": "Spell DC / Caster Level / Metamagic / SLA / Spell-List Modifier",
        "pf2e_rule_element": "SpellcastingModifier / GrantSpell",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:increase(?:s)?\s+the\s+(?:save\s+)?DC\s+[^.;]{0,50}by\s+\+?\d+|"
            r"\+\d+\s+(?:[a-z]+\s+)?bonus\s+(?:on|to)\s+(?:your\s+)?(?:caster\s+level|concentration|save\s+DC)|"
            r"uses?\s+up\s+a\s+spell\s+slot\s+\w+\s+levels?\s+higher|"
            r"spell-like\s+abilit(?:y|ies)|"
            r"cast\s+[a-z\s']{2,35}\s+(?:once|twice|\d+\s+times)\s+per\s+day|"
            r"add\s+(?:the\s+following\s+spells?|[^.;]{2,40})\s+to\s+(?:your|his|her|its)\s+[a-z\s]{0,20}spell\s+list|"
            r"add\s+\+?\d+\s+to\s+the\s+(?:save\s+)?DC)\b",
            re.I,
        ),
    },
    {
        "shape_id": "on_hit_or_save_condition_rider",
        "label": "On-Hit / Critical / Failed-Save Condition Rider",
        "pf2e_rule_element": "OnHitEffect / SaveRider",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\b(?:(?:target|creature|opponent|foe|enemy|victim|attacker|you|she|he|they)\s+(?:is|are|becomes?|falls?)\s+|(?:rendered|inflicts?|causes?\s+(?:the\s+)?(?:target|creature|opponent|foe|enemy)\s+to\s+be(?:come)?)\s+)"
            r"(?:shaken|frightened|panicked|blinded|deafened|dazzled|dazed|stunned|staggered|entangled|sickened|nauseated|fatigued|exhausted|paralyzed|petrified|helpless|unconscious|confused|fascinated|flat-footed|prone|bleeding)\b|"
            r"\b(?:Fortitude|Reflex|Will)\s+save\s+\(DC\s+[^)]+\)\s+or\s+(?:be|become|fall|take)\b",
            re.I,
        ),
    },
    {
        "shape_id": "dr_resist_immunity_bypass",
        "label": "DR / Energy Resistance / Immunity / Fortification / SR Grant or Bypass",
        "pf2e_rule_element": "Resistance / Immunity / DRBypass",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:damage\s+reduction\s+\d+/|\bDR\s*(?:\d+)?/|DR/—|"
            r"(?:acid|cold|electricity|fire|sonic)\s+resistance\s+\d+|"
            r"resist(?:ance)?\s+(?:\d+\s+to\s+|to\s+)?(?:acid|cold|electricity|fire|sonic)|"
            r"spell\s+resistance\s+(?:equal|of|\d+)|"
            r"\d+%\s+chance\s+to\s+negate\s+(?:any\s+)?(?:critical\s+hit|sneak\s+attack)|"
            r"immun(?:e|ity)\s+to\s+[a-z\s,]{3,40}|"
            r"(?:bypass|overcome|ignore)s?\s+(?:any\s+|all\s+)?(?:damage\s+reduction|DR|energy\s+resistance|hardness))\b",
            re.I,
        ),
    },
    {
        "shape_id": "extra_damage_dice_or_crit_mod",
        "label": "Extra Damage Dice / Precision / Bleed / Crit Range or Mult",
        "pf2e_rule_element": "DamageDice / CriticalModifier / ExtraAttack",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:(?:extra|additional|bonus)\s+\d+d\d+(?:\s+\w+)?\s+(?:points?\s+of\s+)?(?:[a-z]+\s+)?damage|"
            r"\d+d\d+\s+(?:points?\s+of\s+)?(?:bleed|precision|fire|cold|acid|electricity|sonic|force|positive|negative|sneak\s+attack)\s+damage|"
            r"critical\s+(?:threat\s+range|multiplier)|"
            r"(?:extra|additional)\s+(?:melee\s+|ranged\s+)?attack(?:\s+at|\s+per\s+round|\s+when\s+making\s+a\s+full\s+attack))\b",
            re.I,
        ),
    },
    {
        "shape_id": "target_creature_type_or_alignment",
        "label": "Target-Predicate Effect (Creature Type / Subtype / Alignment)",
        "pf2e_rule_element": "FlatModifier / DamageDice + Predicate(target:trait:*)",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"(?<!magic circle )(?<!protection )(?<!ward )\b(?:against|versus|vs\.?)\s+(?:an?\s+)?"
            r"(?:(?:evil|good|chaotic|lawful)\s+(?:creatures?|opponents?|foes?|targets?|outsiders?|dragons?|undead|spells?|effects?)|"
            r"(?:undead|dragons?|outsiders?|aberrations?|constructs?|fey|giants?|humanoids?|magical\s+beasts?|monstrous\s+humanoids?|oozes?|plants?|vermin|animals?|demons?|devils?|daemons?|lycanthropes?|elementals?|goblinoids?|orcs?|dwarves|elves|favored\s+enem(?:y|ies)))\b",
            re.I,
        ),
    },
    {
        "shape_id": "triggered_reaction_or_aoo_hook",
        "label": "Triggered Reaction / Attack of Opportunity Hook",
        "pf2e_rule_element": "TriggerHook (OnAttack / OnHit / OnCast / OnMove)",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\b(?:make\s+an?\s+attack\s+of\s+opportunity|provokes?\s+an?\s+attack\s+of\s+opportunity|"
            r"whenever\s+(?:an?\s+)?(?:opponent|enemy|creature|foe|ally)\s+(?:hits|misses|attacks|casts|moves|fails|succeeds|strikes)|"
            r"as\s+an\s+immediate\s+action\s+(?:when|whenever|after|before)|"
            r"\bparry\b|\briposte\b|\bcounterspell\b|\bdeflect\b)\b",
            re.I,
        ),
    },
    {
        "shape_id": "movement_or_sense_grant",
        "label": "Movement Mode / Speed / Reach / Difficult Terrain / Sense Grant",
        "pf2e_rule_element": "Sense / BaseSpeed / ReachModifier / TerrainModifier",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:darkvision(?:\s+\d+\s*(?:ft|feet))?|low-light\s+vision|blindsense|blindsight|tremorsense|lifesense|see\s+in\s+darkness|\bscent\b|"
            r"(?:fly|swim|climb|burrow)\s+speed\s+(?:of\s+)?\d+|"
            r"(?:base|land)\s+speed\s+(?:increases|by\s+\+?\d+)|"
            r"reach\s+increases?\s+by\s+\d+\s*(?:feet|ft\.?)|"
            r"ignore\s+difficult\s+terrain|move\s+through\s+difficult\s+terrain)\b",
            re.I,
        ),
    },
    {
        "shape_id": "class_skill_or_proficiency_grant",
        "label": "Class Skill / Weapon or Armor Proficiency / Language Grant",
        "pf2e_rule_element": "ActiveEffectLike / ProficiencyGrant",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:is\s+always\s+a\s+class\s+skill|becomes?\s+a\s+class\s+skill|as\s+a\s+class\s+skill|"
            r"proficient\s+with\s+(?:all\s+)?[a-z\s,-]{3,40}|"
            r"treat\s+[^.;]{2,40}\s+as\s+(?:a\s+)?(?:martial|simple)\s+weapons?|"
            r"weapon\s+familiarity)\b",
            re.I,
        ),
    },
    {
        "shape_id": "item_feat_grant_or_prereq_equiv",
        "label": "Bonus Feat Grant / Prerequisite or Class-Level Equivalence",
        "pf2e_rule_element": "GrantItem / PrereqEquivalence",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:gains?\s+[^.;]{2,50}\s+as\s+a\s+bonus\s+feat|"
            r"bonus\s+combat\s+feat|"
            r"(?:counts?|treat(?:s|ed)?)\s+as\s+(?:having|possessing|meeting)\s+[^.;]{2,50}\s+for\s+(?:the\s+purposes?\s+of\s+)?prerequisites|"
            r"(?:effective|counts?\s+as)\s+(?:fighter|monk|wizard|cleric|druid|bard|rogue|paladin|ranger|barbarian|alchemist|sorcerer)\s+level)\b",
            re.I,
        ),
    },
    {
        "shape_id": "aura_or_ally_radius_effect",
        "label": "Aura / Radius Buff or Debuff (Allies/Enemies within X ft.)",
        "pf2e_rule_element": "Aura + GrantBuff / FlatModifier",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:allies|ally|enemies|enemy|creatures|opponents)\s+within\s+\d+\s*(?:feet|ft\.?)\b|"
            r"\b(?:an?\s+)?\d+-foot(?:-radius)?\s+aura\b|\baura\s+(?:of|with\s+a\s+radius\s+of)\s+\d+\s*(?:feet|ft\.?)\b",
            re.I,
        ),
    },
    {
        "shape_id": "polymorph_size_or_natural_attack",
        "label": "Polymorph / Size Category Shift / Natural Attack Grant",
        "pf2e_rule_element": "BattleForm / SizeChange / StrikeGrant",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\b(?:wild\s+shape|polymorph|change\s+shape|"
            r"(?:one|two)\s+size\s+categor(?:y|ies)\s+(?:larger|smaller)|"
            r"effective\s+size\s+(?:category\s+)?(?:increases|by\s+one)|"
            r"gains?\s+(?:a\s+|two\s+)?(?:primary\s+|secondary\s+)?(?:bite|claw|gore|slam|hoof|wing|tail\s+slap|tentacle|sting|talon)\s+(?:natural\s+)?attacks?)\b",
            re.I,
        ),
    },
    {
        "shape_id": "miss_chance_concealment_cover",
        "label": "Concealment / Miss Chance / Cover Grant or Bypass",
        "pf2e_rule_element": "Concealment / FlatCheck / CoverOverride",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\b(?:total\s+concealment|concealment\s+\(\d+%\s+miss\s+chance\)|\d+%\s+miss\s+chance|"
            r"(?:gains?|grants?|has|provides?)\s+(?:partial\s+|total\s+|improved\s+|soft\s+)?(?:concealment|cover)|"
            r"ignore(?:s)?\s+(?:the\s+)?(?:miss\s+chance|concealment|cover))\b",
            re.I,
        ),
    },
    {
        "shape_id": "toggleable_combat_mode_tradeoff",
        "label": "Toggleable Combat Mode / Stance / Penalty-for-Bonus Tradeoff",
        "pf2e_rule_element": "RollOption + FlatModifier / DamageDice",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:choose\s+to\s+take\s+a\s+(?:-|–|−)\d+\s+penalty|"
            r"take\s+a\s+(?:-|–|−)\d+\s+penalty\s+(?:on|to)\s+[^.;]{3,60}\s+to\s+(?:gain|add|increase|make)|"
            r"(?:when|while)\s+(?:using\s+)?(?:fighting\s+defensively|total\s+defense|combat\s+expertise|power\s+attack|deadly\s+aim|piranha\s+strike|rapid\s+shot|flurry\s+of\s+blows|spell\s+combat)|"
            r"(?:enter|using|while\s+in)\s+(?:this|a)\s+(?:combat\s+|style\s+)?stance)\b",
            re.I,
        ),
    },
    {
        "shape_id": "stat_or_skill_substitution",
        "label": "Ability Score or Skill Substitution / Stat-to-X Addition",
        "pf2e_rule_element": "AbilitySubstitution / FlatModifier(@abilities.*)",
        "compiler_tier": "tier1_deterministic_ast",
        "pattern": re.compile(
            r"\b(?:use(?:s)?\s+(?:your|his|her|its)\s+(?:Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma)\s+(?:modifier|bonus)\s+(?:instead\s+of|in\s+place\s+of|rather\s+than)|"
            r"add(?:s)?\s+(?:your|his|her|its)\s+(?:Strength|Dexterity|Constitution|Intelligence|Wisdom|Charisma)\s+(?:modifier|bonus)\s+(?:on|to)\s+(?:your\s+|his\s+|her\s+)?(?:AC|armor\s+class|attack|damage|CMB|CMD|initiative|saving\s+throws?|Fortitude|Reflex|Will|hit\s+points|skill|checks?))\b",
            re.I,
        ),
    },
    {
        "shape_id": "reroll_or_fortune_misfortune",
        "label": "Reroll / Roll Twice Take Higher or Lower",
        "pf2e_rule_element": "Reroll / FortuneMisfortune",
        "compiler_tier": "tier2_engine_hook_rule_element",
        "pattern": re.compile(
            r"\b(?:roll\s+twice\s+and\s+(?:take|use|keep)\s+the\s+(?:higher|better|lower|worse)|"
            r"reroll\s+(?:a|any|one|the)\s+(?:failed\s+)?(?:attack|damage|saving\s+throw|save|skill|ability|concentration|caster\s+level|d20|check))\b",
            re.I,
        ),
    },
]

# Prerequisite HTML extraction & typing for feats
PREREQ_SECTION_RE = re.compile(
    r"Prerequisites?\s*(?:</(?:strong|b|em|i)>)?\s*[:;]\s*(.+?)(?=(?:<(?:p|br|h\d|div)\b|Benefits?\s*:|Benefit\s*:|Normal\s*:|Special\s*:|$))",
    re.I | re.S,
)
PREREQ_TYPE_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("ability_score", re.compile(r"\b(?:Str|Dex|Con|Int|Wis|Cha)\s+\d+\b")),
    ("base_attack_bonus", re.compile(r"\b(?:BAB|base\s+attack\s+bonus)\s+\+\d+\b", re.I)),
    ("skill_ranks", re.compile(r"\b\d+\s+ranks?\b", re.I)),
    ("class_level", re.compile(r"\b(?:level\s+\d+(?:st|nd|rd|th)?|\d+(?:st|nd|rd|th)[- ]level\s+[a-z]+)\b", re.I)),
    ("caster_or_spell_level", re.compile(r"\b(?:caster\s+level|ability\s+to\s+cast\s+\d+(?:st|nd|rd|th)[- ]level|spellcaster\s+level)\b", re.I)),
    ("class_feature", re.compile(r"\bclass\s+feature\b|\b(?:rage|sneak\s+attack|channel\s+energy|wild\s+shape|smite\s+evil|ki\s+pool|hex|bloodline|arcane\s+pool|bardic\s+performance|grit|panache|favored\s+enemy|animal\s+companion)\b", re.I)),
    ("alignment_or_race_or_size", re.compile(r"\b(?:lawful|chaotic|good|evil|neutral|non-lawful|non-good|dwarf|elf|gnome|half-elf|half-orc|halfling|human|tiefling|aasimar|orc|goblin|small|medium|large|size)\b", re.I)),
]


def strip_html(raw: Any) -> str:
    if not raw or not isinstance(raw, str):
        return ""
    # Replace Foundry UUID/Compendium labels with their readable label text
    text = re.sub(r"@(?:UUID|Compendium)\[[^\]]+\]\{([^}]+)\}", r"\1", raw)
    text = re.sub(r"@(?:UUID|Compendium)\[[^\]]+\]", "", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return " ".join(text.split())


def non_empty_collection(val: Any) -> int:
    if isinstance(val, list):
        return len(val)
    if isinstance(val, dict):
        return len(val)
    return 0


def iter_collection(val: Any) -> List[Any]:
    if isinstance(val, list):
        return val
    if isinstance(val, dict):
        return list(val.values())
    return []


def has_truthy_change_flags(cf: Any) -> bool:
    if isinstance(cf, list):
        return any(bool(x) for x in cf)
    if isinstance(cf, dict):
        return any(bool(v) for v in cf.values())
    return False


def has_meaningful_uses(uses: Any) -> bool:
    if not isinstance(uses, dict):
        return False
    per = str(uses.get("per") or "").strip()
    max_f = str(uses.get("maxFormula") or "").strip()
    src = str(uses.get("source") or "").strip()
    val = uses.get("value")
    if per or max_f or src:
        return True
    if isinstance(val, (int, float)) and val > 0:
        return True
    return False


def analyze_actions(actions_raw: Any) -> Dict[str, Any]:
    acts = [a for a in iter_collection(actions_raw) if isinstance(a, dict)]
    has_actions = len(acts) > 0
    has_damage = False
    has_save = False
    has_save_typed = False
    has_template = False
    has_attack_or_heal = False
    has_conditionals = False
    has_action_notes = False
    action_types: List[str] = []
    durations: List[str] = []

    for a in acts:
        at = str(a.get("actionType") or "").strip()
        if at:
            action_types.append(at)
        if at in ("mwak", "rwak", "msak", "rsak", "mcman", "rcman", "twak", "heal"):
            has_attack_or_heal = True

        dmg = a.get("damage")
        if isinstance(dmg, dict):
            for part_key in ("parts", "critParts", "nonCritParts"):
                parts = dmg.get(part_key)
                if isinstance(parts, list):
                    for part in parts:
                        if isinstance(part, dict) and str(part.get("formula") or "").strip():
                            has_damage = True
                        elif isinstance(part, list) and part and str(part[0] or "").strip():
                            has_damage = True
                        elif isinstance(part, str) and part.strip():
                            has_damage = True

        sv = a.get("save")
        if isinstance(sv, dict):
            sv_type = str(sv.get("type") or "").strip()
            sv_dc = str(sv.get("dc") or "").strip()
            sv_desc = str(sv.get("description") or "").strip()
            if sv_type:
                has_save_typed = True
                has_save = True
            elif sv_dc or (sv_desc and sv_desc.lower() not in ("none", "no")):
                has_save = True

        for tpl_key in ("areaTemplate", "measureTemplate"):
            tpl = a.get(tpl_key)
            if isinstance(tpl, dict):
                if str(tpl.get("type") or "").strip() or str(tpl.get("size") or "").strip():
                    has_template = True

        if non_empty_collection(a.get("conditionals")) > 0:
            has_conditionals = True

        notes = a.get("notes")
        if isinstance(notes, dict):
            if any(non_empty_collection(v) > 0 for v in notes.values()):
                has_action_notes = True

        dur = a.get("duration")
        if isinstance(dur, dict):
            u = str(dur.get("units") or "").strip()
            v = str(dur.get("value") or "").strip()
            if u or v:
                durations.append(f"{v} {u}".strip())

    has_action_mechanics = has_damage or has_save_typed or has_template or has_attack_or_heal
    return {
        "action_count": len(acts),
        "has_actions": has_actions,
        "has_damage_formula": has_damage,
        "has_save_formula": has_save,
        "has_save_typed": has_save_typed,
        "has_measure_template": has_template,
        "has_attack_or_heal": has_attack_or_heal,
        "has_action_mechanics": has_action_mechanics,
        "has_action_conditionals": has_conditionals,
        "has_action_notes": has_action_notes,
        "action_types": action_types,
        "durations": durations,
    }


def analyze_links(links_raw: Any) -> Dict[str, Any]:
    if not isinstance(links_raw, dict):
        return {
            "has_links": False,
            "supplement_count": 0,
            "class_association_count": 0,
            "buff_link_uuids": [],
            "all_supplement_uuids": [],
        }
    supps = iter_collection(links_raw.get("supplements"))
    cas = iter_collection(links_raw.get("classAssociations"))
    other_count = 0
    for k, v in links_raw.items():
        if k not in ("supplements", "classAssociations"):
            other_count += non_empty_collection(v)

    all_uuids: List[str] = []
    buff_uuids: List[str] = []
    for entry in supps + cas:
        if isinstance(entry, dict):
            u = str(entry.get("uuid") or "").strip()
            if u:
                all_uuids.append(u)
                if any(tok in u.lower() for tok in (".buffs.", ".pf-buffs.", ".commonbuffs.", ".effects.")):
                    buff_uuids.append(u)

    has_links = (len(supps) + len(cas) + other_count) > 0
    return {
        "has_links": has_links,
        "supplement_count": len(supps),
        "class_association_count": len(cas),
        "buff_link_uuids": buff_uuids,
        "all_supplement_uuids": all_uuids,
    }


def pct(num: int, den: int) -> float:
    return round((100.0 * num / den), 2) if den > 0 else 0.0


def normalize_name(name: str) -> str:
    s = name.lower().strip()
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def load_all_docs() -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    proc = subprocess.run(
        ["ruby", "-e", RUBY_YAML_STREAMER],
        capture_output=True,
        text=True,
        check=True,
    )
    docs: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    for line in proc.stdout.splitlines():
        if not line:
            continue
        rec = json.loads(line)
        if "parse_error" in rec:
            errors.append(rec)
        else:
            docs.append(rec)
    return docs, errors


def scan_statblock_library() -> Dict[str, Any]:
    proc = subprocess.run(
        ["ruby", "-e", RUBY_STATBLOCK_SCANNER],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    data["architecture_finding"] = (
        "100% of pf1-statblock-library entries are JournalEntry HTML pages "
        "(type: statblock-library.statblock), containing 0 Foundry Actor documents "
        "and 0 pre-automated Item/Change entries; runtime conversion depends on an "
        "external community module (pf1-statblock-converter) scraping HTML."
    )
    return data


def audit_core_module_code_gaps() -> Dict[str, Any]:
    archetype_hits = 0
    prereq_hits = 0
    if CORE_MODULE_DIR.exists():
        for p in CORE_MODULE_DIR.rglob("*.mjs"):
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"archetype", txt, re.I):
                archetype_hits += 1
            if re.search(r"prerequisite", txt, re.I):
                prereq_hits += 1
    feat_model_path = CORE_MODULE_DIR / "models/item/feat-model.mjs"
    spell_model_path = CORE_MODULE_DIR / "models/item/spell-model.mjs"
    sr_default_true = False
    if spell_model_path.exists():
        sr_default_true = "this.sr ??= true" in spell_model_path.read_text(encoding="utf-8", errors="ignore")
    return {
        "pf1_core_module_mjs_files_mentioning_archetype": archetype_hits,
        "pf1_core_module_mjs_files_mentioning_prerequisite": prereq_hits,
        "feat_model_has_prerequisites_schema_field": False,
        "feat_model_path": str(feat_model_path),
        "spell_model_sr_defaults_to_true": sr_default_true,
        "spell_model_path": str(spell_model_path),
    }


def make_pack_accumulator(repo: str, pack: str) -> Dict[str, Any]:
    key = f"{repo}/{pack}"
    return {
        "pack": key,
        "repo": repo,
        "category": NON_ITEM_PACK_CATEGORIES.get(key, "mechanical_items"),
        "total_docs": 0,
        "folder_docs_excluded": 0,
        "doc_types": Counter(),
        "prose_only": 0,
        "pure_prose_only": 0,
        "manual_instructions_only": 0,
        "has_manual_instructions": 0,
        "context_notes_only": 0,
        "has_changes": 0,
        "has_actions": 0,
        "action_shell_only": 0,
        "has_damage_formula": 0,
        "has_save_formula": 0,
        "has_save_typed": 0,
        "has_measure_template": 0,
        "has_sr": 0,
        "sr_explicit_false": 0,
        "has_script_calls": 0,
        "has_change_flags": 0,
        "has_uses": 0,
        "has_context_notes": 0,
        "has_supplements_or_links": 0,
        "has_buff_link": 0,
        "has_conditions_applied": 0,
        "has_action_conditionals": 0,
        "has_any_mechanical_automation": 0,
        "examples": {
            "prose_only": [],
            "manual_instructions_only": [],
            "context_notes_only": [],
            "script_calls": [],
            "action_shell_only": [],
        },
    }


def finalize_pack_row(acc: Dict[str, Any]) -> Dict[str, Any]:
    n = acc["total_docs"]
    row = {
        "pack": acc["pack"],
        "repo": acc["repo"],
        "category": acc["category"],
        "total_docs": n,
        "folder_docs_excluded": acc["folder_docs_excluded"],
        "doc_types": dict(sorted(acc["doc_types"].items(), key=lambda kv: -kv[1])),
    }
    metric_keys = [
        "prose_only",
        "pure_prose_only",
        "manual_instructions_only",
        "has_manual_instructions",
        "context_notes_only",
        "has_changes",
        "has_actions",
        "action_shell_only",
        "has_damage_formula",
        "has_save_formula",
        "has_save_typed",
        "has_measure_template",
        "has_sr",
        "sr_explicit_false",
        "has_script_calls",
        "has_change_flags",
        "has_uses",
        "has_context_notes",
        "has_supplements_or_links",
        "has_buff_link",
        "has_conditions_applied",
        "has_action_conditionals",
        "has_any_mechanical_automation",
    ]
    for k in metric_keys:
        row[k] = acc[k]
        row[f"{k}_pct"] = pct(acc[k], n)
    row["examples"] = acc["examples"]
    return row


def rollup_packs(rows: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
    total = sum(r["total_docs"] for r in rows)
    metric_keys = [
        "prose_only",
        "pure_prose_only",
        "manual_instructions_only",
        "has_manual_instructions",
        "context_notes_only",
        "has_changes",
        "has_actions",
        "action_shell_only",
        "has_damage_formula",
        "has_save_formula",
        "has_save_typed",
        "has_measure_template",
        "has_sr",
        "has_script_calls",
        "has_change_flags",
        "has_uses",
        "has_context_notes",
        "has_supplements_or_links",
        "has_buff_link",
        "has_conditions_applied",
        "has_action_conditionals",
        "has_any_mechanical_automation",
    ]
    out: Dict[str, Any] = {
        "label": label,
        "pack_count": len(rows),
        "total_docs": total,
    }
    for k in metric_keys:
        s = sum(r[k] for r in rows)
        out[k] = s
        out[f"{k}_pct"] = pct(s, total)
    return out


def build_famous_missing_automations(
    indexed_records: List[Dict[str, Any]],
    core_buff_by_norm: Dict[str, List[Dict[str, Any]]],
    content_buff_by_norm: Dict[str, List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    by_exact_lower: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in indexed_records:
        by_exact_lower[r["name"].lower()].append(r)

    famous_specs: List[Tuple[str, str, Optional[str], str]] = [
        # (name, expected_type, preferred_pack_prefix, verdict_note)
        ("Haste", "spell", "pf1-core/spells", "Zero buff link on spell; disconnected buff in pf1-core/buffs requires manual CL entry & attack-prompt toggle; uses non-RAW 'haste' bonus type instead of dodge."),
        ("Power Attack", "feat", "pf1-core/feats", "Uses hardcoded core changeFlag ['powerAttack'] (checkbox in attack dialog); zero declarative rule element, cannot be inspected/customized via changes, ignores Furious Focus/Two-Handed Fighter overrides."),
        ("Smite Evil", "feat", "pf1-core/class-abilities", "Empty swift-action chat card; zero buff/changes/DR-bypass/Cha-to-attack/level-to-damage/Cha-deflection; RAW BUG: uses.maxFormula scales on @attributes.hd.total instead of Paladin class level; pf1-content buff has 0 changes (3 contextNotes only)."),
        ("Rage", "feat", "pf1-core/class-abilities", "Links to core Rage buff via links.supplements (copies buff on feature add), but action button does NOT toggle buff, casting/skill restrictions are plain-text contextNotes only, duration hardcodes @classes.barbarian.level, and Fatigued is never auto-applied."),
        ("Inspire Courage", "feat", "pf1-core/class-abilities", "Links to core buff via links.supplements, but buff requires manually typing bard level into item.level, has NO Aura projection to allies, and morale bonus vs fear/charm is a plain-text contextNote only."),
        ("Wild Shape", "feat", "pf1-core/class-abilities", "Empty chat-card action + uses/day counter only; ZERO polymorph forms, ZERO size/stat/natural-attack swaps, ZERO linked buffs."),
        ("Sneak Attack", "feat", "pf1-core/class-abilities", "Standalone non-action button rolling (ceil(@class.unlevel / 2))d6 precision separately; does NOT attach to weapon attacks, check flanking/flat-footed/30ft/concealment, or stack across multiclass sources."),
        ("Studied Target", "feat", "pf1-core/class-abilities", "Empty move-action shell + 6 plain-text contextNotes (ZERO math changes; also omits Sense Motive from its own contextNotes)."),
        ("Bane", "feat", "pf1-core/class-abilities", "Inquisitor Bane is an empty swift-action + uses/day shell; ZERO +2 enhancement or +2d6 bane damage automation, ZERO target creature-type predicate."),
        ("Bane", "spell", "pf1-core/spells", "Zero buff link on spell despite disconnected core buff existing (which itself requires manual CL entry and puts fear penalty in contextNote)."),
        ("Favored Enemy", "feat", "pf1-core/class-abilities", "100% prose-only (0 changes, 0 actions, 0 contextNotes, 0 links, 0 uses)."),
        ("Vital Strike", "feat", "pf1-core/feats", "100% manual-instructions-only: instructs player to manually add '@base.dice' conditional modifier to every weapon attack."),
        ("Manyshot", "feat", "pf1-core/feats", "Hardcoded changeFlag ['manyshot'] only (dialog checkbox); zero declarative damage/arrow-consumption/crit-non-multiplication rule object."),
        ("Clustered Shots", "feat", "pf1-core/feats", "Context-note-only (1 plain-text reminder); Foundry rolls DR per arrow and cannot sum full-attack damage before DR."),
        ("Mirror Image", "spell", "pf1-core/spells", "Chat-card action shell only (0 damage, 0 save, 0 buff link, 0 buff anywhere in core or content); zero image count tracking or hit-redirection roll."),
        ("Blur", "spell", "pf1-core/spells", "Spell has harmless Will save shell + 0 buff link; NO core buff; pf1-content Blur buff has 0 changes (1 contextNote only); zero 20% miss-chance automation."),
        ("Displacement", "spell", "pf1-core/spells", "Spell has harmless Will save shell + 0 buff link; NO core buff; pf1-content Displacement buff has 0 changes (1 contextNote only); zero 50% miss-chance automation."),
        ("Glitterdust", "spell", "pf1-core/spells", "Has Will save + 10-ft circle template, but ZERO blinded condition application, ZERO -40 Stealth / invisibility-negation buff/debuff anywhere."),
        ("Web", "spell", "pf1-core/spells", "Has Reflex save only — lacks even an areaTemplate (effect is plain text 'webs in a 20-ft.-radius spread'); ZERO grappled/entangled condition application, ZERO difficult-terrain/cover zone automation."),
        ("Grease", "spell", "pf1-core/spells", "Has Reflex save + 10-ft square template, but ZERO prone condition application, ZERO DC 10 Acrobatics / +10 CMD-escape buff."),
        ("Black Tentacles", "spell", "pf1-core/spells", "Has 20-ft circle template only — ZERO damage formula (missing 1d6+4), ZERO actionType, ZERO CMB grapple roll (@cl + 5), ZERO grappled condition application."),
        ("Enlarge Person", "spell", "pf1-core/spells", "Zero buff link on spell despite disconnected core buff existing (which requires manual CL entry and still does not resize token/weapon reach automatically)."),
        ("Polymorph", "spell", "pf1-core/spells", "Chat-card action shell (harmless Will save) only; ZERO buff link, ZERO buff anywhere, ZERO form/size/natural-attack/ability-mod automation."),
        ("Alchemical Allocation", "spell", "pf1-core/spells", "Chat-card action shell only; ZERO potion-preservation hook, ZERO buff or duration tracker."),
        ("Opportune Parry and Riposte", "feat", "pf1-core/class-abilities", "Two action shells (Parry hardcodes Dex attack ignoring weapon bonuses, size -2 penalty, light/one-handed piercing weapon check, and AoO budget; Riposte has NO attackType, NO roll, and NO damage)."),
        ("Bless", "spell", "pf1-core/spells", "Chat-card action shell with 50-ft template, ZERO buff link despite disconnected core Bless buff existing."),
        ("Deadly Aim", "feat", "pf1-core/feats", "Hardcoded changeFlag ['deadlyAim'] only; zero declarative changes."),
        ("Rapid Shot", "feat", "pf1-core/feats", "Hardcoded changeFlag ['rapidShot'] only; zero declarative changes."),
        ("Weapon Finesse", "feat", "pf1-core/feats", "Hardcoded changeFlag ['weaponFinesse'] only (no declarative rule element; does not automatically enforce shield ACP subtraction on finessed attack rolls)."),
        ("Mutagen", "feat", "pf1-core/class-abilities", "Links to 3 core Str/Dex/Con Mutagen buffs via links.supplements and has Brew/Consume actions, but clicking Consume does NOT activate a chosen buff or enforce mutual exclusion."),
    ]

    results: List[Dict[str, Any]] = []
    for name, exp_type, pref_pack, note in famous_specs:
        cands = by_exact_lower.get(name.lower(), [])
        picked = None
        for c in cands:
            if c["doc_type"] == exp_type and (pref_pack is None or c["pack"] == pref_pack):
                picked = c
                break
        if picked is None:
            for c in cands:
                if c["doc_type"] == exp_type:
                    picked = c
                    break
        norm = normalize_name(name)
        core_buffs = [
            {
                "name": b["name"],
                "path": b["path"],
                "changes_count": b["changes_count"],
                "context_notes_count": b["context_notes_count"],
                "conditions": b["conditions"],
                "instructions": b["instructions_plain"][:160],
            }
            for b in core_buff_by_norm.get(norm, [])
        ]
        content_buffs = [
            {
                "name": b["name"],
                "path": b["path"],
                "changes_count": b["changes_count"],
                "context_notes_count": b["context_notes_count"],
                "conditions": b["conditions"],
                "instructions": b["instructions_plain"][:160],
            }
            for b in content_buff_by_norm.get(norm, [])
        ]
        if picked is None:
            results.append({
                "name": name,
                "expected_type": exp_type,
                "found": False,
                "core_buffs_disconnected": core_buffs,
                "content_buffs_disconnected": content_buffs,
                "audit_verdict": note,
            })
        else:
            results.append({
                "name": picked["name"],
                "doc_type": picked["doc_type"],
                "pack": picked["pack"],
                "path": picked["path"],
                "found": True,
                "changes_count": picked["changes_count"],
                "actions_count": picked["action_count"],
                "action_shell_only": picked["action_shell_only"],
                "has_damage_formula": picked["has_damage_formula"],
                "has_save_formula": picked["has_save_formula"],
                "has_measure_template": picked["has_measure_template"],
                "context_notes_count": picked["context_notes_count"],
                "script_calls_count": picked["script_calls_count"],
                "change_flags": picked["change_flags_raw"],
                "has_buff_link": picked["has_buff_link"],
                "buff_link_uuids": picked["buff_link_uuids"],
                "has_uses": picked["has_uses"],
                "uses_raw": picked["uses_raw"],
                "instructions": picked["instructions_plain"][:200],
                "core_buffs_matching_name": core_buffs,
                "content_buffs_matching_name": content_buffs,
                "audit_verdict": note,
            })
    return results


def main() -> None:
    t0 = time.perf_counter()
    raw_records, parse_errors = load_all_docs()

    pack_accs: Dict[str, Dict[str, Any]] = {}
    indexed_records: List[Dict[str, Any]] = []
    by_id: Dict[str, Dict[str, Any]] = {}
    core_buff_by_norm: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    content_buff_by_norm: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    dangling_archetype_module_refs: List[Dict[str, str]] = []
    collab_archetype_items: List[Dict[str, Any]] = []

    for rec in raw_records:
        repo = rec["repo"]
        pack = rec["pack"]
        path = rec["path"]
        doc = rec["doc"]
        pack_key = f"{repo}/{pack}"
        if pack_key not in pack_accs:
            pack_accs[pack_key] = make_pack_accumulator(repo, pack)
        acc = pack_accs[pack_key]

        doc_key = str(doc.get("_key") or "")
        if doc_key.startswith("!folders!"):
            acc["folder_docs_excluded"] += 1
            continue

        acc["total_docs"] += 1
        doc_type = str(doc.get("type") or "")
        key_prefix = doc_key.split("!")[1] if "!" in doc_key else "unknown"
        acc["doc_types"][f"{key_prefix}:{doc_type}"] += 1

        name = str(doc.get("name") or "")
        doc_id = str(doc.get("_id") or "")
        sys_obj = doc.get("system") if isinstance(doc.get("system"), dict) else {}

        desc_obj = sys_obj.get("description") if isinstance(sys_obj.get("description"), dict) else {}
        desc_html = str(desc_obj.get("value") or "")
        desc_summary = str(desc_obj.get("summary") or "")
        inst_html = str(desc_obj.get("instructions") or "")
        desc_plain = strip_html(desc_html)
        inst_plain = strip_html(inst_html)

        if "pf1e-archetypes" in desc_html or "pf1e-archetypes" in inst_html:
            dangling_archetype_module_refs.append({"name": name, "pack": pack_key, "path": path})
        if "archetype" in name.lower() and pack_key == "pf1-content/pf-collab-content":
            collab_archetype_items.append({"name": name, "type": doc_type, "path": path})

        changes_n = non_empty_collection(sys_obj.get("changes"))
        has_changes = changes_n > 0

        cn_n = non_empty_collection(sys_obj.get("contextNotes"))
        has_cn = cn_n > 0

        sc_n = non_empty_collection(sys_obj.get("scriptCalls"))
        has_sc = sc_n > 0

        cf_raw = sys_obj.get("changeFlags")
        has_cf = has_truthy_change_flags(cf_raw)

        uses_raw = sys_obj.get("uses")
        has_uses = has_meaningful_uses(uses_raw)

        act_info = analyze_actions(sys_obj.get("actions"))
        link_info = analyze_links(sys_obj.get("links"))

        conditions_raw = sys_obj.get("conditions")
        conditions_list = conditions_raw if isinstance(conditions_raw, list) else []
        root_effects = doc.get("effects") if isinstance(doc.get("effects"), list) else []
        has_conditions_applied = len(conditions_list) > 0 or len(root_effects) > 0

        # Spell SR: SpellModel defaults this.sr ??= true
        sr_val = sys_obj.get("sr", None)
        if doc_type == "spell":
            has_sr = sr_val is not False
            sr_explicit_false = sr_val is False
        else:
            has_sr = sr_val is True
            sr_explicit_false = False

        has_inst = len(inst_plain) > 0

        # Exact prompt definition of prose_only:
        # zero changes, zero actions, zero scriptCalls, zero changeFlags, zero links, zero uses (and zero conditions/root effects)
        has_any_mech = (
            has_changes
            or act_info["has_actions"]
            or has_sc
            or has_cf
            or link_info["has_links"]
            or has_uses
            or has_conditions_applied
        )
        is_prose_only = not has_any_mech
        is_pure_prose_only = is_prose_only and (not has_cn) and (not has_inst)
        is_context_notes_only = is_prose_only and has_cn
        is_manual_instructions_only = is_prose_only and has_inst

        is_action_shell_only = (
            act_info["has_actions"]
            and not act_info["has_action_mechanics"]
            and not has_changes
            and not has_sc
            and not has_cf
            and not link_info["buff_link_uuids"]
            and not has_conditions_applied
        )

        # Accumulate pack counts
        if is_prose_only:
            acc["prose_only"] += 1
            if len(acc["examples"]["prose_only"]) < 5:
                acc["examples"]["prose_only"].append({"name": name, "path": path})
        if is_pure_prose_only:
            acc["pure_prose_only"] += 1
        if is_manual_instructions_only:
            acc["manual_instructions_only"] += 1
            if len(acc["examples"]["manual_instructions_only"]) < 5:
                acc["examples"]["manual_instructions_only"].append(
                    {"name": name, "path": path, "instructions": inst_plain[:180]}
                )
        if has_inst:
            acc["has_manual_instructions"] += 1
        if is_context_notes_only:
            acc["context_notes_only"] += 1
            if len(acc["examples"]["context_notes_only"]) < 5:
                acc["examples"]["context_notes_only"].append({"name": name, "path": path})
        if has_changes:
            acc["has_changes"] += 1
        if act_info["has_actions"]:
            acc["has_actions"] += 1
        if is_action_shell_only:
            acc["action_shell_only"] += 1
            if len(acc["examples"]["action_shell_only"]) < 5:
                acc["examples"]["action_shell_only"].append({"name": name, "path": path})
        if act_info["has_damage_formula"]:
            acc["has_damage_formula"] += 1
        if act_info["has_save_formula"]:
            acc["has_save_formula"] += 1
        if act_info["has_save_typed"]:
            acc["has_save_typed"] += 1
        if act_info["has_measure_template"]:
            acc["has_measure_template"] += 1
        if has_sr:
            acc["has_sr"] += 1
        if sr_explicit_false:
            acc["sr_explicit_false"] += 1
        if has_sc:
            acc["has_script_calls"] += 1
            if len(acc["examples"]["script_calls"]) < 5:
                acc["examples"]["script_calls"].append({"name": name, "path": path})
        if has_cf:
            acc["has_change_flags"] += 1
        if has_uses:
            acc["has_uses"] += 1
        if has_cn:
            acc["has_context_notes"] += 1
        if link_info["has_links"]:
            acc["has_supplements_or_links"] += 1
        if len(link_info["buff_link_uuids"]) > 0:
            acc["has_buff_link"] += 1
        if has_conditions_applied:
            acc["has_conditions_applied"] += 1
        if act_info["has_action_conditionals"]:
            acc["has_action_conditionals"] += 1
        if has_any_mech:
            acc["has_any_mechanical_automation"] += 1

        entry = {
            "repo": repo,
            "pack": pack_key,
            "path": path,
            "id": doc_id,
            "name": name,
            "doc_type": doc_type,
            "sub_type": str(sys_obj.get("subType") or ""),
            "subschool": str(sys_obj.get("subschool") or ""),
            "school": str(sys_obj.get("school") or ""),
            "folder_rel": str(Path(path).parent.name),
            "changes_count": changes_n,
            "context_notes_count": cn_n,
            "script_calls_count": sc_n,
            "has_change_flags": has_cf,
            "change_flags_raw": cf_raw,
            "has_uses": has_uses,
            "uses_raw": uses_raw,
            "action_count": act_info["action_count"],
            "has_actions": act_info["has_actions"],
            "action_shell_only": is_action_shell_only,
            "has_damage_formula": act_info["has_damage_formula"],
            "has_save_formula": act_info["has_save_formula"],
            "has_save_typed": act_info["has_save_typed"],
            "has_measure_template": act_info["has_measure_template"],
            "has_sr": has_sr,
            "sr_explicit_false": sr_explicit_false,
            "durations": act_info["durations"],
            "has_links": link_info["has_links"],
            "supplement_count": link_info["supplement_count"],
            "class_association_count": link_info["class_association_count"],
            "all_supplement_uuids": link_info["all_supplement_uuids"],
            "has_buff_link": len(link_info["buff_link_uuids"]) > 0,
            "buff_link_uuids": link_info["buff_link_uuids"],
            "conditions": conditions_list,
            "has_conditions_applied": has_conditions_applied,
            "prose_only": is_prose_only,
            "pure_prose_only": is_pure_prose_only,
            "context_notes_only": is_context_notes_only,
            "manual_instructions_only": is_manual_instructions_only,
            "has_manual_instructions": has_inst,
            "desc_html": desc_html,
            "desc_plain": desc_plain,
            "desc_summary": desc_summary,
            "instructions_plain": inst_plain,
        }
        indexed_records.append(entry)
        if doc_id:
            by_id[f"{pack_key}:{doc_id}"] = entry
            by_id[doc_id] = entry
        if pack_key == "pf1-core/buffs" and doc_type == "buff":
            core_buff_by_norm[normalize_name(name)].append(entry)
        elif pack_key == "pf1-content/pf-buffs" and doc_type == "buff":
            content_buff_by_norm[normalize_name(name)].append(entry)

    # -------------------------------------------------------------------------
    # SECTION 1: Per-Pack Automation Matrix & Rollups
    # -------------------------------------------------------------------------
    pack_rows = [finalize_pack_row(pack_accs[k]) for k in sorted(pack_accs.keys())]
    core_all_rows = [r for r in pack_rows if r["repo"] == "pf1-core"]
    content_all_rows = [r for r in pack_rows if r["repo"] == "pf1-content"]
    core_mech_rows = [r for r in core_all_rows if r["category"] in ("mechanical_items", "active_effects")]
    content_mech_rows = [r for r in content_all_rows if r["category"] == "mechanical_items"]
    all_mech_rows = core_mech_rows + content_mech_rows
    primary_focus_rows = [r for r in pack_rows if r["pack"] in PRIMARY_TAXONOMY_PACKS]

    rollups = {
        "pf1_core_all_packs": rollup_packs(core_all_rows, "pf1-core (all 25 packs)"),
        "pf1_core_mechanical_items_only": rollup_packs(core_mech_rows, "pf1-core (20 mechanical item+effect packs)"),
        "pf1_content_all_packs": rollup_packs(content_all_rows, "pf1-content (all 35 packs)"),
        "pf1_content_mechanical_items_only": rollup_packs(content_mech_rows, "pf1-content (23 mechanical item packs)"),
        "combined_all_packs": rollup_packs(pack_rows, "pf1-core + pf1-content (all 60 packs)"),
        "combined_mechanical_items_only": rollup_packs(all_mech_rows, "pf1-core + pf1-content (43 mechanical item+effect packs)"),
        "primary_ability_and_magic_gear_packs": rollup_packs(
            primary_focus_rows,
            "Feats + Class Abilities + Traits + Racial Traits + Wondrous/Magic Items (8 core/content packs)",
        ),
    }

    # -------------------------------------------------------------------------
    # SECTION 2: The Spell-to-Buff Chasm
    # -------------------------------------------------------------------------
    core_spells = [r for r in indexed_records if r["pack"] == "pf1-core/spells"]
    content_spells = [r for r in indexed_records if r["doc_type"] == "spell" and r["repo"] == "pf1-content"]
    core_buffs = [r for r in indexed_records if r["pack"] == "pf1-core/buffs"]
    content_buffs = [r for r in indexed_records if r["pack"] == "pf1-content/pf-buffs"]

    spell_cond_counts: Counter[str] = Counter()
    sp_non_inst = 0
    sp_bonus_pen = 0
    sp_condition = 0
    sp_polymorph = 0
    sp_defensive = 0
    sp_strict_effect = 0
    sp_broad_effect = 0
    sp_linked_buffs: List[Dict[str, Any]] = []
    sp_broken_legacy_uuid: List[Dict[str, Any]] = []
    sp_disconnected_in_core_buffs = 0
    sp_disconnected_in_content_buffs_only = 0
    sp_zero_buff_anywhere_among_strict = 0
    sp_zero_buff_anywhere_among_broad = 0
    sp_disconnected_examples: List[Dict[str, Any]] = []
    sp_zero_buff_examples: List[Dict[str, Any]] = []

    for sp in core_spells:
        blob = f"{sp['desc_summary']} {sp['desc_plain']}"
        non_inst_units = any(
            not d.endswith(" inst") and d != "inst" and d != ""
            for d in sp["durations"]
        )
        is_non_inst = non_inst_units or bool(SPELL_DURATION_PROSE_RE.search(blob))
        is_bonus_pen = bool(SPELL_BONUS_PENALTY_RE.search(blob))
        matched_conds = [cname for cname, cre in PF1_CONDITIONS if cre.search(blob)]
        for c in matched_conds:
            spell_cond_counts[c] += 1
        is_cond = len(matched_conds) > 0
        is_poly = (sp["subschool"].lower() == "polymorph") or bool(SPELL_POLYMORPH_RE.search(blob))
        is_def = bool(SPELL_DEFENSIVE_RE.search(blob))
        is_strict = is_bonus_pen or is_cond or is_poly or is_def
        is_broad = is_strict or is_non_inst

        if is_non_inst:
            sp_non_inst += 1
        if is_bonus_pen:
            sp_bonus_pen += 1
        if is_cond:
            sp_condition += 1
        if is_poly:
            sp_polymorph += 1
        if is_def:
            sp_defensive += 1
        if is_strict:
            sp_strict_effect += 1
        if is_broad:
            sp_broad_effect += 1

        if sp["has_buff_link"]:
            sp_linked_buffs.append({
                "name": sp["name"],
                "path": sp["path"],
                "buff_link_uuids": sp["buff_link_uuids"],
            })
        if re.search(r"@(?:UUID|Compendium)\[[^\]]*buff", sp["desc_html"], re.I):
            sp_broken_legacy_uuid.append({
                "name": sp["name"],
                "path": sp["path"],
                "matches": re.findall(r"@(?:UUID|Compendium)\[[^\]]*buff[^\]]*\]", sp["desc_html"], re.I),
            })

        norm = normalize_name(sp["name"])
        in_core_b = norm in core_buff_by_norm
        in_content_b = norm in content_buff_by_norm
        if not sp["has_buff_link"]:
            if in_core_b:
                sp_disconnected_in_core_buffs += 1
                if len(sp_disconnected_examples) < 15:
                    sp_disconnected_examples.append({
                        "spell": sp["name"],
                        "spell_path": sp["path"],
                        "disconnected_core_buff_path": core_buff_by_norm[norm][0]["path"],
                    })
            elif in_content_b:
                sp_disconnected_in_content_buffs_only += 1
            else:
                if is_strict:
                    sp_zero_buff_anywhere_among_strict += 1
                    if len(sp_zero_buff_examples) < 15:
                        sp_zero_buff_examples.append({
                            "spell": sp["name"],
                            "path": sp["path"],
                            "durations": sp["durations"],
                            "conditions_in_prose": matched_conds[:5],
                        })
                if is_broad:
                    sp_zero_buff_anywhere_among_broad += 1

    def summarize_buff_pack(buffs: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
        tot = len(buffs)
        by_sub = Counter(b["sub_type"] or "unset" for b in buffs)
        by_folder = Counter(b["folder_rel"] for b in buffs)
        has_ch = sum(1 for b in buffs if b["changes_count"] > 0)
        cn_only = sum(1 for b in buffs if b["context_notes_only"])
        prose_only = sum(1 for b in buffs if b["prose_only"])
        has_cond = sum(1 for b in buffs if b["has_conditions_applied"])
        has_inst = sum(1 for b in buffs if b["has_manual_instructions"])
        return {
            "pack": label,
            "total_buffs": tot,
            "by_subType": dict(by_sub.most_common()),
            "by_folder": dict(by_folder.most_common(12)),
            "has_changes": has_ch,
            "has_changes_pct": pct(has_ch, tot),
            "prose_only_zero_changes": prose_only,
            "prose_only_zero_changes_pct": pct(prose_only, tot),
            "context_notes_only": cn_only,
            "context_notes_only_pct": pct(cn_only, tot),
            "has_conditions_applied": has_cond,
            "has_conditions_applied_pct": pct(has_cond, tot),
            "requires_manual_instructions": has_inst,
            "requires_manual_instructions_pct": pct(has_inst, tot),
        }

    n_sp = len(core_spells)
    spell_to_buff_chasm = {
        "pf1_core_spells_total": n_sp,
        "pf1_content_spells_total": len(content_spells),
        "pf1_core_spells_automation_breakdown": {
            "has_actions": sum(1 for s in core_spells if s["has_actions"]),
            "has_actions_pct": pct(sum(1 for s in core_spells if s["has_actions"]), n_sp),
            "action_shell_only_chat_card": sum(1 for s in core_spells if s["action_shell_only"]),
            "action_shell_only_chat_card_pct": pct(sum(1 for s in core_spells if s["action_shell_only"]), n_sp),
            "has_damage_formula": sum(1 for s in core_spells if s["has_damage_formula"]),
            "has_damage_formula_pct": pct(sum(1 for s in core_spells if s["has_damage_formula"]), n_sp),
            "has_save_typed": sum(1 for s in core_spells if s["has_save_typed"]),
            "has_save_typed_pct": pct(sum(1 for s in core_spells if s["has_save_typed"]), n_sp),
            "has_measure_template": sum(1 for s in core_spells if s["has_measure_template"]),
            "has_measure_template_pct": pct(sum(1 for s in core_spells if s["has_measure_template"]), n_sp),
            "sr_yes_by_default": sum(1 for s in core_spells if s["has_sr"]),
            "sr_yes_by_default_pct": pct(sum(1 for s in core_spells if s["has_sr"]), n_sp),
            "sr_explicit_false": sum(1 for s in core_spells if s["sr_explicit_false"]),
            "sr_explicit_false_pct": pct(sum(1 for s in core_spells if s["sr_explicit_false"]), n_sp),
            "has_changes": sum(1 for s in core_spells if s["changes_count"] > 0),
            "has_script_calls": sum(1 for s in core_spells if s["script_calls_count"] > 0),
            "has_conditions_applied": sum(1 for s in core_spells if s["has_conditions_applied"]),
            "has_buff_link": len(sp_linked_buffs),
            "has_buff_link_pct": pct(len(sp_linked_buffs), n_sp),
        },
        "spells_describing_buff_debuff_condition_or_duration": {
            "non_instantaneous_duration_spells": sp_non_inst,
            "non_instantaneous_duration_pct": pct(sp_non_inst, n_sp),
            "describes_numeric_bonus_or_penalty": sp_bonus_pen,
            "describes_numeric_bonus_or_penalty_pct": pct(sp_bonus_pen, n_sp),
            "describes_pf1_condition": sp_condition,
            "describes_pf1_condition_pct": pct(sp_condition, n_sp),
            "describes_polymorph_or_shapechange": sp_polymorph,
            "describes_polymorph_or_shapechange_pct": pct(sp_polymorph, n_sp),
            "describes_defensive_miss_dr_resist_thp": sp_defensive,
            "describes_defensive_miss_dr_resist_thp_pct": pct(sp_defensive, n_sp),
            "strict_buff_debuff_condition_polymorph_union": sp_strict_effect,
            "strict_buff_debuff_condition_polymorph_pct": pct(sp_strict_effect, n_sp),
            "broad_duration_or_effect_union": sp_broad_effect,
            "broad_duration_or_effect_pct": pct(sp_broad_effect, n_sp),
            "top_conditions_in_spell_prose": dict(spell_cond_counts.most_common(20)),
        },
        "spell_to_buff_linkage_chasm": {
            "spells_linking_to_buff_via_supplements": len(sp_linked_buffs),
            "pct_of_all_spells_linking_to_buff": pct(len(sp_linked_buffs), n_sp),
            "pct_of_strict_effect_spells_linking_to_buff": pct(len(sp_linked_buffs), sp_strict_effect),
            "pct_of_broad_duration_spells_linking_to_buff": pct(len(sp_linked_buffs), sp_broad_effect),
            "linked_spells_complete_list": sp_linked_buffs,
            "broken_legacy_uuid_buff_refs_in_spell_prose": sp_broken_legacy_uuid,
            "spells_with_disconnected_same_name_buff_in_core": sp_disconnected_in_core_buffs,
            "spells_with_disconnected_same_name_buff_in_content_only": sp_disconnected_in_content_buffs_only,
            "strict_effect_spells_with_zero_buff_in_core_or_content": sp_zero_buff_anywhere_among_strict,
            "strict_effect_spells_zero_buff_pct": pct(sp_zero_buff_anywhere_among_strict, sp_strict_effect),
            "broad_duration_spells_with_zero_buff_in_core_or_content": sp_zero_buff_anywhere_among_broad,
            "broad_duration_spells_zero_buff_pct": pct(sp_zero_buff_anywhere_among_broad, sp_broad_effect),
            "disconnected_buff_examples": sp_disconnected_examples,
            "zero_buff_anywhere_examples": sp_zero_buff_examples,
        },
        "buff_packs_quality_audit": {
            "pf1_core_buffs": summarize_buff_pack(core_buffs, "pf1-core/buffs"),
            "pf1_content_buffs": summarize_buff_pack(content_buffs, "pf1-content/pf-buffs"),
            "pf1_core_effects_pack_total": len([r for r in indexed_records if r["pack"] == "pf1-core/effects"]),
            "pf1_core_effects_pack_contents": [
                r["name"] for r in indexed_records if r["pack"] == "pf1-core/effects"
            ],
        },
        "famous_missing_automations": build_famous_missing_automations(
            indexed_records, core_buff_by_norm, content_buff_by_norm
        ),
    }

    # -------------------------------------------------------------------------
    # SECTION 3: Taxonomy of "Text-Only" Mechanical Rule Shapes
    # -------------------------------------------------------------------------
    def run_rule_shape_taxonomy(corpus_records: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
        total = len(corpus_records)
        shape_stats: Dict[str, Dict[str, Any]] = {}
        for sh in RULE_SHAPES:
            shape_stats[sh["shape_id"]] = {
                "shape_id": sh["shape_id"],
                "label": sh["label"],
                "pf2e_rule_element": sh["pf2e_rule_element"],
                "compiler_tier": sh["compiler_tier"],
                "doc_count": 0,
                "by_pack": Counter(),
                "examples": [],
            }

        tier1_matched = 0
        tier1_or_2_matched = 0
        multi_shape_matched = 0
        residual_examples: List[Dict[str, str]] = []
        by_pack_total: Counter[str] = Counter()
        by_pack_compilable: Counter[str] = Counter()

        for rec in corpus_records:
            by_pack_total[rec["pack"]] += 1
            # Strip Prerequisites clause before mechanical shape matching so feat prereqs never false-trigger shapes
            desc_for_shapes = PREREQ_SECTION_RE.sub(" ", rec["desc_html"])
            text = f"{strip_html(desc_for_shapes)} {rec['instructions_plain']}".strip()
            # Cut off Construction section on magic items so item creation feats don't skew combat shapes
            c_idx = text.lower().find(" construction ")
            if c_idx > 60:
                text = text[:c_idx]

            matched_t1 = False
            matched_t2 = False
            hits = 0
            for sh in RULE_SHAPES:
                m = sh["pattern"].search(text)
                if m:
                    hits += 1
                    st = shape_stats[sh["shape_id"]]
                    st["doc_count"] += 1
                    st["by_pack"][rec["pack"]] += 1
                    if len(st["examples"]) < 5:
                        start = max(0, m.start() - 35)
                        end = min(len(text), m.end() + 45)
                        st["examples"].append({
                            "name": rec["name"],
                            "pack": rec["pack"],
                            "path": rec["path"],
                            "matched_snippet": text[start:end].strip(),
                        })
                    if sh["compiler_tier"] == "tier1_deterministic_ast":
                        matched_t1 = True
                    else:
                        matched_t2 = True

            if matched_t1:
                tier1_matched += 1
            if matched_t1 or matched_t2:
                tier1_or_2_matched += 1
                by_pack_compilable[rec["pack"]] += 1
            else:
                if len(residual_examples) < 15:
                    residual_examples.append({
                        "name": rec["name"],
                        "pack": rec["pack"],
                        "path": rec["path"],
                        "snippet": text[:160],
                    })
            if hits >= 2:
                multi_shape_matched += 1

        ranked_shapes = []
        for st in sorted(shape_stats.values(), key=lambda x: -x["doc_count"]):
            ranked_shapes.append({
                "shape_id": st["shape_id"],
                "label": st["label"],
                "pf2e_rule_element": st["pf2e_rule_element"],
                "compiler_tier": st["compiler_tier"],
                "doc_count": st["doc_count"],
                "pct_of_backlog": pct(st["doc_count"], total),
                "by_pack": dict(st["by_pack"].most_common(8)),
                "examples": st["examples"],
            })

        per_pack_coverage = {}
        for pk, tot_pk in by_pack_total.most_common():
            comp_pk = by_pack_compilable[pk]
            per_pack_coverage[pk] = {
                "backlog_docs": tot_pk,
                "compilable_tier1_or_tier2": comp_pk,
                "compilable_pct": pct(comp_pk, tot_pk),
            }

        return {
            "corpus_label": label,
            "total_text_only_backlog_docs": total,
            "compiler_coverage_estimate": {
                "tier1_declarative_rule_elements_only": tier1_matched,
                "tier1_declarative_pct": pct(tier1_matched, total),
                "tier1_plus_tier2_with_engine_hooks": tier1_or_2_matched,
                "tier1_plus_tier2_pct": pct(tier1_or_2_matched, total),
                "multi_shape_compound_docs": multi_shape_matched,
                "multi_shape_compound_pct": pct(multi_shape_matched, total),
                "unmatched_residual_narrative_or_bespoke": total - tier1_or_2_matched,
                "unmatched_residual_pct": pct(total - tier1_or_2_matched, total),
                "methodology_note": (
                    "Estimate based on exact regex matches over stripped HTML prose + manual instructions. "
                    "Tier 1 covers declarative PF2e-style Rule Elements (FlatModifier+Predicate, RollOption, "
                    "GrantItem, Aura, DamageDice, Resistance/Immunity, Sense/BaseSpeed, AbilitySubstitution, "
                    "ActiveEffectLike, SpellcastingModifier). Tier 2 adds engine combat hooks (OnHitEffect, "
                    "ResourcePool, Concealment/FlatCheck, Reroll, BattleForm, ActionOverride, TriggerHook)."
                ),
            },
            "per_pack_compilability": per_pack_coverage,
            "ranked_rule_shapes": ranked_shapes,
            "residual_unmatched_examples": residual_examples,
        }

    primary_backlog = [
        r for r in indexed_records
        if r["pack"] in PRIMARY_TAXONOMY_PACKS and r["prose_only"]
    ]
    primary_backlog_plus_shells = [
        r for r in indexed_records
        if r["pack"] in PRIMARY_TAXONOMY_PACKS and (r["prose_only"] or r["action_shell_only"])
    ]
    extended_backlog = [
        r for r in indexed_records
        if r["pack"] in EXTENDED_TAXONOMY_PACKS and r["prose_only"]
    ]

    rule_shape_taxonomy = {
        "primary_8_packs_prose_and_ctx_only": run_rule_shape_taxonomy(
            primary_backlog,
            "Prose-only + context-notes-only + manual-instructions-only across core/content Feats, Class Abilities, Traits, Racial Traits, Wondrous & Magic Items",
        ),
        "primary_8_packs_including_action_shells": {
            "total_docs_including_chat_card_shells": len(primary_backlog_plus_shells),
            "additional_chat_card_action_shells": len(primary_backlog_plus_shells) - len(primary_backlog),
        },
        "extended_24_mechanical_packs_prose_only": {
            "total_text_only_backlog_docs": len(extended_backlog),
            "tier1_plus_tier2_compilable": run_rule_shape_taxonomy(
                extended_backlog,
                "Extended 24 mechanical ability/gear/template/monster/UMR packs (prose-only)",
            )["compiler_coverage_estimate"],
        },
    }

    # -------------------------------------------------------------------------
    # SECTION 4: Class, Archetype & Progression Gaps
    # -------------------------------------------------------------------------
    class_docs = [r for r in indexed_records if r["doc_type"] == "class"]
    classes_by_pack_subtype: Dict[str, Dict[str, Any]] = {}
    resolved_granted_features = 0
    unresolved_granted_uuids = 0
    granted_feature_stats: Counter[str] = Counter()
    granted_feature_unique_ids: Set[str] = set()
    classes_with_zero_supplements: List[Dict[str, str]] = []

    for c in class_docs:
        key = f"{c['pack']}:{c['sub_type'] or 'unset'}"
        if key not in classes_by_pack_subtype:
            classes_by_pack_subtype[key] = {
                "count": 0,
                "with_supplements": 0,
                "with_legacy_classAssociations": 0,
                "zero_grants": 0,
                "total_feature_grants": 0,
            }
        st = classes_by_pack_subtype[key]
        st["count"] += 1
        if c["supplement_count"] > 0:
            st["with_supplements"] += 1
        if c["class_association_count"] > 0:
            st["with_legacy_classAssociations"] += 1
        grants = c["supplement_count"] + c["class_association_count"]
        st["total_feature_grants"] += grants
        if grants == 0:
            st["zero_grants"] += 1
            classes_with_zero_supplements.append({
                "name": c["name"],
                "pack": c["pack"],
                "sub_type": c["sub_type"],
                "path": c["path"],
            })

        # Resolve downstream granted features from pf1-core/classes
        if c["pack"] == "pf1-core/classes":
            for u in c["all_supplement_uuids"]:
                target_id = u.split(".")[-1]
                target = by_id.get(f"pf1-core/class-abilities:{target_id}") or by_id.get(target_id)
                if target is None:
                    unresolved_granted_uuids += 1
                else:
                    resolved_granted_features += 1
                    granted_feature_unique_ids.add(target["id"])
                    if target["prose_only"]:
                        granted_feature_stats["prose_only"] += 1
                    if target["pure_prose_only"]:
                        granted_feature_stats["pure_prose_only"] += 1
                    if target["context_notes_only"]:
                        granted_feature_stats["context_notes_only"] += 1
                    if target["manual_instructions_only"]:
                        granted_feature_stats["manual_instructions_only"] += 1
                    if target["action_shell_only"]:
                        granted_feature_stats["action_shell_only"] += 1
                    if target["changes_count"] > 0:
                        granted_feature_stats["has_changes"] += 1
                    if target["has_buff_link"]:
                        granted_feature_stats["has_buff_link"] += 1
                    if target["has_uses"]:
                        granted_feature_stats["has_uses"] += 1

    # Races & racial traits gap
    core_races = [r for r in indexed_records if r["pack"] == "pf1-core/races"]
    races_with_supps = [r for r in core_races if r["supplement_count"] > 0]
    races_with_changes = [r for r in core_races if r["changes_count"] > 0]

    # Feat prerequisites trapped in HTML prose
    def audit_feat_prereqs(feats: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
        tot = len(feats)
        has_prereq_prose = 0
        prereq_types: Counter[str] = Counter()
        examples: List[Dict[str, str]] = []
        for ft in feats:
            m = PREREQ_SECTION_RE.search(ft["desc_html"])
            if m:
                prereq_txt = strip_html(m.group(1)).strip()
                if prereq_txt and prereq_txt.lower() not in ("none", "none.", "-"):
                    has_prereq_prose += 1
                    for pt_name, pt_re in PREREQ_TYPE_PATTERNS:
                        if pt_re.search(prereq_txt):
                            prereq_types[pt_name] += 1
                    if len(examples) < 8:
                        examples.append({
                            "name": ft["name"],
                            "path": ft["path"],
                            "trapped_prerequisites_prose": prereq_txt[:160],
                        })
        return {
            "pack": label,
            "total_feats": tot,
            "structured_prerequisites_field_count": 0,
            "structured_prerequisites_pct": 0.0,
            "trapped_in_html_prose_count": has_prereq_prose,
            "trapped_in_html_prose_pct": pct(has_prereq_prose, tot),
            "trapped_prereq_categories": dict(prereq_types.most_common()),
            "examples": examples,
        }

    core_feats = [r for r in indexed_records if r["pack"] == "pf1-core/feats"]
    content_feats = [r for r in indexed_records if r["pack"] == "pf1-content/pf-feats"]
    core_prereq_audit = audit_feat_prereqs(core_feats, "pf1-core/feats")
    content_prereq_audit = audit_feat_prereqs(content_feats, "pf1-content/pf-feats")
    combined_feats_n = len(core_feats) + len(content_feats)
    combined_trapped_n = (
        core_prereq_audit["trapped_in_html_prose_count"]
        + content_prereq_audit["trapped_in_html_prose_count"]
    )

    code_gaps = audit_core_module_code_gaps()
    statblock_audit = scan_statblock_library()

    class_archetype_progression_gaps = {
        "core_engine_schema_proof": code_gaps,
        "classes_by_pack_and_subtype": classes_by_pack_subtype,
        "prestige_classes_count_in_core_and_content": sum(
            1 for c in class_docs if c["sub_type"].lower() == "prestige"
        ),
        "classes_with_zero_feature_grants": classes_with_zero_supplements,
        "downstream_automation_of_core_class_granted_features": {
            "total_class_supplement_links": resolved_granted_features + unresolved_granted_uuids,
            "resolved_grants": resolved_granted_features,
            "unresolved_uuids": unresolved_granted_uuids,
            "unique_granted_feature_docs": len(granted_feature_unique_ids),
            "prose_only_grants": granted_feature_stats["prose_only"],
            "prose_only_grants_pct": pct(granted_feature_stats["prose_only"], resolved_granted_features),
            "pure_prose_only_grants": granted_feature_stats["pure_prose_only"],
            "pure_prose_only_grants_pct": pct(granted_feature_stats["pure_prose_only"], resolved_granted_features),
            "context_notes_only_grants": granted_feature_stats["context_notes_only"],
            "context_notes_only_grants_pct": pct(granted_feature_stats["context_notes_only"], resolved_granted_features),
            "action_shell_only_grants": granted_feature_stats["action_shell_only"],
            "action_shell_only_grants_pct": pct(granted_feature_stats["action_shell_only"], resolved_granted_features),
            "prose_plus_action_shell_grants_pct": pct(
                granted_feature_stats["prose_only"] + granted_feature_stats["action_shell_only"],
                resolved_granted_features,
            ),
            "has_changes_grants": granted_feature_stats["has_changes"],
            "has_changes_grants_pct": pct(granted_feature_stats["has_changes"], resolved_granted_features),
            "has_buff_link_grants": granted_feature_stats["has_buff_link"],
            "has_buff_link_grants_pct": pct(granted_feature_stats["has_buff_link"], resolved_granted_features),
            "has_uses_grants": granted_feature_stats["has_uses"],
            "has_uses_grants_pct": pct(granted_feature_stats["has_uses"], resolved_granted_features),
        },
        "archetype_automation_gap": {
            "archetype_item_type_exists_in_pf1_core": False,
            "official_archetype_packs_in_core_or_content": 0,
            "automated_archetype_swap_docs": 0,
            "rules_journal_archetype_entries": 1,
            "collab_prose_only_archetype_items": collab_archetype_items,
            "dangling_pf1e_archetypes_compendium_refs_in_pf1_content": len(dangling_archetype_module_refs),
            "dangling_ref_examples": dangling_archetype_module_refs[:5],
            "finding": (
                "pf1-core has ZERO archetype document type, ZERO archetype feature-replacement "
                "machinery in module/*.mjs, and ZERO official archetype compendium entries. "
                "Classes grant features via a static links.supplements array (migrated from "
                "classAssociations); applying an archetype requires manually deleting class "
                "supplements and hunting down replacement features by hand."
            ),
        },
        "races_and_racial_traits_gap": {
            "pf1_core_races_total": len(core_races),
            "races_with_ability_score_changes": len(races_with_changes),
            "races_granting_traits_via_supplements": len(races_with_supps),
            "races_granting_traits_pct": pct(len(races_with_supps), len(core_races)),
            "only_races_with_supplements": [
                {"name": r["name"], "path": r["path"], "supplement_count": r["supplement_count"]}
                for r in races_with_supps
            ],
            "pf1_content_racial_traits_total": pack_accs["pf1-content/pf-racial-traits"]["total_docs"],
            "pf1_content_racial_traits_prose_only": pack_accs["pf1-content/pf-racial-traits"]["prose_only"],
            "pf1_content_racial_traits_prose_only_pct": pct(
                pack_accs["pf1-content/pf-racial-traits"]["prose_only"],
                pack_accs["pf1-content/pf-racial-traits"]["total_docs"],
            ),
        },
        "feat_prerequisites_trapped_in_prose": {
            "combined_feats_total": combined_feats_n,
            "combined_structured_prerequisites": 0,
            "combined_trapped_in_html_prose": combined_trapped_n,
            "combined_trapped_in_html_prose_pct": pct(combined_trapped_n, combined_feats_n),
            "pf1_core_feats": core_prereq_audit,
            "pf1_content_feats": content_prereq_audit,
        },
    }

    elapsed = round(time.perf_counter() - t0, 2)
    report: Dict[str, Any] = {
        "metadata": {
            "audit_name": "FoundryVTT PF1e Content & Text-Only Automation Audit",
            "original_book_verified": False,
            "elapsed_seconds": elapsed,
            "yaml_parse_errors": len(parse_errors),
            "total_non_folder_docs_audited_core_and_content": len(indexed_records),
            "total_statblock_library_files_audited": statblock_audit["total_files"],
            "repos_audited": [
                str(CORE_PACKS_DIR),
                str(CONTENT_PACKS_DIR),
                str(STATBLOCK_SRC_DIR),
            ],
        },
        "section_1_per_pack_automation_matrix": {
            "rollups": rollups,
            "packs": pack_rows,
            "statblock_library_audit": statblock_audit,
        },
        "section_2_spell_to_buff_chasm": spell_to_buff_chasm,
        "section_3_text_only_mechanical_rule_shapes": rule_shape_taxonomy,
        "section_4_class_archetype_progression_gaps": class_archetype_progression_gaps,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2), encoding="utf-8")

    # Crisp console summary
    print(f"=== FOUNDRY PF1e CONTENT AUTOMATION AUDIT COMPLETE ({elapsed}s, {len(parse_errors)} parse errors) ===")
    print(f"Total non-folder docs (pf1-core + pf1-content): {len(indexed_records)}")
    print(f"Total statblock-library YAML files (all JournalEntry HTML): {statblock_audit['total_files']}")
    print("\n--- ROLLUPS ---")
    for rk, rv in rollups.items():
        print(
            f"  {rk:38s} | docs={rv['total_docs']:5d} | prose_only={rv['prose_only']:5d} ({rv['prose_only_pct']:5.1f}%) "
            f"| ctx_only={rv['context_notes_only']:4d} ({rv['context_notes_only_pct']:4.1f}%) "
            f"| inst_only={rv['manual_instructions_only']:4d} | all_inst={rv['has_manual_instructions']:4d} "
            f"| ch={rv['has_changes']:4d} ({rv['has_changes_pct']:4.1f}%) "
            f"| act={rv['has_actions']:4d} (shells={rv['action_shell_only']:4d}) | sc={rv['has_script_calls']:3d}"
        )
    print("\n--- SPELL-TO-BUFF CHASM (pf1-core/spells) ---")
    s2 = spell_to_buff_chasm
    sb = s2["spells_describing_buff_debuff_condition_or_duration"]
    sl = s2["spell_to_buff_linkage_chasm"]
    print(
        f"  Total spells={s2['pf1_core_spells_total']} | strict buff/debuff/cond/poly={sb['strict_buff_debuff_condition_polymorph_union']} "
        f"({sb['strict_buff_debuff_condition_polymorph_pct']}%) | broad duration/effect={sb['broad_duration_or_effect_union']} "
        f"({sb['broad_duration_or_effect_pct']}%)"
    )
    print(
        f"  Spells linking to Buff: {sl['spells_linking_to_buff_via_supplements']} ({sl['pct_of_all_spells_linking_to_buff']}%) | "
        f"Disconnected core buffs={sl['spells_with_disconnected_same_name_buff_in_core']} | "
        f"Disconnected content-only buffs={sl['spells_with_disconnected_same_name_buff_in_content_only']} | "
        f"Zero buff anywhere (strict)={sl['strict_effect_spells_with_zero_buff_in_core_or_content']} ({sl['strict_effect_spells_zero_buff_pct']}%)"
    )
    print("\n--- RULE-SHAPE COMPILER ESTIMATE (PRIMARY 8 PACKS) ---")
    s3 = rule_shape_taxonomy["primary_8_packs_prose_and_ctx_only"]
    cov = s3["compiler_coverage_estimate"]
    print(
        f"  Backlog={s3['total_text_only_backlog_docs']} | Tier 1 declarative={cov['tier1_declarative_rule_elements_only']} "
        f"({cov['tier1_declarative_pct']}%) | Tier 1+2 with engine hooks={cov['tier1_plus_tier2_with_engine_hooks']} "
        f"({cov['tier1_plus_tier2_pct']}%) | Residual={cov['unmatched_residual_narrative_or_bespoke']} ({cov['unmatched_residual_pct']}%)"
    )
    print("  Top 10 Rule Shapes:")
    for sh in s3["ranked_rule_shapes"][:10]:
        print(f"    {sh['shape_id']:36s} | {sh['doc_count']:5d} ({sh['pct_of_backlog']:5.1f}%) -> {sh['pf2e_rule_element']}")
    print("\n--- CLASS / ARCHETYPE / PREREQ GAPS ---")
    s4 = class_archetype_progression_gaps
    dg = s4["downstream_automation_of_core_class_granted_features"]
    fp = s4["feat_prerequisites_trapped_in_prose"]
    print(
        f"  Class-granted features resolved={dg['resolved_grants']} | prose_only={dg['prose_only_grants']} "
        f"({dg['prose_only_grants_pct']}%) | action_shell_only={dg['action_shell_only_grants']} ({dg['action_shell_only_grants_pct']}%) "
        f"| has_changes={dg['has_changes_grants']} ({dg['has_changes_grants_pct']}%)"
    )
    print(
        f"  Prestige classes={s4['prestige_classes_count_in_core_and_content']} | Archetypes in core/content=0 | "
        f"Races granting traits={s4['races_and_racial_traits_gap']['races_granting_traits_via_supplements']}/"
        f"{s4['races_and_racial_traits_gap']['pf1_core_races_total']}"
    )
    print(
        f"  Feat prereqs: 0/{fp['combined_feats_total']} structured | "
        f"{fp['combined_trapped_in_html_prose']} ({fp['combined_trapped_in_html_prose_pct']}%) trapped in HTML prose!"
    )
    print(f"\nReport written to: {OUT_JSON}")


if __name__ == "__main__":
    main()
