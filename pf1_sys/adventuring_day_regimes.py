#!/usr/bin/env python3
"""Three-Regime PF1e Adventuring-Day Attrition & Conservation Engine (`pf1_sys/adventuring_day_regimes.py`).

Models character performance across three distinct campaign pacing regimes:
1. `short_day`      -- "15-Minute Adventuring Day": 2 encounters x 3 rounds = 6 rounds, 1.5 elapsed hours.
2. `normal_day`     -- Standard PF1e Adventuring Day: 4 encounters x 4 rounds = 16 rounds, 4.0 elapsed hours.
3. `grueling_crawl` -- Megadungeon Siege (no safe rest/shop): 8 encounters x 4 rounds = 32 rounds, 8.0 elapsed hours.

Core physical and economic conservation invariants:
- Conservation of daily ammo/bombs: total bomb damage over `R` rounds can NEVER exceed
  `daily_ammo_pool * expected_dmg_per_ammo`, regardless of nova rate.
- No double-counting spent ammo: nova weighting scales strictly by `rounds_at_full_power / R`.
- Exact dry-round fallback modeling: once daily bombs, spell slots, Mutagen hours, or
  carried short-buff charges run out, remaining rounds execute at explicit `fallback_dpr`,
  degraded `effective_ac`, and degraded `effective_miss_chance`.
- Buff duration clocks:
  * All-day (>= 8h, e.g., permanent gear, CL 20 Greater Magic Fang 20h): 100% uptime in all regimes.
  * Hour-scale (1-2h, e.g., Greater Mutagen 120m, Barkskin, Heroism): requires `ceil(elapsed_hours / dur)` activations.
  * Round/Encounter-scale (e.g., Sipping Jacket Displacement = 5 rds/day, Boots of Speed = 10 rds/day,
    Shield 1 min/lvl, Haste 5 rds/potion): drains per round or per encounter, then consumes paid potions or expires.
- Consumable gold-bleed audit: compares `gp_burned` in each regime against exact PF1e
  Medium-track Treasure Values per Encounter (`psrd-data/ultimate_equipment/rules/appendix/treasure_generator.json`,
  divided by 4 PCs). Burning > 35% of PC encounter loot on one-shot consumables flags `GOLD_BLEED_BURNER`.
"""
from __future__ import annotations

import json
import math
import pathlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILDS_DIR = ROOT / "builds" / "entries"
OUT_PATH = ROOT / "out" / "pf1_adventuring_day_regimes.json"

# Exact PF1e Medium-Track Party Treasure Values per Encounter (4-PC party)
# Sourced from local `data/pf1_repos/psrd-data/ultimate_equipment/rules/appendix/treasure_generator.json`.
ENCOUNTER_TREASURE_MEDIUM_PARTY_GP: Dict[int, int] = {
    1: 260,
    2: 550,
    3: 800,
    4: 1150,
    5: 1550,
    6: 2000,
    7: 2600,
    8: 3350,
    9: 4250,
    10: 5450,
    11: 7000,
    12: 9000,
    13: 11600,
    14: 15000,
    15: 19500,
    16: 25000,
    17: 32000,
    18: 41000,
    19: 53000,
    20: 67000,
}


def per_pc_encounter_treasure_gp(level: int) -> float:
    """Return expected Medium-track encounter treasure per PC (1/4 party share)."""
    lvl = max(1, min(20, int(level)))
    return ENCOUNTER_TREASURE_MEDIUM_PARTY_GP[lvl] / 4.0


# ============================================================================
# 1. Regime Definitions & Resource Endurance Spec
# ============================================================================

@dataclass(frozen=True)
class AdventuringDayRegime:
    regime_id: str
    label: str
    encounters: int
    rounds_per_encounter: int
    elapsed_hours: float
    dispel_or_surprise_encounters: float
    allows_one_hour_breather: bool
    can_rest_or_resupply_after: bool
    description: str

    @property
    def total_rounds(self) -> int:
        return self.encounters * self.rounds_per_encounter


SHORT_DAY = AdventuringDayRegime(
    regime_id="short_day",
    label="Short Day (15-Min Day)",
    encounters=2,
    rounds_per_encounter=3,
    elapsed_hours=1.5,
    dispel_or_surprise_encounters=0.0,
    allows_one_hour_breather=False,
    can_rest_or_resupply_after=True,
    description="2 encounters (6 combat rounds, 1.5 hours): boss ambush or 15-minute adventuring day.",
)

NORMAL_DAY = AdventuringDayRegime(
    regime_id="normal_day",
    label="Normal Day (4 Encounters)",
    encounters=4,
    rounds_per_encounter=4,
    elapsed_hours=4.0,
    dispel_or_surprise_encounters=0.5,
    allows_one_hour_breather=True,  # 1 mid-day lull can allow 1-hr Mutagen brew or short prep
    can_rest_or_resupply_after=True,
    description="4 encounters (16 combat rounds, 4.0 hours): standard PF1e Core Rulebook adventuring day.",
)

GRUELING_CRAWL = AdventuringDayRegime(
    regime_id="grueling_crawl",
    label="Grueling Crawl (8 Encounters)",
    encounters=8,
    rounds_per_encounter=4,
    elapsed_hours=8.0,
    dispel_or_surprise_encounters=1.5,
    allows_one_hour_breather=False,  # Hostile megadungeon siege: no safe 1-hour camp or town resupply
    can_rest_or_resupply_after=False,
    description="8 encounters (32 combat rounds, 8.0 hours): megadungeon siege with no safe rest or town resupply.",
)

ADVENTURING_DAY_REGIMES: Tuple[AdventuringDayRegime, ...] = (
    SHORT_DAY,
    NORMAL_DAY,
    GRUELING_CRAWL,
)


@dataclass
class ResourceEnduranceSpec:
    """Explicit daily resource pools, buff duration clocks, and consumable burn rates."""
    # Offense pool mechanics: "unlimited", "daily_ammo", "spell_slots", "consumable_martial"
    offense_pool_kind: str = "unlimited"
    # Primary vs fallback offense
    full_tempo_dpr: float = 0.0
    nova_dpr: float = 0.0
    fallback_dpr: float = 12.0
    # Daily ammo / bomb conservation (used when offense_pool_kind == "daily_ammo")
    daily_ammo_pool: float = 0.0
    routine_ammo_per_round: float = 0.0
    nova_ammo_per_round: float = 0.0
    dmg_per_ammo: float = 0.0
    # Spell slot tiers (used when offense_pool_kind == "spell_slots")
    high_tier_slots: int = 0
    mid_tier_slots: int = 0
    low_tier_slots: int = 0
    quicken_charges: int = 0
    control_lockdown_peak: float = 0.0
    # Timed offense booster (e.g., Boots of Speed 10 rds/day, Haste extracts/potions)
    haste_rounds_per_day: float = 0.0
    haste_dpr_bonus_fraction: float = 0.0
    # Hour-scale buff clock (e.g., Greater Mutagen 2h, Barkskin 2h, Heroism 2h)
    hour_buff_duration_hours: float = 2.0
    hour_buff_daily_charges: float = 99.0  # free activations without a 1-hr camp
    hour_buff_breather_bonus: float = 0.0  # extra activation if regime allows a 1-hr breather (e.g., Mutagen re-brew)
    hour_buff_dpr_fraction: float = 0.0
    hour_buff_ac_bonus: float = 0.0
    # Encounter-scale AC buff clock (e.g., Shield extract/potion +4 AC, 1 min/lvl -> 1 charge/encounter)
    encounter_ac_free_charges: float = 99.0
    encounter_ac_paid_charges: float = 0.0
    encounter_ac_bonus: float = 0.0
    encounter_ac_paid_gp: float = 0.0
    # Miss-chance clock (e.g., Sipping Jacket Displacement = 5 free rds/day, then paid 3rd-lvl potions 5 rds each)
    miss_chance_peak: float = 0.0
    miss_chance_free_rounds: float = 0.0
    miss_chance_paid_potions: float = 0.0
    miss_chance_rounds_per_potion: float = 5.0
    miss_chance_potion_gp: float = 356.25
    # Consumable GP burn mechanics
    mandatory_gp_burn_per_encounter: float = 0.0
    carried_consumable_pool_gp: float = 0.0
    # Resilience to ambient dispel / surprise / AMF during long crawls
    buff_dependent_fraction: float = 0.0
    amf_resilient: bool = True


