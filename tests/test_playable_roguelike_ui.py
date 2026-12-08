#!/usr/bin/env python3
"""Tests for Playable 3-Act Roguelike UI, 41-Build Roster Loader, Interactive Session, and HTTP API."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

from pf1_sys.roguelike.encounter_director import EncounterDirector
from pf1_sys.roguelike.interactive_session import RoguelikeSession
from pf1_sys.roguelike.roster_loader import (
    ROSTER_PRESETS,
    build_roster_party,
    compile_build_to_creature,
    list_roster_catalog,
)
from pf1_sys.rules_compiler import PF1SystemIndex
from scripts.play_roguelike import create_server, run_smoke_test

REPO_ROOT = Path(__file__).resolve().parent.parent

# Shared lightweight fixtures so the full suite runs in a few seconds
_SYS_INDEX = PF1SystemIndex.load_or_build()
_DIRECTOR = EncounterDirector(sys_index=_SYS_INDEX)


def _http_json(base_url: str, path: str, payload: Any = None) -> Tuple[int, Any]:
    url = base_url + path
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    else:
        req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_roster_loader_discovers_all_41_verified_builds() -> None:
    catalog = list_roster_catalog(force_reload=True)
    assert len(catalog) == 41, f"Expected 41 verified builds, got {len(catalog)}"

    counts: Dict[str, int] = {}
    ids = set()
    valid_roles = {"tank", "frontliner", "flanker", "ranged", "support", "controller"}
    for entry in catalog:
        assert entry["original_book_verified"] is False
        bid = entry["build_id"]
        assert bid and bid not in ids, f"Duplicate or empty build_id: {bid}"
        ids.add(bid)
        coll = entry["source_collection"]
        counts[coll] = counts.get(coll, 0) + 1
        assert entry["role"] in valid_roles, f"Invalid role {entry['role']} on {bid}"
        assert float(entry["normal_day_pi"]) > 0.0, f"Missing Normal Day PI on {bid}"
        assert entry["balance_band"] != "UNKNOWN", f"Missing balance_band on {bid}"
        st = entry["stats_l12"]
        assert st["hp"] > 0 and st["ac"] >= 10, f"Invalid L12 preview stats on {bid}: {st}"

    assert counts == {"standard_30": 30, "verified_benchmarks": 10, "custom": 1}, f"Unexpected collection counts: {counts}"
    for required_id in (
        "custom_01_gnome_illusionist_tactician",
        "druid12_cave_ooze_shaper",
        "std_01_fighter_greatsword_2h",
        "std_23_usummoner_biped_eidolon",
        "std_28_oracle_life_healer",
        "l12_11class_franken_save_dip",
    ):
        assert required_id in ids, f"Missing expected verified build {required_id}"


def test_roster_compiles_all_41_builds_across_levels_and_rulesets() -> None:
    catalog = list_roster_catalog()
    for entry in catalog:
        bid = entry["build_id"]
        for lvl in (4, 8, 11, 12, 13):
            for rs in ("paizo_1pp", "elephant_in_the_room_2021"):
                hero, dep = compile_build_to_creature(bid, level=lvl, ruleset=rs, index=_SYS_INDEX, owner_slot_idx=0)
                assert hero.hp >= 18, f"{bid} Lv {lvl} HP too low: {hero.hp}"
                assert hero.ac >= 10 and hero.touch_ac >= 10, f"{bid} Lv {lvl} invalid AC"
                assert (hero.melee_single is not None) or (hero.ranged_single is not None), f"{bid} missing attacks"
                assert hero.use_elephant_in_the_room == (rs == "elephant_in_the_room_2021")
                if dep is not None:
                    assert dep.owner_slot_idx == 0 and dep.hp > 0

    # Signature build fidelity checks
    illus, illus_dep = compile_build_to_creature("custom_01_gnome_illusionist_tactician", level=12, ruleset="paizo_1pp")
    assert illus.size == "Small"
    assert illus_dep is None
    assert len(illus.controls) >= 2 and len(illus.terrains) >= 2 and len(illus.buffs) >= 3

    ooze, ooze_comp = compile_build_to_creature("druid12_cave_ooze_shaper", level=12, ruleset="paizo_1pp", owner_slot_idx=2)
    assert ooze.ctype == "ooze" and ooze.precision_immune is True
    assert ooze_comp is not None and ooze_comp.dependent_kind == "animal_companion" and ooze_comp.owner_slot_idx == 2

    summ, eidolon = compile_build_to_creature("std_23_usummoner_biped_eidolon", level=12, ruleset="paizo_1pp", owner_slot_idx=1)
    assert eidolon is not None and eidolon.is_eidolon is True and eidolon.life_link_active is True and eidolon.owner_slot_idx == 1

    franken, _ = compile_build_to_creature("l12_11class_franken_save_dip", level=12, ruleset="paizo_1pp")
    assert (franken.fort + franken.ref + franken.will) >= 85


def test_build_roster_party_mixed_sizes_and_validation() -> None:
    mixed_4 = [
        "druid12_cave_ooze_shaper",
        "std_01_fighter_greatsword_2h",
        "std_28_oracle_life_healer",
        "custom_01_gnome_illusionist_tactician",
    ]
    specs4, core4 = build_roster_party(mixed_4, level=12, ruleset="paizo_1pp", index=_SYS_INDEX)
    assert core4 == [0, 1, 2, 3]
    assert len(specs4) == 5  # 4 PCs + Cave Ooze Druid Animal Companion
    assert specs4[4].dependent_kind == "animal_companion" and specs4[4].owner_slot_idx == 0

    # Test 3-PC and 8-PC bounds plus duplicate disambiguation
    specs3, core3 = build_roster_party(ROSTER_PRESETS["verified_trio_3"]["build_ids"], level=11, ruleset="paizo_1pp", index=_SYS_INDEX)
    assert len(core3) == 3 and len(specs3) >= 3

    specs8, core8 = build_roster_party(ROSTER_PRESETS["verified_expedition_8"]["build_ids"], level=13, ruleset="elephant_in_the_room_2021", index=_SYS_INDEX)
    assert len(core8) == 8 and len(specs8) >= 9  # Includes Unchained Summoner Eidolon

    dup_specs, dup_core = build_roster_party(
        ["std_01_fighter_greatsword_2h", "std_01_fighter_greatsword_2h", "custom_01_gnome_illusionist_tactician"],
        level=12,
    )
    assert len(dup_core) == 3
    assert dup_specs[0].name != dup_specs[1].name and "#2" in dup_specs[1].name

    # Bounds rejection (<3 or >8)
    for bad_list in (["std_01_fighter_greatsword_2h", "std_28_oracle_life_healer"], ["std_01_fighter_greatsword_2h"] * 9):
        try:
            build_roster_party(bad_list, level=12)
            raise AssertionError("Expected ValueError for invalid party size")
        except ValueError:
            pass


def test_interactive_session_full_progression_replays_merchant_rest_and_gini() -> None:
    sess = RoguelikeSession(director=_DIRECTOR, sys_index=_SYS_INDEX)
    st = sess.start_session(
        [
            "druid12_cave_ooze_shaper",
            "std_01_fighter_greatsword_2h",
            "std_28_oracle_life_healer",
            "custom_01_gnome_illusionist_tactician",
        ],
        ruleset="paizo_1pp",
        seed=42,
    )
    assert st["original_book_verified"] is False
    assert st["active"] is True and st["status"] == "in_progress"
    assert st["current_act"] == 1 and st["unlocked_node_ids"] == ["a1_L0_1"]
    assert len(st["party"]) == 5  # 4 core PCs + 1 animal companion

    # Reject locked node cleanly
    try:
        sess.choose_node("a1_L6_1")
        raise AssertionError("Expected ValueError for locked Boss node")
    except ValueError:
        pass

    saw_combat_replay = False
    saw_merchant_buy = False
    saw_campfire_rest = False
    saw_campfire_shrine = False
    steps = 0

    while st["status"] == "in_progress" and steps < 30:
        steps += 1
        am = st["acts"][str(st["current_act"])]
        nxt_ids = st["unlocked_node_ids"]
        pick = nxt_ids[0]
        for nid in nxt_ids:
            nt = am["nodes"][nid]["node_type"]
            if nt == "merchant" and not saw_merchant_buy:
                pick = nid
                break
            if nt == "campfire" and (not saw_campfire_rest or not saw_campfire_shrine):
                pick = nid
        nd = am["nodes"][pick]
        choice = None
        if nd["node_type"] == "campfire":
            if not saw_campfire_shrine:
                choice = "shrine"
                saw_campfire_shrine = True
            else:
                choice = "rest"
                saw_campfire_rest = True

        st = sess.choose_node(pick, choice=choice)
        assert st["original_book_verified"] is False
        json.dumps(st)  # Must remain 100% JSON serializable at every step

        if nd["node_type"] == "campfire" and choice == "shrine":
            assert any(
                any(b["name"] == "Shrine Blessing" for b in p["active_buffs"])
                for p in st["party"] if p["is_core"]
            )

        if st["merchant"] and not saw_merchant_buy:
            gold_before = st["gold"]
            offers = st["merchant"]["offers"]
            assert len(offers) >= 3
            buy_off = next(o for o in offers if not o["purchased"] and st["gold"] >= o["price"])
            st = sess.buy_item(buy_off["offer_id"], target_unit_name=st["party"][1]["name"])
            assert st["gold"] == gold_before - buy_off["price"]
            saw_merchant_buy = True
            st = sess.leave_merchant()
            assert st["merchant"] is None

        if nd["node_type"] in ("skirmish", "elite", "trap_event", "boss"):
            rep = st["last_combat_replay"]
            assert rep is not None and len(rep["frames"]) >= 2
            assert rep["map_w"] >= 14 and rep["map_h"] >= 14
            f0 = rep["frames"][0]
            assert "units" in f0 and len(f0["units"]) >= 5
            u0 = f0["units"][0]
            for req_k in ("x", "y", "hp", "max_hp", "conditions", "alive"):
                assert req_k in u0
            assert len(rep["event_feed"]) == len(rep["frames"])
            saw_combat_replay = True
            if st["status"] == "in_progress":
                st = sess.use_wand_heal()

    assert st["status"] in ("victory", "defeat")
    assert saw_combat_replay and saw_merchant_buy and saw_campfire_shrine and saw_campfire_rest
    assert st["acts_cleared"] >= 1 and st["combats_total"] >= 1
    spot = st["spotlight"]
    assert 0.0 <= spot["damage_gini"] <= 1.0
    assert 0.0 <= spot["spotlight_gini"] <= 1.0
    assert len(spot["per_member"]) == 4


def test_interactive_session_apex_11_13_eitr_and_classic_preset() -> None:
    sess = RoguelikeSession(director=_DIRECTOR, sys_index=_SYS_INDEX)
    st = sess.start_session(
        "verified_eitr_strike_4",
        ruleset="elephant_in_the_room_2021",
        seed=77,
        level_mode="apex_11_13",
    )
    assert st["current_level"] == 11
    assert st["ruleset"] == "elephant_in_the_room_2021"
    st = sess.choose_node(st["unlocked_node_ids"][0])
    assert st["last_combat_replay"] is not None and len(st["last_combat_replay"]["frames"]) >= 2

    # Classic PARTY_PRESETS compatibility
    st2 = sess.start_session("balanced_4", ruleset="paizo_1pp", seed=19)
    assert st2["party_size"] == 4 and st2["current_level"] == 4
    st2 = sess.choose_node(st2["unlocked_node_ids"][0])
    assert st2["combats_total"] == 1


def test_http_server_api_smoke_and_shutdown() -> None:
    t0 = time.perf_counter()
    server, _ = create_server("127.0.0.1", 0, director=_DIRECTOR, sys_index=_SYS_INDEX)
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        # 1. HTML UI served cleanly with zero external CDN links
        with urllib.request.urlopen(base_url + "/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
        assert "PF1e 3-Act Roguelike" in html
        assert "/api/roster" in html
        assert not re.search(r"<(?:script|link)[^>]*(?:src|href)=[\"']https?://", html, flags=re.IGNORECASE), "External CDN link found in sandbox/roguelike.html!"

        # 2. Health, Roster (41 builds), and Presets
        code, health = _http_json(base_url, "/api/health")
        assert code == 200 and health["roster_count"] == 41 and health["original_book_verified"] is False

        code, roster = _http_json(base_url, "/api/roster")
        assert code == 200 and roster["total"] == 41 and len(roster["builds"]) == 41 and roster["original_book_verified"] is False

        code, presets = _http_json(base_url, "/api/presets")
        assert code == 200 and "verified_illusion_tactics_4" in presets["roster_presets"]
        assert "balanced_4" in presets["classic_presets"]

        # 3. Start session -> State -> Choose Entry Node -> Wand Heal
        code, started = _http_json(
            base_url,
            "/api/session/start",
            {
                "build_ids": [
                    "druid12_cave_ooze_shaper",
                    "std_01_fighter_greatsword_2h",
                    "std_28_oracle_life_healer",
                    "custom_01_gnome_illusionist_tactician",
                ],
                "ruleset": "paizo_1pp",
                "seed": 42,
            },
        )
        assert code == 200 and started["active"] is True and started["unlocked_node_ids"] == ["a1_L0_1"]

        code, cur = _http_json(base_url, "/api/session/state")
        assert code == 200 and cur["session_id"] == started["session_id"]

        code, after_node = _http_json(base_url, "/api/session/choose", {"node_id": "a1_L0_1"})
        assert code == 200 and after_node["nodes_cleared"] >= 1
        assert after_node["last_combat_replay"] is not None and len(after_node["last_combat_replay"]["frames"]) >= 2

        code, after_wand = _http_json(base_url, "/api/session/wand", {})
        assert code == 200 and after_wand["active"] is True

        # Advance until we hit a Merchant node (Layer 2 or Layer 4/5) and verify live HTTP /api/session/buy!
        cur_state = after_wand
        bought_http = False
        for _ in range(6):
            if cur_state["status"] != "in_progress" or not cur_state["unlocked_node_ids"]:
                break
            am = cur_state["acts"][str(cur_state["current_act"])]
            nxt = cur_state["unlocked_node_ids"][0]
            for nid in cur_state["unlocked_node_ids"]:
                if am["nodes"][nid]["node_type"] == "merchant":
                    nxt = nid
                    break
            code, cur_state = _http_json(base_url, "/api/session/choose", {"node_id": nxt})
            assert code == 200
            if cur_state.get("merchant"):
                off = next(o for o in cur_state["merchant"]["offers"] if not o["purchased"] and cur_state["gold"] >= o["price"])
                g0 = cur_state["gold"]
                code, cur_state = _http_json(
                    base_url,
                    "/api/session/buy",
                    {"offer_id": off["offer_id"], "target_unit_name": cur_state["party"][0]["name"]},
                )
                assert code == 200 and cur_state["gold"] == g0 - off["price"]
                code, cur_state = _http_json(base_url, "/api/session/leave_merchant", {})
                assert code == 200 and cur_state["merchant"] is None
                bought_http = True
                break
        assert bought_http, "Expected to visit a Merchant node and execute live HTTP /api/session/buy"

        # 4. Clean 400 validation on bad node/offer
        bad_code, bad_resp = _http_json(base_url, "/api/session/choose", {"node_id": "nonexistent_node"})
        assert bad_code == 400 and "error" in bad_resp
        bad_buy_code, _ = _http_json(base_url, "/api/session/buy", {"offer_id": "missing_offer"})
        assert bad_buy_code == 400
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3.0)

    elapsed = time.perf_counter() - t0
    assert elapsed < 10.0, f"HTTP API smoke test took too long: {elapsed:.2f}s"


def test_cli_smoke_test_runner() -> None:
    summary = run_smoke_test(preset="verified_classic_4", ruleset="paizo_1pp", seed=42)
    assert summary["original_book_verified"] is False
    assert summary["roster_count"] == 41
    assert summary["status"] in ("victory", "defeat")
    assert summary["total_replay_frames"] > 0
    assert 0.0 <= summary["damage_gini"] <= 1.0


if __name__ == "__main__":
    tests = [
        ("test_roster_loader_discovers_all_41_verified_builds", test_roster_loader_discovers_all_41_verified_builds),
        ("test_roster_compiles_all_41_builds_across_levels_and_rulesets", test_roster_compiles_all_41_builds_across_levels_and_rulesets),
        ("test_build_roster_party_mixed_sizes_and_validation", test_build_roster_party_mixed_sizes_and_validation),
        ("test_interactive_session_full_progression_replays_merchant_rest_and_gini", test_interactive_session_full_progression_replays_merchant_rest_and_gini),
        ("test_interactive_session_apex_11_13_eitr_and_classic_preset", test_interactive_session_apex_11_13_eitr_and_classic_preset),
        ("test_http_server_api_smoke_and_shutdown", test_http_server_api_smoke_and_shutdown),
        ("test_cli_smoke_test_runner", test_cli_smoke_test_runner),
    ]
    for name, fn in tests:
        fn()
        print(f"PASS: {name}")
    print(f"\nALL PLAYABLE ROGUELIKE UI TESTS: {len(tests)}/{len(tests)} PASS")
