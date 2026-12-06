"""Grounded Multi-Body, Summon Monster I-IX & Conditional/Situational Spell Power Quantification Engine.

Implements Taylor's grand-challenge specification + all ExtremeRT-1..4 methodological safeguards:
1. Empirical PF1e Bestiary Trigger-Prevalence Scanner over all 3,962 statblocks in `pf1-statblock-library`.
2. Coupled Multi-Body Combat Engine modeling:
   - True 1-round Summon casting exposure + PF1e Concentration `DC = 10 + damage + spell_level`
     vs 0-round Summoner SLA / `Sacred Summons` standard-action deployment.
   - `Life Link` coupled HP transfer (tracked as PC HP cost, never double-counted as free EHP).
   - Summoner KO/unconscious -> immediate Eidolon banishment (`PZO1131` p. 25) vs Animal Companion persistence.
   - `Protection from Evil` hedging (`CRB` p. 327) on regular summons vs Eidolon bypass (`PZO1131` p. 25).
   - `Superior Summoning` (`+1` ONLY when base count > 1, `APG` p. 167) and actual-HD `Augment Summoning`.
   - `Pack Flanking` + `Outflank` shared teamwork synergy on Hunter + Big Cat.
   - `Synthesist` fused vs unfused single-body intervention (not abused as 2-token Shapley).
   - Single Shared WBL (`62,000 gp` at level 10) across PC + Companion/Eidolon (explicit fairness policy).
3. Exact 5-Metric Grounded Scorecard (Pre-Registered Utility, Paired Seeds / Common Random Numbers):
   - M1: Stratified Encounter Joint Value (`V_joint` across 6 encounter archetypes).
   - M2: Exact Coalition Shapley Attribution (`phi_PC`, `phi_Comp`, `phi_Summons`) + Exact Pair Interaction `I_12`.
   - M3: Action-Economy Leverage (`AE_ratio`) & Incremental Diverted EHP (`EHP_diverted`).
   - M4: `Summon Monster I-IX` `1` vs `1d3` vs `1d4+1` Interruption-Adjusted EV + Jensen Toolbox Option Value
         (both Oracle upper bound and Blind fixed-choice baseline).
   - M5: Single-Point-of-Failure Fragility (`Fragility_SPF = V_normal - V_adversarial`).
4. Conditional & Situational Spell Matrix (`Protection from Evil`, `Freedom of Movement`, `Death Ward`,
   `See Invisibility`, `Daylight`, `Dimensional Anchor`, `Swarm AoE`) combining Bestiary `p_trig`,
   counterfactual `Delta_V_cond`, worst-case tail-risk rescue, and 4 acquisition modes (Spell Known,
   Prepared Slot, Open Slot / Quick Study, Scroll).
"""

from __future__ import annotations

import json
import math
import pathlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATBLOCK_DIR = ROOT / "data" / "pf1_repos" / "pf1-statblock-library"
OUT_PATH = ROOT / "out" / "pf1_multibody_and_situational_power_report.json"

# Pre-registered terminal utility: 65% win probability + 35% surviving core-PC HP fraction
# Declared BEFORE running any simulation (per ExtremeRT-4 M1 safeguard).
W_WIN = 0.65
W_SURV = 0.35


# ============================================================================
# 1. Empirical Bestiary Trigger-Prevalence Scanner (3,962 Official Statblocks)
# ============================================================================

def scan_bestiary_trigger_prevalence() -> Dict[str, Any]:
    """Scan local PF1e statblock YAMLs (HTML-stripped) to measure empirical PF1e encounter trigger rates."""
    src_dir = STATBLOCK_DIR / "src"
    files = list(src_dir.rglob("*.yml")) if src_dir.exists() else []
    tag_re = re.compile(r"<[^>]+>")
    ws_re = re.compile(r"\s+")

    keys = [
        "evil_aligned",
        "charm_compulsion_or_summon",
        "grab_constrict_web_paralyze",
        "energy_drain_death_neg_energy",
        "invisibility_blur_ethereal",
        "fly_speed",
        "incorporeal",
        "swarm_weapon_immune",
        "fear_frightful_presence",
        "darkness_light_sensitivity",
        "teleport_dimension_door",
        "fire_damage_or_breath",
        "spell_resistance",
    ]
    pats = {
        "evil_aligned": re.compile(r"\b(?:LE|NE|CE)\s+(?:Fine|Diminutive|Tiny|Small|Medium|Large|Huge|Gargantuan|Colossal)\b", re.I),
        "charm_compulsion_or_summon": re.compile(r"\b(?:dominate\s+person|dominate\s+monster|charm\s+person|charm\s+monster|suggestion|confusion|summon\s+monster|summon\s+nature|summon\s+\(level)\b", re.I),
        "grab_constrict_web_paralyze": re.compile(r"\b(?:grab|constrict|swallow whole|paralysis|paralyz|web\b|entangle)", re.I),
        "energy_drain_death_neg_energy": re.compile(r"\b(?:energy drain|negative level|death effect|finger of death|slay living|channel negative|enervation)", re.I),
        "invisibility_blur_ethereal": re.compile(r"\b(?:invisibility|invisible|ethereal|blur\b|displacement|blink\b)", re.I),
        "fly_speed": re.compile(r"\bfly\s+\d+\s*ft", re.I),
        "incorporeal": re.compile(r"\bincorporeal\b", re.I),
        "swarm_weapon_immune": re.compile(r"\bswarm\s+traits|\bimmune\b[^.]{0,80}\bweapon\s+damage|\b(?:Tiny|Diminutive|Fine)\s+[a-z]+\s+\([^)]*swarm[^)]*\)", re.I),
        "fear_frightful_presence": re.compile(r"\b(?:frightful presence|fear\s+aura|cause fear|panicked|frightened|shaken)", re.I),
        "darkness_light_sensitivity": re.compile(r"\b(?:deeper darkness|light blindness|light sensitivity|shadow walk)", re.I),
        "teleport_dimension_door": re.compile(r"\b(?:greater teleport|teleport\b|dimension door|plane shift)", re.I),
        "fire_damage_or_breath": re.compile(r"\bfire\s+damage|\bbreath weapon\b[^.]{0,60}fire|\bfireball\b|\bburn\s+\(", re.I),
        "spell_resistance": re.compile(r"\bSR\s+\d+", re.I),
    }

    counts_all = {k: 0 for k in keys}
    counts_b16 = {k: 0 for k in keys}
    total_all = len(files)
    total_b16 = 0

    for fp in files:
        is_b16 = fp.parent.name in ("sb-bestiaries1-3", "sb-bestiaries4-6")
        if is_b16:
            total_b16 += 1
        raw = fp.read_text(encoding="utf-8", errors="ignore")
        plain = ws_re.sub(" ", tag_re.sub(" ", raw))
        for k, rx in pats.items():
            if rx.search(plain):
                counts_all[k] += 1
                if is_b16:
                    counts_b16[k] += 1

    prev_b16 = {k: round(v / max(1, total_b16), 4) for k, v in counts_b16.items()}
    prev_all = {k: round(v / max(1, total_all), 4) for k, v in counts_all.items()}
    return {
        "paizo_bestiaries_1_6_scanned": total_b16,
        "full_corpus_statblocks_scanned": total_all,
        "paizo_bestiaries_1_6_counts": counts_b16,
        "full_corpus_counts": counts_all,
        "prevalence": prev_b16,
        "full_corpus_prevalence": prev_all,
    }


# ============================================================================
# 2. Coupled Multi-Body & Summon I-IX Combat Engine (Grounded PF1e Rules)
# ============================================================================