@dataclass
class RegimeSimulationOutcome:
    regime_id: str
    regime_label: str
    encounters: int
    total_rounds: int
    elapsed_hours: float
    # Effective regime-adjusted combat stats
    effective_dpr: float
    effective_nova_dpr: float
    nova_weight_in_regime: float
    effective_control_lockdown: float
    effective_ac: int
    effective_miss_chance: float
    effective_sustainable_rounds: float
    # Explicit endurance & burnout diagnostics
    rounds_at_full_power: float
    rounds_in_fallback: float
    full_power_uptime_pct: float
    encounters_dry_of_primary: float
    buff_uptime_pct: float
    # Consumable economy diagnostics
    consumable_gp_burned: float
    pc_expected_loot_gp: float
    gp_burn_pct_of_loot: float
    exhausted_carried_stock: bool
    # Regime value-function scores
    power_index: Optional[float] = None
    balance_band: Optional[str] = None
    offense_score: Optional[float] = None
    defense_score: Optional[float] = None
    save_score: Optional[float] = None
    action_sustainability_score: Optional[float] = None
    economy_score: Optional[float] = None
    versatility_score: Optional[float] = None
    floor_failures: List[str] = field(default_factory=list)
    ceiling_breakouts: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class MultiRegimeAudit:
    build_id: str
    name: str
    level: int
    ruleset: str
    short_day: RegimeSimulationOutcome
    normal_day: RegimeSimulationOutcome
    grueling_crawl: RegimeSimulationOutcome
    regime_volatility: float          # short_day.power_index - grueling_crawl.power_index
    dpr_collapse_pct: float           # 100 * (1 - grueling.effective_dpr / short.effective_dpr)
    endurance_archetype: str          # ALL_DAY_WORKHORSE | MODERATE_ATTRITION | FIFTEEN_MINUTE_NOVA | GOLD_BLEED_BURNER
    is_gold_bleed_burner: bool
    is_fifteen_minute_nova: bool
    gm_pacing_diagnosis: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ============================================================================
# 2. Exact Conservation Simulator for One Regime
# ============================================================================

