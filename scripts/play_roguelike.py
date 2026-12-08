#!/usr/bin/env python3
"""Playable 3-Act PF1e Roguelike Web Server & CLI Smoke Runner (`scripts/play_roguelike.py`).

Run locally:
    PYTHONPATH=. .venv/bin/python scripts/play_roguelike.py
Then open http://127.0.0.1:8770 in a browser.

Headless end-to-end smoke test (no lingering server port):
    PYTHONPATH=. .venv/bin/python scripts/play_roguelike.py --smoke-test
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pf1_sys.roguelike.encounter_director import EncounterDirector
from pf1_sys.roguelike.interactive_session import RoguelikeSession
from pf1_sys.roguelike.party_factory import PARTY_PRESETS
from pf1_sys.roguelike.roster_loader import ROSTER_PRESETS, list_roster_catalog
from pf1_sys.rules_compiler import PF1SystemIndex

HTML_PATH = REPO_ROOT / "sandbox" / "roguelike.html"


def _serialize_classic_presets() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for k, v in PARTY_PRESETS.items():
        out[k] = {
            "key": k,
            "profile": str(v["profile"]),
            "desc": str(v["desc"]),
            "party_size": len(v["members"]),
            "members": [m.label for m in v["members"]],
        }
    return out


def make_handler(session: RoguelikeSession, lock: threading.Lock, html_path: Path = HTML_PATH):
    """Build an HTTP request handler bound to `session` and `lock`."""
    roster_cache = list_roster_catalog()
    classic_presets = _serialize_classic_presets()

    class RoguelikeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any, status: int = 200) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            if not raw:
                return {}
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path in ("/", "/roguelike.html", "/index.html"):
                if not html_path.exists():
                    self._send_json({"error": "sandbox/roguelike.html not found"}, status=404)
                    return
                html = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if path == "/api/health":
                self._send_json(
                    {
                        "status": "ok",
                        "original_book_verified": False,
                        "roster_count": len(roster_cache),
                    }
                )
                return

            if path == "/api/roster":
                self._send_json(
                    {
                        "original_book_verified": False,
                        "total": len(roster_cache),
                        "builds": roster_cache,
                    }
                )
                return

            if path == "/api/presets":
                self._send_json(
                    {
                        "original_book_verified": False,
                        "roster_presets": ROSTER_PRESETS,
                        "classic_presets": classic_presets,
                    }
                )
                return

            if path == "/api/session/state":
                with lock:
                    self._send_json(session.get_state())
                return

            self._send_json({"error": f"unknown endpoint: {path}"}, status=404)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                payload = self._read_json_body()
            except Exception as exc:
                self._send_json({"error": f"invalid JSON payload: {exc}"}, status=400)
                return

            with lock:
                try:
                    if path == "/api/session/start":
                        selection = (
                            payload.get("build_ids")
                            if payload.get("build_ids")
                            else payload.get("build_ids_or_preset", payload.get("preset", "verified_classic_4"))
                        )
                        state = session.start_session(
                            selection,
                            ruleset=str(payload.get("ruleset", "paizo_1pp")),
                            seed=int(payload.get("seed", 42)),
                            level_mode=str(payload.get("level_mode", "classic_4_12")),
                        )
                        self._send_json(state)
                        return

                    if path == "/api/session/choose":
                        node_id = str(payload.get("node_id", "")).strip()
                        if not node_id:
                            raise ValueError("Missing required field `node_id`.")
                        choice = payload.get("choice")
                        state = session.choose_node(
                            node_id,
                            choice=str(choice) if choice is not None else None,
                        )
                        self._send_json(state)
                        return

                    if path == "/api/session/buy":
                        offer_id = str(payload.get("offer_id", "")).strip()
                        if not offer_id:
                            raise ValueError("Missing required field `offer_id`.")
                        target = payload.get("target_unit_name")
                        state = session.buy_item(
                            offer_id,
                            target_unit_name=str(target) if target else None,
                        )
                        self._send_json(state)
                        return

                    if path == "/api/session/wand":
                        self._send_json(session.use_wand_heal())
                        return

                    if path == "/api/session/leave_merchant":
                        self._send_json(session.leave_merchant())
                        return

                    self._send_json({"error": f"unknown endpoint: {path}"}, status=404)
                except (ValueError, KeyError) as exc:
                    self._send_json({"error": str(exc)}, status=400)

    return RoguelikeHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8770,
    *,
    director: Optional[EncounterDirector] = None,
    sys_index: Optional[PF1SystemIndex] = None,
    html_path: Path = HTML_PATH,
) -> Tuple[ThreadingHTTPServer, RoguelikeSession]:
    """Create a configured `ThreadingHTTPServer` and live `RoguelikeSession`."""
    idx = sys_index if sys_index is not None else PF1SystemIndex.load_or_build()
    enc_dir = director if director is not None else EncounterDirector(sys_index=idx)
    session = RoguelikeSession(director=enc_dir, sys_index=idx)
    lock = threading.Lock()
    server = ThreadingHTTPServer((host, port), make_handler(session, lock, html_path=html_path))
    return server, session


def run_smoke_test(
    preset: str = "verified_illusion_tactics_4",
    ruleset: str = "paizo_1pp",
    seed: int = 42,
    level_mode: str = "classic_4_12",
) -> Dict[str, Any]:
    """Execute a complete interactive 3-Act run without binding a server port."""
    t0 = time.perf_counter()
    roster = list_roster_catalog()
    session = RoguelikeSession()
    state = session.start_session(preset, ruleset=ruleset, seed=seed, level_mode=level_mode)

    total_frames = 0
    merchant_buys = 0
    steps = 0
    while state["status"] == "in_progress" and steps < 30:
        steps += 1
        am = state["acts"][str(state["current_act"])]
        nxt_ids: List[str] = state["unlocked_node_ids"]
        pick = nxt_ids[0]
        for nid in nxt_ids:
            nt = am["nodes"][nid]["node_type"]
            if nt == "merchant" and merchant_buys == 0:
                pick = nid
                break
            if nt == "campfire":
                pick = nid
        nd = am["nodes"][pick]
        choice = "shrine" if (nd["node_type"] == "campfire" and steps % 2 == 0) else None
        state = session.choose_node(pick, choice=choice)

        if state.get("merchant") and merchant_buys == 0:
            for off in state["merchant"]["offers"]:
                if not off["purchased"] and state["gold"] >= off["price"]:
                    state = session.buy_item(off["offer_id"])
                    merchant_buys += 1
                    break
        if state.get("last_combat_replay") and nd["node_type"] in ("skirmish", "elite", "trap_event", "boss"):
            total_frames += len(state["last_combat_replay"]["frames"])

    elapsed = round(time.perf_counter() - t0, 2)
    summary = {
        "original_book_verified": False,
        "roster_count": len(roster),
        "preset": preset,
        "ruleset": state["ruleset"],
        "level_mode": state["level_mode"],
        "seed": seed,
        "status": state["status"],
        "acts_cleared": state["acts_cleared"],
        "nodes_cleared": state["nodes_cleared"],
        "combats_won": state["combats_won"],
        "combats_total": state["combats_total"],
        "merchant_buys": merchant_buys,
        "total_replay_frames": total_frames,
        "damage_gini": state["spotlight"]["damage_gini"],
        "spotlight_health": state["spotlight"]["spotlight_health"],
        "elapsed_s": elapsed,
    }
    print(json.dumps(summary, indent=2))
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="PF1e Playable 3-Act Roguelike & 41-Build Verified Roster Sandbox")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--smoke-test", action="store_true", help="Run a full interactive session end-to-end without binding a port")
    ap.add_argument("--preset", default="verified_illusion_tactics_4", help="Preset key for --smoke-test")
    ap.add_argument("--ruleset", default="paizo_1pp", help="paizo_1pp or elephant_in_the_room_2021")
    ap.add_argument("--level-mode", default="classic_4_12", choices=("classic_4_12", "apex_11_13"))
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    if args.smoke_test:
        run_smoke_test(
            preset=args.preset,
            ruleset=args.ruleset,
            seed=args.seed,
            level_mode=args.level_mode,
        )
        return

    server, _ = create_server(args.host, args.port)
    actual_port = server.server_address[1]
    print(f"PF1e Playable 3-Act Roguelike (41 Verified Builds) running at http://{args.host}:{actual_port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down roguelike server.")
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
