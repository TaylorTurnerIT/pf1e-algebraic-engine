#!/usr/bin/env python3
"""
Pathfinder 1e Bestiary (1-4) Monster Creation Rule Audit & Unsupervised Archetype Analysis.
"""
import json
import math
import re
import collections
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.spatial.distance import pdist, squareform
from scipy.cluster.hierarchy import linkage, fcluster
from sklearn.cluster import HDBSCAN, AgglomerativeClustering
from sklearn.decomposition import NMF, PCA
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier, export_text

# ============================================================================
# 1. Official PF1e Tables (Bestiary Appendix 1: Monster Creation)
# ============================================================================

# CR: (HP, AC, HighAtk, LowAtk, HighDmg, LowDmg, PrimaryDC, SecondaryDC, GoodSave, PoorSave)
CR_TABLE = {
    0.5: (10, 11, 1, 0, 4, 3, 11, 8, 3, 0),
    1: (15, 12, 2, 1, 7, 5, 12, 9, 4, 1),
    2: (20, 14, 4, 3, 10, 7, 13, 9, 5, 1),
    3: (30, 15, 6, 4, 13, 9, 14, 10, 6, 2),
    4: (40, 17, 8, 6, 16, 12, 15, 10, 7, 3),
    5: (55, 18, 10, 7, 20, 15, 15, 11, 8, 4),
    6: (70, 19, 12, 8, 25, 18, 16, 11, 9, 5),
    7: (85, 20, 13, 10, 30, 22, 17, 12, 10, 6),
    8: (100, 21, 15, 11, 35, 26, 18, 12, 11, 7),
    9: (115, 23, 17, 12, 40, 30, 18, 13, 12, 8),
    10: (130, 24, 18, 13, 45, 33, 19, 13, 13, 9),
    11: (145, 25, 19, 14, 50, 37, 20, 14, 14, 10),
    12: (160, 27, 21, 15, 55, 41, 21, 15, 15, 11),
    13: (180, 28, 22, 16, 60, 45, 21, 15, 16, 12),
    14: (200, 29, 23, 17, 65, 48, 22, 16, 17, 12),
    15: (220, 30, 24, 18, 70, 52, 23, 16, 18, 13),
    16: (240, 31, 26, 19, 80, 60, 24, 17, 19, 14),
    17: (270, 32, 27, 20, 90, 67, 24, 18, 20, 15),
    18: (300, 33, 28, 21, 100, 75, 25, 18, 20, 16),
    19: (330, 34, 29, 22, 110, 82, 26, 19, 21, 16),
    20: (370, 36, 30, 23, 120, 90, 27, 20, 22, 17),
    21: (400, 37, 31, 24, 130, 98, 27, 20, 23, 18),
    22: (440, 39, 32, 25, 140, 105, 28, 21, 23, 18),
    23: (480, 40, 33, 26, 150, 113, 29, 22, 24, 19),
    24: (520, 42, 35, 27, 165, 124, 30, 23, 25, 20),
    25: (560, 43, 36, 28, 180, 135, 30, 24, 26, 21),
    26: (600, 44, 37, 29, 195, 145, 31, 25, 27, 22),
    27: (640, 45, 38, 30, 210, 155, 32, 26, 28, 23),
    28: (680, 46, 39, 31, 225, 165, 33, 27, 29, 24),
    29: (720, 47, 40, 32, 240, 175, 33, 27, 30, 25),
    30: (760, 49, 41, 33, 255, 185, 34, 28, 31, 26),
}

# Type: (hd_die, bab_num, bab_den, good_saves_rule)
# good_saves_rule is either exact set or ("any", k)
TYPE_TABLE = {
    "aberration": (8, 3, 4, {"will"}),
    "animal": (8, 3, 4, {"fort", "ref"}),
    "construct": (10, 1, 1, set()),
    "dragon": (12, 1, 1, {"fort", "ref", "will"}),
    "fey": (6, 1, 2, {"ref", "will"}),
    "humanoid": (8, 3, 4, ("any", 1)),
    "magical beast": (10, 1, 1, {"fort", "ref"}),
    "monstrous humanoid": (10, 1, 1, {"ref", "will"}),
    "ooze": (8, 3, 4, set()),
    "outsider": (10, 1, 1, ("any", 2)),
    "plant": (8, 3, 4, {"fort"}),
    "undead": (8, 3, 4, {"will"}),
    "vermin": (8, 3, 4, {"fort"}),
}

SIZE_AC_MOD = {
    "Fine": 8, "Diminutive": 4, "Tiny": 2, "Small": 1, "Medium": 0,
    "Large": -1, "Huge": -2, "Gargantuan": -4, "Colossal": -8,
}
SIZE_CMB_MOD = {k: -v for k, v in SIZE_AC_MOD.items()}
CONSTRUCT_BONUS_HP = {
    "Fine": 0, "Diminutive": 0, "Tiny": 0, "Small": 10, "Medium": 20,
    "Large": 30, "Huge": 40, "Gargantuan": 60, "Colossal": 80,
}

# ============================================================================
# 2. Parsing Helpers
# ============================================================================

def parse_cr(cr_val):
    if cr_val is None:
        return None
    s = str(cr_val).strip()
    if "/" in s:
        a, b = s.split("/", 1)
        return float(a) / float(b)
    try:
        return float(s)
    except ValueError:
        return None

def parse_hd(hd_str):
    if not hd_str:
        return None, None, None
    # Match first XdY(+/-Z)
    m = re.search(r"(\d+)d(\d+)(?:\s*([+-]\s*\d+))?", str(hd_str))
    if not m:
        return None, None, None
    hd = int(m.group(1))
    die = int(m.group(2))
    bonus = int(m.group(3).replace(" ", "")) if m.group(3) else 0
    # Check if there are multiple HD terms (e.g. multiclass / mixed)
    all_dice = re.findall(r"(\d+)d(\d+)", str(hd_str))
    if len(all_dice) > 1:
        hd = sum(int(x[0]) for x in all_dice)
    return hd, die, bonus

def parse_abilities(ab_str):
    res = {"Str": None, "Dex": None, "Con": None, "Int": None, "Wis": None, "Cha": None}
    if not ab_str:
        return res
    for stat in res:
        m = re.search(rf"\b{stat}\s+(\d+|—|-)", str(ab_str), re.I)
        if m:
            v = m.group(1)
            res[stat] = None if v in ("—", "-") else int(v)
    return res

def ability_mod(val):
    if val is None:
        return None
    return (val - 10) // 2

def parse_ac(ac_str):
    if not ac_str:
        return None, None, None
    s = str(ac_str)
    m_ac = re.match(r"\s*(-?\d+)", s)
    m_touch = re.search(r"touch\s*(-?\d+)", s, re.I)
    m_ff = re.search(r"flat-footed\s*(-?\d+)", s, re.I)
    return (
        int(m_ac.group(1)) if m_ac else None,
        int(m_touch.group(1)) if m_touch else None,
        int(m_ff.group(1)) if m_ff else None,
    )