def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def simulate_regime(
    *,
    level: int,
    base_ac: int,
    base_miss_chance: float,
    spec: ResourceEnduranceSpec,
    regime: AdventuringDayRegime,
) -> RegimeSimulationOutcome:
    """Compute exact resource-conserved combat stats for one adventuring-day regime."""
    R = float(regime.total_rounds)
    E = float(regime.encounters)
    H = float(regime.elapsed_hours)
    warnings: List[str] = []

    # 1. Hour-scale / 10-min-per-level buff uptime (e.g., Greater Mutagen 2h, Alch-1 dip Mutagen 10 min)
    # Short-duration buffs (< 1h) are drunk right before encounters, so at most E activations are needed.
    hour_activations_needed = min(int(E), math.ceil(H / max(0.1, spec.hour_buff_duration_hours)))
    hour_activations_needed = max(1, hour_activations_needed)
    hour_avail = float(spec.hour_buff_daily_charges) + (
        float(spec.hour_buff_breather_bonus) if regime.allows_one_hour_breather else 0.0
    )
    hour_activations_covered = min(float(hour_activations_needed), hour_avail)
    hour_uptime = _clamp(hour_activations_covered / max(1.0, float(hour_activations_needed)), 0.0, 1.0)

    # 2. Encounter-scale AC buff uptime (Shield extract/potion)
    ac_free = min(E, float(spec.encounter_ac_free_charges))
    ac_rem = max(0.0, E - ac_free)
    ac_paid = min(ac_rem, float(spec.encounter_ac_paid_charges))
    ac_uptime = _clamp((ac_free + ac_paid) / max(1.0, E), 0.0, 1.0)

    # 3. Round-scale miss-chance clock (e.g., Sipping Jacket Displacement = 5 free rds, then paid potions)
    miss_paid_potions_used = 0.0
    if spec.miss_chance_peak > 0.0:
        free_miss_rds = min(R, float(spec.miss_chance_free_rounds))
        rem_miss_rds = max(0.0, R - free_miss_rds)
        # Players spend paid Displacement potions up to a sensible tactical budget (or until stock runs out)
        # In a short/normal day, 1 potion covers ~1-1.25 encounters; in a grueling crawl, stock caps out!
        potions_needed = math.ceil(rem_miss_rds / max(1.0, float(spec.miss_chance_rounds_per_potion)))
        miss_paid_potions_used = min(float(potions_needed), float(spec.miss_chance_paid_potions))
        total_miss_rds = min(R, free_miss_rds + miss_paid_potions_used * float(spec.miss_chance_rounds_per_potion))
        miss_uptime = _clamp(total_miss_rds / max(1.0, R), 0.0, 1.0)
    else:
        miss_uptime = 1.0

    # 4. Consumable GP burn & carried stock exhaustion check
    raw_gp_burn = (
        (E * float(spec.mandatory_gp_burn_per_encounter))
        + (ac_paid * float(spec.encounter_ac_paid_gp))
        + (miss_paid_potions_used * float(spec.miss_chance_potion_gp))
    )
    exhausted_stock = False
    if spec.carried_consumable_pool_gp > 0.0 and raw_gp_burn > spec.carried_consumable_pool_gp:
        exhausted_stock = True
        scale = spec.carried_consumable_pool_gp / max(1.0, raw_gp_burn)
        miss_uptime *= scale
        ac_uptime = _clamp((ac_free + ac_paid * scale) / max(1.0, E), 0.0, 1.0)
        raw_gp_burn = spec.carried_consumable_pool_gp
        warnings.append(
            f"Carried consumable stock ({spec.carried_consumable_pool_gp:,.0f} gp) exhausted before end of {regime.label}."
        )

    # Surprise / dispel attrition tax on buff-dependent characters in longer days
    dispel_frac = _clamp(regime.dispel_or_surprise_encounters / max(1.0, E), 0.0, 0.35)
    surprise_buff_retention = 1.0 - (0.45 * dispel_frac * spec.buff_dependent_fraction)

    # Effective AC and Miss Chance across the regime
    ac_lost_hour = spec.hour_buff_ac_bonus * (1.0 - hour_uptime)
    ac_lost_enc = spec.encounter_ac_bonus * (1.0 - ac_uptime)
    ac_lost_surprise = (spec.hour_buff_ac_bonus + spec.encounter_ac_bonus) * (1.0 - surprise_buff_retention)
    effective_ac = int(round(base_ac - ac_lost_hour - ac_lost_enc - ac_lost_surprise))

    permanent_miss = max(0.0, base_miss_chance - spec.miss_chance_peak)
    effective_miss_chance = round(
        _clamp(permanent_miss + (spec.miss_chance_peak * miss_uptime * surprise_buff_retention), 0.0, 0.85),
        3,
    )

    pc_loot_gp = E * per_pc_encounter_treasure_gp(level)
    gp_burn_pct = round(100.0 * raw_gp_burn / max(1.0, pc_loot_gp), 1)
    if gp_burn_pct > 35.0:
        warnings.append(
            f"Gold-bleed burn: {raw_gp_burn:,.0f} gp = {gp_burn_pct:.1f}% of CR-{level} PC encounter loot ({pc_loot_gp:,.0f} gp)."
        )

    # 5. Offense Pool Conservation across `R` total combat rounds
    haste_uptime = _clamp(spec.haste_rounds_per_day / max(1.0, R), 0.0, 1.0)
    hour_dpr_mult_global = (1.0 - spec.hour_buff_dpr_fraction) + spec.hour_buff_dpr_fraction * hour_uptime
    effective_control = spec.control_lockdown_peak

    if spec.offense_pool_kind == "daily_ammo":
        # EXACT LAW OF CONSERVATION OF BOMBS/AMMO:
        # Total ammo damage over R rounds cannot exceed `daily_ammo_pool * dmg_per_ammo`.
        pool = max(0.0, float(spec.daily_ammo_pool))
        dmg_each = max(0.0, float(spec.dmg_per_ammo))
        tempo = max(0.5, float(spec.routine_ammo_per_round))
        nova_tempo = max(tempo, float(spec.nova_ammo_per_round))

        haste_rds_avail = min(R, float(spec.haste_rounds_per_day))
        ammo_in_haste = min(pool, haste_rds_avail * nova_tempo)
        rds_in_haste = ammo_in_haste / nova_tempo if nova_tempo > 0 else 0.0
        rem_pool = max(0.0, pool - ammo_in_haste)
        rem_rds = max(0.0, R - rds_in_haste)
        ammo_in_routine = min(rem_pool, rem_rds * tempo)
        rds_in_routine = ammo_in_routine / tempo if tempo > 0 else 0.0

        rounds_full_power = min(R, rds_in_haste + rds_in_routine)
        rounds_fallback = max(0.0, R - rounds_full_power)
        total_ammo_used = ammo_in_haste + ammo_in_routine

        unpaced_total_dmg = (total_ammo_used * dmg_each) + (rounds_fallback * spec.fallback_dpr)
        unpaced_avg_dpr = unpaced_total_dmg / max(1.0, R)

        # Paced 1/rd fallback schedule: still strictly bounded by `pool * dmg_each`!
        paced_ammo_used = min(pool, R * tempo)
        paced_ammo_rounds = min(R, pool)
        paced_dry_rounds = max(0.0, R - paced_ammo_rounds)
        paced_total_dmg = (paced_ammo_used * dmg_each) + (paced_dry_rounds * spec.fallback_dpr)
        paced_avg_dpr = paced_total_dmg / max(1.0, R)

        effective_dpr = round((0.60 * unpaced_avg_dpr + 0.40 * paced_avg_dpr) * hour_dpr_mult_global, 2)
        effective_nova = round(
            (spec.nova_dpr if pool >= nova_tempo else max(spec.fallback_dpr, pool * dmg_each)) * hour_dpr_mult_global,
            2,
        )
        # Never double-count spent ammo as a free 25% nova multiplier across a 32-round crawl!
        nova_weight = round(0.25 * _clamp(rounds_full_power / max(1.0, R), 0.0, 1.0), 4)
        encounters_dry = round(max(0.0, E - (rounds_full_power / max(1.0, float(regime.rounds_per_encounter)))), 2)
        effective_sust_rounds = round(rounds_full_power, 2)

        if spec.hour_buff_dpr_fraction > 0.0 and hour_uptime < 0.75:
            warnings.append(
                f"Hour-scale buff lapse (Mutagen/Barkskin): only {hour_uptime*100:.0f}% uptime across {H:.1f}h without safe 1-hour rest."
            )
        if rounds_fallback >= R * 0.50:
            warnings.append(
                f"Severe ammo burnout: {pool:.0f} daily uses dry after {rounds_full_power:.1f}/{int(R)} full-tempo rounds "
                f"({encounters_dry:.1f}/{int(E)} encounters in fallback at {spec.fallback_dpr:.1f} DPR)."
            )
        elif rounds_fallback > 0.5:
            warnings.append(
                f"Ammo depletion: {rounds_full_power:.1f}/{int(R)} full-tempo rounds before dropping to {spec.fallback_dpr:.1f} fallback DPR."
            )

    elif spec.offense_pool_kind == "spell_slots":
        hi_rds = min(R, float(spec.high_tier_slots))
        rem = max(0.0, R - hi_rds)
        mid_rds = min(rem, float(spec.mid_tier_slots))
        rem = max(0.0, rem - mid_rds)
        lo_rds = min(rem, float(spec.low_tier_slots))
        dry_rds = max(0.0, rem - lo_rds)

        quicken_rds = min(hi_rds + mid_rds, float(spec.quicken_charges))
        quicken_bonus_dmg = quicken_rds * max(0.0, spec.nova_dpr - spec.full_tempo_dpr)

        hi_dmg = hi_rds * spec.full_tempo_dpr
        mid_dmg = mid_rds * (spec.full_tempo_dpr * 0.72)
        lo_dmg = lo_rds * (spec.full_tempo_dpr * 0.42)
        dry_dmg = dry_rds * spec.fallback_dpr

        # Round-6 conservation (R6-10 #1): Apply finite-duration hour-buff decay to spell_slots builds too!
        effective_dpr = round(
            ((hi_dmg + mid_dmg + lo_dmg + dry_dmg + quicken_bonus_dmg) / max(1.0, R)) * hour_dpr_mult_global,
            2,
        )
        effective_nova = round(
            (spec.nova_dpr if (spec.high_tier_slots > 0 and spec.quicken_charges > 0) else spec.full_tempo_dpr)
            * hour_dpr_mult_global,
            2,
        )
        if spec.hour_buff_dpr_fraction > 0.0 and hour_uptime < 0.75:
            warnings.append(
                f"Hour-scale buff lapse (Mutagen/Barkskin): only {hour_uptime*100:.0f}% uptime across {H:.1f}h without safe 1-hour rest."
            )
        nova_weight = round(0.25 * _clamp(hi_rds / max(1.0, R), 0.0, 1.0), 4)

        control_slot_coverage = _clamp((hi_rds + 0.75 * mid_rds + 0.35 * lo_rds) / max(1.0, R), 0.0, 1.0)
        effective_control = round(spec.control_lockdown_peak * (0.35 + 0.65 * control_slot_coverage), 4)

        rounds_full_power = round(hi_rds + 0.72 * mid_rds + 0.42 * lo_rds, 2)
        rounds_fallback = round(dry_rds, 2)
        encounters_dry = round(dry_rds / max(1.0, float(regime.rounds_per_encounter)), 2)
        effective_sust_rounds = round(hi_rds + mid_rds + 0.5 * lo_rds, 2)

        if dry_rds >= 4.0:
            warnings.append(
                f"Spell slot exhaustion: {dry_rds:.1f}/{int(R)} rounds forced onto cantrips/wands ({spec.fallback_dpr:.1f} DPR)."
            )
        elif hi_rds < E:
            warnings.append(
                f"Top-tier slots ({spec.high_tier_slots}) cover {hi_rds:.0f}/{int(E)} encounters; later fights use lower slots."
            )

    elif spec.offense_pool_kind == "consumable_martial":
        hour_dpr_mult = (1.0 - spec.hour_buff_dpr_fraction) + spec.hour_buff_dpr_fraction * hour_uptime
        haste_mult = 1.0 - spec.haste_dpr_bonus_fraction * (1.0 - haste_uptime)
        stock_mult = 0.80 if exhausted_stock else 1.0
        total_dpr_mult = hour_dpr_mult * haste_mult * stock_mult * surprise_buff_retention

        effective_dpr = round(max(spec.fallback_dpr, spec.full_tempo_dpr * total_dpr_mult), 2)
        effective_nova = round(max(effective_dpr, spec.nova_dpr * hour_dpr_mult * stock_mult), 2)
        uptime_composite = _clamp(0.45 * hour_uptime + 0.35 * ac_uptime + 0.20 * miss_uptime, 0.0, 1.0)
        nova_weight = round(0.25 * uptime_composite, 4)

        rounds_full_power = round(R * uptime_composite, 2)
        rounds_fallback = round(max(0.0, R - rounds_full_power), 2)
        encounters_dry = round(max(0.0, E * (1.0 - uptime_composite)), 2)
        effective_sust_rounds = round(rounds_full_power, 2)

        if hour_uptime < 0.75:
            warnings.append(
                f"Hour-scale buff lapse (Mutagen/Barkskin): only {hour_uptime*100:.0f}% uptime across {H:.1f}h without safe 1-hour rest."
            )
        if spec.miss_chance_peak >= 0.40 and miss_uptime < 0.70:
            warnings.append(
                f"Displacement miss-chance decay: covered {miss_uptime*100:.0f}% of {int(R)} rounds (Sipping Jacket holds 5 rds/day)."
            )

    else:
        # "unlimited": Fighter / martial chassis. Decay Haste AND any dip hour-buffs (e.g., Mutagen).
        haste_mult = 1.0 - spec.haste_dpr_bonus_fraction * (1.0 - haste_uptime)
        eff_mult = haste_mult * hour_dpr_mult_global
        effective_dpr = round(max(spec.fallback_dpr * hour_dpr_mult_global, spec.full_tempo_dpr * eff_mult), 2)
        effective_nova = round(max(effective_dpr, spec.nova_dpr * (0.65 + 0.35 * haste_uptime) * hour_dpr_mult_global), 2)
        nova_weight = 0.25
        rounds_full_power = R
        rounds_fallback = 0.0
        encounters_dry = 0.0
        effective_sust_rounds = max(24.0, R)
        if spec.hour_buff_dpr_fraction > 0.0 and hour_uptime < 0.75:
            warnings.append(
                f"Hour-scale buff lapse (Mutagen/Barkskin): only {hour_uptime*100:.0f}% uptime across {H:.1f}h without safe 1-hour rest."
            )

    full_power_uptime_pct = round(100.0 * _clamp(rounds_full_power / max(1.0, R), 0.0, 1.0), 1)
    buff_uptime_pct = round(100.0 * _clamp(0.45 * hour_uptime + 0.35 * ac_uptime + 0.20 * miss_uptime, 0.0, 1.0), 1)

    return RegimeSimulationOutcome(
        regime_id=regime.regime_id,
        regime_label=regime.label,
        encounters=regime.encounters,
        total_rounds=regime.total_rounds,
        elapsed_hours=regime.elapsed_hours,
        effective_dpr=effective_dpr,
        effective_nova_dpr=effective_nova,
        nova_weight_in_regime=nova_weight,
        effective_control_lockdown=effective_control,
        effective_ac=effective_ac,
        effective_miss_chance=effective_miss_chance,
        effective_sustainable_rounds=effective_sust_rounds,
        rounds_at_full_power=round(rounds_full_power, 2),
        rounds_in_fallback=round(rounds_fallback, 2),
        full_power_uptime_pct=full_power_uptime_pct,
        encounters_dry_of_primary=encounters_dry,
        buff_uptime_pct=buff_uptime_pct,
        consumable_gp_burned=round(raw_gp_burn, 2),
        pc_expected_loot_gp=round(pc_loot_gp, 2),
        gp_burn_pct_of_loot=gp_burn_pct,
        exhausted_carried_stock=exhausted_stock,
        warnings=warnings,
    )


