#!/usr/bin/env python3
"""
Perfect-Play Combat Strategy Walkthrough:
2x Young Brine Dragon (CR 7, INT 15 -> CR 9 Boss Encounter) vs Level 6 Adventuring Party
(Fighter 6, Rogue 6, Cleric 6, Wizard 6).

Runs:
  1. 100-battle 2x2 Monte Carlo matrix (Greedy vs HTN-Minimax-Synergy on both sides)
  2. Full turn-by-turn traced replay of a razor-close Perfect-vs-Perfect battle
     capturing positions, Aloft status, HTN doctrine/role, exact damage/saves, and HP.
"""
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import pf1_arena as arena
import tournament as T
import exp4_empirical_cr as e4
import exp5_squad_htn_minimax as e5


def run_traced_battle(party_specs, monster_specs, party_bot, monster_bot, seed: int, max_rounds: int = 12):
    rng = random.Random(seed)
    units: List[arena.UnitState] = []
    uid = 0
    for i, sp in enumerate(party_specs):
        x, y = e4.PARTY_STARTS[i]
        units.append(arena.UnitState(uid=uid, team=0, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1
    for i, sp in enumerate(monster_specs):
        x, y = e4.MONSTER_STARTS[i % len(e4.MONSTER_STARTS)]
        units.append(arena.UnitState(uid=uid, team=1, spec=sp, x=x, y=y, hp=sp.hp, ctrl_left=sp.ctrl_uses))
        uid += 1

    init_rolls = []
    for u in units:
        r = rng.randint(1, 20)
        init_rolls.append((r + u.spec.init_mod, u.spec.init_mod, -u.uid, u.uid, r))
    init_rolls.sort(reverse=True)
    order_uids = [x[3] for x in init_rolls]

    def snap_units():
        return [
            {
                "uid": u.uid,
                "team": u.team,
                "name": u.spec.name if u.team == 0 else f"Dragon {u.uid - len(party_specs) + 1}",
                "short": u.spec.name.split()[0][:3].upper() if u.team == 0 else f"D{u.uid - len(party_specs) + 1}",
                "x": u.x,
                "y": u.y,
                "hp": u.hp,
                "max_hp": u.spec.hp,
                "aloft": u.aloft,
                "debuff": u.debuff_turns,
                "aoe_cd": u.aoe_cd,
                "ctrl_left": u.ctrl_left,
            }
            for u in units
        ]

    frames = [{
        "round": 0,
        "actor_uid": -1,
        "actor_name": "Setup",
        "team": -1,
        "doctrine": "INITIAL DEPLOYMENT",
        "role": "—",
        "action_kind": "setup",
        "summary": "4-PC Level 6 Party deploys on west edge; 2 Young Brine Dragons deploy on east edge.",
        "from_pos": None,
        "to_pos": None,
        "target_uid": -1,
        "aoe_center": None,
        "units": snap_units(),
    }]

    for rnd in range(max_rounds):
        for u in units:
            u.aoo_left = 1
        for uid_turn in order_uids:
            u = units[uid_turn]
            if not u.alive:
                continue
            if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
                break

            pol = party_bot if u.team == 0 else monster_bot
            # Inspect HTN squad plan before acting
            doctrine = "SOLO"
            role_name = "TACTICAL"
            allies = [x for x in units if x.alive and x.team == u.team]
            tact_allies = [x for x in allies if x.spec.int_tier >= 3]
            if hasattr(pol, "htn") and len(tact_allies) >= 2 and u.spec.int_tier >= 3:
                plan = pol.htn._build_squad_plan(u, units)
                doctrine = plan.doctrine
                role_name = e5.e3.ROLE_NAMES[plan.assignments[u.uid]]

            from_pos = [u.x, u.y]
            prev_hp = {x.uid: x.hp for x in units}
            prev_deb = {x.uid: x.debuff_turns for x in units}

            act = pol.choose_action(u, units)
            arena.apply_action(rng, u, act, units)

            # Build readable turn summary from actual state delta
            actor_lbl = u.spec.name if u.team == 0 else f"Dragon {u.uid - len(party_specs) + 1}"
            dmg_notes = []
            for x in units:
                if x.uid == u.uid:
                    continue
                dhp = prev_hp[x.uid] - x.hp
                xlbl = x.spec.name if x.team == 0 else f"Dragon {x.uid - len(party_specs) + 1}"
                if dhp > 0:
                    ko = " [KO!]" if x.hp == 0 else ""
                    dmg_notes.append(f"{xlbl} -{dhp} HP{ko}")
                if x.debuff_turns > prev_deb[x.uid]:
                    dmg_notes.append(f"{xlbl} DEBUFFED (2t)")
            aoo_self = prev_hp[u.uid] - u.hp
            if aoo_self > 0:
                dmg_notes.append(f"took {aoo_self} AoO dmg")

            t_lbl = ""
            if act.target_uid != -1:
                tu = units[act.target_uid]
                t_lbl = tu.spec.name if tu.team == 0 else f"Dragon {tu.uid - len(party_specs) + 1}"

            aloft_tag = " [ALOFT]" if act.aloft else ""
            if act.kind == "aoe":
                desc = f"{actor_lbl} moves to {list(act.dest)}{aloft_tag} and fires AoE at {list(act.aoe_center)}"
            elif act.kind == "control":
                desc = f"{actor_lbl} moves to {list(act.dest)}{aloft_tag} and casts Control on {t_lbl}"
            elif act.kind == "full_melee":
                desc = f"{actor_lbl} 5-ft/Full-Attacks {t_lbl} at {list(act.dest)}{aloft_tag}"
            elif act.kind == "move_melee":
                desc = f"{actor_lbl} moves to {list(act.dest)}{aloft_tag} and strikes {t_lbl}"
            elif act.kind == "charge":
                desc = f"{actor_lbl} CHARGES {t_lbl} at {list(act.dest)}{aloft_tag}"
            elif act.kind == "ranged":
                desc = f"{actor_lbl} fires ranged at {t_lbl} from {list(act.dest)}{aloft_tag}"
            elif act.kind == "disengage":
                desc = f"{actor_lbl} repositions to {list(act.dest)}{aloft_tag}"
            else:
                desc = f"{actor_lbl} holds Total Defense at {list(act.dest)}{aloft_tag}"

            if dmg_notes:
                desc += " -> " + ", ".join(dmg_notes)
            elif act.kind in ("full_melee", "move_melee", "charge", "ranged"):
                desc += " -> missed!"
            elif act.kind == "control":
                desc += " -> target saved!"

            frames.append({
                "round": rnd + 1,
                "actor_uid": u.uid,
                "actor_name": actor_lbl,
                "team": u.team,
                "doctrine": doctrine,
                "role": role_name,
                "action_kind": act.kind,
                "summary": desc,
                "from_pos": from_pos,
                "to_pos": [act.dest[0], act.dest[1]],
                "target_uid": act.target_uid,
                "aoe_center": list(act.aoe_center) if act.kind == "aoe" else None,
                "units": snap_units(),
            })
        if not any(x.alive for x in units if x.team == 0) or not any(x.alive for x in units if x.team == 1):
            break

    party_alive = sum(1 for u in units if u.team == 0 and u.alive)
    dragons_alive = sum(1 for u in units if u.team == 1 and u.alive)
    winner = "Party" if dragons_alive == 0 else ("Dragons" if party_alive == 0 else "Draw")
    return {
        "seed": seed,
        "winner": winner,
        "rounds": frames[-1]["round"],
        "party_alive": party_alive,
        "dragons_alive": dragons_alive,
        "party_hp_rem": sum(u.hp for u in units if u.team == 0),
        "dragons_hp_rem": sum(u.hp for u in units if u.team == 1),
        "frames": frames,
    }


def main():
    pool = arena.load_bestiary_pool(4.0, 7.0)
    dragon = next(c for c in pool if c.name == "Young Brine Dragon")
    party = e4.build_benchmark_party()

    exp2_data = json.loads((REPO_ROOT / "out" / "exp2_cma_minimax.json").read_text())
    W_cma_lore = np.array(exp2_data["W_cma_lore"], dtype=float)
    syn_bot = e5.SquadHTNMinimaxBot(W_cma_lore, mode="synergy", beta_htn=0.10, alpha_cma=0.055, name="HTN-Minimax-Synergy")
    greedy_bot = T.GreedyDPRBot()

    print("=== 2x2 PERFECT-PLAY MATRIX: 2x Young Brine Dragon (CR 9 Enc) vs Level 6 Party (100 trials each) ===")
    matrix_res = {}
    for pname, pbot in [("Greedy", greedy_bot), ("Perfect", syn_bot)]:
        for mname, mbot in [("Greedy", greedy_bot), ("Perfect", syn_bot)]:
            tpk = 0
            p_win = 0
            deaths = 0
            hp_lost = 0.0
            rnds = 0
            pc_d = [0, 0, 0, 0]
            dragon_acts = {}
            party_acts = {}
            for s in range(100):
                res = e4.run_party_encounter(party, [dragon, dragon], pbot, mbot, seed=7000 + s)
                tpk += int(res["tpk"] > 0.5)
                p_win += int(res["monsters_killed"] == 2 and res["tpk"] == 0)
                deaths += res["pc_deaths"]
                hp_lost += res["party_hp_lost_pct"]
                rnds += res["rounds"]
                for idx in range(4):
                    pc_d[idx] += res["pc_died_flags"][idx]
                for k, v in res["monster_actions"].items():
                    dragon_acts[k] = dragon_acts.get(k, 0) + v
            key = f"{pname}_Party_vs_{mname}_Dragons"
            tot_ma = sum(dragon_acts.values()) or 1
            matrix_res[key] = {
                "party_win_pct": p_win,
                "tpk_pct": tpk,
                "avg_pc_deaths": round(deaths / 100.0, 2),
                "avg_party_hp_lost": round(hp_lost, 1),
                "avg_rounds": round(rnds / 100.0, 2),
                "pc_ko_pct": {party[i].name: pc_d[i] for i in range(4)},
                "dragon_action_pct": {k: round(100 * v / tot_ma, 1) for k, v in sorted(dragon_acts.items(), key=lambda x: -x[1])},
            }
            print(
                f"  {pname:7s} Party vs {mname:7s} Dragons: PartyWin={p_win:2d}% | TPK={tpk:2d}% | "
                f"Deaths={deaths/100:.2f} | HP Lost={hp_lost:.0f}% | Rnds={rnds/100:.1f} | "
                f"WizKO={pc_d[3]}% FtrKO={pc_d[0]}%"
            )
            print(f"      Dragon action mix: {matrix_res[key]['dragon_action_pct']}")

    # Search for two super rich, close Perfect-vs-Perfect replays (one Party narrow win, one Dragon narrow win)
    best_replay = None
    best_score = -1
    for s in range(7000, 7060):
        tr = run_traced_battle(party, [dragon, dragon], syn_bot, syn_bot, seed=s)
        kinds = set(f["action_kind"] for f in tr["frames"])
        has_aloft = any(u["aloft"] for f in tr["frames"] for u in f["units"])
        has_debuff = any(u["debuff"] > 0 for f in tr["frames"] for u in f["units"])
        # Want a tense 4-6 round knife-edge battle showing AoE, Control, Aloft, Full-Attacks, Flanking, and <=2 survivors!
        sc = (
            (3 if 4 <= tr["rounds"] <= 6 else 0)
            + (3 if "aoe" in kinds and "control" in kinds and "full_melee" in kinds else 0)
            + (3 if has_aloft and has_debuff else 0)
            + (3 if tr["winner"] == "Party" and tr["party_alive"] in (1, 2) else 0)
            + (2 if tr["winner"] == "Dragons" and tr["dragons_alive"] == 1 and tr["dragons_hp_rem"] < 40 else 0)
        )
        if sc > best_score:
            best_score = sc
            best_replay = tr

    print(f"\n=== SELECTED KNIFE-EDGE PERFECT-VS-PERFECT REPLAY (seed={best_replay['seed']}, winner={best_replay['winner']}, {best_replay['rounds']} rounds) ===")
    print(f"Survivors: Party={best_replay['party_alive']}/4 ({best_replay['party_hp_rem']} HP), Dragons={best_replay['dragons_alive']}/2 ({best_replay['dragons_hp_rem']} HP)")
    for fr in best_replay["frames"][1:]:
        print(f"  R{fr['round']} [{fr['doctrine']:14s} | {fr['role']:19s}] {fr['summary']}")

    out = {
        "creature": {
            "name": dragon.name,
            "cr": dragon.cr,
            "hp": dragon.hp,
            "ac": dragon.ac,
            "touch_ac": dragon.touch_ac,
            "fort": dragon.fort,
            "ref": dragon.ref,
            "will": dragon.will,
            "fly_sq": dragon.fly_sq,
            "aoe_dmg": dragon.aoe_dmg,
            "aoe_dc": dragon.aoe_dc,
            "int": dragon.int_val,
            "arch_w": list(dragon.arch_w),
        },
        "matrix_2x2": matrix_res,
        "replay": best_replay,
    }
    (REPO_ROOT / "out" / "brine_dragon_walkthrough.json").write_text(json.dumps(out, indent=2))
    print("\nSaved out/brine_dragon_walkthrough.json")


if __name__ == "__main__":
    main()