def parse_ac_mods_sum(ac_mods_str):
    if not ac_mods_str:
        return None
    s = str(ac_mods_str).strip()
    m_par = re.search(r"\(([^)]+)\)", s)
    if m_par:
        s = m_par.group(1)
    # Split on commas, grab leading signed integer per component
    parts = [p.strip() for p in s.split(",") if p.strip()]
    total = 0
    found = 0
    for p in parts:
        # Ignore conditional notes like "+4 vs. ..." or "; +2 ..."
        if ";" in p:
            p = p.split(";")[0].strip()
        m = re.match(r"([+-]\d+)\b", p)
        if m:
            total += int(m.group(1))
            found += 1
    return total if found > 0 else None

def parse_int_field(val):
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return int(val)
    m = re.search(r"([+-]?\d+)", str(val))
    return int(m.group(1)) if m else None

def parse_dice_avg(expr):
    """Parse damage inside parentheses like '1d8+14/x3 plus 1d6 fire' -> avg damage."""
    if not expr:
        return 0.0
    total = 0.0
    # Safely strip crit ranges/multipliers like /19-20, /19- 20, /17-20/x3, /×3, /3
    cleaned = re.sub(r"/\s*[\d\s\-x×/]+", " ", expr)
    parts = re.split(r"\bplus\b", cleaned, flags=re.I)
    for idx, part in enumerate(parts):
        # Skip ability damage/drain/bleed/negative levels unless explicit energy dice
        if idx > 0 and re.search(r"\b(str|dex|con|int|wis|cha|bleed|drain|level|poison|disease|grab|trip|push|pull|stun|daze|burn|entangle|web|swallow|paralysis|engulf|attach)\b", part, re.I):
            if not re.search(r"\b(fire|cold|acid|electricity|sonic|negative energy|positive energy|unholy|holy|force|vicious)\b", part, re.I):
                continue
        for m in re.finditer(r"(\d+)d(\d+)(?:\s*([+-]\s*\d+))?", part):
            n, d = int(m.group(1)), int(m.group(2))
            if d > 20:  # sanity guard against malformed text
                continue
            mod = int(m.group(3).replace(" ", "")) if m.group(3) else 0
            total += max(1.0, n * (d + 1) / 2.0 + mod)
        if idx == 0 and total == 0.0:
            m_flat = re.match(r"\s*(\d+)\b", part)
            if m_flat:
                total += float(m_flat.group(1))
    return total

def split_outside_parens(text, sep_regex):
    """Split text on regex only when paren depth == 0."""
    chunks = []
    depth = 0
    buf = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
        elif depth == 0:
            m = re.match(sep_regex, text[i:], re.I)
            if m:
                chunks.append("".join(buf).strip())
                buf = []
                i += m.end()
                continue
            buf.append(ch)
            i += 1
        else:
            buf.append(ch)
            i += 1
    if buf:
        chunks.append("".join(buf).strip())
    return [c for c in chunks if c]

def parse_attack_block(block_str):
    """Return (best_atk_bonus, best_routine_dpr, has_touch_attack, num_attacks_in_best)."""
    if not block_str or not str(block_str).strip():
        return None, 0.0, False, 0
    s = str(block_str).strip()
    alternatives = split_outside_parens(s, r"\bor\b")
    best_dpr = 0.0
    best_atk = None
    best_n_atks = 0
    has_touch = False

    for alt in alternatives:
        clauses = split_outside_parens(alt, r",|\band\b")
        alt_dpr = 0.0
        alt_atk = None
        alt_n = 0
        for clause in clauses:
            if not clause:
                continue
            # Check touch
            if re.search(r"\btouch\b", clause, re.I):
                has_touch = True
            # Swarm auto-hit: swarm (3d6 ...)
            if re.search(r"\bswarm\b", clause, re.I):
                m_p = re.search(r"\(([^)]+)\)", clause)
                if m_p:
                    alt_dpr += parse_dice_avg(m_p.group(1))
                    alt_n += 1
                continue
            # Extract count prefix e.g. "2 claws +6 (1d4+4)" or "4 tentacles +10 (...)"
            # Avoid matching weapon enhancement "+2 warhammer"
            m_cnt = re.match(r"^\s*(\d+)\s+[a-zA-Z]", clause)
            count = int(m_cnt.group(1)) if m_cnt else 1
            # Extract damage paren (last paren that has dice or digits, skipping (+5 Str bonus))
            parens = re.findall(r"\(([^)]+)\)", clause)
            dmg_paren = ""
            for p in reversed(parens):
                if not re.search(r"\b(str|strength|dex|bonus)\b", p, re.I):
                    dmg_paren = p
                    break
            # Extract attack bonuses before dmg_paren: look for +X/+Y/+Z or +X or -X
            # Remove parens first so (+5 Str) or (1d8+4) isn't matched as attack bonus
            no_parens = re.sub(r"\([^)]*\)", " ", clause)
            # Remove leading magic weapon enhancement like "+2 " or "+1 flaming "
            no_enh = re.sub(r"^\s*(?:\d+\s+)?\+\d+\s+[a-zA-Z]", " ", no_parens)
            m_bonuses = re.findall(r"([+-]\d+(?:/[+-]\d+)*)", no_enh)
            bonuses = []
            if m_bonuses:
                # Take the last bonus chain (right before damage)
                bonuses = [int(x) for x in m_bonuses[-1].split("/")]
            if bonuses:
                for b in bonuses:
                    if alt_atk is None or b > alt_atk:
                        alt_atk = b
                n_hits = count * len(bonuses)
            else:
                n_hits = count
            dmg = parse_dice_avg(dmg_paren)
            alt_dpr += n_hits * dmg
            alt_n += n_hits
        if alt_dpr > best_dpr or (alt_dpr == best_dpr and (best_atk is None or (alt_atk is not None and alt_atk > best_atk))):
            best_dpr = alt_dpr
            best_atk = alt_atk
            best_n_atks = alt_n
    return best_atk, best_dpr, has_touch, best_n_atks

def parse_speeds(speed_str):
    s = str(speed_str or "")
    land = 0
    m_land = re.match(r"\s*(\d+)\s*ft", s)
    if m_land:
        land = int(m_land.group(1))
    def get_mode(mode):
        m = re.search(rf"\b{mode}\s+(\d+)\s*ft", s, re.I)
        return int(m.group(1)) if m else 0
    fly = get_mode("fly")
    swim = get_mode("swim")
    burrow = get_mode("burrow")
    climb = get_mode("climb")
    max_spd = max(land, fly, swim, burrow, climb, 5)
    return land, fly, swim, burrow, climb, max_spd

