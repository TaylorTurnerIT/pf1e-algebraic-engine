#!/usr/bin/env python3
"""Headless 3-Act Branching PF1e Multi-Fight Roguelike Runner (`pf1_sys/roguelike/runner.py`).

Executes full Level 4 -> Level 12 3-Act branching roguelike runs with:
  - True persistent `UnitV2` state passed directly into `engine.sim.run_battle_v2`
    (HP, spell/ability slots, bomb charges, conditions, negative levels, wards, consumables)
  - Real dungeon clock in minutes across rooms (round/min/10-min/hour buff persistence)
  - Out-of-combat Wand of CLW healing, Merchant shopping, Wondrous Gear drops via
    `BonusLedger` (zero illegal bonus stacking), and 8-hour Campfire Rests
  - Between-Act Level-Up (Lv 4 -> 6 -> 8 -> 10 -> 12) + Prestige unlocks
  - Party-size & balance analytics: Gini coefficient, Top-1/Top-2 Carry damage share,
    Undertuned collateral KO rates, and refined Enemy AI counterplay telemetry!
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from engine.sim import effective_aoos_per_round, run_battle_v2
from engine.tactical_ai import V2TacticalController
from engine.types import (
    ActiveBuff,
    CreatureV2,
    UnitV2,
    infer_buff_duration_minutes,
)
from pf1_sys.adventuring_day import ResourceAwareController, resolve_room_traps
from pf1_sys.roguelike.encounter_director import (
    CR_XP_TABLE,
    EncounterDirector,
    build_tactical_arena,
)
from pf1_sys.roguelike.map_gen import choose_next_node, generate_act_map
from pf1_sys.roguelike.models import (
    ACT_DEFINITIONS,
    EncounterOutcome,
    NodeType,
    PartyMemberConfig,
    RoguelikeRunReport,
    RunConfig,
)
from pf1_sys.roguelike.party_factory import (
    PARTY_PRESETS,
    build_party_for_level,
    compute_effective_apl,
    compute_role_coverage,
    infer_member_role,
)
from pf1_sys.rules_compiler import BonusLedger, PF1SystemIndex, eval_pf1_formula


def compute_gini(values: Sequence[float]) -> float:
    """Compute Gini inequality index in [0.0, 1.0] over nonnegative per-member totals."""
    arr = np.array([max(0.0, float(v)) for v in values], dtype=float)
    n = len(arr)
    if n <= 1 or float(arr.sum()) <= 1e-9:
        return 0.0
    arr.sort()
    idx = np.arange(1, n + 1, dtype=float)
    return float((2.0 * np.sum(idx * arr) / (n * np.sum(arr))) - (n + 1.0) / n)


def _apply_loot_item_to_unit(
    u: UnitV2,
    ledger: BonusLedger,
    item: Dict[str, Any],
    party_level: int,
) -> Tuple[UnitV2, bool]:
    """Apply a wondrous item's exact incremental BonusLedger delta onto `u.spec` (zero stacking leaks)."""
    prev_ac = int(round(ledger.total("ac") + ledger.total("nac") + ledger.total("aac")))
    prev_sv = int(round(ledger.total("allSavingThrows")))
    prev_str = int(round(ledger.total("str") / 2.0))
    prev_con = int(round(ledger.total("con") / 2.0))

    for ch in item.get("changes", ()):
        val = eval_pf1_formula(ch["formula"], {"cl": float(party_level), "level": float(party_level)})
        ledger.add(ch["target"], ch.get("type", "untyped"), val, item["name"])

    d_ac = max(0, int(round(ledger.total("ac") + ledger.total("nac") + ledger.total("aac"))) - prev_ac)
    d_sv = max(0, int(round(ledger.total("allSavingThrows"))) - prev_sv)
    d_str = max(0, int(round(ledger.total("str") / 2.0)) - prev_str)
    d_con = max(0, int(round(ledger.total("con") / 2.0)) - prev_con)
    if (d_ac + d_sv + d_str + d_con) == 0:
        return u, False

    sp = u.spec
    new_melee = tuple(replace(a, atk=a.atk + d_str, dmg=round(a.dmg + d_str, 1)) for a in sp.melee_full)
    hp_gain = d_con * party_level
    u.spec = replace(
        sp,
        ac=sp.ac + d_ac,
        hp=sp.hp + hp_gain,
        fort=sp.fort + d_sv + d_con,
        ref=sp.ref + d_sv,
        will=sp.will + d_sv,
        melee_full=new_melee,
        melee_single=new_melee[0] if new_melee else sp.melee_single,
    )
    if u.alive and hp_gain > 0:
        u.hp = min(u.spec.hp, u.hp + hp_gain)
    return u, True