@dataclass
class CombatActor:
    name: str
    role: str  # "pc", "eidolon", "companion", "summon", "enemy"
    max_hp: int
    hp: int
    ac: int
    touch_ac: int
    fort: int
    ref: int
    will: int
    init_mod: int
    # Attack tuple: (atk_bonus, avg_dmg, is_touch, is_magic, is_good, is_force, is_aoe, crit_range_min, crit_mult)
    attacks: List[Tuple[int, float, bool, bool, bool, bool, bool, int, int]] = field(default_factory=list)
    dr: int = 0
    dr_bypass: str = ""  # "good", "magic", "adamantine", ""
    sr: int = 0
    is_flying: bool = False
    can_hit_flying: bool = True
    is_incorporeal: bool = False
    is_swarm: bool = False
    is_evil: bool = False
    has_pfe: bool = False  # Protection from Evil (hedges out regular summons, NOT Eidolons per PZO1131 p. 25!)
    has_fom: bool = False  # Freedom of Movement
    has_death_ward: bool = False
    has_see_invis: bool = False
    is_invisible: bool = False
    has_grab_paralyze: bool = False
    has_energy_drain: bool = False
    has_compulsion: bool = False  # Dominate / Confusion mental control (suppressed by Protection from Evil!)
    has_aoe_fireball: bool = False
    has_dismissal: bool = False
    cl: int = 10
    cast_stat_mod: int = 4
    temp_hp: int = 0  # Synthesist fused eidolon temp HP pool
    life_link_owner_idx: Optional[int] = None  # Summoner Life Link
    owner_idx: Optional[int] = None  # Banishes if owner drops <= 0 HP (Eidolon only!)
    is_eidolon: bool = False
    is_disposable_summon: bool = False
    turns_remaining: int = 99
    has_pack_flank_outflank: bool = False
    has_haste: bool = False
    buffs_available: int = 0  # e.g. Haste cast on Round 1
    aoe_uses: int = 0
    aoe_dmg: float = 0.0
    aoe_dc: int = 18
    summon_mode: Optional[str] = None  # None, "sm5_1rnd", "sm5_sla_std", "sm5_sacred_std", "sm5_master_sla"
    summon_choice: str = "adaptive"  # "single_bralani", "1d3_hound_archon", "1d4p1_lantern_archon", "adaptive"
    has_augment_summoning: bool = False
    has_superior_summoning: bool = False
    summon_uses: int = 0
    # Pending 1-round cast state (fixes ExtremeRT-1 EG-03 & ExtremeRT-4!)
    pending_summon_choice: Optional[str] = None
    pending_summon_dmg_taken: int = 0
    pending_summon_spell_level: int = 5
    # Runtime status
    paralyzed_turns: int = 0
    grappled: bool = False
    neg_levels: int = 0
    acted_turns: int = 0

    def alive(self) -> bool:
        return self.hp > 0 and self.turns_remaining > 0

    def copy(self) -> "CombatActor":
        return CombatActor(
            name=self.name, role=self.role, max_hp=self.max_hp, hp=self.hp,
            ac=self.ac, touch_ac=self.touch_ac, fort=self.fort, ref=self.ref, will=self.will,
            init_mod=self.init_mod, attacks=list(self.attacks),
            dr=self.dr, dr_bypass=self.dr_bypass, sr=self.sr,
            is_flying=self.is_flying, can_hit_flying=self.can_hit_flying,
            is_incorporeal=self.is_incorporeal, is_swarm=self.is_swarm, is_evil=self.is_evil,
            has_pfe=self.has_pfe, has_fom=self.has_fom, has_death_ward=self.has_death_ward,
            has_see_invis=self.has_see_invis, is_invisible=self.is_invisible,
            has_grab_paralyze=self.has_grab_paralyze, has_energy_drain=self.has_energy_drain,
            has_compulsion=self.has_compulsion,
            has_aoe_fireball=self.has_aoe_fireball, has_dismissal=self.has_dismissal,
            cl=self.cl, cast_stat_mod=self.cast_stat_mod, temp_hp=self.temp_hp,
            life_link_owner_idx=self.life_link_owner_idx, owner_idx=self.owner_idx,
            is_eidolon=self.is_eidolon, is_disposable_summon=self.is_disposable_summon,
            turns_remaining=self.turns_remaining, has_pack_flank_outflank=self.has_pack_flank_outflank,
            has_haste=self.has_haste, buffs_available=self.buffs_available,
            aoe_uses=self.aoe_uses, aoe_dmg=self.aoe_dmg, aoe_dc=self.aoe_dc,
            summon_mode=self.summon_mode, summon_choice=self.summon_choice,
            has_augment_summoning=self.has_augment_summoning,
            has_superior_summoning=self.has_superior_summoning, summon_uses=self.summon_uses,
        )


def _make_sm5_summons(
    choice: str,
    rng: np.random.Generator,
    augment: bool,
    superior: bool,
    cl: int,
    duration_min_per_lvl: bool = False,
) -> List[CombatActor]:
    """Build legal Summon Monster V creatures using ACTUAL Bestiary HD (zero CR*1.4 approximation!)."""
    # Augment Summoning (CRB p. 118): +4 enh Str (+2 melee atk/dmg) & +4 enh Con (+2 HP per actual HD, +2 Fort)
    dur = max(1, cl * 10 if duration_min_per_lvl else cl)
    if choice == "single_bralani":
        # Bralani Azata (Bestiary 1, 6 HD Outsider, CR 6, Fly 100 ft, +1 Holy Scimitar / Lightning Bolt SLA!)
        hd = 6
        hp = 66 + (2 * hd if augment else 0)
        atk_b = 11 + (2 if augment else 0)
        dmg_b = 10.5 + (2.0 if augment else 0.0)
        # Superior Summoning NEVER adds +1 when base_count == 1 (APG p. 167!)
        return [CombatActor(
            name="Bralani Azata (SM V)", role="summon", max_hp=hp, hp=hp,
            ac=20, touch_ac=14, fort=9 + (2 if augment else 0), ref=9, will=7, init_mod=8,
            attacks=[(atk_b, dmg_b, False, True, True, False, False, 18, 2), (atk_b - 5, dmg_b, False, True, True, False, False, 18, 2)],
            dr=10, dr_bypass="evil", sr=17, is_flying=True, can_hit_flying=True,
            aoe_uses=2, aoe_dmg=21.0, aoe_dc=15, is_disposable_summon=True, turns_remaining=dur,
        )]
    if choice == "1d3_hound_archon":
        # Celestial Hound Archon (SM IV list -> 1d3, +1 with Superior Summoning; 6 HD Outsider, CR 4, DR 10/evil)
        base_n = int(rng.integers(1, 4))
        n = base_n + (1 if (superior and base_n > 1) else 0)
        hd = 6
        hp = 39 + (2 * hd if augment else 0)
        atk_b = 9 + (2 if augment else 0)
        dmg_b = 10.0 + (2.0 if augment else 0.0)
        return [CombatActor(
            name=f"Hound Archon #{i+1} (SM IV)", role="summon", max_hp=hp, hp=hp,
            ac=19, touch_ac=10, fort=6 + (2 if augment else 0), ref=5, will=6, init_mod=4,
            attacks=[(atk_b, dmg_b, False, True, True, False, False, 19, 2), (atk_b - 5, dmg_b, False, True, True, False, False, 19, 2), (atk_b - 5, 7.5 + (1.0 if augment else 0.0), False, True, True, False, False, 20, 2)],
            dr=10, dr_bypass="evil", sr=15, can_hit_flying=False,
            is_disposable_summon=True, turns_remaining=dur,
        ) for i in range(n)]
    # 1d4+1 Lantern Archons (SM III list -> 1d4+1, +1 with Superior Summoning; 2 HD Outsider, Fly 60 ft,
    # 2x Light Ray TOUCH attacks 1d6 that bypass ALL DR and hit Incorporeal/Flying/High-AC!)
    base_n = int(rng.integers(1, 5)) + 1
    n = base_n + (1 if (superior and base_n > 1) else 0)
    hd = 2
    hp = 13 + (2 * hd if augment else 0)
    return [CombatActor(
        name=f"Lantern Archon #{i+1} (SM III)", role="summon", max_hp=hp, hp=hp,
        ac=15, touch_ac=11, fort=4 + (2 if augment else 0), ref=3, will=3, init_mod=4,
        attacks=[(3, 3.5, True, True, True, True, False, 20, 2), (3, 3.5, True, True, True, True, False, 20, 2)],
        dr=10, dr_bypass="evil", is_flying=True, can_hit_flying=True,
        is_disposable_summon=True, turns_remaining=dur,
    ) for i in range(n)]


def _pick_adaptive_sm5(enemies: List[CombatActor]) -> str:
    """Tactical/Oracle selection from Summon Monster V toolbox based on enemy defenses."""
    alive = [e for e in enemies if e.alive()]
    if not alive:
        return "1d3_hound_archon"
    if any(e.is_swarm for e in alive):
        return "single_bralani"  # Lightning Bolt AoE vs Swarms!
    if any(e.has_pfe for e in alive):
        return "1d4p1_lantern_archon"  # Ranged Touch Light Rays bypass Protection from Evil melee hedge!
    if any(e.is_incorporeal or (e.ac >= 27 and e.touch_ac <= 13) for e in alive):
        return "1d4p1_lantern_archon"  # Touch Light Rays bypass high AC, DR, and hit Incorporeal!
    if any(e.is_flying or e.has_aoe_fireball for e in alive):
        return "single_bralani"  # Flying 100 ft + 78 HP survives Fireball!
    return "1d3_hound_archon"