def parse_reach(reach_str):
    m = re.search(r"(\d+)\s*ft", str(reach_str or ""))
    return int(m.group(1)) if m else 5

def parse_max_dc(entry):
    fields = ["SpecialAttacks", "Aura", "SpecialAbilities", "SpellLikeAbilities", "SpellsPrepared", "SpellsKnown", "DefensiveAbilities"]
    txt = " ".join(str(entry.get(f) or "") for f in fields)
    dcs = [int(x) for x in re.findall(r"\bDC\s*(\d+)\b", txt)]
    return max(dcs) if dcs else None

def extract_capability_tags(entry, ab, speeds, reach, has_touch, has_ranged):
    land, fly, swim, burrow, climb, _ = speeds
    def f(name): return str(entry.get(name) or "")
    all_combat = " ".join([
        f("Melee"), f("Ranged"), f("SpecialAttacks"), f("SpecialAbilities"),
        f("DefensiveAbilities"), f("Aura"), f("Feats"), f("SQ"), f("SubType"),
        f("DR"), f("SR"), f("Immune"), f("Resist"), f("HP_Mods"), f("Senses"),
        f("SpellLikeAbilities"), f("SpellsPrepared"), f("SpellsKnown"),
    ]).lower()
    off_txt = " ".join([f("Melee"), f("Ranged"), f("SpecialAttacks"), f("SpecialAbilities"), f("Aura"), f("Feats")]).lower()
    sla_txt = f("SpellLikeAbilities").lower()
    spell_txt = (f("SpellsPrepared") + " " + f("SpellsKnown")).lower()
    sub_txt = f("SubType").lower()

    # Count SLAs roughly by comma/semicolon entries
    sla_count = len(re.findall(r"(at will|constant|\d+/day|\d+/week)", sla_txt))
    has_spells = bool(spell_txt.strip())

    tags = {
        "fly": int(fly > 0),
        "swim_or_aquatic": int(swim > 0 or "aquatic" in sub_txt),
        "burrow_or_climb": int(burrow > 0 or climb > 0),
        "high_speed": int(max(land, fly) >= 50),
        "reach_gt_5": int(reach > 5),
        "ranged_capable": int(has_ranged),
        "touch_attack": int(has_touch or bool(re.search(r"\btouch\b", f("Melee").lower() + " " + f("Ranged").lower()))),
        "pounce_or_rake": int(bool(re.search(r"\b(pounce|rake|trample|powerful charge)\b", off_txt))),
        "grab_constrict": int(bool(re.search(r"\b(grab|constrict|pull|attach|engulf)\b", off_txt))),
        "swallow_whole": int(bool(re.search(r"\bswallow whole\b", off_txt))),
        "sneak_stealth": int(bool(re.search(r"\b(sneak attack|invisibility|stealthy|shadow blend|spring attack|flyby attack)\b", all_combat))),
        "breath_or_aoe": int(bool(re.search(r"\b(breath weapon|line of|cone of|burst of|web|whirlwind)\b", off_txt))),
        "gaze_or_aura": int(bool(f("Aura").strip()) or bool(re.search(r"\bgaze\b", off_txt))),
        "poison_disease": int(bool(re.search(r"\b(poison|disease|bleed|disease|curse)\b", off_txt))),
        "drain_or_level": int(bool(re.search(r"\b(energy drain|ability drain|ability damage|str drain|con drain|cha drain|blood drain|negative level)\b", off_txt))),
        "control_status": int(bool(re.search(r"\b(paraly[sz]|stun|daze|confus|dominate|charm|fear|frightful presence|petrif|entangle|trip|nauseat|blind|sleep|hold )\b", off_txt))),
        "spellcasting": int(has_spells),
        "sla_heavy": int(sla_count >= 3),
        "incorporeal": int("incorporeal" in sub_txt or "incorporeal" in f("DefensiveAbilities").lower()),
        "swarm": int("swarm" in sub_txt),
        "regen_fast_heal": int(bool(re.search(r"\b(regeneration|fast healing)\b", all_combat))),
        "dr_or_sr": int(bool(f("DR").strip()) or bool(f("SR").strip())),
        "mindless": int(ab["Int"] is None),
    }
    return tags

# ============================================================================
# 3. Hard Derivation Rule Checker
# ============================================================================

def audit_hard_rules(name, entry, hd, die, hp_bonus, ab, ac_tuple, ac_mods_sum):
    violations = []
    ctype = (entry.get("Type") or "").lower().strip()
    size = (entry.get("Size") or "").strip()
    feats = (entry.get("Feats") or "").lower()
    sub = (entry.get("SubType") or "").lower()
    spec = (entry.get("SpecialAbilities") or "").lower() + " " + (entry.get("SQ") or "").lower()

    if ctype not in TYPE_TABLE or hd is None or die is None:
        return violations

    exp_die, bab_n, bab_d, good_saves = TYPE_TABLE[ctype]

    # 1. Hit Die size mismatch
    if die != exp_die:
        violations.append(("HD_DIE", f"d{die} vs expected d{exp_die} for {ctype}", die - exp_die))

    # 2. BAB mismatch
    bab = parse_int_field(entry.get("BaseAtk"))
    exp_bab = (hd * bab_n) // bab_d
    if bab is not None and bab != exp_bab:
        violations.append(("BAB", f"BAB {bab} vs expected {exp_bab} ({hd} HD {ctype})", bab - exp_bab))

    # 3. HP formula mismatch (separate known special rules: Mythic, Constructed Outsiders, Desecrating Aura)
    hp = parse_int_field(entry.get("HP"))
    is_mythic = bool(entry.get("Mythic")) or ("mythic" in sub)
    aura_txt = (entry.get("Aura") or "").lower()
    def_txt = (entry.get("DefensiveAbilities") or "").lower()
    if hp is not None:
        base_hd_hp = int(hd * (die + 1) / 2)
        if ctype == "construct":
            stat_hp = CONSTRUCT_BONUS_HP.get(size, 0)
        elif ctype == "undead":
            cha_m = ability_mod(ab["Cha"]) or 0
            stat_hp = hd * cha_m
        else:
            con_m = ability_mod(ab["Con"]) or 0
            stat_hp = hd * con_m
        toughness_hp = max(3, hd) if "toughness" in feats else 0
        exp_hp = max(1, base_hd_hp + stat_hp + toughness_hp)
        diff_hp = hp - exp_hp
        if abs(diff_hp) >= 2:
            if is_mythic:
                violations.append(("HP_RULE_MYTHIC", f"HP {hp} vs base {exp_hp} (+{diff_hp} Mythic rank HP)", diff_hp))
            elif "desecrating aura" in aura_txt and abs(diff_hp - 2 * hd) <= 1:
                violations.append(("HP_RULE_DESECRATE", f"HP {hp} vs base {exp_hp} (+{diff_hp} = +2/HD Desecrating Aura)", diff_hp))
            elif "inevitable" in sub and abs(diff_hp - CONSTRUCT_BONUS_HP.get(size, 0)) <= 1:
                violations.append(("HP_RULE_CONSTRUCTED", f"HP {hp} vs base {exp_hp} (+{diff_hp} Constructed size HP on Outsider)", diff_hp))
            elif "armor training" in spec or "change shape" in spec and die != exp_die:
                violations.append(("HP_CLASS_MISSING", f"HP {hp} vs racial {exp_hp} (likely missing Class field)", diff_hp))
            else:
                violations.append(("HP_ERRATA", f"HP {hp} vs expected {exp_hp} ({hd}d{die}, stat={stat_hp}, tough={toughness_hp})", diff_hp))

    # 4. AC breakdown sum mismatch
    ac, touch, ff = ac_tuple
    if ac is not None and ac_mods_sum is not None:
        exp_ac = 10 + ac_mods_sum
        if ac != exp_ac:
            violations.append(("AC_SUM", f"AC {ac} vs 10 + mods ({exp_ac})", ac - exp_ac))

    # 5. CMB mismatch (excluding swarms/incorporeal/special exceptions)
    cmb = parse_int_field(entry.get("CMB"))
    if cmb is not None and bab is not None and size in SIZE_CMB_MOD and "swarm" not in sub and "incorporeal" not in sub:
        str_m = ability_mod(ab["Str"])
        dex_m = ability_mod(ab["Dex"])
        use_dex = (size in ("Fine", "Diminutive", "Tiny")) or ("agile maneuvers" in feats)
        stat_m = dex_m if (use_dex and dex_m is not None) else str_m
        if stat_m is not None:
            exp_cmb = bab + stat_m + SIZE_CMB_MOD[size]
            # Check if grab/improved maneuver note exists? Base CMB shouldn't include "+4 grapple"
            if cmb != exp_cmb:
                # Could be Weapon Finesse or Agile Maneuvers or racial CMB bonus
                violations.append(("CMB", f"CMB {cmb} vs expected {exp_cmb}", cmb - exp_cmb))

    # 6. Mindless creature with non-bonus feats
    if ab["Int"] is None and feats.strip():
        # Split feats and check if any lack 'b' bonus marker
        feat_list = [x.strip() for x in feats.split(",") if x.strip()]
        non_bonus = [x for x in feat_list if not re.search(r"\bb\s*$", x) and not re.search(r"\(b\)", x)]
        if non_bonus:
            violations.append(("MINDLESS_FEATS", f"Int — but has non-marked feats: {', '.join(non_bonus[:3])}", len(non_bonus)))

    return violations

