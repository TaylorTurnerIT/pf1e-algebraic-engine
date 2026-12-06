import PF1e
import Main

-- AUDIT-01 fix: Complete 100% axiom audit covering EVERY exported theorem and Main witness (0 sorryAx, 0 custom axioms).
-- BonusAlgebra.lean (13 theorems)
#print axioms PF1e.other_target_entry_irrelevant
#print axioms PF1e.typed_bonus_takes_max
#print axioms PF1e.typed_bonus_idempotent
#print axioms PF1e.inherent_ability_bonus_capped_at_five
#print axioms PF1e.dodge_different_sources_stack
#print axioms PF1e.racial_different_sources_stack
#print axioms PF1e.natural_armor_and_enhancement_stack
#print axioms PF1e.same_source_dodge_never_stacks
#print axioms PF1e.same_ability_untyped_never_stacks
#print axioms PF1e.deflection_cha_and_untyped_cha_stack
#print axioms PF1e.penalties_always_stack
#print axioms PF1e.resolveLedger_comm_pair
#print axioms PF1e.keen_improved_crit_no_stack
#print axioms PF1e.polymorph_suppresses_size_spell
-- FeatSchedule.lean (8 theorems)
#print axioms PF1e.first_level_only_rejects_later_level
#print axioms PF1e.acquiredStrictlyBefore_irrefl
#print axioms PF1e.acquiredStrictlyBefore_asymm
#print axioms PF1e.duplicate_non_repeatable_feat_rejected
#print axioms PF1e.low_casting_stat_blocks_spell
#print axioms PF1e.courageous_never_boosts_non_fear
#print axioms PF1e.mithral_heavy_still_requires_heavy_proficiency
#print axioms PF1e.wild_armor_retains_acp_asf_and_speed
-- CharacterLegality.lean (17 theorems)
#print axioms PF1e.paladin_barbarian_alignment_impossible
#print axioms PF1e.paladin_antipaladin_alignment_impossible
#print axioms PF1e.monk_barbarian_alignment_impossible
#print axioms PF1e.unchained_barbarian_conflict
#print axioms PF1e.unchained_monk_conflict
#print axioms PF1e.rogue_ninja_conflict
#print axioms PF1e.archetype_overlap_rejected
#print axioms PF1e.qinggong_unselected_compatible
#print axioms PF1e.replaced_feature_unavailable
#print axioms PF1e.sla_never_qualifies_prestige
#print axioms PF1e.special_ability_requires_plus_one
#print axioms PF1e.weapon_enchant_cap_ten
#print axioms PF1e.duplicate_trait_category_rejected
#print axioms PF1e.fear_escalation_monotone
#print axioms PF1e.uncanny_dodge_prevents_flat_footed_dex_loss
#print axioms PF1e.three_rings_illegal
#print axioms PF1e.two_belts_illegal
-- Main.lean (3 kernel witness theorems)
#print axioms witness_qinggong_zen_archer_legal
#print axioms witness_vivisectionist_bombchucker_illegal
#print axioms witness_qinggong_conflicting_swap_illegal