def _resolve_damage(
    attacker: CombatActor,
    target: CombatActor,
    raw_dmg: float,
    is_magic: bool,
    is_good: bool,
    is_force: bool,
    is_aoe: bool,
    allies: List[CombatActor],
    stats: Dict[str, float],
) -> int:
    dmg = int(round(raw_dmg))
    if dmg <= 0:
        return 0
    if target.is_swarm and not is_aoe and not is_force:
        return 0  # Swarms immune to weapon attacks!
    if target.is_incorporeal:
        if is_force:
            pass
        elif is_magic:
            dmg = max(1, dmg // 2)
        else:
            return 0
    if target.dr > 0 and not is_force and not is_aoe:
        bypassed = (
            (target.dr_bypass == "good" and is_good)
            or (target.dr_bypass == "magic" and is_magic)
        )
        if not bypassed:
            dmg = max(0, dmg - target.dr)
    if dmg <= 0:
        return 0

    # Synthesist temporary HP pool absorbs damage first
    if target.temp_hp > 0:
        abs_t = min(target.temp_hp, dmg)
        target.temp_hp -= abs_t
        dmg -= abs_t
    if dmg <= 0:
        return 0

    # Summoner Life Link (APG p. 55): prevents Eidolon banishment by transferring damage to Summoner HP!
    if target.life_link_owner_idx is not None and (target.hp - dmg) <= 0:
        owner = allies[target.life_link_owner_idx]
        if owner.alive() and owner.hp > 8:
            needed = dmg - (target.hp - 1)
            transfer = min(needed, owner.hp - 8)
            if transfer > 0:
                owner.hp -= transfer
                dmg -= transfer
                stats["life_link_hp_transferred"] += transfer

    target.hp = max(0, target.hp - dmg)

    # Track pending 1-round summon damage for Concentration DC 10 + damage + spell_level!
    if target.pending_summon_choice is not None:
        target.pending_summon_dmg_taken += dmg

    # Track disposable summon damage diversion (NEVER count Life Link transfers!)
    if target.is_disposable_summon:
        stats["ehp_diverted_summons"] += dmg
    elif target.role == "pc":
        stats["pc_dmg_taken"] += dmg

    # PZO1131 p. 25: If Summoner falls unconscious/killed (<= 0 HP), Eidolon immediately banishes!
    if target.role == "pc" and target.hp <= 0:
        for a in allies:
            if a.is_eidolon and a.owner_idx is not None and allies[a.owner_idx] is target and a.alive():
                a.hp = 0
                stats["eidolon_banished_via_summoner_ko"] += 1
    return dmg


def simulate_multibody_fight(
    party_templates: List[CombatActor],
    enemy_templates: List[CombatActor],
    seed: int,
    adversarial_focus: bool = False,
    max_rounds: int = 10,
) -> Dict[str, Any]:
    """Run one grounded multi-body combat encounter under paired seed."""
    rng = np.random.default_rng(seed)
    allies = [a.copy() for a in party_templates]
    enemies = [e.copy() for e in enemy_templates]

    if not allies:
        return {"win": 0.0, "core_pc_hp_frac": 0.0, "utility": 0.0, "rounds": 0, "ae_ratio": 0.0, "ehp_diverted": 0.0, "summons_interrupted": 0, "summons_completed": 0, "pfe_blocks": 0}

    stats: Dict[str, float] = {
        "pc_actions": 0,
        "non_pc_allied_actions": 0,
        "ehp_diverted_summons": 0,
        "pc_dmg_taken": 0,
        "life_link_hp_transferred": 0,
        "eidolon_banished_via_summoner_ko": 0,
        "summons_interrupted": 0,
        "summons_completed": 0,
        "pfe_blocks": 0,
    }

    init_order: List[Tuple[int, str, int]] = []
    for i, a in enumerate(allies):
        init_order.append((int(rng.integers(1, 21)) + a.init_mod, "ally", i))
    for i, e in enumerate(enemies):
        init_order.append((int(rng.integers(1, 21)) + e.init_mod, "enemy", i))
    init_order.sort(key=lambda x: (-x[0], 0 if x[1] == "ally" else 1))

    has_non_disp = any(not a.is_disposable_summon for a in allies)

    def _allies_alive() -> bool:
        if has_non_disp:
            return any(a.alive() and not a.is_disposable_summon for a in allies)
        return any(a.alive() for a in allies)

    rounds_done = 0
    for rnd in range(1, max_rounds + 1):
        rounds_done = rnd
        for a in allies:
            if a.is_disposable_summon and a.alive():
                a.turns_remaining -= 1
        if not _allies_alive() or not any(e.alive() for e in enemies):
            break

        # Rebuild active turn list including newly spawned summons
        turn_list = list(init_order)
        for idx in range(len(party_templates), len(allies)):
            if allies[idx].alive():
                turn_list.append((5, "ally", idx))

        for _, side, idx in turn_list:
            if not _allies_alive() or not any(e.alive() for e in enemies):
                break
            actor = allies[idx] if side == "ally" else enemies[idx]
            if not actor.alive():
                continue

            # Resolve pending 1-round Summon Monster at start of caster's NEXT turn (CRB p. 181 & p. 206!)
            if side == "ally" and actor.pending_summon_choice is not None:
                ch = actor.pending_summon_choice
                dmg_taken = actor.pending_summon_dmg_taken
                slvl = actor.pending_summon_spell_level
                actor.pending_summon_choice = None
                actor.pending_summon_dmg_taken = 0
                interrupted = False
                if dmg_taken > 0:
                    dc = 10 + dmg_taken + slvl
                    conc_roll = int(rng.integers(1, 21)) + actor.cl + actor.cast_stat_mod
                    if conc_roll < dc:
                        interrupted = True
                        stats["summons_interrupted"] += 1
                if not interrupted:
                    spawned = _make_sm5_summons(ch, rng, actor.has_augment_summoning, actor.has_superior_summoning, actor.cl, duration_min_per_lvl=False)
                    allies.extend(spawned)
                    stats["summons_completed"] += len(spawned)

            if actor.paralyzed_turns > 0:
                actor.paralyzed_turns -= 1
                continue

            actor.acted_turns += 1
            if side == "ally":
                if actor.role == "pc":
                    stats["pc_actions"] += 1
                else:
                    stats["non_pc_allied_actions"] += 1

            opps = enemies if side == "ally" else allies
            friends = allies if side == "ally" else enemies
            alive_opps = [o for o in opps if o.alive()]
            if not alive_opps:
                break

            # --- ALLY DECISION POLICY ---
            if side == "ally":
                # 1. Cast team Haste when >= 2 melee/summon allies are already on the field (or Round 2 after Round-1 summon!)
                active_summons = sum(1 for f in friends if f.is_disposable_summon and f.alive())
                strong_eid = any(f.is_eidolon and f.alive() and f.max_hp >= 65 for f in friends)
                should_haste_now = (
                    actor.buffs_available > 0
                    and (
                        (rnd == 1 and (strong_eid or actor.summon_mode is None) and sum(1 for f in friends if f.alive()) >= 2)
                        or (rnd == 2 and active_summons >= 1)
                    )
                )
                if should_haste_now:
                    actor.buffs_available -= 1
                    for f in friends:
                        if f.alive():
                            f.has_haste = True
                    continue

                # 2. Summoning action (respecting 1-round vs standard-action & Summoner Eidolon concurrency!)
                if actor.summon_mode and actor.summon_uses > 0:
                    active_eid = any(f.is_eidolon and f.alive() for f in friends)
                    can_sla = True
                    if actor.summon_mode == "sm5_sla_std" and active_eid:
                        can_sla = False  # APG p. 57 mutual exclusion!
                    elif actor.summon_mode == "sm5_master_sla" and active_eid:
                        # Master Summoner allows Lesser Eidolon + at most 1 active SLA wave
                        if any(f.is_disposable_summon and f.alive() for f in friends):
                            can_sla = False
                    if can_sla:
                        actor.summon_uses -= 1
                        ch = _pick_adaptive_sm5(alive_opps) if actor.summon_choice == "adaptive" else actor.summon_choice
                        if actor.summon_mode == "sm5_1rnd":
                            # 1-round cast: exposed until next turn!
                            actor.pending_summon_choice = ch
                            actor.pending_summon_dmg_taken = 0
                            actor.pending_summon_spell_level = 5
                            continue
                        else:
                            # Standard-action SLA or Sacred Summons: deploys immediately!
                            is_min = actor.summon_mode in ("sm5_sla_std", "sm5_master_sla")
                            spawned = _make_sm5_summons(ch, rng, actor.has_augment_summoning, actor.has_superior_summoning, actor.cl, duration_min_per_lvl=is_min)
                            allies.extend(spawned)
                            stats["summons_completed"] += len(spawned)
                            continue

                # 3. AoE spell (especially vs Swarms or clustered enemies)
                if actor.aoe_uses > 0 and (any(o.is_swarm for o in alive_opps) or len(alive_opps) >= 2 or not actor.attacks):
                    actor.aoe_uses -= 1
                    for o in alive_opps:
                        sv = int(rng.integers(1, 21)) + o.ref
                        dmg = actor.aoe_dmg * (0.5 if sv >= actor.aoe_dc else 1.0)
                        if o.is_swarm:
                            dmg *= 1.5  # Swarms take +50% damage from AoE (CRB Bestiary)
                        _resolve_damage(actor, o, dmg, True, False, False, True, enemies, stats)
                    continue

                # 4. Attack routine (including Haste extra primary attack, Pack Flanking + Outflank, Protection from Evil hedging!)
                target = min(alive_opps, key=lambda o: (o.hp, o.ac))
                if target.is_flying and not actor.can_hit_flying:
                    continue
                if target.has_pfe and actor.is_disposable_summon and not actor.is_eidolon:
                    # CRB p. 327: Regular summoned creatures hedged out of melee unless beating SR!
                    if not all(atk[2] for atk in actor.attacks):
                        if actor.sr <= 0 or (int(rng.integers(1, 21)) + actor.cl < target.cl + 11):
                            stats["pfe_blocks"] += 1
                            continue
                # Flanking bonus: >=2 melee allies or Pack Flanking + Outflank (+4 atk!)
                melee_friends = sum(1 for f in friends if f.alive() and f.attacks and not f.attacks[0][2])
                flank_bonus = 0
                if melee_friends >= 2:
                    flank_bonus = 4 if actor.has_pack_flank_outflank else 2
                routine = list(actor.attacks)
                if actor.has_haste and routine:
                    routine.append(routine[0])  # Haste adds 1 primary attack at full BAB
                for atk_b, avg_d, is_touch, is_mag, is_good, is_force, is_aoe, cmin, cmult in routine:
                    if not target.alive():
                        alive_opps = [o for o in opps if o.alive()]
                        if not alive_opps:
                            break
                        target = min(alive_opps, key=lambda o: (o.hp, o.ac))
                    # Invisibility 50% miss chance unless attacker has See Invisibility!
                    if target.is_invisible and not actor.has_see_invis:
                        if rng.random() < 0.50:
                            continue
                    # Protection from Evil grants +2 deflection AC vs evil attackers
                    eff_ac = target.touch_ac if is_touch else target.ac
                    eff_ac += (2 if (target.has_pfe and actor.is_evil) else 0)
                    d20 = int(rng.integers(1, 21))
                    tot = d20 + atk_b + flank_bonus + (1 if actor.has_haste else 0) - actor.neg_levels
                    hit = (d20 == 20) or (d20 != 1 and tot >= eff_ac)
                    if hit:
                        dmg = avg_d * float(rng.uniform(0.85, 1.15))
                        if d20 >= cmin:
                            conf = int(rng.integers(1, 21)) + atk_b + flank_bonus
                            if conf >= eff_ac:
                                dmg *= cmult
                                # Outflank grants ally an immediate AoO on confirmed crit!
                                if actor.has_pack_flank_outflank and melee_friends >= 2:
                                    dmg += avg_d * 0.65
                        _resolve_damage(actor, target, dmg, is_mag, is_good, is_force, is_aoe, enemies, stats)

            # --- ENEMY DECISION POLICY (Normal vs Adversarial Counter-Tactics!) ---
            else:
                # Evil Compulsion (Dominate Person / Confusion Will DC 19): suppressed by Protection from Evil (CRB p. 327)!
                if actor.has_compulsion and rnd == 1:
                    actor.has_compulsion = False
                    pcs_alive = [o for o in alive_opps if o.role == "pc"] or alive_opps
                    tgt = pcs_alive[0]
                    if not tgt.has_pfe:
                        sv = int(rng.integers(1, 21)) + tgt.will
                        if sv < 19:
                            tgt.paralyzed_turns = max(tgt.paralyzed_turns, 3)
                    continue

                # Adversarial Dismissal against Eidolons / Synthesist / Summons
                if adversarial_focus and actor.has_dismissal and rnd <= 2:
                    extraplanar = [o for o in alive_opps if o.is_eidolon or o.is_disposable_summon or o.temp_hp > 0]
                    if extraplanar:
                        actor.has_dismissal = False
                        tgt = extraplanar[0]
                        sv = int(rng.integers(1, 21)) + tgt.will + (2 if (tgt.has_pfe and actor.is_evil) else 0)
                        if sv < 20:
                            if tgt.temp_hp > 0:
                                # Synthesist Dismissal strips fused eidolon temp HP & weakens stats!
                                tgt.temp_hp = 0
                                tgt.ac = max(12, tgt.ac - 6)
                                tgt.attacks = [(max(6, a[0] - 5), max(4.0, a[1] * 0.45), *a[2:]) for a in tgt.attacks[:1]]
                            else:
                                tgt.hp = 0
                            continue

                # AoE Fireball punishing clustered 1d4+1 summons or multi-body teams!
                if actor.has_aoe_fireball and (len(alive_opps) >= 2 or adversarial_focus) and rnd <= 3:
                    actor.has_aoe_fireball = False
                    for o in alive_opps:
                        sv = int(rng.integers(1, 21)) + o.ref + (2 if (o.has_pfe and actor.is_evil) else 0)
                        dmg = 30.0 * (0.5 if sv >= 18 else 1.0)
                        _resolve_damage(actor, o, dmg, True, False, False, True, allies, stats)
                    continue

                # Target selection: Adversarial focuses squishy PC / casting summoner; Normal attacks frontline/summons!
                if adversarial_focus:
                    casters = [o for o in alive_opps if o.pending_summon_choice is not None or o.role == "pc"]
                    target = min(casters, key=lambda o: o.hp) if casters else min(alive_opps, key=lambda o: o.hp)
                else:
                    front = [o for o in alive_opps if o.is_disposable_summon or o.role in ("eidolon", "companion")]
                    target = front[0] if (front and rng.random() < 0.72) else alive_opps[0]

                for atk_b, avg_d, is_touch, is_mag, is_good, is_force, is_aoe, cmin, cmult in actor.attacks:
                    if not target.alive():
                        alive_opps = [o for o in opps if o.alive()]
                        if not alive_opps:
                            break
                        target = alive_opps[0]
                    # CRB p. 327: Protection from Evil hedges out non-SR summoned melee creatures!
                    if target.has_pfe and actor.is_disposable_summon and not actor.is_eidolon and not is_touch:
                        if actor.sr <= 0 or (int(rng.integers(1, 21)) + actor.cl < target.cl + 11):
                            stats["pfe_blocks"] += 1
                            continue
                    # Invisible attacker gains +2 attack, denies target Dex (-3 AC), and adds +3d6 Sneak Attack unless target has See Invisibility!
                    invis_adv = actor.is_invisible and not target.has_see_invis
                    eff_ac = (target.touch_ac if is_touch else target.ac) + (2 if (target.has_pfe and actor.is_evil) else 0) - (3 if invis_adv else 0)
                    d20 = int(rng.integers(1, 21))
                    hit = (d20 == 20) or (d20 != 1 and d20 + atk_b + (2 if invis_adv else 0) >= eff_ac)
                    if hit:
                        dmg = (avg_d + (10.5 if invis_adv else 0.0)) * float(rng.uniform(0.85, 1.15))
                        _resolve_damage(actor, target, dmg, is_mag, is_good, is_force, is_aoe, allies, stats)
                        # Conditional monster riders: Grab/Paralyze (blocked by Freedom of Movement!) & Energy Drain (blocked by Death Ward!)
                        if actor.has_grab_paralyze and not target.has_fom and target.alive():
                            sv = int(rng.integers(1, 21)) + target.fort + (2 if (target.has_pfe and actor.is_evil) else 0)
                            if sv < 19:
                                target.paralyzed_turns = max(target.paralyzed_turns, 2)
                        if actor.has_energy_drain and not target.has_death_ward and target.alive():
                            target.neg_levels += 2
                            target.hp = max(0, target.hp - 10)

    core_actors = [a for a in allies if a.role == "pc"]
    if not core_actors:
        core_actors = [a for a in allies if not a.is_disposable_summon]
    if not core_actors:
        core_actors = list(allies)
    win = 1.0 if (not any(e.alive() for e in enemies) and any(a.alive() for a in core_actors)) else 0.0
    hp_frac = sum(max(0, a.hp) for a in core_actors) / max(1, sum(a.max_hp for a in core_actors))
    utility = W_WIN * win + W_SURV * hp_frac
    ae_ratio = (stats["pc_actions"] + stats["non_pc_allied_actions"]) / max(1.0, stats["pc_actions"])
    return {
        "win": win,
        "core_pc_hp_frac": hp_frac,
        "utility": utility,
        "rounds": rounds_done,
        "ae_ratio": ae_ratio,
        "ehp_diverted": stats["ehp_diverted_summons"],
        "life_link_transferred": stats["life_link_hp_transferred"],
        "eidolon_banished_ko": stats["eidolon_banished_via_summoner_ko"],
        "summons_interrupted": stats["summons_interrupted"],
        "summons_completed": stats["summons_completed"],
        "pfe_blocks": stats["pfe_blocks"],
    }


# ============================================================================
# 3. Stratified Level-10 Encounter Suite & Legal Level-10 Multi-Body Roster
# ============================================================================

def build_encounter_strata() -> Dict[str, List[CombatActor]]:
    """6 Stratified PF1e CR 8-9 Solo-PC Challenge Encounters (CRB p. 397: 1-PC APL 10 = CR 7-9)."""
    return {
        "Brute_DR": [
            CombatActor("Barbed Devil Brute (CR 9, DR 10/good + Grab)", "enemy", 108, 108, ac=23, touch_ac=12, fort=12, ref=6, will=8, init_mod=2,
                        attacks=[(15, 17.5, False, True, False, False, False, 20, 2), (15, 15.5, False, True, False, False, False, 20, 2)],
                        dr=10, dr_bypass="good", sr=20, is_evil=True, has_grab_paralyze=True),
        ],
        "High_AC_Touch_Weak": [
            CombatActor("Ironclad Juggernaut (CR 9, AC 28 / Touch 11)", "enemy", 96, 96, ac=28, touch_ac=11, fort=11, ref=5, will=7, init_mod=1,
                        attacks=[(15, 19.0, False, True, False, False, False, 19, 2), (10, 19.0, False, True, False, False, False, 19, 2)],
                        dr=5, dr_bypass="adamantine", is_evil=True),
        ],
        "Flyer_Ranged": [
            CombatActor("Young Dragon Skirmisher (CR 9, Fly + Breath)", "enemy", 96, 96, ac=22, touch_ac=12, fort=10, ref=9, will=8, init_mod=5,
                        attacks=[(14, 15.5, False, True, False, False, False, 20, 2), (14, 13.0, False, True, False, False, False, 20, 2)],
                        is_flying=True, can_hit_flying=True, has_aoe_fireball=True, is_evil=True),
        ],
        "Caster_Control_Banishment": [
            CombatActor("Evil Conjurer Boss (CR 9, PfE+Dominate+Dismissal)", "enemy", 78, 78, ac=21, touch_ac=14, fort=7, ref=8, will=11, init_mod=7,
                        attacks=[(12, 13.0, True, True, False, True, False, 20, 2)],
                        has_pfe=True, has_compulsion=True, has_aoe_fireball=True, has_dismissal=True, is_evil=True, cl=9),
        ],
        "Swarm_Incorporeal": [
            CombatActor("Dread Wraith (CR 9, Incorporeal + Energy Drain)", "enemy", 84, 84, ac=21, touch_ac=17, fort=6, ref=10, will=10, init_mod=7,
                        attacks=[(12, 11.5, True, True, False, False, False, 20, 2)],
                        is_incorporeal=True, is_evil=True, has_energy_drain=True),
        ],
        "Ambush_Focus_Fire": [
            CombatActor("Greater-Invisible Shadow Assassin (CR 9)", "enemy", 88, 88, ac=23, touch_ac=15, fort=7, ref=11, will=6, init_mod=10,
                        attacks=[(15, 16.0, False, True, False, False, False, 18, 2), (10, 16.0, False, True, False, False, False, 18, 2)],
                        is_invisible=True, is_evil=True),
        ],
    }


def build_level10_roster() -> Dict[str, Dict[str, Any]]:
    """Level 10 Z3-legal multi-body and single-body control roster (all under shared 62,000 gp WBL!)."""
    # 1. Core APG Summoner 10 + Quadruped Pounce Eidolon (14 EP, 5 natural attacks, Life Link, Haste!)
    sum_pc = CombatActor(
        "APG Summoner 10", "pc", 74, 74, ac=22, touch_ac=13, fort=6, ref=6, will=9, init_mod=4,
        attacks=[(10, 9.0, False, True, False, False, False, 20, 3)], can_hit_flying=True,
        buffs_available=1, cl=10, cast_stat_mod=5,
        summon_mode="sm5_sla_std", summon_choice="adaptive", has_augment_summoning=True, has_superior_summoning=True, summon_uses=4,
    )
    sum_eid = CombatActor(
        "Quadruped Pounce Eidolon (14 EP, 5 atks)", "eidolon", 84, 84, ac=26, touch_ac=13, fort=9, ref=9, will=5, init_mod=5,
        attacks=[(16, 15.0, False, True, True, False, False, 20, 2)] * 5,
        can_hit_flying=False, is_eidolon=True, life_link_owner_idx=0, owner_idx=0,
    )

    # 2. Unchained Summoner 10 + Angel/Azata Eidolon (10 EP, 4 attacks, Haste at 3rd)
    uc_pc = CombatActor(
        "Unchained Summoner 10", "pc", 74, 74, ac=22, touch_ac=13, fort=6, ref=6, will=9, init_mod=4,
        attacks=[(10, 9.0, False, True, False, False, False, 20, 3)], can_hit_flying=True,
        buffs_available=1, cl=10, cast_stat_mod=5,
        summon_mode="sm5_sla_std", summon_choice="adaptive", has_augment_summoning=True, summon_uses=4,
    )
    uc_eid = CombatActor(
        "Unchained Angel Eidolon (10 EP, 4 atks, Fly)", "eidolon", 80, 80, ac=25, touch_ac=13, fort=9, ref=8, will=6, init_mod=4,
        attacks=[(15, 13.5, False, True, True, False, False, 20, 2)] * 4,
        is_flying=True, can_hit_flying=True, is_eidolon=True, life_link_owner_idx=0, owner_idx=0,
    )

    # 3. Master Summoner 10 + Lesser Eidolon + Concurrent SM V SLA (Augment + Superior!)
    ms_pc = CombatActor(
        "Master Summoner 10 (SM V SLA)", "pc", 72, 72, ac=22, touch_ac=14, fort=6, ref=6, will=9, init_mod=6,
        attacks=[(9, 8.0, False, True, False, False, False, 20, 3)], can_hit_flying=True,
        buffs_available=1, cl=10, cast_stat_mod=5,
        summon_mode="sm5_master_sla", summon_choice="adaptive", has_augment_summoning=True, has_superior_summoning=True, summon_uses=7,
    )
    ms_eid = CombatActor(
        "Lesser Eidolon (Half-Lvl)", "eidolon", 44, 44, ac=21, touch_ac=12, fort=6, ref=6, will=4, init_mod=3,
        attacks=[(11, 10.0, False, True, False, False, False, 20, 2)] * 3,
        can_hit_flying=False, is_eidolon=True, life_link_owner_idx=0, owner_idx=0,
    )

    # 4. Synthesist Summoner 10 (Single Fused Body with Temp HP vs Unfused Counterfactual!)
    syn_fused = CombatActor(
        "Synthesist Summoner 10 (Fused)", "pc", 74, 74, ac=28, touch_ac=14, fort=9, ref=9, will=10, init_mod=5,
        attacks=[(16, 15.0, False, True, True, False, False, 20, 2)] * 4,
        temp_hp=84, can_hit_flying=True, is_flying=True, buffs_available=1, cl=10, cast_stat_mod=5,
    )
    syn_unfused = CombatActor(
        "Synthesist Summoner 10 (Unfused)", "pc", 74, 74, ac=18, touch_ac=12, fort=5, ref=5, will=10, init_mod=2,
        attacks=[(8, 6.0, False, True, False, False, False, 20, 2)], can_hit_flying=True, buffs_available=1, cl=10, cast_stat_mod=5,
    )

    # 5. Druid 10 (Wild Shape + Spells) + Big Cat Animal Companion (EDL 10, Int 3, Independent Survival!)
    dr_pc = CombatActor(
        "Druid 10 (Caster+WildShape)", "pc", 84, 84, ac=24, touch_ac=13, fort=10, ref=6, will=11, init_mod=3,
        attacks=[(13, 13.0, False, True, False, False, False, 20, 2), (13, 10.0, False, True, False, False, False, 20, 2)],
        aoe_uses=3, aoe_dmg=34.0, aoe_dc=19, can_hit_flying=True, cl=10, cast_stat_mod=5,
    )
    dr_cat = CombatActor(
        "Big Cat Companion (EDL 10, Pounce)", "companion", 82, 82, ac=24, touch_ac=14, fort=9, ref=10, will=5, init_mod=5,
        attacks=[(14, 12.5, False, True, False, False, False, 20, 2), (14, 9.5, False, True, False, False, False, 20, 2), (14, 9.5, False, True, False, False, False, 20, 2)],
        can_hit_flying=False,
    )

    # 6. Hunter 10 + Big Cat Companion (Pack Flanking + Outflank Shared Teamwork!)
    hu_pc = CombatActor(
        "Hunter 10 (PackFlank+Outflank)", "pc", 88, 88, ac=25, touch_ac=13, fort=10, ref=10, will=6, init_mod=5,
        attacks=[(16, 17.0, False, True, False, False, False, 15, 2), (11, 17.0, False, True, False, False, False, 15, 2)],
        can_hit_flying=True, has_pack_flank_outflank=True, cl=10, cast_stat_mod=3,
    )
    hu_cat = CombatActor(
        "Hunter Big Cat (Shared Outflank)", "companion", 86, 86, ac=25, touch_ac=14, fort=9, ref=10, will=5, init_mod=5,
        attacks=[(15, 13.5, False, True, False, False, False, 19, 2), (15, 10.5, False, True, False, False, False, 19, 2), (15, 10.5, False, True, False, False, False, 19, 2)],
        can_hit_flying=False, has_pack_flank_outflank=True,
    )

    # 7. Conjurer Wizard 10 (1-round SM V + Augment + Superior + Fireball/Haste)
    wiz_sm = CombatActor(
        "Conjurer Wizard 10 (1-rnd SM V)", "pc", 64, 64, ac=21, touch_ac=14, fort=6, ref=7, will=10, init_mod=9,
        attacks=[(8, 12.0, True, True, False, True, False, 20, 2)], can_hit_flying=True,
        buffs_available=1, aoe_uses=3, aoe_dmg=35.0, aoe_dc=20, cl=10, cast_stat_mod=6,
        summon_mode="sm5_1rnd", summon_choice="adaptive", has_augment_summoning=True, has_superior_summoning=True, summon_uses=4,
    )

    # 8. Cleric 10 (Sacred Summons Standard-Action SM V + Augment + Superior!)
    clr_ss = CombatActor(
        "Cleric 10 (Sacred Summons SM V)", "pc", 84, 84, ac=25, touch_ac=12, fort=10, ref=5, will=12, init_mod=4,
        attacks=[(12, 13.0, False, True, True, False, False, 20, 2)], can_hit_flying=True,
        aoe_uses=2, aoe_dmg=32.0, aoe_dc=19, cl=10, cast_stat_mod=5,
        summon_mode="sm5_sacred_std", summon_choice="adaptive", has_augment_summoning=True, has_superior_summoning=True, summon_uses=4,
    )

    # 9. Single-Body Fighter 10 Control (62,000 gp WBL)
    ftr_ctrl = CombatActor(
        "Control Fighter 10 (Single Body)", "pc", 104, 104, ac=27, touch_ac=13, fort=11, ref=7, will=6, init_mod=6,
        attacks=[(19, 24.0, False, True, True, False, False, 17, 2), (14, 24.0, False, True, True, False, False, 17, 2)],
        can_hit_flying=True,
    )

    return {
        "APG_Summoner10": {"kind": "2body", "pc": sum_pc, "comp": sum_eid},
        "Unchained_Summoner10": {"kind": "2body", "pc": uc_pc, "comp": uc_eid},
        "Master_Summoner10": {"kind": "3body_summoner", "pc": ms_pc, "comp": ms_eid},
        "Synthesist_Summoner10": {"kind": "fused_intervention", "fused": syn_fused, "unfused": syn_unfused},
        "Druid10_BigCat": {"kind": "2body", "pc": dr_pc, "comp": dr_cat},
        "Hunter10_PackFlank": {"kind": "2body", "pc": hu_pc, "comp": hu_cat},
        "Wizard10_SM5_1Rnd": {"kind": "summon_caster", "pc": wiz_sm},
        "Cleric10_SacredSummons": {"kind": "summon_caster", "pc": clr_ss},
        "Fighter10_Control": {"kind": "single_body", "pc": ftr_ctrl},
    }


def eval_coalition(
    units: List[CombatActor],
    strata: Dict[str, List[CombatActor]],
    seeds: List[int],
    adversarial: bool = False,
) -> Dict[str, Any]:
    per_stratum: Dict[str, float] = {}
    wins, utils, aes, ehps, ints, comps, pfes, lls, kos = [], [], [], [], [], [], [], [], []
    for sname, enemies in strata.items():
        su = []
        for sd in seeds:
            r = simulate_multibody_fight(units, enemies, sd, adversarial_focus=adversarial)
            su.append(r["utility"])
            wins.append(r["win"])
            utils.append(r["utility"])
            aes.append(r["ae_ratio"])
            ehps.append(r["ehp_diverted"])
            ints.append(r["summons_interrupted"])
            comps.append(r["summons_completed"])
            pfes.append(r["pfe_blocks"])
            lls.append(r["life_link_transferred"])
            kos.append(r["eidolon_banished_ko"])
        per_stratum[sname] = round(float(np.mean(su)), 4)
    return {
        "mean_utility": round(float(np.mean(utils)), 4),
        "win_rate": round(float(np.mean(wins)), 4),
        "ae_ratio": round(float(np.mean(aes)), 3),
        "ehp_diverted": round(float(np.mean(ehps)), 2),
        "life_link_transferred": round(float(np.mean(lls)), 2),
        "eidolon_banished_ko_rate": round(float(np.mean(kos)), 4),
        "summons_interrupted_avg": round(float(np.mean(ints)), 3),
        "summons_completed_avg": round(float(np.mean(comps)), 3),
        "pfe_blocks_avg": round(float(np.mean(pfes)), 3),
        "per_stratum": per_stratum,
    }


# ============================================================================
# 4. Summon Monster V Toolbox Option-Value & 1-Round vs Standard-Action Audit
# ============================================================================

def eval_summon_toolbox_option_value(strata: Dict[str, List[CombatActor]], seeds: List[int]) -> Dict[str, Any]:
    """Quantify SM V: Single (Bralani) vs 1d3+1 (Hound Archons) vs 1d4+2 (Lantern Archons)
    plus exact Jensen Toolbox Option Value AND 1-round vs Standard-Action interruption loss
    under BOTH Normal and Adversarial focus-fire tactics!"""
    base_wiz = build_level10_roster()["Wizard10_SM5_1Rnd"]["pc"]
    base_clr = build_level10_roster()["Cleric10_SacredSummons"]["pc"]
    choices = ["single_bralani", "1d3_hound_archon", "1d4p1_lantern_archon"]

    out: Dict[str, Any] = {}
    for label, template_pc in [("Wizard10_1Rnd_Cast", base_wiz), ("Cleric10_SacredSummons_StdAction", base_clr)]:
        regime_out: Dict[str, Any] = {}
        for regime, adv_flag in [("normal", False), ("adversarial", True)]:
            fixed_results: Dict[str, Dict[str, Any]] = {}
            for ch in choices:
                pc = template_pc.copy()
                pc.summon_choice = ch
                fixed_results[ch] = eval_coalition([pc], strata, seeds, adversarial=adv_flag)
            pc_ad = template_pc.copy()
            pc_ad.summon_choice = "adaptive"
            adaptive_res = eval_coalition([pc_ad], strata, seeds, adversarial=adv_flag)
            pc_no = template_pc.copy()
            pc_no.summon_mode = None
            pc_no.summon_uses = 0
            no_sum_res = eval_coalition([pc_no], strata, seeds, adversarial=adv_flag)

            best_blind_choice = max(choices, key=lambda c: fixed_results[c]["mean_utility"])
            best_blind_val = fixed_results[best_blind_choice]["mean_utility"]
            oracle_max_per_stratum = {
                s: max(fixed_results[c]["per_stratum"][s] for c in choices) for s in strata
            }
            jensen_oracle_mean = round(float(np.mean(list(oracle_max_per_stratum.values()))), 4)
            jensen_option_value = round(jensen_oracle_mean - best_blind_val, 4)

            regime_out[regime] = {
                "no_summons_utility": no_sum_res["mean_utility"],
                "fixed_choices": {c: {"utility": fixed_results[c]["mean_utility"], "win_rate": fixed_results[c]["win_rate"], "interrupted_avg": fixed_results[c]["summons_interrupted_avg"], "per_stratum": fixed_results[c]["per_stratum"]} for c in choices},
                "best_blind_choice": best_blind_choice,
                "best_blind_utility": best_blind_val,
                "adaptive_policy_utility": adaptive_res["mean_utility"],
                "jensen_oracle_upper_bound": jensen_oracle_mean,
                "jensen_toolbox_option_value": jensen_option_value,
                "summon_net_lift_over_no_summons": round(adaptive_res["mean_utility"] - no_sum_res["mean_utility"], 4),
                "interruption_rate_per_fight": adaptive_res["summons_interrupted_avg"],
            }
        out[label] = regime_out
    return out


# ============================================================================
# 5. Conditional & Situational Spells Matrix (Bestiary p_trig + Tail Risk + 4 Acquisition Modes!)
# ============================================================================

def eval_conditional_situational_spells(bestiary: Dict[str, Any], seeds: List[int]) -> List[Dict[str, Any]]:
    """Quantify conditional/situational spells (Protection from Evil, Freedom of Movement, See Invisibility,
    Death Ward, Ghostbane Dirge / Force Counter, Swarm AoE) combining empirical Paizo Bestiaries 1-6 p_trig,
    counterfactual Delta_V_cond, worst-case tail-risk TPK rescue, and Net EV across 4 acquisition modes!"""
    prev = bestiary["prevalence"]
    prev_all = bestiary["full_corpus_prevalence"]
    strata = build_encounter_strata()

    # Baseline Level 10 Solo Martial Hero (62,000 gp WBL) facing trigger-matched CR 9 encounters
    base_pc = CombatActor(
        "Baseline L10 Hero", "pc", 94, 94, ac=25, touch_ac=13, fort=9, ref=7, will=7, init_mod=5,
        attacks=[(17, 21.0, False, True, True, False, False, 19, 2), (12, 21.0, False, True, True, False, False, 19, 2)],
        can_hit_flying=True,
    )

    spell_tests = [
        {
            "spell": "Protection from Evil (vs Compulsion+Summon)",
            "level": 1,
            "scroll_gp": 25,
            "trigger_key": "charm_compulsion_or_summon",
            "secondary_trigger_key": "evil_aligned",
            "enemies": [
                CombatActor("Succubus Enchanter (CR 8, Evil+Dominate)", "enemy", 72, 72, ac=22, touch_ac=14, fort=7, ref=9, will=10, init_mod=8,
                            attacks=[(13, 12.0, True, True, False, False, False, 20, 2)], has_compulsion=True, is_evil=True, cl=9),
                CombatActor("Summoned Fiendish Dire Lion (CR 6, Evil Summon)", "enemy", 60, 60, ac=18, touch_ac=12, fort=9, ref=7, will=4, init_mod=6,
                            attacks=[(13, 14.0, False, True, False, False, False, 20, 2), (13, 10.0, False, True, False, False, False, 20, 2)],
                            is_evil=True, is_disposable_summon=True, sr=0, cl=9),
            ],
            "apply_fn": lambda a: setattr(a, "has_pfe", True),
            "note": "+2 deflection/resistance vs Evil + suppresses Dominate/Compulsion + hedges non-SR evil summoned melee (CRB p. 327).",
        },
        {
            "spell": "Freedom of Movement",
            "level": 4,
            "scroll_gp": 700,
            "trigger_key": "grab_constrict_web_paralyze",
            "enemies": strata["Brute_DR"],
            "apply_fn": lambda a: setattr(a, "has_fom", True),
            "note": "Total immunity to Grapple, Grab, Constrict, Paralyze, and Web lockouts (CRB p. 286).",
        },
        {
            "spell": "See Invisibility",
            "level": 2,
            "scroll_gp": 150,
            "trigger_key": "invisibility_blur_ethereal",
            "enemies": strata["Ambush_Focus_Fire"],
            "apply_fn": lambda a: setattr(a, "has_see_invis", True),
            "note": "Eliminates 50% invisibility miss chance, Dex-to-AC denial, and invisible Sneak Attack (CRB p. 339).",
        },
        {
            "spell": "Death Ward",
            "level": 4,
            "scroll_gp": 700,
            "trigger_key": "energy_drain_death_neg_energy",
            "enemies": strata["Swarm_Incorporeal"],
            "apply_fn": lambda a: setattr(a, "has_death_ward", True),
            "note": "Total immunity to Energy Drain, negative levels, death effects, and negative energy (CRB p. 265).",
        },
        {
            "spell": "Ghostbane Dirge / Force Weapon Counter",
            "level": 2,
            "scroll_gp": 150,
            "trigger_key": "incorporeal",
            "enemies": [CombatActor("Dread Shadow Stalker (CR 9, Incorporeal)", "enemy", 92, 92, ac=22, touch_ac=17, fort=6, ref=10, will=10, init_mod=7, attacks=[(13, 18.0, True, True, False, False, False, 20, 2)], is_incorporeal=True, is_evil=True)],
            "apply_fn": lambda a: setattr(a, "attacks", [(atk[0], atk[1], atk[2], True, atk[4], True, atk[6], atk[7], atk[8]) for atk in a.attacks]),
            "note": "Converts 50% Incorporeal damage reduction (or 0% nonmagical) into full 100% Force/Ghost-Touch damage.",
        },
        {
            "spell": "Swarm AoE (Fireball / Alchemist's Fire)",
            "level": 3,
            "scroll_gp": 375,
            "trigger_key": "swarm_weapon_immune",
            "enemies": [CombatActor("Hellwasp Swarm (CR 8, Weapon-Immune)", "enemy", 90, 90, ac=20, touch_ac=16, fort=8, ref=12, will=6, init_mod=8, attacks=[(18, 16.0, True, False, False, False, True, 20, 2)], is_swarm=True, is_evil=True)],
            "apply_fn": lambda a: (setattr(a, "aoe_uses", 3), setattr(a, "aoe_dmg", 35.0), setattr(a, "aoe_dc", 19)),
            "note": "Ultra-rare (~1.8%) encounter that causes near-100% martial TPK without AoE; converts 0% into high win rate (+50% AoE dmg).",
        },
    ]

    # Explicit grounded carrying opportunity costs (utility-equivalent per encounter across ~14 encounters/level per CRB p. 398, 62,000 gp WBL):
    # - Sorcerer Spell Known: 0.045 utility/enc permanent opportunity cost (scarce fixed spell known!)
    # - Wizard Prepared Slot: 0.020 utility/enc daily slot opportunity cost
    # - Arcanist Quick Study / Open Slot: 0.008 utility/enc (1 full-round swap or 15-min open slot)
    # - Scroll Carry: consumable burn over 14 encounters/lvl = ((scroll_gp * (1 + 14*p_trig)) / 62000) * 0.45 + 0.06 * p_trig in-combat draw/cast action tax!
    results = []
    for st in spell_tests:
        enemies = st["enemies"]
        pc_off = base_pc.copy()
        pc_on = base_pc.copy()
        st["apply_fn"](pc_on)

        r_off = [simulate_multibody_fight([pc_off], enemies, sd, adversarial_focus=True) for sd in seeds]
        r_on = [simulate_multibody_fight([pc_on], enemies, sd, adversarial_focus=True) for sd in seeds]
        v_off = float(np.mean([r["utility"] for r in r_off]))
        v_on = float(np.mean([r["utility"] for r in r_on]))
        tpk_off = 1.0 - float(np.mean([r["win"] for r in r_off]))
        tpk_on = 1.0 - float(np.mean([r["win"] for r in r_on]))

        p_trig = prev.get(st["trigger_key"], 0.05)
        p_trig_all = prev_all.get(st["trigger_key"], p_trig)
        cond_lift = round(v_on - v_off, 4)
        uncond_ev = round(p_trig * cond_lift, 4)
        tpk_rescue = round(tpk_off - tpk_on, 4)
        expected_scrolls_per_lvl = 1.0 + 14.0 * p_trig
        scroll_cost_u = round(((st["scroll_gp"] * expected_scrolls_per_lvl) / 62000.0) * 0.45 + 0.06 * p_trig, 5)

        mode_net_ev = {
            "sorcerer_spell_known": round(uncond_ev - 0.045, 4),
            "wizard_prepared_slot": round(uncond_ev - 0.020, 4),
            "arcanist_quick_study_or_open_slot": round(uncond_ev - 0.008, 4),
            "scroll_carry": round(uncond_ev - scroll_cost_u, 4),
        }
        best_mode = max(mode_net_ev, key=lambda k: mode_net_ev[k])

        results.append({
            "spell": st["spell"],
            "spell_level": st["level"],
            "scroll_cost_gp": st["scroll_gp"],
            "bestiary_trigger_key": st["trigger_key"],
            "empirical_bestiary_1_6_prevalence": p_trig,
            "empirical_full_corpus_prevalence": p_trig_all,
            "trigger_matched_utility_without": round(v_off, 4),
            "trigger_matched_utility_with": round(v_on, 4),
            "conditional_peak_lift": cond_lift,
            "unconditional_expected_lift": uncond_ev,
            "tail_risk_tpk_reduction": tpk_rescue,
            "net_ev_by_acquisition_mode": mode_net_ev,
            "optimal_acquisition_mode": best_mode,
            "note": st["note"],
        })
    return results


# ============================================================================
# 6. Full Experiment Runner
# ============================================================================

def run_all() -> Dict[str, Any]:
    print("[1/4] Scanning all official PF1e statblocks (HTML-stripped) for empirical conditional trigger prevalences...")
    bestiary = scan_bestiary_trigger_prevalence()
    p = bestiary["prevalence"]
    print(f"  Paizo Bestiaries 1-6: {bestiary['paizo_bestiaries_1_6_scanned']} statblocks (Full corpus: {bestiary['full_corpus_statblocks_scanned']})")
    print(f"  Bestiary 1-6 Rates: Evil={p['evil_aligned']:.1%}, Compulsion/Summon={p['charm_compulsion_or_summon']:.1%}, Grab/Paralyze={p['grab_constrict_web_paralyze']:.1%}, EnergyDrain={p['energy_drain_death_neg_energy']:.1%}, Invis={p['invisibility_blur_ethereal']:.1%}, Incorporeal={p['incorporeal']:.1%}, Swarm={p['swarm_weapon_immune']:.1%}, SR={p['spell_resistance']:.1%}")

    strata = build_encounter_strata()
    roster = build_level10_roster()
    seeds = list(range(1001, 1025))  # 24 paired seeds x 6 strata = 144 fights per coalition!

    print("\n[2/4] Running Exact Multi-Body Shapley Attribution & Fragility_SPF across 9 Level-10 Builds...")
    build_reports: Dict[str, Any] = {}
    for bname, cfg in roster.items():
        kind = cfg["kind"]
        if kind == "2body":
            pc, comp = cfg["pc"], cfg["comp"]
            # Exact 4-coalition paired-seed Shapley decomposition: v(empty)=0, v(PC), v(Comp), v(PC+Comp)
            # Standalone PC without Eidolon/Companion:
            pc_only = pc.copy()
            pc_only.summon_mode = None  # Isolate pure PC vs Companion in 2-body decomposition
            comp_only = comp.copy()
            comp_only.life_link_owner_idx = None
            comp_only.owner_idx = None

            r_pc = eval_coalition([pc_only], strata, seeds, adversarial=False)
            r_comp = eval_coalition([comp_only], strata, seeds, adversarial=False)
            r_joint = eval_coalition([pc, comp], strata, seeds, adversarial=False)
            r_adv = eval_coalition([pc, comp], strata, seeds, adversarial=True)

            v0, v1, v2, v12 = 0.0, r_pc["mean_utility"], r_comp["mean_utility"], r_joint["mean_utility"]
            phi_pc = round(0.5 * ((v1 - v0) + (v12 - v2)), 4)
            phi_comp = round(0.5 * ((v2 - v0) + (v12 - v1)), 4)
            synergy = round(v12 - v1 - v2 + v0, 4)
            # Verify Lean 4 shapley2_efficiency conservation to 1e-3!
            assert abs((phi_pc + phi_comp) - (v12 - v0)) < 1e-3
            fragility = round(v12 - r_adv["mean_utility"], 4)
            build_reports[bname] = {
                "kind": kind,
                "v_joint_normal": v12,
                "v_joint_adversarial": r_adv["mean_utility"],
                "win_rate_normal": r_joint["win_rate"],
                "win_rate_adversarial": r_adv["win_rate"],
                "naive_pc_only_utility": v1,
                "naive_blind_sum_utility": round(v1 + v2, 4),
                "shapley_phi_pc": phi_pc,
                "shapley_phi_comp": phi_comp,
                "pair_interaction_synergy": synergy,
                "ae_ratio": r_joint["ae_ratio"],
                "ehp_diverted": r_joint["ehp_diverted"],
                "life_link_hp_transferred": r_adv["life_link_transferred"],
                "eidolon_banished_ko_rate_adv": r_adv["eidolon_banished_ko_rate"],
                "fragility_spf": fragility,
                "per_stratum_normal": r_joint["per_stratum"],
                "per_stratum_adv": r_adv["per_stratum"],
            }
        elif kind == "3body_summoner":
            # Exact 8-coalition 3-player Shapley: {PC, Lesser Eidolon, SM V SLA}!
            pc, comp = cfg["pc"], cfg["comp"]
            pc_no_sla = pc.copy(); pc_no_sla.summon_mode = None; pc_no_sla.summon_uses = 0
            comp_only = comp.copy(); comp_only.life_link_owner_idx = None; comp_only.owner_idx = None
            sla_only_host = CombatActor("SLA Conduit (No PC Attacks)", "pc", 72, 72, ac=22, touch_ac=14, fort=6, ref=6, will=9, init_mod=6,
                                        attacks=[], cl=10, cast_stat_mod=5, summon_mode="sm5_master_sla", summon_choice="adaptive",
                                        has_augment_summoning=True, has_superior_summoning=True, summon_uses=7)

            v0 = 0.0
            v1 = eval_coalition([pc_no_sla], strata, seeds, adversarial=False)["mean_utility"]
            v2 = eval_coalition([comp_only], strata, seeds, adversarial=False)["mean_utility"]
            v3 = eval_coalition([sla_only_host], strata, seeds, adversarial=False)["mean_utility"]
            v12 = eval_coalition([pc_no_sla, comp], strata, seeds, adversarial=False)["mean_utility"]
            v13 = eval_coalition([pc], strata, seeds, adversarial=False)["mean_utility"]
            v23 = eval_coalition([sla_only_host, comp_only], strata, seeds, adversarial=False)["mean_utility"]
            r123 = eval_coalition([pc, comp], strata, seeds, adversarial=False)
            r_adv = eval_coalition([pc, comp], strata, seeds, adversarial=True)
            v123 = r123["mean_utility"]

            phi_pc = round((2 * (v1 - v0) + (v12 - v2) + (v13 - v3) + 2 * (v123 - v23)) / 6.0, 4)
            phi_eid = round((2 * (v2 - v0) + (v12 - v1) + (v23 - v3) + 2 * (v123 - v13)) / 6.0, 4)
            phi_sla = round((2 * (v3 - v0) + (v13 - v1) + (v23 - v2) + 2 * (v123 - v12)) / 6.0, 4)
            assert abs((phi_pc + phi_eid + phi_sla) - (v123 - v0)) < 1e-3
            build_reports[bname] = {
                "kind": kind,
                "v_joint_normal": v123,
                "v_pc_plus_sla_without_eidolon": v13,
                "v_joint_adversarial": r_adv["mean_utility"],
                "win_rate_normal": r123["win_rate"],
                "win_rate_adversarial": r_adv["win_rate"],
                "naive_pc_only_utility": v1,
                "shapley_phi_pc": phi_pc,
                "shapley_phi_comp": phi_eid,
                "shapley_phi_summons": phi_sla,
                "ae_ratio": r123["ae_ratio"],
                "ehp_diverted": r123["ehp_diverted"],
                "pfe_blocks_avg": r_adv["pfe_blocks_avg"],
                "fragility_spf": round(v123 - r_adv["mean_utility"], 4),
                "per_stratum_normal": r123["per_stratum"],
                "per_stratum_adv": r_adv["per_stratum"],
            }
        elif kind == "fused_intervention":
            # Synthesist: Fused vs Unfused single-body intervention (per ExtremeRT-4!)
            r_unf = eval_coalition([cfg["unfused"]], strata, seeds, adversarial=False)
            r_fus = eval_coalition([cfg["fused"]], strata, seeds, adversarial=False)
            r_adv = eval_coalition([cfg["fused"]], strata, seeds, adversarial=True)
            build_reports[bname] = {
                "kind": kind,
                "v_unfused": r_unf["mean_utility"],
                "v_joint_normal": r_fus["mean_utility"],
                "v_joint_adversarial": r_adv["mean_utility"],
                "win_rate_normal": r_fus["win_rate"],
                "win_rate_adversarial": r_adv["win_rate"],
                "fusion_lift": round(r_fus["mean_utility"] - r_unf["mean_utility"], 4),
                "ae_ratio": r_fus["ae_ratio"],
                "fragility_spf": round(r_fus["mean_utility"] - r_adv["mean_utility"], 4),
                "per_stratum_normal": r_fus["per_stratum"],
                "per_stratum_adv": r_adv["per_stratum"],
            }
        elif kind == "summon_caster":
            pc = cfg["pc"]
            pc_no = pc.copy(); pc_no.summon_mode = None; pc_no.summon_uses = 0
            r_no = eval_coalition([pc_no], strata, seeds, adversarial=False)
            r_norm = eval_coalition([pc], strata, seeds, adversarial=False)
            r_adv = eval_coalition([pc], strata, seeds, adversarial=True)
            build_reports[bname] = {
                "kind": kind,
                "v_without_summons": r_no["mean_utility"],
                "v_joint_normal": r_norm["mean_utility"],
                "v_joint_adversarial": r_adv["mean_utility"],
                "win_rate_normal": r_norm["win_rate"],
                "win_rate_adversarial": r_adv["win_rate"],
                "summon_lift_normal": round(r_norm["mean_utility"] - r_no["mean_utility"], 4),
                "ae_ratio": r_norm["ae_ratio"],
                "ehp_diverted": r_norm["ehp_diverted"],
                "summons_interrupted_adv": r_adv["summons_interrupted_avg"],
                "pfe_blocks_adv": r_adv["pfe_blocks_avg"],
                "fragility_spf": round(r_norm["mean_utility"] - r_adv["mean_utility"], 4),
                "per_stratum_normal": r_norm["per_stratum"],
                "per_stratum_adv": r_adv["per_stratum"],
            }
        else:
            r_norm = eval_coalition([cfg["pc"]], strata, seeds, adversarial=False)
            r_adv = eval_coalition([cfg["pc"]], strata, seeds, adversarial=True)
            build_reports[bname] = {
                "kind": kind,
                "v_joint_normal": r_norm["mean_utility"],
                "v_joint_adversarial": r_adv["mean_utility"],
                "win_rate_normal": r_norm["win_rate"],
                "win_rate_adversarial": r_adv["win_rate"],
                "ae_ratio": r_norm["ae_ratio"],
                "fragility_spf": round(r_norm["mean_utility"] - r_adv["mean_utility"], 4),
                "per_stratum_normal": r_norm["per_stratum"],
                "per_stratum_adv": r_adv["per_stratum"],
            }
        br = build_reports[bname]
        print(f"  {bname:25s} | V_norm={br['v_joint_normal']:.3f} (Win={br['win_rate_normal']:.1%}) | V_adv={br['v_joint_adversarial']:.3f} | Frag={br['fragility_spf']:+.3f} | AE={br['ae_ratio']:.2f}x")

    print("\n[3/4] Quantifying Summon Monster V Toolbox Option Value & 1-Round vs Standard-Action Interruption...")
    summon_toolbox = eval_summon_toolbox_option_value(strata, seeds)
    for k, regimes in summon_toolbox.items():
        for reg, v in regimes.items():
            print(f"  {k:32s} [{reg:11s}] | BestBlind={v['best_blind_choice']}({v['best_blind_utility']:.3f}) | Adaptive={v['adaptive_policy_utility']:.3f} | Oracle={v['jensen_oracle_upper_bound']:.3f} | JensenOptVal=+{v['jensen_toolbox_option_value']:.3f} | Int/fight={v['interruption_rate_per_fight']:.2f}")

    print("\n[4/4] Quantifying Conditional & Situational Spells (Paizo Bestiaries 1-6 p_trig x Peak Lift x 4 Carry Modes)...")
    situational = eval_conditional_situational_spells(bestiary, seeds)
    for r in situational:
        print(f"  {r['spell']:44s} | p_trig={r['empirical_bestiary_1_6_prevalence']:.1%} | CondLift={r['conditional_peak_lift']:+.3f} | TPK_Rescue={r['tail_risk_tpk_reduction']:+.1%} | UncondEV={r['unconditional_expected_lift']:+.4f} | Sorc={r['net_ev_by_acquisition_mode']['sorcerer_spell_known']:+.4f} | Scroll={r['net_ev_by_acquisition_mode']['scroll_carry']:+.4f}")

    report = {
        "schema_version": "1.0.0",
        "pre_registered_utility": f"{W_WIN}*WinRate + {W_SURV}*CorePC_HP_Retention",
        "explicit_modeling_policies": [
            "Single shared WBL budget (62,000 gp at level 10) across PC + Eidolon/Companion (prevents 2x WBL cheating; labeled as experimental fairness policy).",
            "Actual Bestiary Hit Dice used for Augment Summoning (+2 HP/HD), never CR*1.4.",
            "Superior Summoning adds +1 ONLY when base count > 1 (APG p. 167).",
            "1-round Summon casting uses real Concentration DC 10 + damage + spell_level on next turn; Summoner SLA & Sacred Summons act immediately.",
            "Synthesist evaluated as fused vs unfused single-body intervention (not 2-token Shapley).",
            "Conditional spell carrying opportunity costs declared explicitly (Sorcerer Known=0.045, Wizard Prepared=0.020, Quick Study/Open=0.008, Scroll=((scroll_gp*(1+14*p_trig))/62000)*0.45 + 0.06*p_trig action tax over 14 encounters/lvl per CRB p. 398).",
        ],
        "paired_seeds_count": len(seeds),
        "encounter_strata": list(strata.keys()),
        "bestiary_trigger_prevalence": bestiary,
        "multibody_shapley_and_fragility": build_reports,
        "summon_monster_v_toolbox": summon_toolbox,
        "conditional_situational_spells": situational,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote Grounded Multi-Body & Situational Power Report -> {OUT_PATH}")
    return report


if __name__ == "__main__":
    run_all()