# ============================================================================
# 3. Inventory Entry -> ResourceEnduranceSpec Extractor
# ============================================================================

def _compute_abilities(entry: Dict[str, Any]) -> Dict[str, int]:
    base = entry.get("base_abilities") or {}
    racial = entry.get("racial_ability_bonuses") or {}
    gear = entry.get("gear_ability_bonuses") or {}
    bumps = entry.get("level_up_bumps") or {}
    totals = {
        ab: int(base.get(ab, 10)) + int(racial.get(ab, 0)) + int(gear.get(ab, 0))
        for ab in ("str", "dex", "con", "int", "wis", "cha")
    }
    for ab in bumps.values():
        if isinstance(ab, str) and ab in totals:
            totals[ab] += 1
    return totals


def _mod(score: int) -> int:
    return (score - 10) // 2


def _d20_hit(atk: int, ac: float) -> float:
    return _clamp((21.0 - (ac - atk)) / 20.0, 0.05, 0.95)


def resource_spec_from_inventory_entry(
    entry: Dict[str, Any],
    *,
    cr_mean_ac: float,
    cr_mean_touch_ac: float,
    full_tempo_dpr: float,
    nova_dpr: float,
    control_lockdown: float,
    miss_chance: float,
) -> ResourceEnduranceSpec:
    """Derive exact daily resource pools and buff duration clocks from a `builds/entries/*.json` entry."""
    level = int(entry.get("level", 12))
    abilities = _compute_abilities(entry)
    mods = {k: _mod(v) for k, v in abilities.items()}
    items = entry.get("items") or []
    feats = {str(f.get("feat", "")) for f in (entry.get("feats_by_level") or [])}
    traits = {str(t) for t in (entry.get("traits") or [])}
    archetypes = {str(a) for a in (entry.get("archetypes") or [])}
    class_levels = entry.get("class_levels") or {}
    ver = entry.get("verification") or {}
    bab = int(ver.get("computed_bab") or round(0.75 * level))

    bomb_claim = entry.get("alchemist_bomb_claim")
    metamagic_claims = entry.get("metamagic_claims") or []
    alch_lvl = int(class_levels.get("class:alchemist", 0))
    wiz_lvl = int(class_levels.get("class:wizard", 0))

    has_boots_of_speed = any("boots of speed" in str(it.get("name", "")).lower() for it in items)
    has_quicken_rod = any("quicken" in str(it.get("name", "")).lower() for it in items)
    has_sipping_jacket = any("sipping jacket" in str(it.get("name", "")).lower() for it in items)
    has_hedge = "Hedge Magician" in traits

    burnable_potion_gp = 0.0
    reusable_potion_gp = 0.0
    displacement_potions = 0
    haste_potions = 0
    shield_of_faith_potions = 0
    for it in items:
        nm = str(it.get("name", "")).lower()
        notes = str(it.get("notes", "")).lower()
        cost = float(it.get("cost_gp") or 0)
        if any(tok in nm for tok in ("potion of ", "elixir of ")) and "boro bead" not in nm:
            if "reusable" in notes or "alchemical allocation" in notes:
                reusable_potion_gp += cost
            else:
                burnable_potion_gp += cost
                m_qty = re.search(r"(\d+)\s*x", nm)
                qty = int(m_qty.group(1)) if m_qty else 1
                if "displacement" in nm:
                    displacement_potions += qty
                elif "haste" in nm:
                    haste_potions += qty
                elif "shield of faith" in nm:
                    shield_of_faith_potions += qty

    # 1. Fast Bombs Alchemist
    if bomb_claim and bomb_claim.get("uses_fast_bombs"):
        bombs_per_round = int(bomb_claim.get("bombs_per_round", 5))
        dice = 1 + (max(1, alch_lvl) - 1) // 2
        pbs = 1 if "Point-Blank Shot" in feats else 0
        avg_raw = 3.5 * dice + mods["int"] + pbs
        base_atk = bab + mods["dex"] + pbs - 2 - 2
        atks = [base_atk, base_atk, base_atk, base_atk - 5, base_atk - 5][:bombs_per_round]
        avg_hit = sum(_d20_hit(a, cr_mean_touch_ac) for a in atks) / max(1, len(atks))
        dmg_per_bomb = avg_hit * avg_raw
        daily_bombs = alch_lvl + mods["int"] + (2 if "Extra Bombs" in feats else 0)

        has_backup_weapon = any(
            it.get("slot") in ("weapon", "ranged", "melee") and float(it.get("cost_gp") or 0) >= 2000
            for it in items
        )
        if has_backup_weapon:
            fb_hit = _d20_hit(bab + mods["dex"] + 2, cr_mean_ac)
            fallback_dpr = round(2.0 * fb_hit * (4.5 + 2.0 + mods["str"]), 2)
        else:
            # Throw Anything acid flask / light crossbow fallback (~11.5 DPR)
            fb_hit = _d20_hit(bab + mods["dex"] + pbs, cr_mean_touch_ac)
            fallback_dpr = round(fb_hit * (3.5 + mods["int"] + pbs), 2)

        return ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=full_tempo_dpr,
            nova_dpr=nova_dpr,
            fallback_dpr=fallback_dpr,
            daily_ammo_pool=float(daily_bombs),
            routine_ammo_per_round=float(bombs_per_round),
            nova_ammo_per_round=float(bombs_per_round + (1 if has_boots_of_speed else 0)),
            dmg_per_ammo=round(dmg_per_bomb, 3),
            haste_rounds_per_day=10.0 if has_boots_of_speed else 0.0,
            haste_dpr_bonus_fraction=0.18 if has_boots_of_speed else 0.0,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=2.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_bonus=1.0 if has_boots_of_speed else 0.0,
            miss_chance_peak=0.0,
            mandatory_gp_burn_per_encounter=15.0,
            buff_dependent_fraction=0.25,
            amf_resilient=True,
        )

    # 2. Vivisectionist / Consumable-Powered Martial Alchemist
    if "Vivisectionist" in archetypes or (alch_lvl >= 8 and (reusable_potion_gp > 0 or burnable_potion_gp > 5000)):
        # Exact mechanical clocks for Vivisectionist 12:
        # - Greater Mutagen lasts 2 hours (1 activation without camp, +1 if Normal Day allows 1-hr breather).
        #   In an 8-hr Grueling Crawl with NO 1-hr camp, Mutagen covers 2/8h, and 3rd/4th extracts (Beast Shape)
        #   can cover ~1 additional 2h-equiv window -> 2.0/4 windows (50% uptime).
        # - Shield extract (1st-lvl, 12 min/cast): 5-6 free casts/day cover 5 encounters; Shield of Faith potions cover rest.
        # - Sipping Jacket absorbs ONE Displacement potion (CL 5 = 5 free rounds/day!). Additional rounds require
        #   drinking carried Displacement potions (5 rds each, 356.25 gp brewed with Hedge Magician or 750 gp market),
        #   capped at 3 potions burned per single day so the character doesn't empty their entire campaign bandolier in 1 crawl.
        brew_cost_l3 = 356.25 if has_hedge else 750.0
        brew_cost_l1 = 23.75 if has_hedge else 50.0
        max_disp_potions_day = min(3.0, float(displacement_potions)) if displacement_potions > 0 else 0.0
        # Routine one-shot potion burn per fight (e.g. Shield of Faith + Enlarge Person + occasional Haste/CSW)
        # Reusable Alchemical Allocation handles GMF +5, Barkskin +5, Heroism +2 for 0 gp!
        mandatory_burn = (195.0 if has_hedge else 380.0) if reusable_potion_gp > 0 else 1100.0

        return ResourceEnduranceSpec(
            offense_pool_kind="consumable_martial",
            full_tempo_dpr=full_tempo_dpr,
            nova_dpr=nova_dpr,
            fallback_dpr=round(full_tempo_dpr * 0.45, 2),  # when Mutagen & Haste lapse without backup weapon
            haste_rounds_per_day=float(10 + 5 * min(2, haste_potions)) if haste_potions else 10.0,
            haste_dpr_bonus_fraction=0.22,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0,     # 1 Mutagen + Beast Shape/extract coverage
            hour_buff_breather_bonus=1.0,    # Normal Day 1-hr lull allows fresh Mutagen brew
            hour_buff_dpr_fraction=0.35,     # Feral Mutagen claws/bite +6 Str + 6d6 SA synergy
            hour_buff_ac_bonus=6.0,          # Greater Mutagen +4 nat AC + Barkskin refresh risk
            encounter_ac_free_charges=5.0,   # 1st-lvl Shield extracts
            encounter_ac_paid_charges=float(min(4, shield_of_faith_potions)),
            encounter_ac_bonus=4.0,
            encounter_ac_paid_gp=brew_cost_l1,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=5.0 if has_sipping_jacket else 0.0,  # Sipping Jacket CL 5 = 5 rounds/day!
            miss_chance_paid_potions=max_disp_potions_day,
            miss_chance_rounds_per_potion=5.0,
            miss_chance_potion_gp=brew_cost_l3,
            mandatory_gp_burn_per_encounter=mandatory_burn,
            carried_consumable_pool_gp=burnable_potion_gp,
            buff_dependent_fraction=0.75,    # heavily reliant on pre-buffs + potions; surprise rounds hurt!
            amf_resilient=True,
        )

    # 3. Cave Druid / Ooze Wild-Shaper (all-day 50h Wild Shape + zero-spell Vital Strike + timed Strong Jaw slots)
    druid_lvl = int(class_levels.get("class:druid", 0))
    if "Cave Druid" in archetypes or (druid_lvl >= 10 and "Vital Strike" in feats):
        # 50h/day Ooze Wild Shape + 12h Greater Magic Fang + 4h Extended Barkskin (2 casts = 8h) = flat AC & zero ammo burn!
        # Strong Jaw (4th-lvl Druid spell, 12 min/cast, ~3-4 casts/day -> ~16 rounds/day) elevates DPR from 75.5 -> 127.8;
        # after Strong Jaw casts are spent on a Grueling 8-encounter crawl, zero-spell 14d8 Vital Strike holds at ~75.5 DPR!
        return ResourceEnduranceSpec(
            offense_pool_kind="unlimited",
            full_tempo_dpr=full_tempo_dpr,
            nova_dpr=nova_dpr,
            fallback_dpr=round(full_tempo_dpr * 0.59, 2),  # zero-spell 14d8 Vital Strike (~75.5 DPR)
            control_lockdown_peak=control_lockdown,
            haste_rounds_per_day=16.0,  # ~4 casts of 12-min Strong Jaw covering 4 full encounters (16 rounds)
            haste_dpr_bonus_fraction=0.41,  # Strong Jaw delta (127.8 -> 75.5 when Strong Jaw lapses)
            hour_buff_duration_hours=4.0,  # Lesser Extend Rod on Barkskin & Resinous Skin
            hour_buff_daily_charges=2.0,   # Covers full 8h crawl via 2 casts of 2nd/3rd slots
            hour_buff_ac_bonus=0.0,
            encounter_ac_free_charges=99.0,
            encounter_ac_bonus=0.0,
            miss_chance_peak=0.0,
            mandatory_gp_burn_per_encounter=0.0,
            buff_dependent_fraction=0.20,  # Constant melded gear + Wild armor stays active even if dispelled
            amf_resilient=True,
        )

    # 4. Full Arcane / Divine / Psychic Caster (9th-level caster chassis)
    full_caster_lvls = sum(
        int(class_levels.get(cid, 0))
        for cid in (
            "class:wizard", "class:sorcerer", "class:witch", "class:arcanist",
            "class:cleric", "class:druid", "class:oracle", "class:shaman", "class:psychic",
        )
    )
    if wiz_lvl >= 9 or metamagic_claims or (full_caster_lvls >= 9 and control_lockdown >= 0.25):
        is_divine_or_druid = any(
            int(class_levels.get(cid, 0)) >= 9
            for cid in ("class:cleric", "class:druid", "class:oracle", "class:shaman")
        )
        is_hexer = int(class_levels.get("class:witch", 0)) >= 9 or int(class_levels.get("class:shaman", 0)) >= 9
        return ResourceEnduranceSpec(
            offense_pool_kind="spell_slots",
            full_tempo_dpr=full_tempo_dpr,
            nova_dpr=nova_dpr,
            fallback_dpr=round(max(14.0, full_tempo_dpr * (0.65 if is_hexer else (0.50 if is_divine_or_druid else 0.25))), 2),
            high_tier_slots=5,
            mid_tier_slots=8,
            low_tier_slots=7,
            quicken_charges=3 if has_quicken_rod else 0,
            control_lockdown_peak=control_lockdown,
            hour_buff_duration_hours=12.0,
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=4.0 if not is_divine_or_druid else 2.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_bonus=4.0 if not is_divine_or_druid else 2.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=12.0 if miss_chance > 0 else 0.0,
            mandatory_gp_burn_per_encounter=25.0,
            buff_dependent_fraction=0.60 if is_divine_or_druid else 0.80,
            amf_resilient=is_divine_or_druid,
        )

    # 5. Standard Alchemist Bomber (1 bomb/round without Fast Bombs burnout)
    if alch_lvl >= 9 and not ("Vivisectionist" in archetypes):
        daily_bombs = alch_lvl + mods["int"] + (2 if "Extra Bombs" in feats else 0)
        return ResourceEnduranceSpec(
            offense_pool_kind="daily_ammo",
            full_tempo_dpr=full_tempo_dpr,
            nova_dpr=nova_dpr,
            fallback_dpr=round(full_tempo_dpr * 0.45, 2),
            daily_ammo_pool=float(daily_bombs),
            routine_ammo_per_round=1.0,
            nova_ammo_per_round=2.0 if has_boots_of_speed else 1.0,
            dmg_per_ammo=round(full_tempo_dpr, 2),
            haste_rounds_per_day=10.0 if has_boots_of_speed else 0.0,
            haste_dpr_bonus_fraction=0.12 if has_boots_of_speed else 0.0,
            hour_buff_duration_hours=2.0,
            hour_buff_daily_charges=2.0,
            hour_buff_ac_bonus=2.0,
            encounter_ac_free_charges=5.0,
            encounter_ac_bonus=4.0,
            miss_chance_peak=miss_chance,
            miss_chance_free_rounds=10.0 if miss_chance > 0 else 0.0,
            mandatory_gp_burn_per_encounter=0.0,
            buff_dependent_fraction=0.45,
            amf_resilient=True,
        )

    # 4. Martial / Unlimited Weapon Chassis (Fighter 12, etc.)
    return ResourceEnduranceSpec(
        offense_pool_kind="unlimited",
        full_tempo_dpr=full_tempo_dpr,
        nova_dpr=nova_dpr,
        fallback_dpr=round(full_tempo_dpr * 0.90, 2),
        haste_rounds_per_day=10.0 if has_boots_of_speed else 0.0,
        haste_dpr_bonus_fraction=0.08 if has_boots_of_speed else 0.0,
        hour_buff_duration_hours=24.0,
        hour_buff_daily_charges=99.0,
        hour_buff_ac_bonus=0.0,
        encounter_ac_free_charges=99.0,
        encounter_ac_bonus=1.0 if has_boots_of_speed else 0.0,
        miss_chance_peak=0.0,
        mandatory_gp_burn_per_encounter=0.0,
        buff_dependent_fraction=0.10,
        amf_resilient=True,
    )