# ============================================================================
# 4. Convex Archetypal Analysis (Cutler & Breiman 1994)
# ============================================================================

def project_simplex(v):
    """Project vector v onto the probability simplex {x >= 0, sum(x) = 1}."""
    n = len(v)
    u = np.sort(v)[::-1]
    cssv = np.cumsum(u) - 1
    ind = np.arange(1, n + 1)
    cond = u - cssv / ind > 0
    rho = ind[cond][-1]
    theta = cssv[cond][-1] / float(rho)
    return np.maximum(v - theta, 0.0)

def solve_simplex_ls(A, b, n_iter=40):
    """Minimize ||A x - b||^2 s.t. x >= 0, sum(x) = 1 via projected gradient / FISTA."""
    m = A.shape[1]
    AtA = A.T @ A
    Atb = A.T @ b
    L = np.linalg.norm(AtA, ord=2) + 1e-8
    x = np.ones(m) / m
    y = x.copy()
    t = 1.0
    for _ in range(n_iter):
        grad = AtA @ y - Atb
        x_new = project_simplex(y - grad / L)
        t_new = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t * t))
        y = x_new + ((t - 1.0) / t_new) * (x_new - x)
        x = x_new
        t = t_new
    return x

def archetypal_analysis(X, k=6, n_outer=25, seed=42):
    """
    X: (n, d). Find Z = B @ X (k, d) where rows of B are on simplex,
    and A (n, k) with rows on simplex, minimizing ||X - A @ Z||_F^2.
    """
    rng = np.random.default_rng(seed)
    n, d = X.shape
    # FurthestSum initialization (exact extreme-corner seeding)
    idx = [int(rng.integers(0, n))]
    dists = np.full(n, np.inf)
    for _ in range(k - 1):
        d_new = np.sum((X - X[idx[-1]]) ** 2, axis=1)
        dists = np.minimum(dists, d_new)
        idx.append(int(np.argmax(dists)))
    Z = X[idx].copy()
    A = np.zeros((n, k))

    for it in range(n_outer):
        # Update A: each row minimizes ||Z^T a_i - x_i||^2 on simplex
        Zt = Z.T
        for i in range(n):
            A[i] = solve_simplex_ls(Zt, X[i], n_iter=25)
        # Update Z = B X: solve Z_unconstrained = pinv(A) X, then project each archetype z_j onto conv(X)
        # More accurately, solve for each archetype column sequentially
        for j in range(k):
            a_j = A[:, j]
            denom = float(a_j @ a_j)
            if denom < 1e-8:
                continue
            others = A @ Z - np.outer(a_j, Z[j])
            target_z = (a_j @ (X - others)) / denom
            # Express target_z as convex combination of X (use top 60 nearest/extreme candidates for speed)
            # Candidate pool: 40 highest-norm + 40 nearest to target_z
            d_to_t = np.sum((X - target_z) ** 2, axis=1)
            cand = np.unique(np.concatenate([np.argsort(d_to_t)[:40], np.argsort(-np.sum(X**2, axis=1))[:40]]))
            b_sub = solve_simplex_ls(X[cand].T, target_z, n_iter=35)
            Z[j] = b_sub @ X[cand]

    # Final A pass
    Zt = Z.T
    for i in range(n):
        A[i] = solve_simplex_ls(Zt, X[i], n_iter=40)
    recon = A @ Z
    r2 = 1.0 - np.sum((X - recon) ** 2) / np.sum((X - X.mean(axis=0)) ** 2)
    return A, Z, r2

# ============================================================================
# 5. Main Pipeline
# ============================================================================