def _apply_pre_act_long_buffs(units: List[UnitV2], party_level: int) -> List[str]:
    """Cast hour/level and 10-min/level exploration buffs at Act start or post-Campfire (spending real slots!)."""
    applied: List[str] = []
    for u in units:
        if not u.alive:
            continue
        for bidx, bspec in enumerate(u.spec.buffs):
            if bidx >= len(u.buff_uses) or u.buff_uses[bidx] <= 0:
                continue
            dur_m = bspec.duration_minutes if bspec.duration_minutes > 0.0 else infer_buff_duration_minutes(bspec.name, party_level, bspec.duration)
            if dur_m < 40.0:
                continue  # Only pre-cast true long-duration buffs (>= 40 min: Mage Armor, Barkskin Lv4+, Mutagen Lv4+)
            if any(ab.name == bspec.name for ab in u.active_buffs):
                continue
            u.buff_uses[bidx] -= 1
            u.active_buffs.append(
                ActiveBuff(
                    name=bspec.name,
                    ac_bonus=bspec.ac_bonus,
                    touch_ac_bonus=bspec.touch_ac_bonus,
                    atk_bonus=bspec.atk_bonus,
                    extra_attack=bspec.extra_attack,
                    concealment=bspec.concealment,
                    mirror_images=bspec.mirror_images,
                    turns_left=max(10, min(100, int(round(dur_m * 10.0)))),
                    bonus_type=bspec.bonus_type,
                    duration_minutes_left=dur_m,
                    caster_level=max(1, party_level),
                )
            )
            applied.append(f"{u.spec.name}:{bspec.name}({int(dur_m)}m)")
    return applied


def _compute_slot_fraction(units: List[UnitV2], core_n: int) -> float:
    max_s = 0
    cur_s = 0
    for u in units[:core_n]:
        if not u.alive:
            continue
        max_s += (
            sum(max(0, a.uses) for a in u.spec.aoes)
            + sum(c.uses for c in u.spec.controls)
            + sum(b.uses for b in u.spec.buffs)
            + sum(h.uses for h in u.spec.heals)
            + sum(t.uses for t in u.spec.terrains)
        )
        cur_s += (
            sum(max(0, x) for x in u.aoe_uses)
            + sum(max(0, x) for x in u.ctrl_uses)
            + sum(max(0, x) for x in u.buff_uses)
            + sum(max(0, x) for x in u.heal_uses)
            + sum(max(0, x) for x in u.terrain_uses)
        )
    if max_s <= 0:
        return 1.0
    return cur_s / float(max_s)


def _seed_starting_consumables(units: List[UnitV2], core_n: int, party_level: int) -> None:
    """Give each core hero realistic PF1e starting potions (1-2 Cure potions + 1 buff potion for martials)."""
    heal_name = "Potion of Cure Moderate Wounds" if party_level >= 5 else "Potion of Cure Light Wounds"
    heal_avg = 12.0 if party_level >= 5 else 5.5
    for u in units[:core_n]:
        if not u.combat_consumables:
            u.combat_consumables.append(
                {"name": heal_name, "kind": "heal", "heal_avg": heal_avg, "qty": 1, "is_potion": True}
            )
            if u.spec.melee_single is not None and not u.spec.aoes:
                u.combat_consumables.append(
                    {
                        "name": "Potion of Shield of Faith +2",
                        "kind": "buff",
                        "ac_bonus": 2,
                        "touch_ac_bonus": 2,
                        "bonus_type": "deflection",
                        "duration": 10,
                        "duration_minutes": 3.0,
                        "cl": 3,
                        "qty": 1,
                        "is_potion": True,
                    }
                )