# ============================================================================
# 4. Regime-Relative Scorer & Multi-Regime Pacing Classifier
# ============================================================================

def score_regime_outcome(
    base_profile: Any,
    out: RegimeSimulationOutcome,
    bm: Any,
) -> Dict[str, Any]:
    """Score one regime outcome with strict conservation (no double-counted nova, regime-relative endurance)."""
    from pf1_sys.build_value_function import (
        _axis_band,
        _initiative_win_prob,
        _piecewise_linear,
        _score_defense,
        _score_economy_leverage,
        _score_saves,
        _score_versatility_resilience,
        BuildCombatProfile,
    )

    # 1. Conserved Offense Score (uses exact regime nova_weight_in_regime so spent bombs aren't double-counted!)
    routine = max(0.0, float(out.effective_dpr))
    nova = max(routine, float(out.effective_nova_dpr))
    nw = _clamp(float(out.nova_weight_in_regime), 0.0, 0.25)
    blended_dpr = (1.0 - nw) * routine + nw * nova

    is_pure_spell_blaster = out.effective_control_lockdown >= 0.25 and not base_profile.bypasses_dr
    dr_mult = 1.0 if (base_profile.bypasses_dr or base_profile.targets_touch_ac or is_pure_spell_blaster or blended_dpr <= 0.0) else 0.95
    eff_weapon_dpr = blended_dpr * dr_mult
    sr_mult = 1.0 if base_profile.bypasses_sr else (1.0 - 0.50 * bm.sr_prevalence)
    lockdown_p = _clamp(out.effective_control_lockdown, 0.0, 1.0) * sr_mult
    control_equiv_dpr = lockdown_p * (bm.mean_hp / 1.4)
    eff_off = max(eff_weapon_dpr, control_equiv_dpr) + 0.35 * min(eff_weapon_dpr, control_equiv_dpr)
    hp_ratio = eff_off / max(1.0, bm.mean_hp)
    off_knots = [
        (0.00, 0.0), (0.20, 22.0), (0.45, 50.0),
        (0.80, 68.0), (1.15, 81.0), (1.40, 88.0), (2.00, 100.0),
    ]
    off_score = round(_piecewise_linear(hp_ratio, off_knots), 2)

    # 2. Build regime-adjusted profile for Defense, Saves, Economy, Versatility
    gold_bleed_penalty = max(0.0, (out.gp_burn_pct_of_loot - 25.0) / 100.0)
    adj_eff_val = base_profile.effective_market_value_gp * max(0.35, 1.0 - 0.85 * gold_bleed_penalty)

    reg_prof = BuildCombatProfile(
        build_id=base_profile.build_id,
        name=base_profile.name,
        level=base_profile.level,
        ruleset=base_profile.ruleset,
        expected_dpr_vs_ac=routine,
        targets_touch_ac=base_profile.targets_touch_ac,
        nova_dpr=nova,
        control_lockdown_rate=out.effective_control_lockdown,
        bypasses_sr=base_profile.bypasses_sr,
        bypasses_dr=base_profile.bypasses_dr,
        hp=base_profile.hp,
        ac=out.effective_ac,
        touch_ac=base_profile.touch_ac,
        flat_footed_ac=min(base_profile.flat_footed_ac, out.effective_ac),
        miss_chance=out.effective_miss_chance,
        kiting_damage_denial=base_profile.kiting_damage_denial,
        fort=base_profile.fort,
        ref=base_profile.ref,
        will=base_profile.will,
        initiative=base_profile.initiative,
        actions_per_round_equiv=base_profile.actions_per_round_equiv,
        sustainable_rounds_per_day=out.effective_sustainable_rounds,
        amf_resilient=base_profile.amf_resilient,
        wbl_spent_gp=base_profile.wbl_spent_gp,
        wbl_cap_gp=base_profile.wbl_cap_gp,
        effective_market_value_gp=round(adj_eff_val, 2),
        consumable_share_pct=base_profile.consumable_share_pct,
        downtime_crafting_days=base_profile.downtime_crafting_days,
        abilities_used=base_profile.abilities_used,
    )

    def_ax = _score_defense(reg_prof, bm)
    sav_ax = _score_saves(reg_prof, bm)
    eco_ax = _score_economy_leverage(reg_prof, bm)
    vrs_ax = _score_versatility_resilience(reg_prof, bm)

    # Extra gold-bleed floor drag if a build burns > 35% of PC encounter loot on one-shot consumables,
    # or empties its entire carried consumable stock mid-dungeon!
    eco_score = eco_ax.score
    if out.gp_burn_pct_of_loot > 35.0:
        eco_score = round(_clamp(eco_score - (out.gp_burn_pct_of_loot - 35.0) * 0.95, 5.0, 100.0), 2)
    if out.exhausted_carried_stock:
        eco_score = min(eco_score, 15.0)

    # 3. Regime-Relative Action & Sustainability Score (normalized to THIS regime's round count!)
    init_prob = _initiative_win_prob(base_profile.initiative, bm.mean_init)
    uptime_frac = _clamp(out.full_power_uptime_pct / 100.0, 0.0, 1.0)
    init_pts = 22.0 * init_prob
    action_pts = _piecewise_linear(
        max(0.5, float(base_profile.actions_per_round_equiv)),
        [(1.0, 5.0), (2.0, 20.0), (2.5, 27.0), (3.0, 33.0), (3.6, 38.0)],
    )
    # Uptime across the regime is worth up to 35 pts; collapsing below 35% uptime triggers burnout floor!
    uptime_pts = _piecewise_linear(
        uptime_frac,
        [(0.0, 0.0), (0.15, 3.0), (0.35, 10.0), (0.60, 20.0), (0.85, 29.0), (1.00, 35.0)],
    )
    amf_pts = 5.0 if base_profile.amf_resilient else -5.0
    act_raw = init_pts + action_pts + uptime_pts + amf_pts
    if uptime_frac < 0.25:
        act_raw = min(act_raw, 22.0)  # RED_FLOOR burnout guard when dry > 75% of the adventuring day!
    elif uptime_frac < 0.45:
        act_raw -= (0.45 - uptime_frac) * 55.0
    if out.exhausted_carried_stock:
        act_raw = min(act_raw, 24.0)
    act_score = round(_clamp(act_raw, 0.0, 100.0), 2)

    axis_scores = {
        "offense": (off_score, 0.26),
        "defense": (def_ax.score, 0.22),
        "saves": (sav_ax.score, 0.20),
        "action_sustainability": (act_score, 0.14),
        "economy_leverage": (eco_score, 0.10),
        "versatility_resilience": (vrs_ax.score, 0.08),
    }
    weighted_mean = sum(sc * w for sc, w in axis_scores.values())
    # Include action_sustainability in weakest-link drag so resource burnout visibly pulls down Power Index!
    min_core = min(off_score, def_ax.score, sav_ax.score, act_score)
    overall = round(_clamp(0.82 * weighted_mean + 0.18 * min_core, 0.0, 100.0), 2)

    floor_failures: List[str] = []
    ceiling_breakouts: List[str] = []
    for ax_name, (sc, _) in axis_scores.items():
        if sc < 25.0:
            floor_failures.append(f"{ax_name}: score {sc:.1f} < 25 (RED_FLOOR)")
        elif sc > 85.0:
            ceiling_breakouts.append(f"{ax_name}: score {sc:.1f} > 85 (RED_CEILING)")

    extreme_dpr = routine > max(200.0, 1.34 * bm.mean_hp)
    extreme_eco = float(eco_ax.metrics["wealth_multiplier"]) > 4.0 and out.gp_burn_pct_of_loot <= 35.0
    max_axis = max(sc for sc, _ in axis_scores.values())

    if floor_failures and (ceiling_breakouts or max_axis >= 75.0):
        band = "SKEWED_SPECIALIST"
    elif floor_failures or overall < 40.0:
        band = "UNDERPOWERED_TRAP"
    elif len(ceiling_breakouts) >= 2 or overall > 84.0 or extreme_dpr or extreme_eco:
        band = "COMICALLY_OP_OUTLIER"
    elif overall > 72.0 or len(ceiling_breakouts) == 1:
        band = "HIGH_OP_BORDERLINE"
    else:
        band = "HEALTHY_TABLE_VIABLE"

    return {
        "overall_power_index": overall,
        "balance_band": band,
        "offense_score": off_score,
        "defense_score": def_ax.score,
        "save_score": sav_ax.score,
        "action_sustainability_score": act_score,
        "economy_score": eco_score,
        "versatility_score": vrs_ax.score,
        "floor_failures": floor_failures,
        "ceiling_breakouts": ceiling_breakouts,
    }