def main():
    with open("data/bestiaryDB.json") as f:
        raw_db = json.load(f)

    paizo_sources = {"Bestiary", "Bestiary 2", "Bestiary 3", "Bestiary 4"}

    records = []
    hard_violation_counts = collections.Counter()
    hard_examples = collections.defaultdict(list)
    pure_racial_count = 0

    for name, entry in raw_db.items():
        if entry.get("Source") not in paizo_sources:
            continue
        if entry.get("IsTemplate"):
            continue
        has_class = bool((entry.get("Class") or "").strip())
        cr = parse_cr(entry.get("CR"))
        if cr is None:
            continue
        hd, die, hp_bonus = parse_hd(entry.get("HD"))
        ab = parse_abilities(entry.get("AbilityScores"))
        ac_tuple = parse_ac(entry.get("AC"))
        ac_mods_sum = parse_ac_mods_sum(entry.get("AC_Mods"))
        fort = parse_int_field(entry.get("Fort"))
        ref = parse_int_field(entry.get("Ref"))
        will = parse_int_field(entry.get("Will"))
        hp = parse_int_field(entry.get("HP"))
        bab = parse_int_field(entry.get("BaseAtk"))

        m_atk, m_dpr, m_touch, m_n = parse_attack_block(entry.get("Melee"))
        r_atk, r_dpr, r_touch, r_n = parse_attack_block(entry.get("Ranged"))
        best_atk = max([x for x in (m_atk, r_atk) if x is not None], default=None)
        best_dpr = max(m_dpr, r_dpr)
        has_touch = m_touch or r_touch
        has_ranged = bool((entry.get("Ranged") or "").strip())

        speeds = parse_speeds(entry.get("Speed"))
        reach = parse_reach(entry.get("Reach"))
        max_dc = parse_max_dc(entry)
        tags = extract_capability_tags(entry, ab, speeds, reach, has_touch, has_ranged)

        # Hard derivation audit on pure racial creatures (no class levels)
        viols = []
        if not has_class:
            pure_racial_count += 1
            viols = audit_hard_rules(name, entry, hd, die, hp_bonus, ab, ac_tuple, ac_mods_sum)
            for vtype, vmsg, vdiff in viols:
                hard_violation_counts[vtype] += 1
                hard_examples[vtype].append((abs(vdiff), name, cr, vmsg))

        # Keep CR >= 0.5 and CR <= 30 with core stats present for CR residual analysis
        if cr < 0.5 or cr > 30:
            continue
        cr_key = 0.5 if cr == 0.5 else int(round(cr))
        if cr_key not in CR_TABLE:
            continue
        if hp is None or ac_tuple[0] is None or fort is None or ref is None or will is None:
            continue

        t_hp, t_ac, t_hatk, t_latk, t_hdmg, t_ldmg, t_pdc, t_sdc, t_gsave, t_psave = CR_TABLE[cr_key]
        t_msave = 0.5 * (t_gsave + t_psave)

        hp_ratio = (hp - t_hp) / float(t_hp)
        d_ac = ac_tuple[0] - t_ac
        touch_ac = ac_tuple[1] if ac_tuple[1] is not None else ac_tuple[0]
        ac_touch_gap = ac_tuple[0] - touch_ac
        d_atk = (best_atk - t_hatk) if best_atk is not None else -6.0
        dpr_log_ratio = math.log2((best_dpr + 1.0) / (t_hdmg + 1.0))
        dpr_ratio = (best_dpr - t_hdmg) / float(t_hdmg)
        d_fort = fort - t_msave
        d_ref = ref - t_msave
        d_will = will - t_msave
        d_dc = (max_dc - t_pdc) if max_dc is not None else None

        # Check explicit table-band violations
        best_save = max(fort, ref, will)
        worst_save = min(fort, ref, will)

        # Intelligence tier
        iv = ab["Int"]
        if iv is None:
            int_tier = 0  # Mindless
        elif iv <= 2:
            int_tier = 1  # Animal
        elif iv <= 7:
            int_tier = 2  # Low / Instinctive
        elif iv <= 13:
            int_tier = 3  # Tactical
        else:
            int_tier = 4  # Genius

        records.append({
            "name": name,
            "source": entry.get("Source"),
            "cr": cr,
            "type": (entry.get("Type") or "").lower().strip(),
            "size": (entry.get("Size") or "").strip(),
            "has_class": has_class,
            "hd": hd,
            "hp": hp,
            "ac": ac_tuple[0],
            "touch_ac": touch_ac,
            "best_atk": best_atk,
            "best_dpr": round(best_dpr, 2),
            "ranged_dpr_ratio": round(r_dpr / (best_dpr + 1e-6), 3) if best_dpr > 0 else 0.0,
            "fort": fort, "ref": ref, "will": will,
            "max_dc": max_dc,
            "int": iv, "wis": ab["Wis"], "int_tier": int_tier,
            "max_speed": speeds[5], "fly_speed": speeds[1], "reach": reach,
            # Residuals vs Appendix 1 CR Table
            "hp_ratio": hp_ratio,
            "d_ac": d_ac,
            "ac_touch_gap": ac_touch_gap,
            "d_atk": d_atk,
            "dpr_ratio": dpr_ratio,
            "dpr_log_ratio": dpr_log_ratio,
            "d_fort": d_fort,
            "d_ref": d_ref,
            "d_will": d_will,
            "d_dc": d_dc,
            "best_save_over_good": best_save - t_gsave,
            "worst_save_under_poor": worst_save - t_psave,
            "hard_violations": [v[0] for v in viols],
            "tags": tags,
        })

    print(f"=== DATASET SUMMARY ===")
    print(f"Pure racial Bestiary 1-4 audited for hard derivation rules: {pure_racial_count}")
    print(f"Bestiary 1-4 (CR 1/2 to 30) analyzed for CR residuals & clustering: {len(records)}")

    print("\n=== HARD DERIVATION RULE VIOLATIONS (Pure Racial Monsters) ===")
    for k, v in hard_violation_counts.most_common():
        pct = 100.0 * v / pure_racial_count
        print(f"  {k:16s}: {v:4d} ({pct:5.1f}%)")
        top_ex = sorted(hard_examples[k], reverse=True)[:5]
        for _, nm, cr, msg in top_ex:
            print(f"      - {nm} (CR {cr:g}): {msg}")

    # ========================================================================
    # CR Residual Statistics & Total Stat Budget Index
    # ========================================================================
    res_cols = ["hp_ratio", "d_ac", "d_atk", "dpr_log_ratio", "d_fort", "d_ref", "d_will"]
    R_raw = np.array([[r[c] for c in res_cols] for r in records], dtype=float)
    # Clip extreme hp_ratio / dpr_log_ratio slightly only for Z-score composite
    R_clip = R_raw.copy()
    R_clip[:, 0] = np.clip(R_clip[:, 0], -0.8, 1.5)
    R_clip[:, 3] = np.clip(R_clip[:, 3], -3.0, 2.5)
    scaler_r = StandardScaler()
    R_z = scaler_r.fit_transform(R_clip)

    # Offense index = mean(z_atk, z_dpr); Defense index = mean(z_hp, z_ac, z_fort, z_ref, z_will)
    off_idx = 0.5 * (R_z[:, 2] + R_z[:, 3])
    def_idx = (R_z[:, 0] + R_z[:, 1] + 0.5 * (R_z[:, 4] + R_z[:, 5] + R_z[:, 6])) / 3.5
    total_stat_idx = 0.5 * (off_idx + def_idx)

    for i, r in enumerate(records):
        r["off_idx"] = float(off_idx[i])
        r["def_idx"] = float(def_idx[i])
        r["total_stat_idx"] = float(total_stat_idx[i])

    print("\n=== MEDIAN RESIDUALS ACROSS BESTIARY 1-4 (CR 1/2 - 30) ===")
    for j, c in enumerate(res_cols):
        med = np.median(R_raw[:, j])
        p10, p90 = np.percentile(R_raw[:, j], [10, 90])
        print(f"  {c:14s}: median={med:+.3f}  [p10={p10:+.3f}, p90={p90:+.3f}]")

    # Also check DC residual for creatures with DCs
    dcs = [r["d_dc"] for r in records if r["d_dc"] is not None]
    print(f"  {'d_dc':14s}: median={np.median(dcs):+.3f}  [p10={np.percentile(dcs,10):+.3f}, p90={np.percentile(dcs,90):+.3f}] (n={len(dcs)})")

    print("\n=== TOP 12 RAW-STAT UNDERPERFORMERS (Special Abilities Carry the CR) ===")
    order = np.argsort(total_stat_idx)
    for i in order[:12]:
        r = records[i]
        active_tags = [k for k, v in r["tags"].items() if v]
        print(f"  {r['name']:28s} CR {r['cr']:4g} | idx={r['total_stat_idx']:+.2f} | HP={r['hp_ratio']:+.0%} AC={r['d_ac']:+d} Atk={r['d_atk']:+.0f} DPR={r['best_dpr']:5.1f} | tags={active_tags[:5]}")

    print("\n=== TOP 12 RAW-STAT OVERPERFORMERS (Punches Above Table on Raw Numbers) ===")
    for i in order[-12:][::-1]:
        r = records[i]
        active_tags = [k for k, v in r["tags"].items() if v]
        print(f"  {r['name']:28s} CR {r['cr']:4g} | idx={r['total_stat_idx']:+.2f} | HP={r['hp_ratio']:+.0%} AC={r['d_ac']:+d} Atk={r['d_atk']:+.0f} DPR={r['best_dpr']:5.1f} | tags={active_tags[:5]}")

    # ========================================================================
    # Implicit Ability CR-Budget Regression
    # ========================================================================
    tag_names = list(records[0]["tags"].keys())
    T = np.array([[r["tags"][t] for t in tag_names] for r in records], dtype=float)
    ridge = Ridge(alpha=5.0)
    ridge.fit(T, total_stat_idx)
    r2_tags = ridge.score(T, total_stat_idx)
    print(f"\n=== IMPLICIT ABILITY BUDGET REGRESSION (Tags -> Total Stat Budget Index, R^2={r2_tags:.3f}) ===")
    coefs = sorted(zip(tag_names, ridge.coef_, T.sum(axis=0)), key=lambda x: x[1])
    print("  Most negative (abilities that 'cost' raw stat budget):")
    for nm, c, cnt in coefs[:10]:
        print(f"    {nm:20s}: coef={c:+.3f}  (n={int(cnt)})")
    print("  Most positive (traits paired with above-table raw stats):")
    for nm, c, cnt in coefs[-6:][::-1]:
        print(f"    {nm:20s}: coef={c:+.3f}  (n={int(cnt)})")

    # Also check by Creature Type
    print("\n=== MEAN STAT RESIDUALS BY CREATURE TYPE ===")
    by_type = collections.defaultdict(list)
    for r in records:
        by_type[r["type"]].append(r)
    for tp, lst in sorted(by_type.items(), key=lambda kv: np.mean([x["total_stat_idx"] for x in kv[1]])):
        print(
            f"  {tp:20s} (n={len(lst):3d}): total={np.mean([x['total_stat_idx'] for x in lst]):+.2f} "
            f"| HP={np.median([x['hp_ratio'] for x in lst]):+.0%} AC={np.median([x['d_ac'] for x in lst]):+.1f} "
            f"DPR_log={np.median([x['dpr_log_ratio'] for x in lst]):+.2f} Will={np.median([x['d_will'] for x in lst]):+.1f}"
        )

    # ========================================================================
    # Clustering 1: HDBSCAN on 6D Joint Tactical PCA (Residuals + Tags)
    # ========================================================================
    C_raw = np.array([
        [
            np.clip(r["hp_ratio"], -0.8, 1.5),
            np.clip(r["d_ac"], -8, 10),
            np.clip(r["ac_touch_gap"], -5, 25),
            np.clip(r["d_atk"], -8, 8),
            np.clip(r["dpr_log_ratio"], -3.0, 2.5),
            np.clip(r["d_fort"], -8, 8),
            np.clip(r["d_ref"], -8, 8),
            np.clip(r["d_will"], -8, 8),
            r["ranged_dpr_ratio"],
            math.log2(max(r["max_speed"], 5) / 30.0),
            math.log2(max(r["reach"], 2.5) / 5.0),
            r["int_tier"] / 4.0,
        ]
        for r in records
    ], dtype=float)
    C_z = StandardScaler().fit_transform(C_raw)

    # Joint tactical matrix (residuals + key combat tags)
    aa_tag_names = [
        "fly", "reach_gt_5", "ranged_capable", "touch_attack",
        "pounce_or_rake", "grab_constrict", "sneak_stealth",
        "breath_or_aoe", "gaze_or_aura", "poison_disease",
        "drain_or_level", "control_status", "spellcasting",
        "sla_heavy", "incorporeal", "swarm", "mindless",
    ]
    X_aa_cont = np.column_stack([
        C_z[:, 0],  # hp_ratio
        C_z[:, 1],  # d_ac
        C_z[:, 3],  # d_atk
        C_z[:, 4],  # dpr_log_ratio
        C_z[:, 7],  # d_will
        C_z[:, 8],  # ranged_ratio
        C_z[:, 9],  # log_speed
        C_z[:, 10], # log_reach
        C_z[:, 11], # int_tier
    ])
    X_aa_tags = np.array([[r["tags"][t] for t in aa_tag_names] for r in records], dtype=float)
    X_aa = np.hstack([X_aa_cont * 0.65, X_aa_tags * 1.15])

    pca6 = PCA(n_components=6, random_state=42)
    X_pca6 = pca6.fit_transform(X_aa)
    hdb = HDBSCAN(min_cluster_size=24, min_samples=6, copy=True)
    hdb_labels = hdb.fit_predict(X_pca6)
    hdb_counts = collections.Counter(hdb_labels)
    print(f"\n=== HDBSCAN CLUSTERING (6D Joint Tactical Space, var={pca6.explained_variance_ratio_.sum():.1%}) ===")
    print(f"Found {len([k for k in hdb_counts if k >= 0])} clusters, noise (-1) count: {hdb_counts[-1]} ({100*hdb_counts[-1]/len(records):.1f}%)")
    hdb_profiles = []
    for cl in sorted(hdb_counts):
        idxs = [i for i, l in enumerate(hdb_labels) if l == cl]
        sub = [records[i] for i in idxs]
        tag_means = sorted([(t, np.mean([r["tags"][t] for r in sub])) for t in aa_tag_names], key=lambda x: -x[1])
        top_tags = [f"{t}({p:.0%})" for t, p in tag_means[:4] if p >= 0.25]
        # Representative examples sorted by highest CR spread / iconic names
        sample_names = [r["name"] for r in sorted(sub, key=lambda x: abs(x["total_stat_idx"]), reverse=(cl == -1))[:6]]
        label_str = "NOISE/OUTLIERS" if cl == -1 else f"Cluster {cl}"
        hdb_profiles.append({
            "cluster": int(cl),
            "count": len(sub),
            "med_hp_ratio": round(float(np.median([r["hp_ratio"] for r in sub])), 3),
            "med_d_ac": round(float(np.median([r["d_ac"] for r in sub])), 1),
            "med_dpr_log": round(float(np.median([r["dpr_log_ratio"] for r in sub])), 3),
            "med_int_tier": round(float(np.median([r["int_tier"] for r in sub])), 1),
            "top_tags": top_tags,
            "examples": sample_names,
        })
        print(
            f"  {label_str:15s} (n={len(sub):3d}): HP={np.median([r['hp_ratio'] for r in sub]):+.0%} "
            f"AC={np.median([r['d_ac'] for r in sub]):+.1f} DPR_log={np.median([r['dpr_log_ratio'] for r in sub]):+.2f} "
            f"INT_t={np.median([r['int_tier'] for r in sub]):.1f} | {top_tags}"
        )
        print(f"      examples: {', '.join(sample_names)}")

    # ========================================================================
    # Clustering 2: Two-View Comparison (Stat-Residual View vs. Ability-Tag View)
    # ========================================================================
    agg_stat = AgglomerativeClustering(n_clusters=5, linkage="ward").fit_predict(C_z[:, :8])
    # L2-normalize tags with IDF weighting for balanced cosine-like Ward clustering
    idf = np.log((len(records) + 1.0) / (X_aa_tags.sum(axis=0) + 1.0)) + 1.0
    T_tfidf = X_aa_tags * idf
    norms = np.linalg.norm(T_tfidf, axis=1, keepdims=True)
    T_norm = np.divide(T_tfidf, np.where(norms > 0, norms, 1.0))
    agg_tag = AgglomerativeClustering(n_clusters=5, linkage="ward").fit_predict(T_norm)

    pair_counts = collections.Counter(zip(agg_stat, agg_tag))
    print("\n=== TWO-VIEW CLUSTERING: STAT RESIDUALS (5) vs ABILITY TAGS (5) ===")
    stat_names = {}
    for sc in range(5):
        sub = [records[i] for i in range(len(records)) if agg_stat[i] == sc]
        stat_names[sc] = f"S{sc}(HP{np.median([r['hp_ratio'] for r in sub]):+.0%},DPR{np.median([r['dpr_log_ratio'] for r in sub]):+.1f},Will{np.median([r['d_will'] for r in sub]):+.0f})"
        print(
            f"  StatView {sc} (n={len(sub):3d}): HP={np.median([r['hp_ratio'] for r in sub]):+.0%} "
            f"AC={np.median([r['d_ac'] for r in sub]):+.1f} Atk={np.median([r['d_atk'] for r in sub]):+.1f} "
            f"DPR_log={np.median([r['dpr_log_ratio'] for r in sub]):+.2f} Will={np.median([r['d_will'] for r in sub]):+.1f}"
        )
    for tc in range(5):
        sub = [records[i] for i in range(len(records)) if agg_tag[i] == tc]
        tag_means = sorted([(t, np.mean([r["tags"][t] for r in sub])) for t in aa_tag_names], key=lambda x: -x[1])
        top_tags = [f"{t}({p:.0%})" for t, p in tag_means[:4] if p >= 0.25]
        print(f"  TagView  {tc} (n={len(sub):3d}): {top_tags}")

    # Cross-tab matrix
    print("  Cross-tab (rows=StatView 0..4, cols=TagView 0..4):")
    for sc in range(5):
        row = [pair_counts[(sc, tc)] for tc in range(5)]
        print(f"    S{sc}: " + "  ".join(f"{x:4d}" for x in row))

    # ========================================================================
    # Clustering 3: Convex Archetypal Analysis (k=6 Pure Tactical Corners)
    # ========================================================================
    A_weights, Z_arch, aa_r2 = archetypal_analysis(X_aa, k=6, n_outer=25, seed=7)
    print(f"\n=== CONVEX ARCHETYPAL ANALYSIS (k=6 Pure Playstyle Corners, R^2={aa_r2:.3f}) ===")
    arch_profiles = []
    for k_idx in range(6):
        w = A_weights[:, k_idx]
        top_idx = np.argsort(-w)[:8]
        dom_idx = [i for i in range(len(records)) if np.argmax(A_weights[i]) == k_idx]
        sub = [records[i] for i in dom_idx]
        tag_means = sorted([(t, np.mean([r["tags"][t] for r in sub])) for t in aa_tag_names], key=lambda x: -x[1])
        top_tags = [f"{t}({p:.0%})" for t, p in tag_means[:5] if p >= 0.25]
        exemplars = [(records[i]["name"], records[i]["cr"], float(w[i])) for i in top_idx[:5]]
        prof = {
            "id": k_idx,
            "dominant_count": len(sub),
            "mean_weight": float(w.mean()),
            "med_hp_ratio": float(np.median([r["hp_ratio"] for r in sub])),
            "med_d_ac": float(np.median([r["d_ac"] for r in sub])),
            "med_d_atk": float(np.median([r["d_atk"] for r in sub])),
            "med_dpr_log": float(np.median([r["dpr_log_ratio"] for r in sub])),
            "med_d_will": float(np.median([r["d_will"] for r in sub])),
            "med_int_tier": float(np.median([r["int_tier"] for r in sub])),
            "top_tags": top_tags,
            "exemplars": exemplars,
        }
        arch_profiles.append(prof)
        print(
            f"  Archetype {k_idx} (dom n={len(sub):3d}, avg_w={w.mean():.2f}): "
            f"HP={prof['med_hp_ratio']:+.0%} AC={prof['med_d_ac']:+.1f} Atk={prof['med_d_atk']:+.1f} "
            f"DPR_log={prof['med_dpr_log']:+.2f} Will={prof['med_d_will']:+.1f} INT_t={prof['med_int_tier']:.1f}"
        )
        print(f"      tags: {top_tags}")
        print(f"      purest exemplars: {', '.join(f'{nm} (CR {cr:g}, w={wt:.2f})' for nm, cr, wt in exemplars)}")

    # Show famous hybrid creatures (Dragons, Lich, Shadow, Balor, Tarrasque, Owlbear, Goblin, etc.)
    print("\n=== FAMOUS CREATURE ARCHETYPE BLENDS (Convex Weights Sum to 1.0) ===")
    famous = ["Adult Red Dragon", "Shadow", "Owlbear", "Lich", "Balor", "Tarrasque", "Pugwampi", "Quickling", "Purple Worm", "Basilisk", "Aboleth", "Goblin", "Erinyes Devil", "Iron Golem", "Pixie", "Gelatinous Cube", "Rust Monster"]
    name_to_idx = {r["name"]: i for i, r in enumerate(records)}
    for fn in famous:
        if fn in name_to_idx:
            i = name_to_idx[fn]
            r = records[i]
            w_str = " ".join(f"A{k}:{A_weights[i,k]:.2f}" for k in range(6) if A_weights[i,k] >= 0.08)
            print(f"  {fn:20s} CR {r['cr']:4g} | HDB={hdb_labels[i]:2d} | idx={r['total_stat_idx']:+.2f} | {w_str}")

    # ========================================================================
    # Rule Distillation: Depth-4 Decision Tree predicting Dominant Archetype
    # ========================================================================
    dom_arch = np.argmax(A_weights, axis=1)
    feat_names_dt = ["hp_ratio", "d_ac", "d_atk", "dpr_log_ratio", "d_will", "ranged_ratio", "max_speed", "reach", "int_tier"] + aa_tag_names
    X_dt = np.column_stack([
        [r["hp_ratio"] for r in records],
        [r["d_ac"] for r in records],
        [r["d_atk"] for r in records],
        [r["dpr_log_ratio"] for r in records],
        [r["d_will"] for r in records],
        [r["ranged_dpr_ratio"] for r in records],
        [r["max_speed"] for r in records],
        [r["reach"] for r in records],
        [r["int_tier"] for r in records],
        X_aa_tags,
    ])
    dt3 = DecisionTreeClassifier(max_depth=3, min_samples_leaf=15, random_state=42).fit(X_dt, dom_arch)
    dt4 = DecisionTreeClassifier(max_depth=4, min_samples_leaf=12, random_state=42).fit(X_dt, dom_arch)
    print(f"\n=== DISTILLED RULE-TREE FIDELITY ===")
    print(f"  Depth-3 tree accuracy recovering dominant archetype: {dt3.score(X_dt, dom_arch):.1%}")
    print(f"  Depth-4 tree accuracy recovering dominant archetype: {dt4.score(X_dt, dom_arch):.1%}")
    print(export_text(dt3, feature_names=feat_names_dt))

    # ========================================================================
    # 2D PCA Projection for Visualization + Save Structured Summary JSON
    # ========================================================================
    pca = PCA(n_components=2, random_state=42)
    coords = pca.fit_transform(X_aa)

    summary = {
        "counts": {
            "total_db": len(raw_db),
            "pure_racial_b1_4": pure_racial_count,
            "analyzed_b1_4": len(records),
        },
        "median_residuals": {
            c: {
                "median": round(float(np.median(R_raw[:, j])), 3),
                "p10": round(float(np.percentile(R_raw[:, j], 10)), 3),
                "p90": round(float(np.percentile(R_raw[:, j], 90)), 3),
            }
            for j, c in enumerate(res_cols)
        } | {
            "d_dc": {
                "median": round(float(np.median(dcs)), 3),
                "p10": round(float(np.percentile(dcs, 10)), 3),
                "p90": round(float(np.percentile(dcs, 90)), 3),
                "n": len(dcs),
            }
        },
        "type_residuals": [
            {
                "type": tp,
                "n": len(lst),
                "mean_total": round(float(np.mean([x["total_stat_idx"] for x in lst])), 3),
                "med_hp_ratio": round(float(np.median([x["hp_ratio"] for x in lst])), 3),
                "med_d_ac": round(float(np.median([x["d_ac"] for x in lst])), 2),
                "med_dpr_log": round(float(np.median([x["dpr_log_ratio"] for x in lst])), 3),
                "med_d_will": round(float(np.median([x["d_will"] for x in lst])), 2),
            }
            for tp, lst in sorted(by_type.items(), key=lambda kv: np.mean([x["total_stat_idx"] for x in kv[1]]))
        ],
        "hard_violations": {
            k: {
                "count": v,
                "pct": round(100.0 * v / pure_racial_count, 2),
                "top_examples": [
                    {"name": nm, "cr": cr, "msg": msg}
                    for _, nm, cr, msg in sorted(hard_examples[k], reverse=True)[:8]
                ],
            }
            for k, v in hard_violation_counts.most_common()
        },
        "ability_regression": {
            "r2": round(float(r2_tags), 4),
            "coefs": [
                {"tag": nm, "coef": round(float(c), 4), "count": int(cnt)}
                for nm, c, cnt in coefs
            ],
        },
        "hdb_profiles": hdb_profiles,
        "archetypes": arch_profiles,
        "aa_r2": round(float(aa_r2), 4),
        "dt3_acc": round(float(dt3.score(X_dt, dom_arch)), 4),
        "dt4_acc": round(float(dt4.score(X_dt, dom_arch)), 4),
        "hdbscan_noise_count": int(hdb_counts[-1]),
        "hdbscan_cluster_count": len([k for k in hdb_counts if k >= 0]),
        "pca_var_ratio": [round(float(x), 4) for x in pca.explained_variance_ratio_],
        "creatures": [
            {
                "name": r["name"],
                "source": r["source"],
                "cr": r["cr"],
                "type": r["type"],
                "size": r["size"],
                "hp_ratio": round(r["hp_ratio"], 3),
                "d_ac": r["d_ac"],
                "d_atk": round(r["d_atk"], 1),
                "dpr_log_ratio": round(r["dpr_log_ratio"], 3),
                "best_dpr": r["best_dpr"],
                "d_will": round(r["d_will"], 1),
                "off_idx": round(r["off_idx"], 3),
                "def_idx": round(r["def_idx"], 3),
                "total_stat_idx": round(r["total_stat_idx"], 3),
                "int": r["int"],
                "int_tier": r["int_tier"],
                "hdb": int(hdb_labels[i]),
                "dom_arch": int(dom_arch[i]),
                "arch_w": [round(float(x), 3) for x in A_weights[i]],
                "x": round(float(coords[i, 0]), 3),
                "y": round(float(coords[i, 1]), 3),
                "tags": [t for t, v in r["tags"].items() if v],
                "hard_violations": r["hard_violations"],
            }
            for i, r in enumerate(records)
        ],
    }
    Path("out/analysis_summary.json").write_text(json.dumps(summary, indent=2))
    print("\nSaved out/analysis_summary.json")

if __name__ == "__main__":
    main()
