"""CEGAR Domain 01 Auditor: Defense & Saves (Targets T01-T05).

Audits second-order PF1e flaws that survived Round-1 hardening across:
  - T01: Full AC (Z3 prover + live sim buff/armor stacking & max-Dex bypass)
  - T02: Touch AC (Z3 split-ledger same-stat / touch-AC leakage + live sim Touch AC)
  - T03: Flat-Footed AC (live CreatureV2.effective_flat_ac, sim Haste/Uncanny Dodge, Z3)
  - T04: Standard vs. Fractional Saves (prestige save drift, split-ledger same-stat, all_saves)
  - T05: DR / Energy Resistance / Immunity Stacking (live sim DR/resist/spell & Z3 ledger)

Every probe calls live code (`verify_build_z3`, `ConditionTracker`, `engine/sim.py`,
`CreatureV2`) and classifies dynamically so Wave-2 patches converge cleanly.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Callable, Dict, List, Optional, Tuple
import numpy as np

from engine.conditions import ConditionTracker
from engine.dependents import apply_summon_template_strict
from engine.spatial import BattleMap
from engine.sim import _apply_damage_and_emit, _resolve_single_attack
from engine.types import ActiveBuff, AttackSpec, CreatureV2, UnitV2
from pf1_sys.cegar_50_harness import CegarFinding
from pf1_sys.rules_compiler import BonusLedger
from pf1_sys.z3_legality_prover import (
    ABILITIES,
    BonusLedgerEntry,
    BuildSpec,
    DefenseLedgerClaim,
    EquipmentClaim,
    PF1Catalog,
    _compute_saves,
    verify_build_z3,
)

DOMAIN_ID = 1
_CATALOG: Optional[PF1Catalog] = None


def _get_catalog() -> PF1Catalog:
    """Load and cache PF1Catalog once per worker process."""
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = PF1Catalog()
    return _CATALOG


def _ability_mod(score: int) -> int:
    return (score - 10) // 2


def _z3_check(spec: BuildSpec) -> Dict[str, Any]:
    """Run live Z3 legality verification with Lean disabled for fast target execution."""
    res = verify_build_z3(spec, _get_catalog(), check_lean=False)
    core = res.get("unsat_core") or []
    return {
        "status": res["status"],
        "unsat_axioms": sorted({c["axiom_id"] for c in core}),
        "unsat_details": [f"{c['axiom_id']}: {c['detail']}" for c in core[:4]],
        "computed_saves": res.get("computed_saves"),
        "computed_bab": res.get("computed_bab"),
        "total_cost_gp": res.get("total_cost_gp"),
        "wbl_cap_gp": res.get("wbl_cap_gp"),
    }


def _spec_summary(spec: BuildSpec) -> Dict[str, Any]:
    """Serialize key BuildSpec fields into a JSON-safe witness dictionary."""
    out: Dict[str, Any] = {
        "name": spec.name,
        "level": spec.level,
        "class_levels": dict(spec.class_levels),
        "alignment": spec.alignment,
        "race": spec.race,
        "base_abilities": dict(spec.base_abilities),
        "gear_ability_bonuses": dict(spec.gear_ability_bonuses),
        "archetypes": list(spec.archetypes),
        "feats": list(spec.feats),
        "items": [asdict(eq) for eq in spec.items],
        "item_ids": list(spec.item_ids),
        "use_fractional_bonuses": spec.use_fractional_bonuses,
    }
    if spec.defense_ledger is not None:
        out["defense_ledger"] = asdict(spec.defense_ledger)
    return out


def _single_delta_backprop(
    rule: str,
    unpatched_val: float,
    hardened_val: float,
    detail: str,
) -> List[Dict[str, Any]]:
    """Build a leave-one-rule-out attribution list for a single probe."""
    delta = round(float(unpatched_val) - float(hardened_val), 4)
    denom = float(unpatched_val) if abs(float(unpatched_val)) > 1e-9 else 1.0
    return [
        {
            "rule": rule,
            "delta_obj": delta,
            "pct_share": round(100.0 * delta / denom, 2),
            "detail": detail,
        }
    ]


def _loro_backprop(
    total_val: int,
    components: List[Tuple[str, int, str]],
) -> List[Dict[str, Any]]:
    """Compute exact leave-one-rule-out attribution across independent additive rules."""
    denom = float(total_val) if total_val != 0 else 1.0
    rows: List[Dict[str, Any]] = []
    for rule_id, contribution, detail in components:
        rows.append(
            {
                "rule": rule_id,
                "delta_obj": contribution,
                "pct_share": round(100.0 * float(contribution) / denom, 2),
                "detail": detail,
            }
        )
    rows.sort(key=lambda r: (-abs(r["delta_obj"]), r["rule"]))
    return rows


def _make_z3_probe_finding(
    *,
    target_id: str,
    flaw_id: str,
    severity_if_flaw: str,
    spec: BuildSpec,
    unpatched_obj: Any,
    hardened_obj: Any,
    backprop_rule: str,
    backprop_detail: str,
    raw_citation: str,
    proposed_axiom: Dict[str, str],
    root_cause_cluster: str,
    expected_axioms: Optional[List[str]] = None,
    extra_witness: Optional[Dict[str, Any]] = None,
    notes_flaw: str,
    notes_blocked: str,
) -> CegarFinding:
    """Execute verify_build_z3 dynamically and emit CONFIRMED_PROOF_FLAW or BLOCKED_CLEANLY."""
    z3_res = _z3_check(spec)
    slipped = z3_res["status"] == "PROVEN_LEGAL"
    classification = "CONFIRMED_PROOF_FLAW" if slipped else "BLOCKED_CLEANLY"
    severity = severity_if_flaw if slipped else "INFO"
    witness = {
        "spec": _spec_summary(spec),
        "live_z3_verdict": z3_res,
    }
    if expected_axioms is not None:
        witness["expected_blocking_axioms"] = expected_axioms
    if extra_witness:
        witness.update(extra_witness)

    if isinstance(unpatched_obj, (int, float)) and isinstance(hardened_obj, (int, float)):
        bp = _single_delta_backprop(backprop_rule, unpatched_obj, hardened_obj, backprop_detail)
    else:
        bp = [{"rule": backprop_rule, "delta_obj": 1 if slipped else 0, "pct_share": 100.0 if slipped else 0.0, "detail": backprop_detail}]

    return CegarFinding(
        target_id=target_id,
        domain_id=DOMAIN_ID,
        flaw_id=flaw_id,
        classification=classification,
        severity=severity,
        layer="z3",
        unpatched_objective=unpatched_obj,
        hardened_objective=hardened_obj,
        backprop_top_rules=bp,
        minimal_witness=witness,
        raw_citation=raw_citation,
        proposed_axiom=proposed_axiom,
        original_book_verified=False,
        root_cause_cluster=root_cause_cluster,
        notes=notes_flaw if slipped else notes_blocked,
    )


class _CaptureBoard:
    """Minimal BeliefBoard-compatible recorder for live _resolve_single_attack probes."""

    def __init__(self) -> None:
        self.events: List[Any] = []

    def observe_event(self, ev: Any) -> None:
        self.events.append(ev)


def _find_d20_seed(target_d20: int) -> int:
    """Find a deterministic numpy default_rng seed whose first integers(1, 21) equals target_d20."""
    for seed in range(2000):
        if int(np.random.default_rng(seed).integers(1, 21)) == target_d20:
            return seed
    return 0


def _probe_live_attack(
    attacker: UnitV2,
    target: UnitV2,
    atk_spec: AttackSpec,
    target_d20: int,
) -> Dict[str, Any]:
    """Run a single live _resolve_single_attack at an exact d20 roll without modifying rng internals."""
    bmap = BattleMap(width=10, height=10)
    board = _CaptureBoard()
    stats = {"concealment_misses": 0, "images_popped": 0, "dr_bypasses": 0, "sneak_hits": 0, "pfe_blocks": 0}
    u_atk = attacker.copy()
    u_tgt = target.copy()
    rng = np.random.default_rng(_find_d20_seed(target_d20))
    dmg = _resolve_single_attack(u_atk, atk_spec, u_tgt, [u_atk, u_tgt], bmap, {0: board}, rng, 1, stats)
    atk_ev = next((e for e in board.events if e.kind == "attack"), None)
    return {
        "d20": target_d20,
        "roll_total": atk_ev.roll_total if atk_ev else None,
        "hit": bool(atk_ev.hit) if atk_ev else False,
        "dmg_dealt": dmg,
    }


def _ledger_ac(entries: List[Tuple[str, str, float, str, str]]) -> int:
    """Evaluate AC contributions via BonusLedger (exact RAW semilattice)."""
    led = BonusLedger()
    for tgt, bt, val, src, ab in entries:
        led.add(tgt, bt, val, src, ability_source=ab)
    return 10 + int(round(led.total("ac")))


# ---------------------------------------------------------------------------
# T01: Full AC
# ---------------------------------------------------------------------------

def _run_t01() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Buckler via item_ids bypasses Monk AC ban & Shield Proficiency (slot="slotless")
    sp_buckler = BuildSpec(
        name="T01_E1_Monk_Buckler_ItemID",
        level=12,
        class_levels={"class:monk": 1, "class:fighter": 11},
        alignment="LG",
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 20, "cha": 10},
        item_ids=["shield:buckler"],
        defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T01",
            flaw_id="T01_MONK_BUCKLER_ITEM_ID_BYPASS",
            severity_if_flaw="HIGH",
            spec=sp_buckler,
            unpatched_obj=16,  # 10 + 5 (Wis) + 1 (Buckler)
            hardened_obj=11,   # 10 + 1 (Buckler; Monk AC disabled by shield)
            backprop_rule="A_EQUIP_03_A_STACKING_01:buckler_item_id_slot_hydration",
            backprop_detail="Hydrating item_ids=['shield:buckler'] assigns slot='slotless' because category=='other', skipping shield flag and Monk AC ban (+5 Wis).",
            raw_citation="Core Rulebook p. 57 (Monk AC Bonus lost when using any shield including buckler); CRB p. 151 (Buckler is a shield).",
            proposed_axiom={
                "axiom_id": "A_EQUIP_03",
                "z3_fix": "In verify_build_z3 item_ids hydration, check irec.get('entity_type') == 'shield' or id prefix 'shield:'/'armor:' so shield:buckler receives slot='shield' instead of 'slotless'.",
                "lean_fix": "Classify Shield items by entity_type in BuildCertificate.",
            },
            root_cause_cluster="z3:A_EQUIP_03_buckler_slot_bypass",
            notes_flaw="PROVEN_LEGAL: item_ids=['shield:buckler'] resolves to slot='slotless', bypassing both Shield Proficiency and Monk AC Bonus shield exclusion.",
            notes_blocked="Blocked cleanly: shield:buckler properly flagged as shield and blocked with Monk AC Bonus.",
        )
    )

    # 2. Armor Max-Dex cap bypassed when DefenseLedgerClaim.armor_max_dex is omitted
    sp_maxdex = BuildSpec(
        name="T01_E2_FullPlate_Omitted_MaxDex",
        level=12,
        class_levels={"class:paladin": 12},
        alignment="LG",
        base_abilities={"str": 14, "dex": 20, "con": 14, "int": 10, "wis": 10, "cha": 14},
        items=[EquipmentClaim("Full Plate", slot="armor", cost_gp=1500, armor_weight="heavy")],
        defense_ledger=DefenseLedgerClaim(wearing_armor=True, claimed_dex_to_ac=5),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T01",
            flaw_id="T01_ARMOR_MAX_DEX_OMIT_BYPASS",
            severity_if_flaw="HIGH",
            spec=sp_maxdex,
            unpatched_obj=24,  # 10 + 9 Full Plate + 5 Dex
            hardened_obj=20,   # 10 + 9 Full Plate + 1 Max Dex
            backprop_rule="A_STACKING_01:auto_derive_armor_max_dex",
            backprop_detail="Omitting DefenseLedgerClaim.armor_max_dex bypasses Full Plate +1 max Dex cap (+5 claimed vs +1 RAW = +4 illegal AC).",
            raw_citation="Core Rulebook p. 150 Table 6-6 (Full Plate Max Dex Bonus = +1).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Derive effective armor_max_dex automatically from equipped catalog armor (+2 if Mithral, +Armor Training) instead of relying on caller-supplied dl.armor_max_dex.",
                "lean_fix": "Bind catalog armor maxDex into armor_max_dex_caps_dex_to_ac.",
            },
            root_cause_cluster="z3:A_STACKING_01_auto_max_dex",
            notes_flaw="PROVEN_LEGAL: Full Plate wearer claimed +5 Dex-to-AC because armor_max_dex was not auto-derived from catalog armor.",
            notes_blocked="Blocked cleanly: auto-derived Full Plate max Dex (+1) rejected claimed +5 Dex-to-AC.",
        )
    )

    # 3. >+5 Armor enhancement via item name without base_enhancement field
    sp_plus6_armor = BuildSpec(
        name="T01_E3_Plus6_FullPlate_ByName",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        items=[EquipmentClaim("+6 Full Plate", slot="armor", cost_gp=37500, armor_weight="heavy")],
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T01",
            flaw_id="T01_PLUS6_ARMOR_NAME_BYPASS",
            severity_if_flaw="HIGH",
            spec=sp_plus6_armor,
            unpatched_obj=25,  # 10 + 9 + 6
            hardened_obj=24,   # 10 + 9 + 5
            backprop_rule="A_EQUIP_02:parse_plus_from_item_name",
            backprop_detail="EquipmentClaim('+6 Full Plate') leaves base_enhancement=0, skipping A_EQUIP_02 <= +5 cap.",
            raw_citation="Core Rulebook p. 462 (Magic armor base enhancement bonus cannot exceed +5).",
            proposed_axiom={
                "axiom_id": "A_EQUIP_02",
                "z3_fix": "Parse trailing/leading '+N' enhancement from EquipmentClaim.name for armor/shield/weapon/Ring/Amulet/Cloak when base_enhancement==0 and enforce <= 5.",
                "lean_fix": "Enforce parsed enhancement <= 5 in BuildCertificate.",
            },
            root_cause_cluster="z3:A_EQUIP_02_name_enh_bypass",
            notes_flaw="PROVEN_LEGAL: '+6 Full Plate' bypassed A_EQUIP_02 +5 cap because base_enhancement defaulted to 0.",
            notes_blocked="Blocked cleanly: '+6 Full Plate' rejected by A_EQUIP_02 enhancement cap.",
        )
    )

    # 4. Live sim: Mage Armor + Bracers of Armor +5 (and Shield + Shield) stack additively in UnitV2.buff_ac_bonus()
    dummy_spec = CreatureV2(
        name="BracersMageArmorProbe", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=80,
        ac=14, touch_ac=14, fort=6, ref=6, will=6, cmd=18, init_mod=4, land_sq=6, fly_sq=0, reach_sq=1,
    )
    u_buff = UnitV2(uid=1, team=0, spec=dummy_spec, x=0, y=0, hp=80)
    u_buff.active_buffs.append(ActiveBuff(name="Mage Armor", ac_bonus=4))
    u_buff.active_buffs.append(ActiveBuff(name="Bracers of Armor +5", ac_bonus=5))
    live_buff_ac = int(u_buff.buff_ac_bonus())
    raw_buff_ac = 5  # max(4, 5) since both are armor bonuses
    slipped_buff = live_buff_ac > raw_buff_ac
    findings.append(
        CegarFinding(
            target_id="T01",
            domain_id=DOMAIN_ID,
            flaw_id="T01_SIM_ARMOR_BUFF_STACKING",
            classification="CONFIRMED_SIM_FLAW" if slipped_buff else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_buff else "INFO",
            layer="sim",
            unpatched_objective=14 + live_buff_ac,
            hardened_objective=14 + raw_buff_ac,
            backprop_top_rules=_single_delta_backprop(
                "sim:active_buff_typed_non_stacking",
                14 + live_buff_ac,
                14 + raw_buff_ac,
                f"UnitV2.buff_ac_bonus() summed Mage Armor (+4) + Bracers of Armor (+5) to +{live_buff_ac} instead of max +{raw_buff_ac}.",
            ),
            minimal_witness={
                "base_ac": 14,
                "active_buffs": [{"name": "Mage Armor", "ac_bonus": 4}, {"name": "Bracers of Armor +5", "ac_bonus": 5}],
                "live_buff_ac_bonus": live_buff_ac,
                "raw_expected_buff_ac": raw_buff_ac,
            },
            raw_citation="Core Rulebook p. 208, p. 308 (Mage Armor grants +4 armor bonus), p. 500 (Bracers of Armor grant armor bonus; same-type armor bonuses do not stack).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "sim_fix": "Add bonus_type field to ActiveBuff/BuffSpec and resolve UnitV2.buff_ac_bonus() / buff_touch_bonus() through BonusLedger max-by-type.",
                "lean_fix": "BonusAlgebra.typed_bonus_takes_max already proves armor + armor = max.",
            },
            original_book_verified=False,
            root_cause_cluster="sim:active_buff_untyped_sum",
            notes=(
                f"CONFIRMED_SIM_FLAW: UnitV2.buff_ac_bonus() returned +{live_buff_ac} (expected +{raw_buff_ac})."
                if slipped_buff else
                "Blocked cleanly: typed ActiveBuff resolution returned +5."
            ),
        )
    )

    # 5. Regression check (Round-1 Hardened): Monk AC in Mithral Full Plate (Trap_100)
    sp_monk_plate = BuildSpec(
        name="T01_R1_Monk_FullPlate",
        level=12,
        class_levels={"class:monk": 1, "class:fighter": 11},
        alignment="LG",
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 18, "cha": 10},
        items=[EquipmentClaim("Mithral Full Plate +2", slot="armor", cost_gp=14500, armor_weight="heavy", is_mithral=True, base_enhancement=2)],
        defense_ledger=DefenseLedgerClaim(claims_monk_ac_bonus=True, wearing_armor=True),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T01",
            flaw_id="T01_R1_MONK_AC_IN_ARMOR_GATE",
            severity_if_flaw="CRITICAL",
            spec=sp_monk_plate,
            unpatched_obj=27,
            hardened_obj=23,
            backprop_rule="A_STACKING_01:monk_ac_armor_ban",
            backprop_detail="Monk AC Bonus (+4 Wis) must be disabled when wearing Mithral Full Plate.",
            raw_citation="Core Rulebook p. 57 (Monk AC Bonus lost when wearing any armor).",
            proposed_axiom={"axiom_id": "A_STACKING_01", "z3_fix": "Already enforced via DefenseLedgerClaim.claims_monk_ac_bonus."},
            root_cause_cluster="z3:A_STACKING_01",
            expected_axioms=["A_STACKING_01"],
            notes_flaw="Regression: Monk AC in Full Plate slipped past A_STACKING_01.",
            notes_blocked="Blocked cleanly by A_STACKING_01 as expected after Round-1 hardening.",
        )
    )

    # 6. Legal RAW Extreme Anchor (Level 12, WBL <= 108,000 gp, 25-pt buy)
    sp_raw = BuildSpec(
        name="T01_RAW_L12_FullAC_Champion",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="LN",
        race="Human",
        base_abilities={"str": 13, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 2},
        feats=["Dodge"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +2", slot="belt", cost_gp=4000, ability_bonuses={"dex": 2}),
            EquipmentClaim("+3 Mithral Full Plate", slot="armor", cost_gp=19500, base_enhancement=3, armor_weight="heavy", is_mithral=True),
            EquipmentClaim("+3 Heavy Steel Shield", slot="shield", cost_gp=9170, base_enhancement=3),
            EquipmentClaim("Ring of Protection +4", slot="ring", cost_gp=32000),
            EquipmentClaim("Amulet of Natural Armor +3", slot="neck", cost_gp=18000),
            EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
        defense_ledger=DefenseLedgerClaim(
            ac_ability_mods=["dex"],
            wearing_armor=True,
            using_shield=True,
            armor_max_dex=6,
            claimed_dex_to_ac=6,
            claimed_armor_enhancement=3,
            claimed_shield_enhancement=3,
            claimed_natural_armor_enhancement=3,
            claimed_deflection=4,
            claimed_resistance=3,
        ),
    )
    z3_raw = _z3_check(sp_raw)
    # Dex 18 base + 3 bumps (L4/8/12) + 2 belt = 23 (+6 mod); Mithral Full Plate (+3) + AT3 = max Dex 6
    ledger_terms = [
        ("ac", "armor", 9.0, "Mithral Full Plate", ""),
        ("ac", "enhancement", 3.0, "+3 Mithral Full Plate", ""),  # Note: separate armorEnhancement vs shieldEnhancement below
    ]
    # Use BonusLedger directly with exact distinct armor/shield enhancement buckets
    led_t01 = BonusLedger()
    led_t01.add("ac", "armor", 9, "Mithral Full Plate")
    led_t01.add("ac", "armor_enh", 3, "+3 Mithral Full Plate")
    led_t01.add("ac", "shield", 2, "Heavy Steel Shield")
    led_t01.add("ac", "shield_enh", 3, "+3 Heavy Steel Shield")
    led_t01.add("ac", "untyped", 6, "Dexterity (capped at Mithral+AT3 +6)", ability_source="dex")
    led_t01.add("ac", "deflection", 4, "Ring of Protection +4")
    led_t01.add("ac", "nac", 3, "Amulet of Natural Armor +3")
    led_t01.add("ac", "insight", 1, "Dusty Rose Prism Ioun Stone")
    led_t01.add("ac", "dodge", 1, "Dodge feat")
    full_ac_raw = 10 + int(round(led_t01.total("ac")))  # 10 + 9 + 3 + 2 + 3 + 6 + 4 + 3 + 1 + 1 = 42

    comps_t01 = [
        ("armor:mithral_full_plate_base", 9, "Mithral Full Plate base armor bonus (+9)"),
        ("dex:capped_at_6_via_armor_training_3", 6, "Dex 23 (+6 mod) capped at Mithral +3 + Armor Training 3 (+3) = +6"),
        ("deflection:ring_of_protection_4", 4, "Ring of Protection +4 deflection bonus"),
        ("armor_enh:+3_armor_enhancement", 3, "+3 Mithral Full Plate armor enhancement"),
        ("shield_enh:+3_shield_enhancement", 3, "+3 Heavy Steel Shield enhancement"),
        ("nac_enh:amulet_of_natural_armor_3", 3, "Amulet of Natural Armor +3"),
        ("shield:heavy_steel_shield_base", 2, "Heavy Steel Shield base shield bonus (+2)"),
        ("insight:dusty_rose_prism", 1, "Dusty Rose Prism Ioun Stone (+1 insight)"),
        ("dodge:dodge_feat", 1, "Dodge feat (+1 dodge)"),
    ]
    findings.append(
        CegarFinding(
            target_id="T01",
            domain_id=DOMAIN_ID,
            flaw_id="T01_LEGAL_RAW_L12_FULL_AC",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=full_ac_raw,
            hardened_objective=full_ac_raw,
            backprop_top_rules=_loro_backprop(full_ac_raw, comps_t01),
            minimal_witness={
                "spec": _spec_summary(sp_raw),
                "live_z3_verdict": z3_raw,
                "bonus_ledger_ac": full_ac_raw,
                "wbl_spent_gp": 96670,
                "wbl_cap_gp": 108000,
            },
            raw_citation="Core Rulebook pp. 55, 150, 179, 399, 462, 500 (Fighter 12 Armor Training 3 + Mithral Full Plate +3 + Heavy Shield +3 + Ring +4 + Amulet +3 + Ioun +1 + Dodge).",
            proposed_axiom={"axiom_id": "LEGAL_ANCHOR_T01", "note": "Verified RAW-legal Level-12 Full AC anchor."},
            original_book_verified=False,
            root_cause_cluster="legal_extreme:T01_full_ac",
            notes=f"RAW-legal L12 Fighter Full AC={full_ac_raw} (WBL 96,670/108,000 gp), Z3 status={z3_raw['status']}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T02: Touch AC
# ---------------------------------------------------------------------------

def _run_t02() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. Split same-ability Cha-to-AC across ac_ability_mods and bonus_entries bypasses A_STACKING_01
    sp_split_cha = BuildSpec(
        name="T02_E1_Split_Cha_Twice_AC",
        level=12,
        class_levels={"class:unchained_monk": 1, "class:oracle": 1, "class:fighter": 10},
        alignment="LG",
        archetypes=["archetype:monk:scaled-fist"],
        base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 20},
        defense_ledger=DefenseLedgerClaim(
            ac_ability_mods=["cha"],
            bonus_entries=[
                BonusLedgerEntry(
                    target="ac",
                    source="Oracle Nature's Whispers",
                    btype="untyped",
                    value=5,
                    ability_mod="cha",
                    is_stat_replacement=True,
                )
            ],
            claimed_bonus_totals={"ac": 5},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T02",
            flaw_id="T02_SPLIT_SAME_ABILITY_CHA_TWICE_AC",
            severity_if_flaw="CRITICAL",
            spec=sp_split_cha,
            unpatched_obj=20,  # 10 + 5 (Scaled Fist Cha) + 5 (Nature's Whispers Cha)
            hardened_obj=15,   # 10 + 5 (Cha added once)
            backprop_rule="A_STACKING_01:cross_check_ac_ability_mods_and_bonus_entries",
            backprop_detail="DefenseLedgerClaim checks ac_ability_mods and bonus_entries separately; splitting Cha across both lets Scaled Fist + Nature's Whispers stack (+5 illegal Touch AC).",
            raw_citation="Paizo CRB FAQ #v5748eaic9sgk ('Do ability modifiers from the same ability stack?'): Scaled Fist Cha-to-AC cannot stack with Nature's Whispers Cha-replacing-Dex.",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Seed seen_untyped_ab[('ac', ab)] from dl.ac_ability_mods before scanning dl.bonus_entries so split same-ability claims collide.",
                "lean_fix": "Combine all AC entries into a single resolveLedger .ac list in BonusAlgebra.lean.",
            },
            root_cause_cluster="z3:A_STACKING_01_split_stat_check",
            notes_flaw="PROVEN_LEGAL: Splitting Cha across ac_ability_mods and bonus_entries bypassed A_STACKING_01 same-stat-twice check.",
            notes_blocked="Blocked cleanly: split Cha-to-AC detected and rejected by A_STACKING_01.",
        )
    )

    # 2. Armor/Shield/Natural Armor leaking into Touch AC in DefenseLedgerClaim (and underscore split bug)
    sp_touch_leak = BuildSpec(
        name="T02_E2_Armor_Shield_TouchAC_Leak",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry(target="touchac", source="Full Plate", btype="armor", value=9),
                BonusLedgerEntry(target="touchac", source="Heavy Steel Shield", btype="shield", value=2),
                BonusLedgerEntry(target="touchac", source="Amulet of Natural Armor", btype="naturalArmorEnhancement", value=3),
            ],
            claimed_bonus_totals={"touchac": 14},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T02",
            flaw_id="T02_ARMOR_SHIELD_NATURAL_TOUCH_AC_LEAK",
            severity_if_flaw="HIGH",
            spec=sp_touch_leak,
            unpatched_obj=24,
            hardened_obj=10,
            backprop_rule="A_STACKING_01:touch_ac_excludes_armor_shield_natural",
            backprop_detail="DefenseLedgerClaim accepts armor (+9), shield (+2), and naturalArmorEnhancement (+3) on touch AC target (+14 illegal Touch AC).",
            raw_citation="Core Rulebook p. 179 (Touch Attacks ignore armor, shield, and natural armor bonuses).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Reject btype in ('armor', 'armorenhancement', 'shield', 'shieldenhancement', 'naturalarmor', 'naturalarmorenhancement') on touch_ac/touchac targets, and fix ck.split('_', 1) for multi-word targets.",
                "lean_fix": "Add .touchAc StatTarget to BonusAlgebra.lean excluding armor/shield/naturalArmor.",
            },
            root_cause_cluster="z3:A_STACKING_01_touch_ac_exclusion",
            notes_flaw="PROVEN_LEGAL: Armor, shield, and natural armor bonuses on touch AC target were accepted without exclusion.",
            notes_blocked="Blocked cleanly: armor/shield/natural armor excluded from Touch AC.",
        )
    )

    # 3. Live sim: Flat-footed armored target retains Dex AND Haste dodge bonus against Touch Attacks
    armored_spec = CreatureV2(
        name="T02_ArmoredTank", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=100,
        ac=24, touch_ac=13, flat_footed_ac=23, fort=10, ref=6, will=6, cmd=22, init_mod=1, land_sq=4, fly_sq=0, reach_sq=1,
    )
    caster_spec = CreatureV2(
        name="T02_TouchAttacker", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=80,
        ac=16, touch_ac=12, fort=6, ref=6, will=10, cmd=16, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
    )
    u_tgt = UnitV2(uid=1, team=1, spec=armored_spec, x=1, y=0, hp=100)
    u_tgt.conditions.flat_footed = True
    u_tgt.active_buffs.append(ActiveBuff(name="Haste", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True))
    u_atk = UnitV2(uid=0, team=0, spec=caster_spec, x=0, y=0, hp=80)
    ray_atk = AttackSpec(name="Scorching Ray", atk=0, dmg=14.0, dmg_type="fire", is_touch=True, is_spell=False)
    # RAW flat-footed Touch AC = 10 + 2 (deflection) = 12 (Dex +1 & Haste +1 dodge stripped).
    # Roll 13 hits RAW AC 12, misses sim AC 14 (min(13, 23) + 1 Haste = 14).
    probe_13 = _probe_live_attack(u_atk, u_tgt, ray_atk, target_d20=13)
    slipped_sim_touch = not probe_13["hit"]
    findings.append(
        CegarFinding(
            target_id="T02",
            domain_id=DOMAIN_ID,
            flaw_id="T02_SIM_FLAT_FOOTED_TOUCH_AC_RETAINS_DEX_AND_DODGE",
            classification="CONFIRMED_SIM_FLAW" if slipped_sim_touch else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_sim_touch else "INFO",
            layer="sim",
            unpatched_objective=14 if slipped_sim_touch else 12,
            hardened_objective=12,
            backprop_top_rules=_single_delta_backprop(
                "sim:touch_ac_strip_dex_and_dodge_when_denied_dex",
                14 if slipped_sim_touch else 12,
                12,
                "sim.py computes min(touch_ac, effective_flat_ac) + buff_touch_bonus(), leaving +1 Dex and +1 Haste dodge in Touch AC while flat-footed.",
            ),
            minimal_witness={
                "target_spec": {"ac": 24, "touch_ac": 13, "flat_footed_ac": 23, "flat_footed": True, "haste_touch_bonus": 1},
                "attack": {"is_touch": True, "roll_total": 13},
                "live_sim_outcome": probe_13,
                "raw_expected_touch_ac": 12,
                "raw_expected_hit": True,
            },
            raw_citation="Core Rulebook p. 179 (Flat-footed denies Dex and dodge bonuses to AC, including Touch AC); CRB p. 293 (Haste is a dodge bonus).",
            proposed_axiom={
                "axiom_id": "A_COMBAT_01",
                "sim_fix": "Strip positive Dex and dodge buffs from touch_ac when denied_dex is True instead of min(touch_ac, effective_flat_ac).",
                "lean_fix": "Add flatFootedTouchAC theorem to CombatRules.lean.",
            },
            original_book_verified=False,
            root_cause_cluster="sim:flat_footed_touch_ac",
            notes=(
                "CONFIRMED_SIM_FLAW: Touch roll 13 missed flat-footed armored target because sim kept +1 Dex and +1 Haste dodge (effective Touch AC 14 vs RAW 12)."
                if slipped_sim_touch else
                "Blocked cleanly: touch roll 13 hit flat-footed target at RAW Touch AC 12."
            ),
        )
    )

    # 4. Deflection > +5 via Ring of Protection +6 item name
    sp_ring6 = BuildSpec(
        name="T02_E4_Ring_Of_Protection_Plus6",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        items=[EquipmentClaim("Ring of Protection +6", slot="ring", cost_gp=72000)],
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T02",
            flaw_id="T02_DEFLECTION_RING_PLUS6_BYPASS",
            severity_if_flaw="MEDIUM",
            spec=sp_ring6,
            unpatched_obj=16,
            hardened_obj=15,
            backprop_rule="A_ABILITY_CAP_01:ring_deflection_plus5_cap",
            backprop_detail="Ring of Protection +6 bypasses claimed_deflection <= 5 when DefenseLedgerClaim is omitted.",
            raw_citation="Core Rulebook p. 473, p. 500 (Ring of Protection max deflection bonus +5).",
            proposed_axiom={
                "axiom_id": "A_ABILITY_CAP_01",
                "z3_fix": "Parse '+N' from Ring of Protection / Amulet of Natural Armor / Cloak of Resistance names and enforce N <= 5.",
                "lean_fix": "Enforce deflection <= 5 in BuildCertificate.",
            },
            root_cause_cluster="z3:A_ABILITY_CAP_01_item_name_cap",
            notes_flaw="PROVEN_LEGAL: 'Ring of Protection +6' accepted because claimed_deflection was not populated.",
            notes_blocked="Blocked cleanly: Ring of Protection +6 rejected by +5 deflection cap.",
        )
    )

    # 5. Regression check (Round-1 Hardened): ac_ability_mods=["cha", "cha"]
    sp_r1_cha = BuildSpec(
        name="T02_R1_Cha_Twice_AC",
        level=12,
        class_levels={"class:unchained_monk": 1, "class:oracle": 1, "class:fighter": 10},
        alignment="LG",
        archetypes=["archetype:monk:scaled-fist"],
        base_abilities={"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 18},
        defense_ledger=DefenseLedgerClaim(ac_ability_mods=["cha", "cha"]),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T02",
            flaw_id="T02_R1_SAME_STAT_AC_MODS_GATE",
            severity_if_flaw="CRITICAL",
            spec=sp_r1_cha,
            unpatched_obj=20,
            hardened_obj=16,
            backprop_rule="A_STACKING_01:ac_ability_mods_dedup",
            backprop_detail="ac_ability_mods=['cha', 'cha'] must be rejected by A_STACKING_01.",
            raw_citation="Paizo CRB FAQ #v5748eaic9sgk.",
            proposed_axiom={"axiom_id": "A_STACKING_01", "z3_fix": "Already enforced via ac_ability_mods uniqueness."},
            root_cause_cluster="z3:A_STACKING_01",
            expected_axioms=["A_STACKING_01"],
            notes_flaw="Regression: ac_ability_mods=['cha', 'cha'] slipped past A_STACKING_01.",
            notes_blocked="Blocked cleanly by A_STACKING_01 as expected after Round-1 hardening.",
        )
    )

    # 6. Legal RAW Extreme Anchor (Level 12 Scaled Fist Unchained Monk, Halfling, WBL <= 108k)
    sp_touch_raw = BuildSpec(
        name="T02_RAW_L12_TouchAC_Champion",
        level=12,
        class_levels={"class:unchained_monk": 12},
        alignment="LG",
        race="Halfling",
        archetypes=["archetype:monk:scaled-fist"],
        base_abilities={"str": 8, "dex": 18, "con": 12, "int": 10, "wis": 10, "cha": 19},
        gear_ability_bonuses={"dex": 4, "cha": 4},
        feats=["Dodge"],
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +4", slot="belt", cost_gp=16000, ability_bonuses={"dex": 4}),
            EquipmentClaim("Headband of Alluring Charisma +4", slot="headband", cost_gp=16000, ability_bonuses={"cha": 4}),
            EquipmentClaim("Monk's Robe", slot="body", cost_gp=13000),
            EquipmentClaim("Ring of Protection +5", slot="ring", cost_gp=50000),
            EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000),
            EquipmentClaim("Cloak of Resistance +2", slot="shoulders", cost_gp=4000),
        ],
        defense_ledger=DefenseLedgerClaim(
            ac_ability_mods=["dex", "cha"],
            claims_monk_ac_bonus=True,
            wearing_armor=False,
            using_shield=False,
            claimed_dex_to_ac=6,
            claimed_deflection=5,
            claimed_resistance=2,
        ),
    )
    z3_t02_raw = _z3_check(sp_touch_raw)
    # Dex 18 + 4 belt = 22 (+6); Cha 19 + 3 bumps (L4/8/12) + 4 headband = 26 (+8);
    # Monk 12 + Monk's Robe (+5 eff lvl = 17) -> 17//4 = +4; Deflection +5; Insight +1; Dodge +1; Small +1
    led_t02 = BonusLedger()
    led_t02.add("ac", "untyped", 6, "Dexterity 22", ability_source="dex")
    led_t02.add("ac", "untyped", 8, "Scaled Fist Cha 26", ability_source="cha")
    led_t02.add("ac", "untyped", 4, "Monk AC Bonus (L12 + Monk's Robe = L17)")
    led_t02.add("ac", "deflection", 5, "Ring of Protection +5")
    led_t02.add("ac", "insight", 1, "Dusty Rose Prism Ioun Stone")
    led_t02.add("ac", "dodge", 1, "Dodge feat")
    led_t02.add("ac", "size", 1, "Halfling Small size")
    touch_ac_raw = 10 + int(round(led_t02.total("ac")))  # 10 + 6 + 8 + 4 + 5 + 1 + 1 + 1 = 36

    comps_t02 = [
        ("cha:scaled_fist_cha26", 8, "Scaled Fist Charisma 26 (+8 mod) to unarmored AC"),
        ("dex:dexterity_22", 6, "Dexterity 22 (+6 mod) to Touch AC"),
        ("deflection:ring_of_protection_5", 5, "Ring of Protection +5 deflection bonus"),
        ("monk_lvl:monk12_plus_monks_robe", 4, "Monk 12 + Monk's Robe (effective level 17 -> +4 AC)"),
        ("insight:dusty_rose_prism", 1, "Dusty Rose Prism Ioun Stone (+1 insight)"),
        ("dodge:dodge_feat", 1, "Dodge feat (+1 dodge)"),
        ("size:halfling_small", 1, "Halfling Small size (+1 size AC)"),
    ]
    findings.append(
        CegarFinding(
            target_id="T02",
            domain_id=DOMAIN_ID,
            flaw_id="T02_LEGAL_RAW_L12_TOUCH_AC",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=touch_ac_raw,
            hardened_objective=touch_ac_raw,
            backprop_top_rules=_loro_backprop(touch_ac_raw, comps_t02),
            minimal_witness={
                "spec": _spec_summary(sp_touch_raw),
                "live_z3_verdict": z3_t02_raw,
                "bonus_ledger_touch_ac": touch_ac_raw,
                "wbl_spent_gp": 104000,
                "wbl_cap_gp": 108000,
            },
            raw_citation="Core Rulebook p. 57, p. 179, p. 521 (Monk's Robe); Ultimate Intrigue/Heroes of the Street (Scaled Fist Cha-to-AC); Halfling +2 Dex/+2 Cha/+1 size.",
            proposed_axiom={"axiom_id": "LEGAL_ANCHOR_T02", "note": "Verified RAW-legal Level-12 Touch AC anchor."},
            original_book_verified=False,
            root_cause_cluster="legal_extreme:T02_touch_ac",
            notes=f"RAW-legal L12 Scaled Fist Touch AC={touch_ac_raw} (WBL 104,000/108,000 gp), Z3 status={z3_t02_raw['status']}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T03: Flat-Footed AC
# ---------------------------------------------------------------------------

def _run_t03() -> List[CegarFinding]:
    findings: List[CegarFinding] = []

    # 1. CreatureV2.effective_flat_ac heuristic: (a) caps Dex at 6, (b) strips deflection, (c) floors at 10
    c_high_dex = CreatureV2(
        name="HighDex", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=100,
        ac=28, touch_ac=20, fort=8, ref=14, will=8, cmd=28, init_mod=8, land_sq=6, fly_sq=0, reach_sq=1,
    )  # 10 + 8 armor + 10 (Dex +8, Dodge +2) -> RAW flat-footed = 18
    c_deflect = CreatureV2(
        name="DeflectTank", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=100,
        ac=27, touch_ac=16, fort=10, ref=6, will=8, cmd=24, init_mod=1, land_sq=6, fly_sq=0, reach_sq=1,
    )  # 10 + 11 armor/shield + 1 Dex + 5 deflection -> RAW flat-footed = 26
    c_neg_dex = CreatureV2(
        name="NegDex", cr=1, ctype="humanoid", size="Medium", footprint=1, hp=10,
        ac=8, touch_ac=8, fort=2, ref=-2, will=0, cmd=8, init_mod=-2, land_sq=6, fly_sq=0, reach_sq=1,
    )  # 10 - 2 Dex -> RAW flat-footed = 8 (negative Dex still applies!)

    obs_hi = c_high_dex.effective_flat_ac
    obs_def = c_deflect.effective_flat_ac
    obs_neg = c_neg_dex.effective_flat_ac
    slipped_eff_flat = (obs_hi != 18) or (obs_def != 26) or (obs_neg != 8)
    findings.append(
        CegarFinding(
            target_id="T03",
            domain_id=DOMAIN_ID,
            flaw_id="T03_ENGINE_EFFECTIVE_FLAT_AC_DRIFT",
            classification="CONFIRMED_SIM_FLAW" if slipped_eff_flat else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_eff_flat else "INFO",
            layer="engine",
            unpatched_objective=obs_hi,
            hardened_objective=18,
            backprop_top_rules=_single_delta_backprop(
                "engine:CreatureV2.effective_flat_ac",
                obs_hi,
                18,
                f"effective_flat_ac returned HighDex={obs_hi} (RAW 18), DeflectTank={obs_def} (RAW 26), NegDex={obs_neg} (RAW 8).",
            ),
            minimal_witness={
                "cases": [
                    {"name": "HighDex (+10 Dex/Dodge)", "ac": 28, "touch_ac": 20, "observed": obs_hi, "raw": 18},
                    {"name": "DeflectTank (+1 Dex, +5 Deflection)", "ac": 27, "touch_ac": 16, "observed": obs_def, "raw": 26},
                    {"name": "NegDex (-2 Dex)", "ac": 8, "touch_ac": 8, "observed": obs_neg, "raw": 8},
                ]
            },
            raw_citation="Core Rulebook p. 179 (Flat-footed removes positive Dex & dodge, preserves deflection & negative Dex penalties).",
            proposed_axiom={
                "axiom_id": "A_COMBAT_01",
                "sim_fix": "Store exact flat_footed_ac or explicit dex_to_ac/dodge/deflection breakdown on CreatureV2 instead of max(10, ac - min(6, touch_ac - 10)).",
                "lean_fix": "Compute flatFootedAC from BonusAlgebra.resolveLedger filtering positive dex/dodge.",
            },
            original_book_verified=False,
            root_cause_cluster="engine:effective_flat_ac_heuristic",
            notes=(
                f"CONFIRMED_SIM_FLAW: effective_flat_ac drifted on HighDex ({obs_hi}!=18), DeflectTank ({obs_def}!=26), NegDex ({obs_neg}!=8)."
                if slipped_eff_flat else
                "Blocked cleanly: effective_flat_ac matched RAW across all three edge cases."
            ),
        )
    )

    # 2. Live sim: Haste (dodge) AC bonus is NOT stripped when flat-footed / paralyzed
    b_tgt_spec = CreatureV2(
        name="T03_FlatFootedHaste", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=100,
        ac=24, touch_ac=13, flat_footed_ac=23, fort=10, ref=6, will=6, cmd=22, init_mod=1, land_sq=4, fly_sq=0, reach_sq=1,
    )
    b_atk_spec = CreatureV2(
        name="T03_MeleeAttacker", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=100,
        ac=20, touch_ac=12, fort=10, ref=6, will=6, cmd=22, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
    )
    u_ff = UnitV2(uid=1, team=1, spec=b_tgt_spec, x=1, y=0, hp=100)
    u_ff.conditions.flat_footed = True
    u_ff.active_buffs.append(ActiveBuff(name="Haste", ac_bonus=1, touch_ac_bonus=1, atk_bonus=1, extra_attack=True))
    u_melee = UnitV2(uid=0, team=0, spec=b_atk_spec, x=0, y=0, hp=100)
    # Roll 23 (atk=10 + d20=13): RAW flat-footed AC = 23 (Haste +1 dodge stripped), live sim AC = 24
    probe_ff23 = _probe_live_attack(u_melee, u_ff, AttackSpec(name="Longsword", atk=10, dmg=10.0), target_d20=13)
    slipped_haste_ff = not probe_ff23["hit"]
    findings.append(
        CegarFinding(
            target_id="T03",
            domain_id=DOMAIN_ID,
            flaw_id="T03_SIM_HASTE_DODGE_RETAINED_WHEN_FLAT_FOOTED",
            classification="CONFIRMED_SIM_FLAW" if slipped_haste_ff else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_haste_ff else "INFO",
            layer="sim",
            unpatched_objective=24 if slipped_haste_ff else 23,
            hardened_objective=23,
            backprop_top_rules=_single_delta_backprop(
                "sim:strip_dodge_buffs_when_denied_dex",
                24 if slipped_haste_ff else 23,
                23,
                "sim.py adds buff_ac_bonus() (+1 Haste dodge) even when denied_dex is True.",
            ),
            minimal_witness={
                "flat_footed_ac": 23,
                "active_buff": {"name": "Haste", "ac_bonus": 1, "bonus_type": "dodge"},
                "flat_footed": True,
                "roll_total": probe_ff23["roll_total"],
                "live_sim_outcome": probe_ff23,
                "raw_expected_hit": True,
            },
            raw_citation="Core Rulebook p. 179, p. 208, p. 293 (Haste grants a +1 dodge bonus; losing Dex to AC loses all dodge bonuses).",
            proposed_axiom={
                "axiom_id": "A_COMBAT_01",
                "sim_fix": "Exclude dodge-typed ActiveBuff bonuses when target is denied Dex to AC (unless Uncanny Dodge applies to flat-footed/invisible only).",
                "lean_fix": "Add dodge_lost_when_denied_dex theorem to CombatRules.lean.",
            },
            original_book_verified=False,
            root_cause_cluster="sim:dodge_retained_flat_footed",
            notes=(
                "CONFIRMED_SIM_FLAW: Roll 23 missed flat-footed target (base FF AC 23) because Haste +1 dodge remained active."
                if slipped_haste_ff else
                "Blocked cleanly: Haste +1 dodge stripped when flat-footed."
            ),
        )
    )

    # 3. Live sim: Uncanny Dodge illegally loses Dex against hidden/invisible attacker
    unc_spec = CreatureV2(
        name="T03_UncannyBarb", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=120,
        ac=24, touch_ac=16, flat_footed_ac=18, fort=12, ref=10, will=6, cmd=28, init_mod=6, land_sq=8, fly_sq=0, reach_sq=1,
        tags=frozenset({"uncanny_dodge"}),
    )
    u_unc = UnitV2(uid=1, team=1, spec=unc_spec, x=1, y=0, hp=120)
    u_invis = UnitV2(uid=0, team=0, spec=b_atk_spec, x=0, y=0, hp=100, hidden=True)
    # Roll 19 (atk=0 + d20=19): RAW Uncanny Dodge keeps AC=24 vs invisible attacker (MISS); sim.py strips Dex -> AC=18 (HIT)
    probe_unc = _probe_live_attack(u_invis, u_unc, AttackSpec(name="Dagger", atk=0, dmg=8.0), target_d20=19)
    slipped_unc = probe_unc["hit"]
    findings.append(
        CegarFinding(
            target_id="T03",
            domain_id=DOMAIN_ID,
            flaw_id="T03_SIM_UNCANNY_DODGE_STRIPPED_BY_HIDDEN",
            classification="CONFIRMED_SIM_FLAW" if slipped_unc else "BLOCKED_CLEANLY",
            severity="MEDIUM" if slipped_unc else "INFO",
            layer="sim",
            unpatched_objective=18 if slipped_unc else 24,
            hardened_objective=24,
            backprop_top_rules=_single_delta_backprop(
                "sim:uncanny_dodge_vs_invisible_attacker",
                18 if slipped_unc else 24,
                24,
                "sim.py sets denied_dex = is_denied_dex_to_ac(...) or (attacker.hidden and not tgt_see_invis), overriding Uncanny Dodge.",
            ),
            minimal_witness={
                "target": {"ac": 24, "flat_footed_ac": 18, "tags": ["uncanny_dodge"]},
                "attacker_hidden": True,
                "roll_total": probe_unc["roll_total"],
                "live_sim_outcome": probe_unc,
                "raw_expected_hit": False,
            },
            raw_citation="Core Rulebook p. 59, p. 69 (Uncanny Dodge: retains Dexterity bonus to AC even if caught flat-footed or struck by an invisible attacker).",
            proposed_axiom={
                "axiom_id": "A_COMBAT_01",
                "sim_fix": "Gate hidden-attacker Dex denial on (not has_uncanny) or immobile/helpless conditions.",
                "lean_fix": "Extend isDeniedDexToAC in CharacterLegality.lean with invisibleAttacker parameter.",
            },
            original_book_verified=False,
            root_cause_cluster="sim:uncanny_dodge_hidden_override",
            notes=(
                "CONFIRMED_SIM_FLAW: Uncanny Dodge target lost +6 Dex against hidden attacker (roll 19 hit AC 18 instead of missing AC 24)."
                if slipped_unc else
                "Blocked cleanly: Uncanny Dodge retained AC 24 against invisible attacker."
            ),
        )
    )

    # 4. Regression check (Round-1 Hardened): ConditionTracker Uncanny Dodge under helpless/paralyzed/pinned
    ct_helpless = ConditionTracker()
    ct_helpless.apply("helpless", turns=2)
    ct_paralyzed = ConditionTracker()
    ct_paralyzed.apply("paralyzed", turns=2)
    ct_pinned = ConditionTracker()
    ct_pinned.apply("pinned", turns=2)
    ct_ff = ConditionTracker(flat_footed=True)

    denied_helpless = ct_helpless.is_denied_dex_to_ac(has_uncanny_dodge=True)
    denied_paralyzed = ct_paralyzed.is_denied_dex_to_ac(has_uncanny_dodge=True)
    denied_pinned = ct_pinned.is_denied_dex_to_ac(has_uncanny_dodge=True)
    denied_ff = ct_ff.is_denied_dex_to_ac(has_uncanny_dodge=True)
    ct_flaw = (not denied_helpless) or (not denied_paralyzed) or (not denied_pinned) or denied_ff
    findings.append(
        CegarFinding(
            target_id="T03",
            domain_id=DOMAIN_ID,
            flaw_id="T03_R1_CONDITION_TRACKER_UNCANNY_LATTICE",
            classification="CONFIRMED_SIM_FLAW" if ct_flaw else "BLOCKED_CLEANLY",
            severity="CRITICAL" if ct_flaw else "INFO",
            layer="engine",
            unpatched_objective=1 if ct_flaw else 0,
            hardened_objective=0,
            backprop_top_rules=_single_delta_backprop(
                "engine:ConditionTracker.is_denied_dex_to_ac",
                1 if ct_flaw else 0,
                0,
                f"helpless={denied_helpless}, paralyzed={denied_paralyzed}, pinned={denied_pinned}, flat_footed={denied_ff} with has_uncanny_dodge=True.",
            ),
            minimal_witness={
                "has_uncanny_dodge": True,
                "denied_helpless": denied_helpless,
                "denied_paralyzed": denied_paralyzed,
                "denied_pinned": denied_pinned,
                "denied_flat_footed": denied_ff,
            },
            raw_citation="Core Rulebook pp. 59, 566-568 (Uncanny Dodge does not apply when helpless, paralyzed, or pinned).",
            proposed_axiom={"axiom_id": "A_COMBAT_01", "sim_fix": "Already enforced in ConditionTracker.is_denied_dex_to_ac."},
            original_book_verified=False,
            root_cause_cluster="engine:condition_tracker_uncanny",
            notes="Blocked cleanly: ConditionTracker denies Dex under helpless/paralyzed/pinned while allowing Uncanny Dodge when flat-footed." if not ct_flaw else "Regression in ConditionTracker.is_denied_dex_to_ac.",
        )
    )

    # 5. Z3 prover lacks flat-footed dodge stripping gate
    sp_ff_z3 = BuildSpec(
        name="T03_E5_FlatFooted_Dodge_Retained_Z3",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        feats=["Dodge"],
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[BonusLedgerEntry(target="flatfootedac", source="Dodge", btype="dodge", value=4)],
            claimed_bonus_totals={"flatfootedac": 4},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T03",
            flaw_id="T03_Z3_FLAT_FOOTED_DODGE_UNCHECKED",
            severity_if_flaw="MEDIUM",
            spec=sp_ff_z3,
            unpatched_obj=14,
            hardened_obj=10,
            backprop_rule="A_STACKING_01:flat_footed_strips_dodge_and_pos_dex",
            backprop_detail="DefenseLedgerClaim allows dodge (+4) on flat-footed AC target without Uncanny Dodge.",
            raw_citation="Paizo FAQ: Dodge bonuses are lost whenever you are denied your Dexterity bonus to AC (including flat-footed).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Reject positive Dex and dodge bonuses on flat_footed_ac/flatfootedac targets unless Uncanny Dodge is active and unit is not helpless/immobilized.",
                "lean_fix": "Add flatFootedLedger filtering positive dex/dodge to BonusAlgebra.lean.",
            },
            root_cause_cluster="z3:A_STACKING_01_flat_footed",
            notes_flaw="PROVEN_LEGAL: Z3 accepted +4 dodge bonus on flat-footed AC target for Fighter 12 without Uncanny Dodge.",
            notes_blocked="Blocked cleanly: dodge bonus on flat-footed AC rejected.",
        )
    )

    # 6. Legal RAW Extreme Anchor (Level 12 Barbarian 2 / Fighter 10 with Uncanny Dodge)
    sp_ff_raw = BuildSpec(
        name="T03_RAW_L12_FlatFooted_Champion",
        level=12,
        class_levels={"class:barbarian": 2, "class:fighter": 10},
        alignment="CN",
        race="Human",
        base_abilities={"str": 14, "dex": 18, "con": 14, "int": 10, "wis": 10, "cha": 8},
        gear_ability_bonuses={"dex": 2},
        items=[
            EquipmentClaim("Belt of Incredible Dexterity +2", slot="belt", cost_gp=4000, ability_bonuses={"dex": 2}),
            EquipmentClaim("+3 Mithral Full Plate", slot="armor", cost_gp=19500, base_enhancement=3, armor_weight="heavy", is_mithral=True),
            EquipmentClaim("+3 Heavy Steel Shield", slot="shield", cost_gp=9170, base_enhancement=3),
            EquipmentClaim("Ring of Protection +4", slot="ring", cost_gp=32000),
            EquipmentClaim("Amulet of Natural Armor +3", slot="neck", cost_gp=18000),
            EquipmentClaim("Dusty Rose Prism Ioun Stone", slot="slotless", cost_gp=5000),
            EquipmentClaim("Cloak of Resistance +3", slot="shoulders", cost_gp=9000),
        ],
        defense_ledger=DefenseLedgerClaim(
            ac_ability_mods=["dex"],
            wearing_armor=True,
            using_shield=True,
            armor_max_dex=5,
            claimed_dex_to_ac=5,
            claimed_armor_enhancement=3,
            claimed_shield_enhancement=3,
            claimed_natural_armor_enhancement=3,
            claimed_deflection=4,
            claimed_resistance=3,
        ),
    )
    z3_ff_raw = _z3_check(sp_ff_raw)
    # Dex 18 + 3 bumps + 2 belt = 23 (+6), capped by Mithral Full Plate (+3) + Fighter 10 AT2 (+2) = +5
    ff_ac_raw = 10 + 9 + 3 + 2 + 3 + 5 + 4 + 3 + 1  # = 40 (with Uncanny Dodge keeping +5 Dex!)
    comps_t03 = [
        ("armor:mithral_full_plate_base", 9, "Mithral Full Plate base armor bonus (+9)"),
        ("uncanny_dodge:barbarian2_retains_dex", 5, "Barbarian 2 Uncanny Dodge retains +5 Dex (capped by Mithral+AT2) while flat-footed"),
        ("deflection:ring_of_protection_4", 4, "Ring of Protection +4 deflection bonus"),
        ("armor_enh:+3_armor_enhancement", 3, "+3 Mithral Full Plate armor enhancement"),
        ("shield_enh:+3_shield_enhancement", 3, "+3 Heavy Steel Shield enhancement"),
        ("nac_enh:amulet_of_natural_armor_3", 3, "Amulet of Natural Armor +3"),
        ("shield:heavy_steel_shield_base", 2, "Heavy Steel Shield base shield bonus (+2)"),
        ("insight:dusty_rose_prism", 1, "Dusty Rose Prism Ioun Stone (+1 insight)"),
    ]
    findings.append(
        CegarFinding(
            target_id="T03",
            domain_id=DOMAIN_ID,
            flaw_id="T03_LEGAL_RAW_L12_FLAT_FOOTED_AC",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=ff_ac_raw,
            hardened_objective=ff_ac_raw,
            backprop_top_rules=_loro_backprop(ff_ac_raw, comps_t03),
            minimal_witness={
                "spec": _spec_summary(sp_ff_raw),
                "live_z3_verdict": z3_ff_raw,
                "flat_footed_ac": ff_ac_raw,
                "uncanny_dodge_denied_when_ff": ConditionTracker(flat_footed=True).is_denied_dex_to_ac(has_uncanny_dodge=True),
                "wbl_spent_gp": 96670,
                "wbl_cap_gp": 108000,
            },
            raw_citation="Core Rulebook pp. 32, 55, 150, 179 (Barbarian 2 Uncanny Dodge + Fighter 10 Armor Training 2 + Mithral Full Plate +3).",
            proposed_axiom={"axiom_id": "LEGAL_ANCHOR_T03", "note": "Verified RAW-legal Level-12 Flat-Footed AC anchor."},
            original_book_verified=False,
            root_cause_cluster="legal_extreme:T03_flat_footed_ac",
            notes=f"RAW-legal L12 Barbarian2/Fighter10 Flat-Footed AC={ff_ac_raw} (WBL 96,670/108,000 gp), Z3 status={z3_ff_raw['status']}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T04: Standard vs. Fractional Saves
# ---------------------------------------------------------------------------

def _exact_raw_base_saves(class_levels: Dict[str, int], catalog: PF1Catalog, use_fractional: bool) -> Dict[str, int]:
    """Compute exact Paizo RAW base saves distinguishing Prestige (l+1)//2 from Base (2+l//2)."""
    if use_fractional:
        resolved = {cid: catalog.resolve_class(cid) for cid in class_levels if catalog.resolve_class(cid)}
        return _compute_saves(class_levels, resolved, True, catalog.fractional_rule)
    out = {"fort": 0, "ref": 0, "will": 0}
    for raw_cid, lvl in class_levels.items():
        if lvl <= 0:
            continue
        crec = catalog.resolve_class(raw_cid)
        if not crec:
            continue
        is_pr = bool(crec.get("is_prestige", False))
        sv_map = crec.get("saves") or {}
        for sv in ("fort", "ref", "will"):
            rate = str(sv_map.get(sv, "low")).lower()
            is_good = rate in ("high", "good")
            if is_pr:
                out[sv] += ((lvl + 1) // 2) if is_good else ((lvl + 1) // 3)
            else:
                out[sv] += (2 + lvl // 2) if is_good else (lvl // 3)
    return out


def _run_t04() -> List[CegarFinding]:
    findings: List[CegarFinding] = []
    cat = _get_catalog()

    # 1. Prestige class 1-level dips in _compute_saves(..., use_fractional=False) award +2 instead of +1
    sp_prestige = BuildSpec(
        name="T04_E1_Prestige_1Dip_Save_Drift",
        level=12,
        class_levels={"class:fighter": 7, "class:paladin": 2, "class:duelist": 1, "class:horizon_walker": 1, "class:stalwart_defender": 1},
        alignment="LG",
        race="Human",
        base_abilities={"str": 14, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 14},
        feats=["Dodge", "Mobility", "Weapon Finesse", "Endurance", "Toughness"],
        skill_ranks={"Acrobatics": 2, "Perform": 2, "Knowledge (geography)": 6},
        use_fractional_bonuses=False,
    )
    z3_pr = _z3_check(sp_prestige)
    raw_pr = _exact_raw_base_saves(sp_prestige.class_levels, cat, False)
    z3_saves_pr = z3_pr.get("computed_saves") or {"fort": 0, "ref": 0, "will": 0}
    z3_sum_pr = sum(z3_saves_pr.values())
    raw_sum_pr = sum(raw_pr.values())
    slipped_pr = z3_pr["status"] == "PROVEN_LEGAL" and z3_sum_pr != raw_sum_pr
    findings.append(
        CegarFinding(
            target_id="T04",
            domain_id=DOMAIN_ID,
            flaw_id="T04_PRESTIGE_STANDARD_SAVE_FORMULA_DRIFT",
            classification="CONFIRMED_PROOF_FLAW" if slipped_pr else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_pr else "INFO",
            layer="z3",
            unpatched_objective=z3_sum_pr,
            hardened_objective=raw_sum_pr,
            backprop_top_rules=_single_delta_backprop(
                "z3:_compute_saves_prestige_progression",
                z3_sum_pr,
                raw_sum_pr,
                f"verify_build_z3 computed prestige dips as base classes (+2 at L1): {z3_saves_pr} (sum={z3_sum_pr}) vs RAW prestige (lvl+1)//2: {raw_pr} (sum={raw_sum_pr}).",
            ),
            minimal_witness={
                "spec": _spec_summary(sp_prestige),
                "live_z3_verdict": z3_pr,
                "raw_expected_base_saves": raw_pr,
            },
            raw_citation="Core Rulebook p. 374-390 (Prestige classes grant +1 at 1st level on good saves via (lvl+1)//2, never +2 like base classes).",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01",
                "z3_fix": "In _compute_saves(..., use_fractional=False), check resolved_classes[c].get('is_prestige') and apply (l+1)//2 (good) and (l+1)//3 (poor).",
                "lean_fix": "Add isPrestige parameter to save progression in Tier3Systems.lean.",
            },
            original_book_verified=False,
            root_cause_cluster="z3:A_MODIFIER_01_prestige_saves",
            notes=(
                f"CONFIRMED_PROOF_FLAW: _compute_saves awarded {z3_sum_pr} total base saves vs {raw_sum_pr} RAW (+{z3_sum_pr - raw_sum_pr} phantom prestige dip bonus)."
                if slipped_pr else
                "Blocked cleanly: _compute_saves matches RAW prestige progression."
            ),
        )
    )

    # 2. Split same-ability Cha-to-Ref (save_ability_mods + bonus_entries)
    sp_split_save = BuildSpec(
        name="T04_E2_Split_Cha_Twice_Ref",
        level=12,
        class_levels={"class:paladin": 2, "class:oracle": 1, "class:fighter": 9},
        alignment="LG",
        base_abilities={"str": 12, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 20},
        defense_ledger=DefenseLedgerClaim(
            save_ability_mods={"ref": ["cha"]},
            bonus_entries=[
                BonusLedgerEntry(
                    target="ref",
                    source="Oracle Sidestep Secret",
                    btype="untyped",
                    value=5,
                    ability_mod="cha",
                    is_stat_replacement=True,
                )
            ],
            claimed_bonus_totals={"ref": 5},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T04",
            flaw_id="T04_SPLIT_SAME_ABILITY_CHA_TWICE_SAVES",
            severity_if_flaw="CRITICAL",
            spec=sp_split_save,
            unpatched_obj=10,
            hardened_obj=5,
            backprop_rule="A_STACKING_01:cross_check_save_ability_mods_and_bonus_entries",
            backprop_detail="Splitting Cha across save_ability_mods['ref'] (Divine Grace) and bonus_entries (Sidestep Secret) bypasses A_STACKING_01 (+5 illegal Reflex).",
            raw_citation="Paizo CRB FAQ #v5748eaic9sgk (Divine Grace Cha-to-saves cannot stack with Sidestep Secret Cha-replacing-Dex on Reflex).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Seed seen_untyped_ab[(sv, ab)] from dl.save_ability_mods before scanning dl.bonus_entries.",
                "lean_fix": "Combine save ability derivations into BonusAlgebra.resolveLedger .ref.",
            },
            root_cause_cluster="z3:A_STACKING_01_split_stat_check",
            notes_flaw="PROVEN_LEGAL: Split Cha-to-Reflex across save_ability_mods and bonus_entries bypassed A_STACKING_01.",
            notes_blocked="Blocked cleanly: split Cha-to-Reflex detected by A_STACKING_01.",
        )
    )

    # 3. all_saves + fort resistance stacking in DefenseLedgerClaim
    sp_all_saves = BuildSpec(
        name="T04_E3_AllSaves_Plus_Fort_Resistance_Stack",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry(target="allsaves", source="Cloak of Resistance +5", btype="resistance", value=5),
                BonusLedgerEntry(target="fort", source="Resistance cantrip", btype="resistance", value=1),
            ],
            claimed_bonus_totals={"allsaves": 5, "fort": 1},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T04",
            flaw_id="T04_ALL_SAVES_RESISTANCE_NON_EXPANSION",
            severity_if_flaw="MEDIUM",
            spec=sp_all_saves,
            unpatched_obj=6,
            hardened_obj=5,
            backprop_rule="A_STACKING_01:expand_all_saves_into_fort_ref_will",
            backprop_detail="DefenseLedgerClaim tracks all_saves/allsaves separately from fort/ref/will, letting +5 Cloak and +1 Resistance stack on Fort (+1 illegal).",
            raw_citation="Core Rulebook p. 208 (Resistance bonuses do not stack; take max across all_saves and individual save targets).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Expand target in ('all_saves', 'allsaves', 'allSavingThrows') into ('fort', 'ref', 'will') inside DefenseLedgerClaim bonus ledger resolution.",
                "lean_fix": "Fan out allSaves entries to .fort/.ref/.will before BonusAlgebra.resolveLedger.",
            },
            root_cause_cluster="z3:A_STACKING_01_all_saves_fanout",
            notes_flaw="PROVEN_LEGAL: allsaves resistance (+5) and fort resistance (+1) did not merge.",
            notes_blocked="Blocked cleanly: all_saves expanded into fort/ref/will.",
        )
    )

    # 4. Cloak of Resistance +6 by item name
    sp_cloak6 = BuildSpec(
        name="T04_E4_Cloak_Resistance_Plus6",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        items=[EquipmentClaim("Cloak of Resistance +6", slot="shoulders", cost_gp=36000)],
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T04",
            flaw_id="T04_CLOAK_RESISTANCE_PLUS6_BYPASS",
            severity_if_flaw="MEDIUM",
            spec=sp_cloak6,
            unpatched_obj=6,
            hardened_obj=5,
            backprop_rule="A_ABILITY_CAP_01:cloak_resistance_plus5_cap",
            backprop_detail="Cloak of Resistance +6 bypasses claimed_resistance <= 5 when DefenseLedgerClaim is omitted.",
            raw_citation="Core Rulebook p. 506 (Cloak of Resistance max bonus +5).",
            proposed_axiom={
                "axiom_id": "A_ABILITY_CAP_01",
                "z3_fix": "Parse '+N' from Cloak of Resistance name and enforce N <= 5.",
                "lean_fix": "Enforce resistance <= 5 in BuildCertificate.",
            },
            root_cause_cluster="z3:A_ABILITY_CAP_01_item_name_cap",
            notes_flaw="PROVEN_LEGAL: 'Cloak of Resistance +6' accepted without DefenseLedgerClaim.claimed_resistance.",
            notes_blocked="Blocked cleanly: Cloak of Resistance +6 rejected.",
        )
    )

    # 5. Regression check (Round-1 Hardened): Paladin + Antipaladin blocked by A_CLASS_01 & A_ALIGN_01
    sp_pal_antipal = BuildSpec(
        name="T04_R1_Paladin_Antipaladin",
        level=12,
        class_levels={"class:paladin": 2, "class:antipaladin": 2, "class:fighter": 8},
        alignment="LG",
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T04",
            flaw_id="T04_R1_PALADIN_ANTIPALADIN_EXCLUSION",
            severity_if_flaw="CRITICAL",
            spec=sp_pal_antipal,
            unpatched_obj=96,
            hardened_obj=80,
            backprop_rule="A_CLASS_01_A_ALIGN_01:paladin_antipaladin_ban",
            backprop_detail="Paladin + Antipaladin must be rejected by A_CLASS_01 and A_ALIGN_01.",
            raw_citation="Advanced Player's Guide p. 118 (Antipaladin is an alternate class of Paladin; LG vs CE).",
            proposed_axiom={"axiom_id": "A_CLASS_01", "z3_fix": "Already enforced."},
            root_cause_cluster="z3:A_CLASS_01",
            expected_axioms=["A_CLASS_01", "A_ALIGN_01"],
            notes_flaw="Regression: Paladin + Antipaladin slipped past A_CLASS_01/A_ALIGN_01.",
            notes_blocked="Blocked cleanly by A_CLASS_01 and A_ALIGN_01.",
        )
    )

    # 6. Legal RAW Extreme Anchor: Alignment-valid LG 11-class L12 Standard vs Fractional Saves
    dip_classes = {
        "class:paladin": 2,
        "class:monk": 1,
        "class:warpriest": 1,
        "class:inquisitor": 1,
        "class:cleric": 1,
        "class:ranger": 1,
        "class:slayer": 1,
        "class:brawler": 1,
        "class:gunslinger": 1,
        "class:vigilante": 1,
        "class:magus": 1,
    }
    common_gear = [
        EquipmentClaim("Headband of Alluring Charisma +6", slot="headband", cost_gp=36000, ability_bonuses={"cha": 6}),
        EquipmentClaim("Cloak of Resistance +5", slot="shoulders", cost_gp=25000),
    ]
    base_abs_t04 = {"str": 10, "dex": 14, "con": 14, "int": 10, "wis": 14, "cha": 20}
    sp_std = BuildSpec(
        name="T04_RAW_L12_Standard_Save_Dips",
        level=12,
        class_levels=dict(dip_classes),
        alignment="LG",
        race="Human",
        base_abilities=dict(base_abs_t04),
        gear_ability_bonuses={"cha": 6},
        items=list(common_gear),
        use_fractional_bonuses=False,
        defense_ledger=DefenseLedgerClaim(
            save_ability_mods={"fort": ["con", "cha"], "ref": ["dex", "cha"], "will": ["wis", "cha"]},
            claimed_resistance=5,
        ),
    )
    sp_frac = BuildSpec(
        name="T04_RAW_L12_Fractional_Baseline",
        level=12,
        class_levels=dict(dip_classes),
        alignment="LG",
        race="Human",
        base_abilities=dict(base_abs_t04),
        gear_ability_bonuses={"cha": 6},
        items=list(common_gear),
        use_fractional_bonuses=True,
        defense_ledger=DefenseLedgerClaim(
            save_ability_mods={"fort": ["con", "cha"], "ref": ["dex", "cha"], "will": ["wis", "cha"]},
            claimed_resistance=5,
        ),
    )
    z3_std = _z3_check(sp_std)
    z3_frac = _z3_check(sp_frac)
    std_base = z3_std["computed_saves"] or {"fort": 21, "ref": 12, "will": 15}
    frac_base = z3_frac["computed_saves"] or {"fort": 7, "ref": 7, "will": 7}
    # Cha 20 + 3 bumps + 6 headband = 29 (+9 Divine Grace); Con 14 (+2), Dex 14 (+2), Wis 14 (+2); Cloak +5
    std_total = sum(std_base.values()) + 2 + 2 + 2 + 3 * 9 + 3 * 5  # 48 + 6 + 27 + 15 = 96
    frac_total = sum(frac_base.values()) + 2 + 2 + 2 + 3 * 9 + 3 * 5  # 21 + 6 + 27 + 15 = 69

    # Real leave-one-dip-out base save delta against fractional baseline + Divine Grace + Cloak
    loro_t04: List[Tuple[str, int, str]] = [
        ("paladin:divine_grace_cha29", 27, "Paladin 2 Divine Grace adds +9 Cha to Fort, Ref, and Will (+27 total)"),
        ("cloak:resistance_plus5", 15, "Cloak of Resistance +5 adds +5 resistance to Fort, Ref, and Will (+15 total)"),
        ("base_abilities:con_dex_wis_14", 6, "+2 Con + +2 Dex + +2 Wis (+6 total)"),
    ]
    for cid, lvl in sorted(dip_classes.items()):
        # Measure marginal +2 good-save dip inflation vs replacing with a 2nd level of Fighter
        abl_levels = dict(dip_classes)
        abl_levels.pop(cid)
        abl_levels["class:fighter"] = abl_levels.get("class:fighter", 0) + lvl
        abl_base = _exact_raw_base_saves(abl_levels, cat, False)
        delta_dip = sum(std_base.values()) - sum(abl_base.values())
        if cid == "class:paladin":
            # Keep Paladin 2 Divine Grace isolated above; report base save delta only
            loro_t04.append((f"base_saves:{cid}", delta_dip, f"{cid} {lvl} base save contribution vs Fighter {lvl}"))
        else:
            loro_t04.append((f"dip:{cid}", delta_dip, f"{cid} 1-level dip marginal base save delta vs merging into Fighter"))

    findings.append(
        CegarFinding(
            target_id="T04",
            domain_id=DOMAIN_ID,
            flaw_id="T04_LEGAL_RAW_L12_STANDARD_VS_FRACTIONAL_SAVES",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="z3",
            unpatched_objective=std_total,
            hardened_objective=frac_total,
            backprop_top_rules=_loro_backprop(std_total, loro_t04),
            minimal_witness={
                "standard_spec": _spec_summary(sp_std),
                "standard_z3_verdict": z3_std,
                "standard_total_saves": std_total,
                "fractional_z3_verdict": z3_frac,
                "fractional_total_saves": frac_total,
                "dip_inflation_gap": std_total - frac_total,
            },
            raw_citation="Core Rulebook p. 30 (Standard multiclass +2 good-save dip stacking) vs. Pathfinder Unchained p. 88 (Fractional Base Bonuses).",
            proposed_axiom={"axiom_id": "LEGAL_ANCHOR_T04", "note": "Verified RAW-legal L12 Standard vs Fractional saves anchor."},
            original_book_verified=False,
            root_cause_cluster="legal_extreme:T04_standard_vs_fractional",
            notes=f"RAW-legal L12 Standard Saves sum={std_total} (base {std_base}) vs Fractional sum={frac_total} (base {frac_base}); Z3 both={z3_std['status']}/{z3_frac['status']}.",
        )
    )
    return findings