def classify_endurance_archetype(
    short_out: RegimeSimulationOutcome,
    normal_out: RegimeSimulationOutcome,
    grueling_out: RegimeSimulationOutcome,
) -> Tuple[str, bool, bool, float, float, str]:
    """Classify build endurance curve across Short -> Normal -> Grueling adventuring days."""
    s_idx = float(short_out.power_index or 0.0)
    n_idx = float(normal_out.power_index or 0.0)
    g_idx = float(grueling_out.power_index or 0.0)
    volatility = round(s_idx - g_idx, 2)

    dpr_collapse_pct = (
        round(100.0 * max(0.0, 1.0 - (grueling_out.effective_dpr / short_out.effective_dpr)), 1)
        if short_out.effective_dpr > 1.0
        else 0.0
    )

    is_gold_bleed = (
        normal_out.gp_burn_pct_of_loot > 35.0
        or grueling_out.gp_burn_pct_of_loot > 35.0
        or grueling_out.exhausted_carried_stock
    )
    is_fifteen_min_nova = (
        volatility >= 14.0
        or (dpr_collapse_pct >= 55.0 and grueling_out.encounters_dry_of_primary >= 4.0)
        or grueling_out.encounters_dry_of_primary >= 5.0
    )

    if is_gold_bleed and is_fifteen_min_nova:
        archetype = "GOLD_BLEED_BURNER"
        diagnosis = (
            f"Dual failure: burns {grueling_out.gp_burn_pct_of_loot:.1f}% of encounter loot on one-shot consumables "
            f"and drops {volatility:.1f} pts ({dpr_collapse_pct:.0f}% DPR collapse) from Short ({s_idx:.1f}) to Grueling ({g_idx:.1f})."
        )
    elif is_gold_bleed:
        archetype = "GOLD_BLEED_BURNER"
        diagnosis = (
            f"Unsustainable campaign gold burn: spends {max(normal_out.gp_burn_pct_of_loot, grueling_out.gp_burn_pct_of_loot):.1f}% "
            f"of expected CR-L PC encounter loot on single-use consumables."
        )
    elif is_fifteen_min_nova:
        archetype = "FIFTEEN_MINUTE_NOVA"
        diagnosis = (
            f"15-minute adventuring day spike: scores {s_idx:.1f} ({short_out.balance_band}) in Short Day (6 rds) "
            f"but drops {volatility:.1f} pts to {g_idx:.1f} ({grueling_out.balance_band}) in Grueling Crawl "
            f"({dpr_collapse_pct:.0f}% DPR collapse, {grueling_out.encounters_dry_of_primary:.1f}/8 encounters dry)."
        )
    elif volatility >= 6.0 or dpr_collapse_pct >= 20.0:
        archetype = "MODERATE_ATTRITION"
        diagnosis = (
            f"Gradual daily attrition: Short {s_idx:.1f} -> Normal {n_idx:.1f} -> Grueling {g_idx:.1f} "
            f"(-{volatility:.1f} pts across 32 rounds as short buffs or spell slots thin out)."
        )
    else:
        archetype = "ALL_DAY_WORKHORSE"
        diagnosis = (
            f"Flat all-day endurance curve: Short {s_idx:.1f} -> Normal {n_idx:.1f} -> Grueling {g_idx:.1f} "
            f"(only {volatility:.1f} pt drop across 32 rounds, {grueling_out.gp_burn_pct_of_loot:.1f}% loot burn)."
        )

    return archetype, is_gold_bleed, is_fifteen_min_nova, volatility, dpr_collapse_pct, diagnosis