def _merchant_shop(
    units: List[UnitV2],
    core_n: int,
    ledgers: List[BonusLedger],
    gold: int,
    wand_charges: int,
    party_level: int,
    sys_index: PF1SystemIndex,
    rng: np.random.Generator,
) -> Tuple[int, int, int, List[str]]:
    """Smart PF1e Merchant outfitter: refills Wand of CLW, stocks potions, and buys best wondrous upgrades."""
    spent = 0
    bought: List[str] = []

    # 1. Refill Wand of Cure Light Wounds (750 gp per 50 charges = 15 gp/charge)
    if wand_charges < 25 and gold >= 375:
        buy_ch = min(50 - wand_charges, gold // 15)
        cost = buy_ch * 15
        if buy_ch >= 10:
            wand_charges += buy_ch
            gold -= cost
            spent += cost
            bought.append(f"Wand CLW +{buy_ch}ch ({cost}gp)")

    # 2. Restock combat healing potions on vulnerable / low-stock heroes (300 gp CMW / 750 gp CSW)
    pot_cost = 750 if party_level >= 9 else 300
    pot_name = "Potion of Cure Serious Wounds" if party_level >= 9 else "Potion of Cure Moderate Wounds"
    pot_avg = 18.5 if party_level >= 9 else 12.0
    for u in units[:core_n]:
        if gold < pot_cost:
            break
        cur_heals = sum(int(c.get("qty", 0)) for c in u.combat_consumables if c.get("kind") == "heal")
        if cur_heals < 2:
            u.combat_consumables.append(
                {"name": pot_name, "kind": "heal", "heal_avg": pot_avg, "qty": 1, "is_potion": True}
            )
            gold -= pot_cost
            spent += pot_cost
            bought.append(f"{u.spec.name}: {pot_name}")

    # 3. Buy 1-2 wondrous gear upgrades within remaining gold using BonusLedger (zero wasted bonuses!)
    wondrous_pool = [
        it for it in sys_index.magic_items
        if it.get("changes") and 1000 <= float(it.get("price", 0)) <= max(2000, gold)
    ]
    if wondrous_pool and gold >= 1000:
        sample_n = min(12, len(wondrous_pool))
        idxs = rng.choice(len(wondrous_pool), size=sample_n, replace=False)
        cands = sorted([wondrous_pool[int(i)] for i in idxs], key=lambda x: float(x["price"]), reverse=True)
        for it in cands:
            price = int(it["price"])
            if price > gold:
                continue
            # Prefer equipping the weakest / lowest-AC alive hero who actually gains a non-overlapping bonus
            order = sorted(range(core_n), key=lambda k: (units[k].spec.ac, units[k].spec.hp))
            for idx_u in order:
                _, gained = _apply_loot_item_to_unit(units[idx_u], ledgers[idx_u], it, party_level)
                if gained:
                    gold -= price
                    spent += price
                    bought.append(f"{units[idx_u].spec.name}: {it['name']} ({price}gp)")
                    break
            if len(bought) >= 4:
                break

    return gold, wand_charges, spent, bought


def _draft_loot_drop(
    units: List[UnitV2],
    core_n: int,
    ledgers: List[BonusLedger],
    party_level: int,
    sys_index: PF1SystemIndex,
    rng: np.random.Generator,
    *,
    is_boss_or_elite: bool,
) -> List[str]:
    """Award 1 wondrous item drop (higher tier for Elites/Bosses) applied via BonusLedger."""
    lo_gp = 1000 if not is_boss_or_elite else max(2000, party_level * 400)
    hi_gp = max(4000, party_level * (1800 if is_boss_or_elite else 1000))
    pool = [
        it for it in sys_index.magic_items
        if it.get("changes") and lo_gp <= float(it.get("price", 0)) <= hi_gp
    ]
    if not pool:
        return []
    idxs = rng.choice(len(pool), size=min(4, len(pool)), replace=False)
    for i in idxs:
        it = pool[int(i)]
        order = sorted(range(core_n), key=lambda k: (units[k].spec.ac, units[k].spec.fort + units[k].spec.will))
        for idx_u in order:
            _, gained = _apply_loot_item_to_unit(units[idx_u], ledgers[idx_u], it, party_level)
            if gained:
                return [f"{units[idx_u].spec.name}: {it['name']} ({int(it['price'])}gp)"]
    return []


def run_roguelike_campaign(
    config: RunConfig,
    *,
    director: Optional[EncounterDirector] = None,
    sys_index: Optional[PF1SystemIndex] = None,
    verbose: bool = False,
) -> RoguelikeRunReport:
    """Execute one complete 3-Act (Lv 4 -> Lv 12) Slay-the-Spire branching PF1e roguelike run."""
    idx = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
    enc_dir = director if director is not None else EncounterDirector(sys_index=idx)
    rng = np.random.default_rng(config.seed)

    if config.custom_members:
        members: Sequence[PartyMemberConfig] = config.custom_members
        party_profile = "custom"
    else:
        preset = PARTY_PRESETS.get(config.preset_name, PARTY_PRESETS["balanced_4"])
        members = preset["members"]
        party_profile = str(preset["profile"])

    party_size = len(members)
    member_labels = [m.label for m in members]
    member_tiers = [m.tier for m in members]
    member_roles = [infer_member_role(m) for m in members]
    role_pillars_covered, role_balance_score = compute_role_coverage(members)

    # Run-level persistent economy & ledgers
    clock_minutes = 0.0
    gold = 500 * party_size
    total_gold_earned = gold
    total_gold_spent = 0
    total_xp = 0
    wand_charges = 35
    wand_used = 0
    potions_used = 0
    campfire_rests = 0
    merchant_visits = 0
    elites_cleared = 0
    buff_carryover_events = 0

    # Aggregate combat & spotlight telemetry keyed by core member label
    member_total_damage: Dict[str, int] = {lbl: 0 for lbl in member_labels}
    member_total_kills: Dict[str, int] = {lbl: 0 for lbl in member_labels}
    member_total_healing: Dict[str, int] = {lbl: 0 for lbl in member_labels}
    member_ko_counts: Dict[str, int] = {lbl: 0 for lbl in member_labels}
    total_collateral_kos = 0
    total_maneuvers_landed = 0
    total_grapple_escapes = 0
    total_dispels_landed = 0
    total_spring_attacks = 0
    total_traps_spotted = 0
    total_traps_triggered = 0

    encounters: List[EncounterOutcome] = []
    used_boss_names: Set[str] = set()
    hero_ledgers: List[BonusLedger] = [BonusLedger() for _ in range(party_size)]

    # Start at Level 4 (Act I)
    cur_level = 4
    all_specs, core_indices = build_party_for_level(
        members, cur_level, idx, ruleset=config.ruleset, enable_prestige=config.enable_prestige
    )
    party_units: List[UnitV2] = [
        UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
        for i, sp in enumerate(all_specs)
    ]
    _seed_starting_consumables(party_units, party_size, cur_level)

    acts_cleared = 0
    nodes_cleared = 0
    combats_won = 0
    combats_total = 0
    tpk_node: Optional[str] = None
    alive_run = True

    for act_def in ACT_DEFINITIONS:
        if not alive_run:
            break
        act_num = int(act_def["act"])
        travel_min = float(act_def["travel_minutes"])
        act_map = generate_act_map(act_num, rng)

        # Act transition: Level-Up + Campfire Rest (for Act 2 -> Lv 7, Act 3 -> Lv 10)
        act_start_lvl = int(act_def["start_level"])
        if act_start_lvl != cur_level:
            cur_level = act_start_lvl
            old_consumables = [list(u.combat_consumables) for u in party_units[:party_size]]
            all_specs, core_indices = build_party_for_level(
                members, cur_level, idx, ruleset=config.ruleset, enable_prestige=config.enable_prestige
            )
            party_units = [
                UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
                for i, sp in enumerate(all_specs)
            ]
            for i in range(party_size):
                party_units[i].combat_consumables = old_consumables[i]
            hero_ledgers = [BonusLedger() for _ in range(party_size)]
            clock_minutes += 480.0
            wand_charges = min(50, wand_charges + 15)

        # Pre-Act long-duration exploration buffs (Mage Armor, Barkskin, Mutagen)
        _apply_pre_act_long_buffs(party_units, cur_level)

        node = act_map.nodes[act_map.start_node_id]
        while True:
            node.visited = True
            # Mid-act level milestone at Layer 3 (Act 1 -> Lv 5, Act 2 -> Lv 8, Act 3 -> Lv 11)
            # and Boss level milestone at Layer 6 (Act 1 -> Lv 6, Act 2 -> Lv 9, Act 3 -> Lv 12)
            target_lvl = (
                int(act_def["boss_level"])
                if node.layer >= 6
                else (int(act_def["mid_level"]) if node.layer >= 3 else int(act_def["start_level"]))
            )
            if target_lvl > cur_level:
                # Level up in-place: upgrade base specs while preserving HP fraction, spent slots, active buffs, consumables!
                old_fracs = [u.hp / max(1.0, float(u.spec.hp)) for u in party_units[:party_size]]
                old_buffs = [list(u.active_buffs) for u in party_units[:party_size]]
                old_cons = [list(u.combat_consumables) for u in party_units[:party_size]]
                cur_level = target_lvl
                all_specs, core_indices = build_party_for_level(
                    members, cur_level, idx, ruleset=config.ruleset, enable_prestige=config.enable_prestige
                )
                new_units: List[UnitV2] = []
                for i, sp in enumerate(all_specs):
                    nu = UnitV2(i, 0, sp, 1, 1 + i, 0, sp.hp, aoo_left=effective_aoos_per_round(sp))
                    if i < party_size:
                        nu.hp = max(1, min(sp.hp, int(round(sp.hp * max(0.35, old_fracs[i])))))
                        nu.active_buffs = old_buffs[i]
                        nu.combat_consumables = old_cons[i]
                    new_units.append(nu)
                party_units = new_units

            eff_apl = compute_effective_apl(cur_level, party_size)
            hp_before_pct = sum(max(0, u.hp) for u in party_units[:party_size]) / max(
                1.0, float(sum(u.spec.hp for u in party_units[:party_size]))
            )

            # ---- NON-COMBAT NODES: CAMPFIRE & MERCHANT ----
            if node.node_type == NodeType.CAMPFIRE:
                campfire_rests += 1
                clock_minutes += 480.0  # Exact 8-hour PF1e rest!
                notes: List[str] = ["8-hour Campfire Rest: full HP & daily spell slots restored."]
                for u in party_units:
                    u.advance_dungeon_minutes(480.0)
                    u.hp = u.spec.hp
                    u.fled = False
                    u.aoe_uses = [a.uses for a in u.spec.aoes]
                    u.aoe_cds = [0 for _ in u.spec.aoes]
                    u.ctrl_uses = [c.uses for c in u.spec.controls]
                    u.heal_uses = [h.uses for h in u.spec.heals]
                    u.buff_uses = [b.uses for b in u.spec.buffs]
                    u.terrain_uses = [t.uses for t in u.spec.terrains]
                    u.summon_uses = [s.uses for s in u.spec.summons]
                    u.poly_uses = [p.uses for p in u.spec.polymorphs]
                    u.conditions.durations.pop("fatigued", None)
                    u.conditions.durations.pop("exhausted", None)
                    if u.conditions.negative_levels > 0:
                        u.conditions.negative_levels = max(0, u.conditions.negative_levels - 1)
                pre_b = _apply_pre_act_long_buffs(party_units, cur_level)
                if pre_b:
                    notes.append("Pre-cast long buffs: " + ", ".join(pre_b))
                encounters.append(
                    EncounterOutcome(
                        act=act_num, layer=node.layer, node_id=node.node_id, node_type=node.node_type.value,
                        title=node.title, party_level=cur_level, effective_apl=eff_apl, encounter_cr=0.0,
                        arena_template="camp", enemies=[], won=True, rounds=0,
                        clock_minutes_after=round(clock_minutes, 1),
                        party_hp_pct_before=round(hp_before_pct, 3), party_hp_pct_after=1.0,
                        team0_alive=party_size, team0_total=party_size, collateral_kos=0, notes=notes,
                    )
                )
                nodes_cleared += 1

            elif node.node_type == NodeType.MERCHANT:
                merchant_visits += 1
                clock_minutes += 20.0
                expired_all: List[str] = []
                for u in party_units:
                    adv = u.advance_dungeon_minutes(20.0)
                    expired_all.extend(adv["expired_buffs"])
                gold, wand_charges, spent_here, bought = _merchant_shop(
                    party_units, party_size, hero_ledgers, gold, wand_charges, cur_level, idx, rng
                )
                total_gold_spent += spent_here
                encounters.append(
                    EncounterOutcome(
                        act=act_num, layer=node.layer, node_id=node.node_id, node_type=node.node_type.value,
                        title=node.title, party_level=cur_level, effective_apl=eff_apl, encounter_cr=0.0,
                        arena_template="shop", enemies=[], won=True, rounds=0,
                        clock_minutes_after=round(clock_minutes, 1),
                        party_hp_pct_before=round(hp_before_pct, 3), party_hp_pct_after=round(hp_before_pct, 3),
                        team0_alive=sum(1 for u in party_units[:party_size] if u.alive),
                        team0_total=party_size, collateral_kos=0,
                        gold_delta=-spent_here, loot_acquired=bought,
                        buffs_expired_after=expired_all,
                        notes=[f"Merchant visit: spent {spent_here} gp ({gold} gp remaining, Wand {wand_charges}ch)."],
                    )
                )
                nodes_cleared += 1

            else:
                # ---- COMBAT NODES: SKIRMISH / ELITE / TRAP_EVENT / BOSS ----
                combats_total += 1
                buffs_in = sorted({f"{u.spec.name}:{b.name}" for u in party_units[:party_size] for b in u.active_buffs})
                if buffs_in:
                    buff_carryover_events += len(buffs_in)

                enemies, enc_cr, room_traps = enc_dir.build_encounter(
                    act_num=act_num,
                    node_type=node.node_type,
                    effective_apl=eff_apl,
                    party_size=party_size,
                    cr_offset=node.cr_offset,
                    rng=rng,
                    used_boss_names=used_boss_names,
                )

                t_spotted, t_triggered = 0, 0
                trap_notes: List[str] = []
                if room_traps:
                    tres = resolve_room_traps(party_units[:party_size], room_traps, rng)
                    t_spotted = int(tres["spotted"])
                    t_triggered = int(tres["triggered"])
                    total_traps_spotted += t_spotted
                    total_traps_triggered += t_triggered
                    trap_notes = list(tres["events"])

                bmap = build_tactical_arena(node.arena_template, party_size)
                # Resource horizon: conserve top slots early in Act, unleash fully on Elites & Bosses!
                rem_to_boss = max(0, 6 - node.layer)
                enc_rem_hint = 0 if node.node_type in (NodeType.BOSS, NodeType.ELITE) else min(2, rem_to_boss)
                ctrl_party = ResourceAwareController(encounters_remaining=enc_rem_hint)
                ctrl_enemy = V2TacticalController()

                # Pass persistent UnitV2 directly into run_battle_v2 (ZERO slot-string hacking, true max HP!)
                res = run_battle_v2(
                    [u.spec for u in party_units],
                    enemies,
                    ctrl_party,
                    ctrl_enemy,
                    seed=int(rng.integers(1, 10_000_000)),
                    bmap=bmap,
                    belief_mode0=config.belief_mode_party,
                    belief_mode1=config.belief_mode_enemy,
                    max_rounds=config.max_rounds_per_fight,
                    initial_team0_units=party_units,
                )

                # Sync exact post-battle persistent UnitV2 state back!
                party_units = res["team0_final_units"]
                st = res["stats"]
                rounds = int(st.get("rounds", 1))
                won = (int(res["winner"]) == 0)

                # Per-member damage / kill / heal / collateral-KO accounting (attribute companion dmg to its owner!)
                per_u = res.get("per_unit_stats", {})
                per_member_dmg: Dict[str, int] = {lbl: 0 for lbl in member_labels}
                for uid_k, u_st in per_u.items():
                    if u_st["team"] != 0:
                        continue
                    slot_i = int(uid_k)
                    if slot_i < party_size:
                        lbl = member_labels[slot_i]
                    else:
                        # Dependent (e.g. Cave Druid Animal Companion) attributes damage/kills to its owner slot!
                        owner_slot = party_units[slot_i].spec.owner_slot_idx if slot_i < len(party_units) else 0
                        lbl = member_labels[owner_slot] if 0 <= owner_slot < party_size else member_labels[0]
                    per_member_dmg[lbl] += int(u_st["damage_dealt"])
                    member_total_damage[lbl] += int(u_st["damage_dealt"])
                    member_total_kills[lbl] += int(u_st["kills"])
                    member_total_healing[lbl] += int(u_st["healing_done"])
                    if slot_i < party_size and int(u_st["ko_count"]) > 0:
                        member_ko_counts[lbl] += int(u_st["ko_count"])

                core_alive_n = sum(1 for u in party_units[:party_size] if u.alive)
                coll_kos = sum(1 for u in party_units[:party_size] if not u.alive) if won else 0
                total_collateral_kos += coll_kos

                man_l = int(st.get("maneuvers_landed", 0))
                grp_e = int(st.get("grapple_escapes", 0))
                dsp_l = int(st.get("dispels_landed", 0))
                spr_a = int(st.get("spring_attacks", 0))
                con_u = int(st.get("consumables_used", 0))
                total_maneuvers_landed += man_l
                total_grapple_escapes += grp_e
                total_dispels_landed += dsp_l
                total_spring_attacks += spr_a
                potions_used += con_u

                hp_after_pct = sum(max(0, u.hp) for u in party_units[:party_size]) / max(
                    1.0, float(sum(u.spec.hp for u in party_units[:party_size]))
                )

                # Advance dungeon clock for combat rounds (0.1 min/round)
                clock_minutes += round(rounds * 0.1, 2)

                gold_gain = 0
                xp_gain = 0
                loot_dropped: List[str] = []
                expired_after: List[str] = []

                if won:
                    combats_won += 1
                    nodes_cleared += 1
                    if node.node_type == NodeType.ELITE:
                        elites_cleared += 1
                    xp_gain = sum(CR_XP_TABLE.get(max(1, min(17, int(round(e.cr)))), 1200) for e in enemies)
                    total_xp += xp_gain
                    mult = 2.0 if node.node_type == NodeType.BOSS else (1.5 if node.node_type == NodeType.ELITE else 1.0)
                    gold_gain = int(round(act_def["base_gold_per_room"] * mult * (party_size / 4.0)))
                    gold += gold_gain
                    total_gold_earned += gold_gain

                    if node.node_type in (NodeType.ELITE, NodeType.BOSS, NodeType.TRAP_EVENT):
                        loot_dropped = _draft_loot_drop(
                            party_units, party_size, hero_ledgers, cur_level, idx, rng,
                            is_boss_or_elite=(node.node_type in (NodeType.ELITE, NodeType.BOSS)),
                        )

                    # Out-of-combat stabilization & Wand of CLW top-up before next room (if not end of Act)
                    if node.node_type != NodeType.BOSS:
                        wand_here = 0
                        # Stabilize & recover KO'd allies if party has Wand charges or living healer
                        for u in party_units:
                            if not u.alive and wand_charges >= 2:
                                u.hp = 1
                                u.fled = False
                                wand_charges -= 2
                                wand_used += 2
                                wand_here += 2
                        # Top up wounded heroes to >= 88% HP with Wand of CLW (1d8+1 per charge)
                        for u in party_units:
                            while u.alive and u.hp < int(u.spec.hp * 0.88) and wand_charges > 0:
                                u.hp = min(u.spec.hp, u.hp + int(rng.integers(2, 10)))
                                wand_charges -= 1
                                wand_used += 1
                                wand_here += 1
                        # Advance clock for room travel + wand healing (ticks 10-min/hr buffs accurately!)
                        step_mins = travel_min + wand_here * 0.1
                        clock_minutes += step_mins
                        for u in party_units:
                            adv = u.advance_dungeon_minutes(step_mins)
                            expired_after.extend(adv["expired_buffs"])

                encounters.append(
                    EncounterOutcome(
                        act=act_num,
                        layer=node.layer,
                        node_id=node.node_id,
                        node_type=node.node_type.value,
                        title=node.title,
                        party_level=cur_level,
                        effective_apl=eff_apl,
                        encounter_cr=enc_cr,
                        arena_template=node.arena_template,
                        enemies=[e.name for e in enemies],
                        won=won,
                        rounds=rounds,
                        clock_minutes_after=round(clock_minutes, 1),
                        party_hp_pct_before=round(hp_before_pct, 3),
                        party_hp_pct_after=round(hp_after_pct, 3),
                        team0_alive=core_alive_n,
                        team0_total=party_size,
                        collateral_kos=coll_kos,
                        traps_spotted=t_spotted,
                        traps_triggered=t_triggered,
                        gold_delta=gold_gain,
                        xp_gained=xp_gain,
                        loot_acquired=loot_dropped,
                        buffs_persisted_in=buffs_in,
                        buffs_expired_after=expired_after,
                        maneuvers_landed=man_l,
                        grapple_escapes=grp_e,
                        dispels_landed=dsp_l,
                        spring_attacks=spr_a,
                        consumables_used=con_u,
                        per_member_damage=per_member_dmg,
                        notes=trap_notes,
                    )
                )

                if verbose:
                    st_tag = "WIN" if won else "TPK"
                    print(
                        f"  [Act {act_num} L{node.layer} {node.node_type.value:10s}] {st_tag} | Lv{cur_level} (APL {eff_apl:.0f}) "
                        f"vs CR {enc_cr:.1f} ({', '.join(e.name for e in enemies)[:44]}) | {rounds}r | "
                        f"HP {hp_after_pct*100:4.0f}% | Alive {core_alive_n}/{party_size} | "
                        f"Man={man_l} Dsp={dsp_l} Spr={spr_a} Clock={clock_minutes:.0f}m"
                    )

                if not won:
                    tpk_node = f"Act {act_num} L{node.layer}: {node.title} ({', '.join(e.name for e in enemies)})"
                    alive_run = False
                    break

            # Advance along branching DAG (or finish Act at Boss!)
            if node.node_id == act_map.boss_node_id:
                acts_cleared += 1
                break

            cur_hp_pct = sum(max(0, u.hp) for u in party_units[:party_size]) / max(
                1.0, float(sum(u.spec.hp for u in party_units[:party_size]))
            )
            slot_frac = _compute_slot_fraction(party_units, party_size)
            node = choose_next_node(
                act_map,
                node,
                policy=config.route_policy,
                party_hp_pct=cur_hp_pct,
                slot_frac=slot_frac,
                gold=gold,
                wand_charges=wand_charges,
                rng=rng,
            )

    # Compute Party Balance & Disproportionate Spotlight Metrics
    dmg_vals = [member_total_damage[lbl] for lbl in member_labels]
    tot_dmg = float(sum(dmg_vals))
    sorted_dmgs = sorted(dmg_vals, reverse=True)
    top1_share = (sorted_dmgs[0] / tot_dmg) if tot_dmg > 0 else 0.0
    top2_share = (sum(sorted_dmgs[:2]) / tot_dmg) if tot_dmg > 0 else 0.0
    dmg_gini = compute_gini(dmg_vals)

    carry_dmg = sum(
        member_total_damage[m.label] for m in members if m.tier == "verified_carry"
    )
    carry_share = (carry_dmg / tot_dmg) if tot_dmg > 0 else 0.0

    undertuned_members = [m.label for m in members if m.tier == "undertuned"]
    undertuned_kos = sum(member_ko_counts[lbl] for lbl in undertuned_members)
    undertuned_ko_rate = (
        undertuned_kos / float(max(1, combats_total * len(undertuned_members)))
        if undertuned_members
        else 0.0
    )

    return RoguelikeRunReport(
        original_book_verified=False,
        preset_name=config.preset_name if not config.custom_members else "custom",
        ruleset=config.ruleset,
        route_policy=config.route_policy,
        seed=config.seed,
        party_size=party_size,
        party_profile=party_profile,
        member_labels=member_labels,
        member_tiers=member_tiers,
        member_roles=member_roles,
        role_pillars_covered=role_pillars_covered,
        role_balance_score=role_balance_score,
        cleared_all_acts=(acts_cleared == len(ACT_DEFINITIONS)),
        acts_cleared=acts_cleared,
        nodes_cleared=nodes_cleared,
        combats_won=combats_won,
        combats_total=combats_total,
        final_level=cur_level,
        total_clock_minutes=round(clock_minutes, 1),
        total_gold_earned=total_gold_earned,
        total_gold_spent=total_gold_spent,
        total_xp=total_xp,
        wand_charges_used=wand_used,
        potions_used=potions_used,
        campfire_rests=campfire_rests,
        merchant_visits=merchant_visits,
        elites_cleared=elites_cleared,
        tpk_node=tpk_node,
        member_total_damage=member_total_damage,
        member_total_kills=member_total_kills,
        member_total_healing=member_total_healing,
        member_ko_counts=member_ko_counts,
        top1_damage_share=round(top1_share, 4),
        top2_damage_share=round(top2_share, 4),
        damage_gini=round(dmg_gini, 4),
        total_collateral_kos=total_collateral_kos,
        carry_damage_share=round(carry_share, 4),
        undertuned_ko_rate_per_fight=round(undertuned_ko_rate, 4),
        total_maneuvers_landed=total_maneuvers_landed,
        total_grapple_escapes=total_grapple_escapes,
        total_dispels_landed=total_dispels_landed,
        total_spring_attacks=total_spring_attacks,
        total_traps_spotted=total_traps_spotted,
        total_traps_triggered=total_traps_triggered,
        buff_carryover_events=buff_carryover_events,
        encounters=encounters,
    )