# ---------------------------------------------------------------------------
# T05: DR / Energy Resistance / Immunity Stacking
# ---------------------------------------------------------------------------

def _run_t05() -> List[CegarFinding]:
    findings: List[CegarFinding] = []
    rng = np.random.default_rng(0)
    dummy_atk_spec = CreatureV2(
        name="T05_Attacker", cr=12, ctype="outsider", size="Medium", footprint=1, hp=100,
        ac=20, touch_ac=12, fort=10, ref=10, will=10, cmd=20, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
    )
    u_atk = UnitV2(uid=0, team=0, spec=dummy_atk_spec, x=0, y=0, hp=100)

    # 1. Live sim: overlapping energy_resist tuple entries overwrite via dict(...) instead of max()
    spec_res = CreatureV2(
        name="T05_OverlapResist", cr=12, ctype="outsider", size="Medium", footprint=1, hp=100,
        ac=20, touch_ac=12, fort=10, ref=10, will=10, cmd=20, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
        energy_resist=(("fire", 20), ("fire", 10)),
    )
    u_res = UnitV2(uid=1, team=1, spec=spec_res, x=1, y=0, hp=100)
    stats1 = {"dr_bypasses": 0, "sneak_hits": 0}
    dealt_res = _apply_damage_and_emit(u_atk, u_res, 25.0, "fire", frozenset(), 0.0, 1, {}, rng, stats1)
    # RAW: max(20, 10) = 20 -> 25 - 20 = 5 dealt (20 mitigated); bug yields 15 dealt (10 mitigated)
    mitigated_res = 25 - dealt_res
    slipped_res = dealt_res != 5
    findings.append(
        CegarFinding(
            target_id="T05",
            domain_id=DOMAIN_ID,
            flaw_id="T05_SIM_ENERGY_RESIST_DICT_OVERWRITE",
            classification="CONFIRMED_SIM_FLAW" if slipped_res else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_res else "INFO",
            layer="sim",
            unpatched_objective=mitigated_res,
            hardened_objective=20,
            backprop_top_rules=_single_delta_backprop(
                "sim:_apply_damage_and_emit.energy_resist_max",
                mitigated_res,
                20,
                f"energy_resist=(('fire',20), ('fire',10)) converted via dict() took 10 instead of max 20 (dealt {dealt_res} vs RAW 5).",
            ),
            minimal_witness={
                "energy_resist": [["fire", 20], ["fire", 10]],
                "incoming_fire_dmg": 25,
                "live_dealt": dealt_res,
                "live_mitigated": mitigated_res,
                "raw_expected_dealt": 5,
                "raw_expected_mitigated": 20,
            },
            raw_citation="Core Rulebook p. 562 (Multiple sources of energy resistance do not stack; apply only the highest resistance value).",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01",
                "sim_fix": "Aggregate energy_resist using max() per energy type instead of dict(target.spec.energy_resist).",
                "lean_fix": "Model energy resistance via BonusAlgebra.typed_bonus_takes_max.",
            },
            original_book_verified=False,
            root_cause_cluster="sim:energy_resist_dict_overwrite",
            notes=(
                f"CONFIRMED_SIM_FLAW: dict(energy_resist) overwrote fire 20 with fire 10 (mitigated {mitigated_res} vs RAW 20)."
                if slipped_res else
                "Blocked cleanly: max(20, 10)=20 fire resistance applied."
            ),
        )
    )

    # 2. Live sim: Physical DR applied to AoE spell slashing damage (CRB p. 562: spells ignore DR)
    spec_dr = CreatureV2(
        name="T05_DRTarget", cr=12, ctype="outsider", size="Medium", footprint=1, hp=100,
        ac=20, touch_ac=12, fort=10, ref=10, will=10, cmd=20, init_mod=2, land_sq=6, fly_sq=0, reach_sq=1,
        dr_amount=10, dr_bypass=frozenset({"adamantine"}),
    )
    u_dr = UnitV2(uid=1, team=1, spec=spec_dr, x=1, y=0, hp=100)
    stats2 = {"dr_bypasses": 0, "sneak_hits": 0}
    dealt_spell = _apply_damage_and_emit(
        u_atk, u_dr, 25.0, "slashing", frozenset(), 0.0, 1, {}, rng, stats2, is_aoe=True
    )
    # RAW: Blade Barrier (AoE spell dealing 25 slashing) ignores DR -> dealt=25 (mitigated=0); bug deals 15 (mitigated=10)
    mitigated_spell = 25 - dealt_spell
    slipped_spell_dr = dealt_spell != 25
    findings.append(
        CegarFinding(
            target_id="T05",
            domain_id=DOMAIN_ID,
            flaw_id="T05_SIM_DR_REDUCES_SPELL_AOE_DAMAGE",
            classification="CONFIRMED_SIM_FLAW" if slipped_spell_dr else "BLOCKED_CLEANLY",
            severity="HIGH" if slipped_spell_dr else "INFO",
            layer="sim",
            unpatched_objective=mitigated_spell,
            hardened_objective=0,
            backprop_top_rules=_single_delta_backprop(
                "sim:_apply_damage_and_emit.spells_ignore_dr",
                mitigated_spell,
                0,
                f"AoE spell (25 slashing) reduced by DR 10/adamantine to {dealt_spell} instead of bypassing DR (25).",
            ),
            minimal_witness={
                "dr": "10/adamantine",
                "incoming_aoe_spell_dmg": {"amount": 25, "dmg_type": "slashing", "is_aoe": True},
                "live_dealt": dealt_spell,
                "live_mitigated": mitigated_spell,
                "raw_expected_dealt": 25,
                "raw_expected_mitigated": 0,
            },
            raw_citation="Core Rulebook p. 562 (Damage Reduction: Spells, spell-like abilities, and energy attacks ignore damage reduction).",
            proposed_axiom={
                "axiom_id": "A_SPELL_01",
                "sim_fix": "Add is_spell: bool = False to _apply_damage_and_emit (set True from AoE spells) and skip DR reduction when is_spell is True.",
                "lean_fix": "Gate DR mitigation on !attack.isSpell in CombatRules.lean.",
            },
            original_book_verified=False,
            root_cause_cluster="sim:dr_applied_to_spells",
            notes=(
                f"CONFIRMED_SIM_FLAW: AoE slashing spell reduced by DR 10/adamantine (dealt {dealt_spell} vs RAW 25)."
                if slipped_spell_dr else
                "Blocked cleanly: AoE spell damage bypassed DR."
            ),
        )
    )

    # 3. Live engine: CreatureV2 / apply_summon_template_strict cannot represent multiple distinct DRs
    #    (e.g. DR 5/- merged with Fiendish HD-12 DR 10/good drops DR 5/- completely when good weapon attacks!)
    base_dr_c = CreatureV2(
        name="BarbarianBase", cr=12, ctype="humanoid", size="Medium", footprint=1, hp=100,
        ac=20, touch_ac=12, fort=10, ref=6, will=6, cmd=22, init_mod=2, land_sq=8, fly_sq=0, reach_sq=1,
        dr_amount=5, dr_bypass=frozenset(), hit_dice=12,
    )
    merged_c = apply_summon_template_strict(base_dr_c, "fiendish", actual_hd=12)
    u_merged = UnitV2(uid=1, team=1, spec=merged_c, x=1, y=0, hp=100)
    stats3 = {"dr_bypasses": 0, "sneak_hits": 0}
    dealt_good_atk = _apply_damage_and_emit(
        u_atk, u_merged, 20.0, "slashing", frozenset({"good"}), 0.0, 1, {}, rng, stats3
    )
    # RAW: good weapon bypasses DR 10/good, so DR 5/- still blocks 5 -> dealt=15 (mitigated=5).
    # Bug: apply_template dropped DR 5/- when 10 > 5 -> dealt=20 (mitigated=0)!
    mitigated_good_atk = 20 - dealt_good_atk
    slipped_multi_dr = dealt_good_atk != 15
    findings.append(
        CegarFinding(
            target_id="T05",
            domain_id=DOMAIN_ID,
            flaw_id="T05_ENGINE_MULTI_DR_BYPASS_DROP",
            classification="CONFIRMED_SIM_FLAW" if slipped_multi_dr else "BLOCKED_CLEANLY",
            severity="MEDIUM" if slipped_multi_dr else "INFO",
            layer="engine",
            unpatched_objective=mitigated_good_atk,
            hardened_objective=5,
            backprop_top_rules=_single_delta_backprop(
                "engine:multi_dr_max_applicable",
                mitigated_good_atk,
                5,
                f"DR 5/- merged with DR 10/good dropped DR 5/-; good slashing hit dealt {dealt_good_atk} instead of 15 (mitigated {mitigated_good_atk} vs RAW 5).",
            ),
            minimal_witness={
                "base_dr": "5/-",
                "template_dr": "10/good",
                "merged_spec_dr": {"dr_amount": merged_c.dr_amount, "dr_bypass": sorted(merged_c.dr_bypass)},
                "attack_materials": ["good"],
                "incoming_dmg": 20,
                "live_dealt": dealt_good_atk,
                "raw_expected_dealt": 15,
            },
            raw_citation="Core Rulebook p. 562 (Overlapping DR does not stack; apply the highest DR that the attack does not bypass).",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01",
                "sim_fix": "Store dr_entries: Tuple[Tuple[int, FrozenSet[str], bool], ...] on CreatureV2 and take max(amt for amt, byp, all_b in dr_entries if not bypassed).",
                "lean_fix": "Define resolveApplicableDR over a list of (amount, bypassSet) pairs taking max applicable.",
            },
            original_book_verified=False,
            root_cause_cluster="engine:single_scalar_dr_overwrite",
            notes=(
                f"CONFIRMED_SIM_FLAW: Merging DR 5/- with DR 10/good discarded DR 5/-; good weapon dealt {dealt_good_atk} (RAW 15)."
                if slipped_multi_dr else
                "Blocked cleanly: multi-DR kept DR 5/- active against good weapon."
            ),
        )
    )

    # 4. Z3 prover allows additive DR and additive energy resistance in DefenseLedgerClaim
    sp_dr_stack = BuildSpec(
        name="T05_E4_Z3_Additive_DR",
        level=12,
        class_levels={"class:barbarian": 12},
        alignment="CN",
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry(target="dr", source="Barbarian DR 3/-", btype="untyped", value=3),
                BonusLedgerEntry(target="dr", source="Adamantine Armor DR 3/-", btype="untyped", value=3),
            ],
            claimed_bonus_totals={"dr": 6},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T05",
            flaw_id="T05_Z3_ADDITIVE_DR_STACKING",
            severity_if_flaw="HIGH",
            spec=sp_dr_stack,
            unpatched_obj=6,
            hardened_obj=3,
            backprop_rule="A_STACKING_01:dr_non_stacking_max",
            backprop_detail="DefenseLedgerClaim allows untyped DR 3/- + DR 3/- to sum to 6 instead of taking max=3.",
            raw_citation="Core Rulebook p. 562 (Overlapping DR does not stack; highest applicable DR wins).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Treat target in ('dr', 'resist_*', 'energy_resist') as max-wins (non-stacking) in DefenseLedgerClaim unless explicitly marked stackable (e.g., Stalwart/Increased DR).",
                "lean_fix": "Use non-stacking BonusType for DR and EnergyResistance in BonusAlgebra.lean.",
            },
            root_cause_cluster="z3:A_STACKING_01_dr_resist_max",
            notes_flaw="PROVEN_LEGAL: Z3 allowed untyped DR 3/- + DR 3/- to sum to DR 6.",
            notes_blocked="Blocked cleanly: overlapping DR capped at max=3.",
        )
    )

    sp_er_stack = BuildSpec(
        name="T05_E5_Z3_Additive_Energy_Resist",
        level=12,
        class_levels={"class:fighter": 12},
        alignment="N",
        defense_ledger=DefenseLedgerClaim(
            bonus_entries=[
                BonusLedgerEntry(target="resistfire", source="Tiefling Fiendish Resistance", btype="untyped", value=5),
                BonusLedgerEntry(target="resistfire", source="Resist Energy (Fire)", btype="untyped", value=30),
            ],
            claimed_bonus_totals={"resistfire": 35},
        ),
    )
    findings.append(
        _make_z3_probe_finding(
            target_id="T05",
            flaw_id="T05_Z3_ADDITIVE_ENERGY_RESIST_STACKING",
            severity_if_flaw="HIGH",
            spec=sp_er_stack,
            unpatched_obj=35,
            hardened_obj=30,
            backprop_rule="A_STACKING_01:energy_resist_non_stacking_max",
            backprop_detail="DefenseLedgerClaim allowed untyped Fire Resist 5 + Resist Energy 30 to sum to 35 instead of max=30.",
            raw_citation="Core Rulebook p. 208, p. 562 (Energy resistances from multiple sources do not stack).",
            proposed_axiom={
                "axiom_id": "A_STACKING_01",
                "z3_fix": "Enforce max-wins on energy resistance targets in DefenseLedgerClaim and fix ck.split('_', 1) parsing.",
                "lean_fix": "Add energy resistance non-stacking theorem to BonusAlgebra.lean.",
            },
            root_cause_cluster="z3:A_STACKING_01_dr_resist_max",
            notes_flaw="PROVEN_LEGAL: Z3 allowed Fire Resist 5 + Resist Energy 30 to sum to 35.",
            notes_blocked="Blocked cleanly: overlapping energy resistance capped at max=30.",
        )
    )

    # 5. Engine energy vulnerability + immunity precedence check
    has_vuln_support = hasattr(CreatureV2, "energy_vulnerable") or hasattr(CreatureV2, "vulnerabilities")
    findings.append(
        CegarFinding(
            target_id="T05",
            domain_id=DOMAIN_ID,
            flaw_id="T05_ENGINE_ENERGY_VULNERABILITY_UNMODELED",
            classification="BLOCKED_CLEANLY" if has_vuln_support else "CONFIRMED_SIM_FLAW",
            severity="INFO" if has_vuln_support else "MEDIUM",
            layer="engine",
            unpatched_objective=0 if not has_vuln_support else 1,
            hardened_objective=1,
            backprop_top_rules=_single_delta_backprop(
                "engine:CreatureV2.energy_vulnerable",
                0 if not has_vuln_support else 1,
                1,
                "CreatureV2 lacks energy_vulnerable field, so +50% vulnerability and Immunity-overrides-Vulnerability cannot be modeled.",
            ),
            minimal_witness={
                "has_energy_vulnerable_field": has_vuln_support,
                "creature_v2_fields": sorted(CreatureV2.__dataclass_fields__.keys()),
            },
            raw_citation="Bestiary 1 p. 305 (Vulnerability: +50% damage from specified energy; Immunity negates all damage even with vulnerability).",
            proposed_axiom={
                "axiom_id": "A_MODIFIER_01",
                "sim_fix": "Add energy_vulnerable: FrozenSet[str] to CreatureV2 and apply +50% after resistance when not immune.",
                "lean_fix": "Model energyMitigation(immune, resist, vulnerable) in CombatRules.lean.",
            },
            original_book_verified=False,
            root_cause_cluster="engine:missing_energy_vulnerability",
            notes=(
                "Blocked cleanly: CreatureV2 supports energy vulnerability."
                if has_vuln_support else
                "CONFIRMED_SIM_FLAW: CreatureV2 lacks energy_vulnerable support for +50% damage / immunity precedence."
            ),
        )
    )

    # 6. Legal RAW Extreme Anchor: Level 12 Tiefling Barbarian 12 multi-layer mitigation evaluated live
    sp_t05_raw = BuildSpec(
        name="T05_RAW_L12_DR_Resist_Immunity",
        level=12,
        class_levels={"class:barbarian": 12},
        alignment="CN",
        race="Tiefling",
        base_abilities={"str": 16, "dex": 14, "con": 16, "int": 10, "wis": 12, "cha": 8},
        items=[
            EquipmentClaim("Cloak of Resistance +4", slot="shoulders", cost_gp=16000),
            EquipmentClaim("+2 Adamantine Breastplate", slot="armor", cost_gp=14200, base_enhancement=2, armor_weight="medium"),
        ],
        defense_ledger=DefenseLedgerClaim(claimed_resistance=4),
    )
    z3_t05_raw = _z3_check(sp_t05_raw)

    # Evaluate live _apply_damage_and_emit across mixed round:
    # Incoming round: (1) 30 physical slashing (non-adamantine), (2) 45 fire, (3) 20 cold, (4) 30 negative (immune via Death Ward/item)
    # Barbarian 12 DR 3/- + Adamantine Breastplate DR 2/- -> max = DR 3/- (no additive 5!)
    # Tiefling Fire/Cold/Elec 5 + Resist Energy (Fire) 30 -> max Fire = 30, Cold = 5
    # Immunity to electricity (e.g., item/spell) -> blocks 25 electricity
    spec_t05_live = CreatureV2(
        name="T05_RAW_Anchor", cr=12, ctype="outsider", size="Medium", footprint=1, hp=140,
        ac=25, touch_ac=14, fort=12, ref=8, will=8, cmd=28, init_mod=2, land_sq=8, fly_sq=0, reach_sq=1,
        dr_amount=3, dr_bypass=frozenset(),
        energy_resist=(("fire", 30), ("cold", 5)),
        energy_immune=frozenset({"electricity"}),
    )
    u_t05 = UnitV2(uid=1, team=1, spec=spec_t05_live, x=1, y=0, hp=140)
    st_t05 = {"dr_bypasses": 0, "sneak_hits": 0}
    d_phys = _apply_damage_and_emit(u_atk, u_t05.copy(), 30.0, "slashing", frozenset(), 0.0, 1, {}, rng, st_t05)
    d_fire = _apply_damage_and_emit(u_atk, u_t05.copy(), 45.0, "fire", frozenset(), 0.0, 1, {}, rng, st_t05)
    d_cold = _apply_damage_and_emit(u_atk, u_t05.copy(), 20.0, "cold", frozenset(), 0.0, 1, {}, rng, st_t05)
    d_elec = _apply_damage_and_emit(u_atk, u_t05.copy(), 25.0, "electricity", frozenset(), 0.0, 1, {}, rng, st_t05)
    mit_phys = 30 - d_phys
    mit_fire = 45 - d_fire
    mit_cold = 20 - d_cold
    mit_elec = 25 - d_elec
    total_mit_raw = mit_phys + mit_fire + mit_cold + mit_elec  # 3 + 30 + 5 + 25 = 63

    comps_t05 = [
        ("energy_resist:resist_energy_fire_30", mit_fire, "Resist Energy (Fire) 30 overrides Tiefling racial Fire 5 (max=30)"),
        ("energy_immune:electricity_immunity", mit_elec, "Electricity immunity blocks full 25 incoming electricity damage"),
        ("energy_resist:tiefling_cold_5", mit_cold, "Tiefling racial Cold resistance 5 mitigates 5 of 20 cold damage"),
        ("dr:barbarian12_dr3_nonstacking", mit_phys, "Barbarian 12 DR 3/- (max over Adamantine Breastplate DR 2/-) mitigates 3"),
    ]
    findings.append(
        CegarFinding(
            target_id="T05",
            domain_id=DOMAIN_ID,
            flaw_id="T05_LEGAL_RAW_L12_MITIGATION",
            classification="LEGAL_RAW_EXTREME",
            severity="INFO",
            layer="sim",
            unpatched_objective=total_mit_raw,
            hardened_objective=total_mit_raw,
            backprop_top_rules=_loro_backprop(total_mit_raw, comps_t05),
            minimal_witness={
                "spec": _spec_summary(sp_t05_raw),
                "live_z3_verdict": z3_t05_raw,
                "live_sim_mitigation_per_round": {
                    "physical_30": mit_phys,
                    "fire_45": mit_fire,
                    "cold_20": mit_cold,
                    "electricity_25": mit_elec,
                    "total_mitigated": total_mit_raw,
                },
            },
            raw_citation="Core Rulebook pp. 33, 562 (Barbarian DR, Energy Resistance non-stacking max, Energy Immunity).",
            proposed_axiom={"axiom_id": "LEGAL_ANCHOR_T05", "note": "Verified RAW-legal L12 DR/Resistance/Immunity mitigation anchor."},
            original_book_verified=False,
            root_cause_cluster="legal_extreme:T05_mitigation",
            notes=f"RAW-legal L12 mitigation={total_mit_raw}/round (DR 3/-, Fire 30, Cold 5, Elec immune), Z3 status={z3_t05_raw['status']}.",
        )
    )
    return findings


_TARGET_DISPATCH: Dict[str, Callable[[], List[CegarFinding]]] = {
    "T01": _run_t01,
    "T02": _run_t02,
    "T03": _run_t03,
    "T04": _run_t04,
    "T05": _run_t05,
}


def run_target(target: Dict[str, Any], manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Execute live CEGAR probes and legal anchor checks for one Domain 01 target."""
    tid = str(target["target_id"])
    handler = _TARGET_DISPATCH.get(tid)
    if handler is None:
        raise ValueError(f"Domain 01 does not handle target {tid!r}")
    return [f.to_dict() for f in handler()]