def evaluate_profile_across_regimes(
    *,
    base_profile: Any,
    spec: ResourceEnduranceSpec,
    bm: Any,
) -> MultiRegimeAudit:
    """Run Short Day, Normal Day, and Grueling Crawl regimes and score each with strict conservation."""
    outcomes: Dict[str, RegimeSimulationOutcome] = {}
    for regime in ADVENTURING_DAY_REGIMES:
        out = simulate_regime(
            level=base_profile.level,
            base_ac=base_profile.ac,
            base_miss_chance=base_profile.miss_chance,
            spec=spec,
            regime=regime,
        )
        scored = score_regime_outcome(base_profile, out, bm)
        out.power_index = scored["overall_power_index"]
        out.balance_band = scored["balance_band"]
        out.offense_score = scored["offense_score"]
        out.defense_score = scored["defense_score"]
        out.save_score = scored["save_score"]
        out.action_sustainability_score = scored["action_sustainability_score"]
        out.economy_score = scored["economy_score"]
        out.versatility_score = scored["versatility_score"]
        out.floor_failures = scored["floor_failures"]
        out.ceiling_breakouts = scored["ceiling_breakouts"]
        outcomes[regime.regime_id] = out

    short_o = outcomes["short_day"]
    normal_o = outcomes["normal_day"]
    grueling_o = outcomes["grueling_crawl"]

    archetype, is_gold_bleed, is_nova, vol, collapse, diag = classify_endurance_archetype(
        short_o, normal_o, grueling_o
    )
    return MultiRegimeAudit(
        build_id=base_profile.build_id,
        name=base_profile.name,
        level=base_profile.level,
        ruleset=base_profile.ruleset,
        short_day=short_o,
        normal_day=normal_o,
        grueling_crawl=grueling_o,
        regime_volatility=vol,
        dpr_collapse_pct=collapse,
        endurance_archetype=archetype,
        is_gold_bleed_burner=is_gold_bleed,
        is_fifteen_minute_nova=is_nova,
        gm_pacing_diagnosis=diag,
    )


# ============================================================================
# 5. Standalone Preview CLI
# ============================================================================

def _run_standalone_preview() -> None:
    from pf1_sys.build_value_function import (
        BuildCombatProfile,
        load_cr_benchmark,
        profile_from_inventory_entry,
    )

    bm12 = load_cr_benchmark(12)
    audits: List[MultiRegimeAudit] = []

    for path in sorted(BUILDS_DIR.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        prof = profile_from_inventory_entry(entry)
        bm = load_cr_benchmark(prof.level)
        rspec = prof.resource_spec or resource_spec_from_inventory_entry(
            entry,
            cr_mean_ac=bm.mean_ac,
            cr_mean_touch_ac=bm.mean_touch_ac,
            full_tempo_dpr=prof.expected_dpr_vs_ac,
            nova_dpr=prof.nova_dpr,
            control_lockdown=prof.control_lockdown_rate,
            miss_chance=prof.miss_chance,
        )
        audits.append(evaluate_profile_across_regimes(base_profile=prof, spec=rspec, bm=bm))

    # Synthetic Anchor: Pure One-Shot Potion Spammer (NO Alchemical Allocation!)
    spam_prof = BuildCombatProfile(
        build_id="CALIB_ONE_SHOT_POTION_BURNER",
        name="Synthetic Anchor: One-Shot Potion Spammer (No Alchemical Allocation)",
        level=12,
        ruleset="paizo_1pp",
        expected_dpr_vs_ac=115.0,
        nova_dpr=140.0,
        hp=95.0,
        ac=34,
        touch_ac=15,
        flat_footed_ac=28,
        miss_chance=0.50,
        fort=14,
        ref=13,
        will=11,
        initiative=8,
        actions_per_round_equiv=2.9,
        sustainable_rounds_per_day=12.0,
        wbl_spent_gp=108000.0,
        wbl_cap_gp=108000.0,
        effective_market_value_gp=108000.0,
        consumable_share_pct=65.0,
    )
    spam_spec = ResourceEnduranceSpec(
        offense_pool_kind="consumable_martial",
        full_tempo_dpr=115.0,
        nova_dpr=140.0,
        fallback_dpr=38.0,
        haste_rounds_per_day=10.0,
        haste_dpr_bonus_fraction=0.25,
        hour_buff_duration_hours=2.0,
        hour_buff_daily_charges=1.0,
        hour_buff_dpr_fraction=0.30,
        hour_buff_ac_bonus=6.0,
        encounter_ac_free_charges=0.0,
        encounter_ac_paid_charges=4.0,
        encounter_ac_bonus=4.0,
        encounter_ac_paid_gp=300.0,
        miss_chance_peak=0.50,
        miss_chance_free_rounds=0.0,
        miss_chance_paid_potions=3.0,
        miss_chance_rounds_per_potion=5.0,
        miss_chance_potion_gp=750.0,
        mandatory_gp_burn_per_encounter=1250.0,
        carried_consumable_pool_gp=9000.0,
        buff_dependent_fraction=0.80,
        amf_resilient=False,
    )
    audits.append(evaluate_profile_across_regimes(base_profile=spam_prof, spec=spam_spec, bm=bm12))

    print(
        f"3-Regime Adventuring Day Stress Audit (CR 12 loot/PC = {per_pc_encounter_treasure_gp(12):,.0f} gp/enc, "
        f"n={bm12.creature_count} Artemis creatures)"
    )
    print("-" * 160)
    print(
        f"{'Build ID':<42} | {'Short (6r)':<22} | {'Normal (16r)':<22} | {'Grueling (32r)':<22} | "
        f"{'Vol':>5} {'DPR%':>5} {'Burn%':>5} | {'Archetype':<19}"
    )
    print("-" * 160)
    for a in audits:
        s_str = f"{a.short_day.power_index:>4.1f} {a.short_day.effective_dpr:>5.1f}d AC{a.short_day.effective_ac:>2} {int(a.short_day.effective_miss_chance*100):>2}%"
        n_str = f"{a.normal_day.power_index:>4.1f} {a.normal_day.effective_dpr:>5.1f}d AC{a.normal_day.effective_ac:>2} {int(a.normal_day.effective_miss_chance*100):>2}%"
        g_str = f"{a.grueling_crawl.power_index:>4.1f} {a.grueling_crawl.effective_dpr:>5.1f}d AC{a.grueling_crawl.effective_ac:>2} {int(a.grueling_crawl.effective_miss_chance*100):>2}%"
        print(
            f"{a.build_id:<42} | {s_str:<22} | {n_str:<22} | {g_str:<22} | "
            f"{a.regime_volatility:>+5.1f} {a.dpr_collapse_pct:>4.0f}% {a.grueling_crawl.gp_burn_pct_of_loot:>4.0f}% | "
            f"{a.endurance_archetype:<19}"
        )
        print(
            f"    Bands: Short={a.short_day.balance_band} | Normal={a.normal_day.balance_band} | "
            f"Grueling={a.grueling_crawl.balance_band} | DryEnc(Crawl)={a.grueling_crawl.encounters_dry_of_primary:.1f}/8"
        )
    print("-" * 160)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(
        json.dumps(
            {
                "schema_version": "1.0.0",
                "original_book_verified": False,
                "regimes": [asdict(r) for r in ADVENTURING_DAY_REGIMES],
                "audits": [a.to_dict() for a in audits],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    _run_standalone_preview()
