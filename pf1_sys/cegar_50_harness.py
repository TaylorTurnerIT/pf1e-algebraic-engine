"""50-Target Parametric CEGAR Harness & 10-Domain Manifest Runner.

Loads `dataset/pf1_ir_v1/cegar_targets_50.json`, validates the 50-target manifest,
discovers domain runner modules (`pf1_sys.cegar_domains.domain_01` .. `domain_10`),
executes targets across up to 14 local CPU workers with strict SIGALRM + process-kill
wall-clock timeouts, validates `CegarFinding` outputs, and aggregates domain JSON
reports into `out/cegar_50/master_summary.json`.

Domain Runner Contract (`pf1_sys/cegar_domains/domain_XX.py`):
  Preferred per-target entrypoint (enables per-target isolation & 14-worker fanout):
    def run_target(target: dict[str, Any], manifest: dict[str, Any]) -> list[CegarFinding | dict[str, Any]]
  Alternative per-domain entrypoint:
    def run_domain(targets: list[dict[str, Any]], manifest: dict[str, Any]) -> dict[str, Any] | list[CegarFinding | dict[str, Any]]
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
import datetime as _dt
import importlib
import importlib.util
import json
import math
import multiprocessing
import os
import pathlib
import re
import signal
import sys
import time
import traceback
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union


ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST_PATH = ROOT / "dataset" / "pf1_ir_v1" / "cegar_targets_50.json"
DEFAULT_OUT_DIR = ROOT / "out" / "cegar_50"
DOMAIN_PACKAGE = "pf1_sys.cegar_domains"
MAX_WORKERS = 14
DEFAULT_TIMEOUT_SECONDS = 15

VALID_CLASSIFICATIONS: Tuple[str, ...] = (
    "CONFIRMED_PROOF_FLAW",
    "CONFIRMED_SIM_FLAW",
    "CONFIRMED_LEAN_CRACK",
    "LEGAL_RAW_EXTREME",
    "BLOCKED_CLEANLY",
)
FLAW_CLASSIFICATIONS = frozenset(
    {"CONFIRMED_PROOF_FLAW", "CONFIRMED_SIM_FLAW", "CONFIRMED_LEAN_CRACK"}
)
VALID_LAYERS: Tuple[str, ...] = ("z3", "lean", "sim", "engine")
VALID_SEVERITIES: Tuple[str, ...] = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")
SEVERITY_RANK: Dict[str, int] = {
    "CRITICAL": 4,
    "HIGH": 3,
    "MEDIUM": 2,
    "LOW": 1,
    "INFO": 0,
}

REQUIRED_TARGET_FIELDS: Tuple[str, ...] = (
    "target_id",
    "domain_id",
    "domain_slug",
    "name",
    "decision_space",
    "feasibility_gate",
    "objective_metric",
    "backprop_method",
    "raw_oracle_books",
    "timeout_seconds",
)


class TargetTimeoutError(TimeoutError):
    """Raised inside a worker process when SIGALRM expires."""


def _alarm_handler(signum: int, frame: Any) -> None:  # pragma: no cover - signal path
    raise TargetTimeoutError("Wall-clock timeout exceeded via SIGALRM")


@dataclass
class CegarFinding:
    """Standard finding record produced by every CEGAR domain runner."""

    target_id: str
    domain_id: int
    flaw_id: str
    classification: str
    severity: str
    layer: str
    unpatched_objective: Any
    hardened_objective: Any
    backprop_top_rules: List[Any]
    minimal_witness: Dict[str, Any]
    raw_citation: Any
    proposed_axiom: Any
    original_book_verified: bool = False
    root_cause_cluster: Optional[str] = None
    notes: str = ""
    runtime_seconds: Optional[float] = None

    def __post_init__(self) -> None:
        validate_finding_dict(self.to_dict())

    def to_dict(self) -> Dict[str, Any]:
        """Serialize finding to a JSON-compatible dictionary."""
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "CegarFinding":
        """Construct and validate a CegarFinding from a dictionary."""
        if not isinstance(raw, dict):
            raise ValueError(f"Finding must be a dict, got {type(raw).__name__}")
        validate_finding_dict(raw)
        return cls(
            target_id=str(raw["target_id"]),
            domain_id=int(raw["domain_id"]),
            flaw_id=str(raw["flaw_id"]),
            classification=str(raw["classification"]),
            severity=str(raw["severity"]).upper(),
            layer=str(raw["layer"]),
            unpatched_objective=raw["unpatched_objective"],
            hardened_objective=raw["hardened_objective"],
            backprop_top_rules=list(raw["backprop_top_rules"]),
            minimal_witness=dict(raw["minimal_witness"]),
            raw_citation=raw["raw_citation"],
            proposed_axiom=raw["proposed_axiom"],
            original_book_verified=bool(raw.get("original_book_verified", False)),
            root_cause_cluster=raw.get("root_cause_cluster"),
            notes=str(raw.get("notes", "")),
            runtime_seconds=raw.get("runtime_seconds"),
        )


def validate_finding_dict(data: Dict[str, Any]) -> None:
    """Validate a finding dictionary against the standard CegarFinding schema."""
    required = (
        "target_id",
        "domain_id",
        "flaw_id",
        "classification",
        "severity",
        "layer",
        "unpatched_objective",
        "hardened_objective",
        "backprop_top_rules",
        "minimal_witness",
        "raw_citation",
        "proposed_axiom",
        "original_book_verified",
    )
    missing = [k for k in required if k not in data]
    if missing:
        raise ValueError(f"Finding missing required fields: {missing}")

    if not isinstance(data["target_id"], str) or not re.fullmatch(r"T\d{2}", data["target_id"]):
        raise ValueError(f"Invalid finding target_id: {data['target_id']!r}")

    domain_id = data["domain_id"]
    if isinstance(domain_id, bool) or not isinstance(domain_id, int) or not (1 <= domain_id <= 10):
        raise ValueError(f"Invalid finding domain_id: {domain_id!r}")

    if not isinstance(data["flaw_id"], str) or not data["flaw_id"].strip():
        raise ValueError(f"Invalid finding flaw_id: {data['flaw_id']!r}")

    if data["classification"] not in VALID_CLASSIFICATIONS:
        raise ValueError(
            f"Invalid finding classification {data['classification']!r}; "
            f"expected one of {VALID_CLASSIFICATIONS}"
        )

    sev = str(data["severity"]).upper()
    if sev not in VALID_SEVERITIES:
        raise ValueError(
            f"Invalid finding severity {data['severity']!r}; expected one of {VALID_SEVERITIES}"
        )

    if data["layer"] not in VALID_LAYERS:
        raise ValueError(
            f"Invalid finding layer {data['layer']!r}; expected one of {VALID_LAYERS}"
        )

    if not isinstance(data["backprop_top_rules"], list):
        raise ValueError("backprop_top_rules must be a list")

    if not isinstance(data["minimal_witness"], dict):
        raise ValueError("minimal_witness must be a dict")

    if not isinstance(data["original_book_verified"], bool):
        raise ValueError("original_book_verified must be a bool")


def normalize_finding(item: Union[CegarFinding, Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and normalize either a CegarFinding or dict into a canonical dict."""
    if isinstance(item, CegarFinding):
        return item.to_dict()
    return CegarFinding.from_dict(item).to_dict()


def load_manifest(manifest_path: pathlib.Path = DEFAULT_MANIFEST_PATH) -> Dict[str, Any]:
    """Load the 50-target CEGAR manifest JSON."""
    path = pathlib.Path(manifest_path)
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Manifest root must be a JSON object: {path}")
    return data


def _is_non_empty_field(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, dict)):
        return len(val) > 0
    return True


def validate_manifest(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the 50-target, 10-domain manifest and return a structured summary.

    Raises ValueError with detailed diagnostics if any schema rule fails.
    """
    errors: List[str] = []

    if manifest.get("original_book_verified") is not False:
        errors.append("Top-level `original_book_verified` must be boolean false.")

    domains = manifest.get("domains")
    targets = manifest.get("targets")

    if not isinstance(domains, list):
        errors.append("Top-level `domains` must be a list.")
        domains = []
    if not isinstance(targets, list):
        errors.append("Top-level `targets` must be a list.")
        targets = []

    if len(domains) != 10:
        errors.append(f"Expected exactly 10 domains, found {len(domains)}.")
    if len(targets) != 50:
        errors.append(f"Expected exactly 50 targets, found {len(targets)}.")

    domain_map: Dict[int, Dict[str, Any]] = {}
    seen_slugs: set[str] = set()
    for idx, dom in enumerate(domains):
        if not isinstance(dom, dict):
            errors.append(f"domains[{idx}] is not an object.")
            continue
        did = dom.get("domain_id")
        slug = dom.get("domain_slug")
        if isinstance(did, bool) or not isinstance(did, int) or not (1 <= did <= 10):
            errors.append(f"domains[{idx}] invalid domain_id: {did!r}.")
            continue
        if did in domain_map:
            errors.append(f"Duplicate domain_id {did}.")
            continue
        if not isinstance(slug, str) or not slug.strip():
            errors.append(f"Domain {did} missing non-empty domain_slug.")
        elif slug in seen_slugs:
            errors.append(f"Duplicate domain_slug {slug!r}.")
        else:
            seen_slugs.add(slug)
        domain_map[did] = dom

    for expected_did in range(1, 11):
        if expected_did not in domain_map:
            errors.append(f"Missing domain_id {expected_did} in `domains`.")

    seen_tids: set[str] = set()
    domain_target_counts: Dict[int, List[str]] = {d: [] for d in range(1, 11)}

    for idx, tgt in enumerate(targets):
        if not isinstance(tgt, dict):
            errors.append(f"targets[{idx}] is not an object.")
            continue

        missing = [f for f in REQUIRED_TARGET_FIELDS if f not in tgt]
        if missing:
            errors.append(f"targets[{idx}] ({tgt.get('target_id', '?')}) missing fields: {missing}.")
            continue

        tid = tgt["target_id"]
        if not isinstance(tid, str) or not re.fullmatch(r"T\d{2}", tid):
            errors.append(f"targets[{idx}] invalid target_id {tid!r} (expected T01..T50).")
        elif tid in seen_tids:
            errors.append(f"Duplicate target_id {tid!r}.")
        else:
            seen_tids.add(tid)

        did = tgt["domain_id"]
        if isinstance(did, bool) or not isinstance(did, int) or not (1 <= did <= 10):
            errors.append(f"{tid}: invalid domain_id {did!r}.")
        else:
            domain_target_counts[did].append(str(tid))
            dom_meta = domain_map.get(did)
            if dom_meta and tgt["domain_slug"] != dom_meta.get("domain_slug"):
                errors.append(
                    f"{tid}: domain_slug {tgt['domain_slug']!r} != domain {did} slug {dom_meta.get('domain_slug')!r}."
                )

        for req_nonempty in ("name", "decision_space", "feasibility_gate", "objective_metric", "backprop_method"):
            if not _is_non_empty_field(tgt.get(req_nonempty)):
                errors.append(f"{tid}: `{req_nonempty}` must be non-empty.")

        books = tgt.get("raw_oracle_books")
        if (
            not isinstance(books, list)
            or not books
            or not all(isinstance(b, str) and b.strip() for b in books)
        ):
            errors.append(f"{tid}: `raw_oracle_books` must be a non-empty list of strings.")

        timeout = tgt.get("timeout_seconds")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            errors.append(f"{tid}: `timeout_seconds` must be a positive number, got {timeout!r}.")

        if tgt.get("original_book_verified") is not False:
            errors.append(f"{tid}: `original_book_verified` must be boolean false.")

    expected_tids = {f"T{i:02d}" for i in range(1, 51)}
    missing_tids = sorted(expected_tids - seen_tids)
    extra_tids = sorted(seen_tids - expected_tids)
    if missing_tids:
        errors.append(f"Missing target IDs: {missing_tids}.")
    if extra_tids:
        errors.append(f"Unexpected target IDs: {extra_tids}.")

    for did in range(1, 11):
        tlist = domain_target_counts[did]
        if len(tlist) != 5:
            errors.append(f"Domain {did:02d} has {len(tlist)} targets (expected 5): {tlist}.")
        expected_slice = [f"T{(did - 1) * 5 + j:02d}" for j in range(1, 6)]
        if sorted(tlist) != expected_slice:
            errors.append(f"Domain {did:02d} target IDs {sorted(tlist)} != expected {expected_slice}.")
        dom_meta = domain_map.get(did)
        if dom_meta and "target_ids" in dom_meta and dom_meta["target_ids"] != expected_slice:
            errors.append(
                f"Domain {did:02d} metadata target_ids {dom_meta['target_ids']} != {expected_slice}."
            )

    if errors:
        raise ValueError("Manifest validation failed:\n  - " + "\n  - ".join(errors))

    return {
        "valid": True,
        "manifest_name": manifest.get("manifest_name"),
        "schema_version": manifest.get("schema_version"),
        "original_book_verified": manifest.get("original_book_verified"),
        "domain_count": len(domains),
        "target_count": len(targets),
        "domains": [
            {
                "domain_id": dom["domain_id"],
                "domain_slug": dom["domain_slug"],
                "domain_title": dom.get("domain_title", dom["domain_slug"]),
                "target_ids": domain_target_counts[dom["domain_id"]],
            }
            for dom in sorted(domains, key=lambda d: d["domain_id"])
        ],
    }


def domain_module_name(domain_id: int) -> str:
    """Return the dotted module name for a domain runner."""
    return f"{DOMAIN_PACKAGE}.domain_{domain_id:02d}"


def discover_domain_runner(domain_id: int) -> Optional[pathlib.Path]:
    """Return the file path of `pf1_sys/cegar_domains/domain_XX.py` if it exists."""
    candidate = ROOT / "pf1_sys" / "cegar_domains" / f"domain_{domain_id:02d}.py"
    if candidate.is_file():
        return candidate
    spec = importlib.util.find_spec(domain_module_name(domain_id))
    if spec and spec.origin:
        return pathlib.Path(spec.origin)
    return None


def _ensure_root_on_sys_path() -> None:
    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)


def _extract_findings_list(raw_result: Any, target_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Coerce runner output (finding, list of findings, or dict) into validated finding dicts."""
    if raw_result is None:
        return []
    if isinstance(raw_result, CegarFinding):
        items: Sequence[Any] = [raw_result]
    elif isinstance(raw_result, list):
        items = raw_result
    elif isinstance(raw_result, dict):
        if "findings" in raw_result and isinstance(raw_result["findings"], list):
            items = raw_result["findings"]
        elif "target_id" in raw_result and "flaw_id" in raw_result:
            items = [raw_result]
        else:
            raise ValueError(
                f"Runner output dict for {target_id or 'domain'} must contain 'findings' list."
            )
    else:
        raise ValueError(f"Unsupported runner return type: {type(raw_result).__name__}")

    normalized: List[Dict[str, Any]] = []
    for item in items:
        rec = normalize_finding(item)
        if target_id is not None and rec["target_id"] != target_id:
            raise ValueError(
                f"Runner returned finding for {rec['target_id']!r} while executing {target_id!r}."
            )
        normalized.append(rec)
    return normalized


def _target_worker_entry(
    module_name: str,
    target: Dict[str, Any],
    manifest: Dict[str, Any],
    timeout_seconds: float,
    conn: Any,
) -> None:  # pragma: no cover - executed in child process
    """Execute one target inside an isolated spawned process with SIGALRM protection."""
    _ensure_root_on_sys_path()
    t0 = time.monotonic()
    alarm_secs = max(1, int(math.ceil(timeout_seconds)))
    old_handler = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, _alarm_handler)
        signal.alarm(alarm_secs)
        mod = importlib.import_module(module_name)
        if not hasattr(mod, "run_target"):
            raise AttributeError(f"{module_name} does not define run_target(target, manifest)")
        raw = mod.run_target(target, manifest)
        findings = _extract_findings_list(raw, target_id=target["target_id"])
        elapsed = round(time.monotonic() - t0, 4)
        for f in findings:
            if f.get("runtime_seconds") is None:
                f["runtime_seconds"] = elapsed
        conn.send(
            {
                "status": "OK",
                "target_id": target["target_id"],
                "domain_id": target["domain_id"],
                "runtime_seconds": elapsed,
                "findings": findings,
                "error": None,
            }
        )
    except TargetTimeoutError as exc:
        conn.send(
            {
                "status": "TIMEOUT",
                "target_id": target["target_id"],
                "domain_id": target["domain_id"],
                "runtime_seconds": round(time.monotonic() - t0, 4),
                "findings": [],
                "error": str(exc),
            }
        )
    except Exception as exc:
        conn.send(
            {
                "status": "ERROR",
                "target_id": target["target_id"],
                "domain_id": target["domain_id"],
                "runtime_seconds": round(time.monotonic() - t0, 4),
                "findings": [],
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=8),
            }
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)
        conn.close()


def _domain_worker_entry(
    module_name: str,
    domain_id: int,
    targets: List[Dict[str, Any]],
    manifest: Dict[str, Any],
    timeout_seconds: float,
    conn: Any,
) -> None:  # pragma: no cover - executed in child process
    """Execute a whole domain runner (`run_domain`) inside an isolated spawned process."""
    _ensure_root_on_sys_path()
    t0 = time.monotonic()
    alarm_secs = max(1, int(math.ceil(timeout_seconds)))
    old_handler = signal.getsignal(signal.SIGALRM)
    try:
        signal.signal(signal.SIGALRM, _alarm_handler)
        signal.alarm(alarm_secs)
        mod = importlib.import_module(module_name)
        if hasattr(mod, "run_domain"):
            raw = mod.run_domain(targets, manifest)
        elif hasattr(mod, "run"):
            raw = mod.run()
        else:
            raise AttributeError(f"{module_name} defines neither run_target nor run_domain")
        findings = _extract_findings_list(raw, target_id=None)
        elapsed = round(time.monotonic() - t0, 4)
        conn.send(
            {
                "status": "OK",
                "domain_id": domain_id,
                "runtime_seconds": elapsed,
                "findings": findings,
                "target_statuses": raw.get("target_statuses", {}) if isinstance(raw, dict) else {},
                "error": None,
            }
        )
    except TargetTimeoutError as exc:
        conn.send(
            {
                "status": "TIMEOUT",
                "domain_id": domain_id,
                "runtime_seconds": round(time.monotonic() - t0, 4),
                "findings": [],
                "target_statuses": {},
                "error": str(exc),
            }
        )
    except Exception as exc:
        conn.send(
            {
                "status": "ERROR",
                "domain_id": domain_id,
                "runtime_seconds": round(time.monotonic() - t0, 4),
                "findings": [],
                "target_statuses": {},
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(limit=8),
            }
        )
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old_handler)
        conn.close()


def _run_isolated_process(
    entry_fn: Any,
    args: Tuple[Any, ...],
    timeout_seconds: float,
    meta: Dict[str, Any],
) -> Dict[str, Any]:
    """Run `entry_fn` in a spawned Process with pipe polling and hard SIGKILL watchdog."""
    ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=entry_fn, args=(*args, child_conn), daemon=True)
    t0 = time.monotonic()
    hard_deadline = t0 + max(1.0, float(timeout_seconds)) + 1.5
    proc.start()
    child_conn.close()

    payload: Optional[Dict[str, Any]] = None
    try:
        while True:
            if parent_conn.poll(0.05):
                try:
                    payload = parent_conn.recv()
                except EOFError:
                    payload = None
                break
            if not proc.is_alive():
                if parent_conn.poll(0.05):
                    try:
                        payload = parent_conn.recv()
                    except EOFError:
                        payload = None
                break
            if time.monotonic() >= hard_deadline:
                break

        if payload is None and proc.is_alive():
            proc.terminate()
            proc.join(timeout=0.5)
            if proc.is_alive():
                proc.kill()
                proc.join(timeout=1.0)
            elapsed = round(time.monotonic() - t0, 4)
            return {
                **meta,
                "status": "TIMEOUT",
                "runtime_seconds": elapsed,
                "findings": [],
                "error": f"Hard wall-clock watchdog killed runaway process after {elapsed}s (limit {timeout_seconds}s)",
            }

        proc.join(timeout=1.0)
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=1.0)

        if payload is None:
            elapsed = round(time.monotonic() - t0, 4)
            return {
                **meta,
                "status": "ERROR",
                "runtime_seconds": elapsed,
                "findings": [],
                "error": f"Worker exited with code {proc.exitcode} without returning payload",
            }
        return payload
    finally:
        parent_conn.close()


def _detect_domain_mode(domain_id: int) -> str:
    """Inspect a domain runner file safely to see if it exposes `run_target` or `run_domain`."""
    runner_path = discover_domain_runner(domain_id)
    if runner_path is None:
        return "MISSING"
    text = runner_path.read_text(encoding="utf-8")
    if re.search(r"^\s*def\s+run_target\s*\(", text, flags=re.MULTILINE):
        return "TARGET"
    if re.search(r"^\s*def\s+run_domain\s*\(", text, flags=re.MULTILINE):
        return "DOMAIN"
    return "DOMAIN"


def run_domains(
    manifest: Dict[str, Any],
    domain_ids: Sequence[int],
    *,
    out_dir: pathlib.Path = DEFAULT_OUT_DIR,
    workers: int = MAX_WORKERS,
    timeout_override: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute selected domains across up to 14 workers and write per-domain JSON files."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    capped_workers = max(1, min(MAX_WORKERS, int(workers), os.cpu_count() or MAX_WORKERS))
    targets_by_domain: Dict[int, List[Dict[str, Any]]] = {d: [] for d in domain_ids}
    for tgt in manifest["targets"]:
        did = int(tgt["domain_id"])
        if did in targets_by_domain:
            targets_by_domain[did].append(tgt)

    domain_meta = {int(d["domain_id"]): d for d in manifest["domains"]}
    target_jobs: List[Tuple[int, Dict[str, Any], float]] = []
    domain_jobs: List[Tuple[int, List[Dict[str, Any]], float]] = []
    missing_domains: List[int] = []

    for did in domain_ids:
        mode = _detect_domain_mode(did)
        if mode == "MISSING":
            missing_domains.append(did)
            continue
        d_targets = sorted(targets_by_domain[did], key=lambda t: t["target_id"])
        if mode == "TARGET":
            for tgt in d_targets:
                tout = float(timeout_override if timeout_override is not None else tgt.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
                target_jobs.append((did, tgt, tout))
        else:
            total_tout = sum(
                float(timeout_override if timeout_override is not None else t.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
                for t in d_targets
            )
            domain_jobs.append((did, d_targets, total_tout))

    per_domain_target_results: Dict[int, List[Dict[str, Any]]] = {d: [] for d in domain_ids}
    per_domain_findings: Dict[int, List[Dict[str, Any]]] = {d: [] for d in domain_ids}
    per_domain_whole_result: Dict[int, Dict[str, Any]] = {}

    t_start = time.monotonic()
    with ThreadPoolExecutor(max_workers=capped_workers) as pool:
        future_map: Dict[Any, Tuple[str, int, Optional[str]]] = {}

        for did, tgt, tout in target_jobs:
            mod_name = domain_module_name(did)
            fut = pool.submit(
                _run_isolated_process,
                _target_worker_entry,
                (mod_name, tgt, manifest, tout),
                tout,
                {"target_id": tgt["target_id"], "domain_id": did},
            )
            future_map[fut] = ("TARGET", did, tgt["target_id"])

        for did, d_targets, total_tout in domain_jobs:
            mod_name = domain_module_name(did)
            fut = pool.submit(
                _run_isolated_process,
                _domain_worker_entry,
                (mod_name, did, d_targets, manifest, total_tout),
                total_tout,
                {"domain_id": did},
            )
            future_map[fut] = ("DOMAIN", did, None)

        for fut in as_completed(future_map):
            kind, did, tid = future_map[fut]
            res = fut.result()
            if kind == "TARGET":
                per_domain_target_results[did].append(
                    {
                        "target_id": tid,
                        "status": res.get("status", "ERROR"),
                        "runtime_seconds": res.get("runtime_seconds"),
                        "finding_count": len(res.get("findings", [])),
                        "error": res.get("error"),
                    }
                )
                per_domain_findings[did].extend(res.get("findings", []))
            else:
                per_domain_whole_result[did] = res
                per_domain_findings[did].extend(res.get("findings", []))

    written_files: List[str] = []
    domain_summaries: List[Dict[str, Any]] = []

    for did in sorted(domain_ids):
        dmeta = domain_meta[did]
        d_targets = sorted(targets_by_domain[did], key=lambda t: t["target_id"])

        if did in missing_domains:
            d_status = "MISSING_RUNNER"
            target_statuses = [
                {
                    "target_id": t["target_id"],
                    "status": "MISSING_RUNNER",
                    "runtime_seconds": 0.0,
                    "finding_count": 0,
                    "error": f"Module {domain_module_name(did)} not found",
                }
                for t in d_targets
            ]
        elif did in per_domain_whole_result:
            wres = per_domain_whole_result[did]
            d_status = wres.get("status", "ERROR")
            raw_tstat = wres.get("target_statuses", {})
            counts_by_tid: Dict[str, int] = {}
            for f in per_domain_findings[did]:
                counts_by_tid[f["target_id"]] = counts_by_tid.get(f["target_id"], 0) + 1
            target_statuses = []
            for t in d_targets:
                tid = t["target_id"]
                t_st = raw_tstat.get(tid, d_status if d_status != "OK" else ("OK" if counts_by_tid.get(tid, 0) > 0 else "OK"))
                target_statuses.append(
                    {
                        "target_id": tid,
                        "status": t_st,
                        "runtime_seconds": wres.get("runtime_seconds"),
                        "finding_count": counts_by_tid.get(tid, 0),
                        "error": wres.get("error") if d_status != "OK" else None,
                    }
                )
        else:
            target_statuses = sorted(per_domain_target_results[did], key=lambda x: str(x["target_id"]))
            statuses_set = {ts["status"] for ts in target_statuses}
            if statuses_set == {"OK"}:
                d_status = "OK"
            elif "TIMEOUT" in statuses_set and statuses_set <= {"OK", "TIMEOUT"}:
                d_status = "PARTIAL_TIMEOUT"
            else:
                d_status = "PARTIAL_ERROR" if "OK" in statuses_set else "ERROR"

        findings_sorted = sorted(
            per_domain_findings[did],
            key=lambda f: (f["target_id"], f["flaw_id"]),
        )
        out_payload = {
            "schema_version": "1.0.0",
            "generated_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "original_book_verified": False,
            "domain_id": did,
            "domain_slug": dmeta["domain_slug"],
            "domain_title": dmeta.get("domain_title", dmeta["domain_slug"]),
            "runner_module": domain_module_name(did),
            "status": d_status,
            "target_statuses": target_statuses,
            "finding_count": len(findings_sorted),
            "findings": findings_sorted,
        }
        out_path = out_dir / f"domain_{did:02d}.json"
        with out_path.open("w", encoding="utf-8") as fh:
            json.dump(out_payload, fh, indent=2)
        written_files.append(str(out_path))
        domain_summaries.append(
            {
                "domain_id": did,
                "domain_slug": dmeta["domain_slug"],
                "status": d_status,
                "finding_count": len(findings_sorted),
                "output_file": str(out_path),
            }
        )

    return {
        "runtime_seconds": round(time.monotonic() - t_start, 4),
        "workers_used": capped_workers,
        "missing_domains": missing_domains,
        "written_files": written_files,
        "domains": domain_summaries,
    }


def _cluster_key_for_finding(finding: Dict[str, Any]) -> str:
    """Derive a deterministic root-cause cluster identifier for deduplication."""
    explicit = finding.get("root_cause_cluster")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    prop = finding.get("proposed_axiom")
    axiom_token = ""
    if isinstance(prop, dict):
        axiom_token = str(prop.get("axiom_id") or prop.get("id") or prop.get("name") or "")
    elif isinstance(prop, str):
        m = re.search(r"\b(A_[A-Z0-9_]+)\b", prop)
        axiom_token = m.group(1) if m else prop.strip()[:64]

    if not axiom_token:
        cit = finding.get("raw_citation")
        cit_str = json.dumps(cit, sort_keys=True) if isinstance(cit, dict) else str(cit or "unknown")
        axiom_token = cit_str.strip()[:64]

    norm = re.sub(r"[^a-zA-Z0-9_.:-]+", "_", axiom_token).strip("_").lower()
    return f"{finding['layer']}:{norm or finding['flaw_id'].lower()}"


def _numeric_gap_ratio(unpatched: Any, hardened: Any) -> Optional[float]:
    if isinstance(unpatched, bool) or isinstance(hardened, bool):
        return None
    if isinstance(unpatched, (int, float)) and isinstance(hardened, (int, float)):
        denom = max(abs(float(unpatched)), 1e-9)
        return (float(unpatched) - float(hardened)) / denom
    return None


def aggregate_outputs(
    manifest: Dict[str, Any],
    *,
    out_dir: pathlib.Path = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """Aggregate `out/cegar_50/domain_01.json`..`domain_10.json` into `master_summary.json`."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    domains_reported: List[int] = []
    domains_missing: List[int] = []
    all_findings: List[Dict[str, Any]] = []
    target_status_map: Dict[str, str] = {t["target_id"]: "MISSING" for t in manifest["targets"]}
    validation_errors: List[str] = []

    for did in range(1, 11):
        dpath = out_dir / f"domain_{did:02d}.json"
        if not dpath.is_file():
            domains_missing.append(did)
            continue
        with dpath.open("r", encoding="utf-8") as fh:
            ddata = json.load(fh)
        domains_reported.append(did)

        for ts in ddata.get("target_statuses", []):
            tid = ts.get("target_id")
            if tid in target_status_map:
                target_status_map[tid] = str(ts.get("status", "UNKNOWN"))

        for raw_f in ddata.get("findings", []):
            try:
                norm_f = normalize_finding(raw_f)
                all_findings.append(norm_f)
                if target_status_map.get(norm_f["target_id"]) == "MISSING":
                    target_status_map[norm_f["target_id"]] = "OK"
            except Exception as exc:
                validation_errors.append(f"domain_{did:02d}.json invalid finding: {exc}")

    classification_counts: Dict[str, int] = {c: 0 for c in VALID_CLASSIFICATIONS}
    severity_counts: Dict[str, int] = {s: 0 for s in VALID_SEVERITIES}
    layer_counts: Dict[str, int] = {l: 0 for l in VALID_LAYERS}

    targets_with_findings: set[str] = set()
    targets_with_confirmed_flaws: set[str] = set()
    clusters: Dict[str, Dict[str, Any]] = {}
    gap_ratios: List[float] = []

    for f in all_findings:
        cls = f["classification"]
        sev = f["severity"].upper()
        lyr = f["layer"]
        tid = f["target_id"]
        did = f["domain_id"]

        classification_counts[cls] = classification_counts.get(cls, 0) + 1
        severity_counts[sev] = severity_counts.get(sev, 0) + 1
        layer_counts[lyr] = layer_counts.get(lyr, 0) + 1
        targets_with_findings.add(tid)

        if cls in FLAW_CLASSIFICATIONS:
            targets_with_confirmed_flaws.add(tid)
            gap = _numeric_gap_ratio(f.get("unpatched_objective"), f.get("hardened_objective"))
            if gap is not None:
                gap_ratios.append(gap)

            ckey = _cluster_key_for_finding(f)
            if ckey not in clusters:
                clusters[ckey] = {
                    "cluster_id": ckey,
                    "flaw_count": 0,
                    "max_severity": sev,
                    "classifications": set(),
                    "layers": set(),
                    "affected_targets": set(),
                    "affected_domains": set(),
                    "proposed_axiom": f.get("proposed_axiom"),
                    "raw_citation": f.get("raw_citation"),
                    "representative_flaw_id": f["flaw_id"],
                }
            cl = clusters[ckey]
            cl["flaw_count"] += 1
            if SEVERITY_RANK.get(sev, 0) > SEVERITY_RANK.get(cl["max_severity"], 0):
                cl["max_severity"] = sev
            cl["classifications"].add(cls)
            cl["layers"].add(lyr)
            cl["affected_targets"].add(tid)
            cl["affected_domains"].add(did)

    serialized_clusters = sorted(
        (
            {
                "cluster_id": cl["cluster_id"],
                "flaw_count": cl["flaw_count"],
                "max_severity": cl["max_severity"],
                "classifications": sorted(cl["classifications"]),
                "layers": sorted(cl["layers"]),
                "affected_targets": sorted(cl["affected_targets"]),
                "affected_domains": sorted(cl["affected_domains"]),
                "proposed_axiom": cl["proposed_axiom"],
                "raw_citation": cl["raw_citation"],
                "representative_flaw_id": cl["representative_flaw_id"],
            }
            for cl in clusters.values()
        ),
        key=lambda c: (-SEVERITY_RANK.get(c["max_severity"], 0), -c["flaw_count"], c["cluster_id"]),
    )

    status_breakdown: Dict[str, int] = {}
    for st in target_status_map.values():
        status_breakdown[st] = status_breakdown.get(st, 0) + 1

    targets_covered = sum(
        1 for st in target_status_map.values() if st not in ("MISSING", "MISSING_RUNNER")
    )
    ok_targets = {tid for tid, st in target_status_map.items() if st == "OK"}
    clean_targets = sorted(ok_targets - targets_with_confirmed_flaws)
    confirmed_flaw_count = sum(classification_counts[c] for c in FLAW_CLASSIFICATIONS)

    summary = {
        "schema_version": "1.0.0",
        "generated_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "manifest_name": manifest.get("manifest_name"),
        "original_book_verified": False,
        "manifest_targets_total": len(manifest["targets"]),
        "domains_reported": domains_reported,
        "domains_missing": domains_missing,
        "targets_covered": targets_covered,
        "targets_with_findings": len(targets_with_findings),
        "total_findings": len(all_findings),
        "confirmed_flaw_count": confirmed_flaw_count,
        "root_cause_cluster_count": len(serialized_clusters),
        "classification_counts": classification_counts,
        "severity_counts": severity_counts,
        "layer_counts": layer_counts,
        "target_status_breakdown": status_breakdown,
        "convergence_metrics": {
            "coverage_ratio": round(targets_covered / max(1, len(manifest["targets"])), 4),
            "clean_target_count": len(clean_targets),
            "clean_target_rate": round(len(clean_targets) / max(1, targets_covered), 4),
            "flaw_target_count": len(targets_with_confirmed_flaws),
            "flaws_per_covered_target": round(confirmed_flaw_count / max(1, targets_covered), 4),
            "deduplication_ratio": round(len(serialized_clusters) / max(1, confirmed_flaw_count), 4)
            if confirmed_flaw_count
            else 0.0,
            "mean_objective_gap_ratio": round(sum(gap_ratios) / len(gap_ratios), 4) if gap_ratios else 0.0,
            "timeout_count": status_breakdown.get("TIMEOUT", 0),
            "error_count": status_breakdown.get("ERROR", 0),
        },
        "root_cause_clusters": serialized_clusters,
        "validation_errors": validation_errors,
    }

    summary_path = out_dir / "master_summary.json"
    with summary_path.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    return summary


def _print_target_list(manifest: Dict[str, Any], domain_filter: Optional[Sequence[int]] = None) -> None:
    dom_titles = {int(d["domain_id"]): d.get("domain_title", d["domain_slug"]) for d in manifest["domains"]}
    allowed = set(domain_filter) if domain_filter else None
    current_did: Optional[int] = None
    for tgt in sorted(manifest["targets"], key=lambda t: t["target_id"]):
        did = int(tgt["domain_id"])
        if allowed is not None and did not in allowed:
            continue
        if did != current_did:
            current_did = did
            print(f"\nDomain {did:02d} — {dom_titles.get(did, tgt['domain_slug'])} ({tgt['domain_slug']})")
        print(
            f"  {tgt['target_id']}: {tgt['name']} "
            f"[timeout={tgt['timeout_seconds']}s, layers={','.join(tgt['decision_space'].get('layers', []))}]"
        )


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for the 50-target CEGAR harness."""
    parser = argparse.ArgumentParser(
        description="50-Target Parametric CEGAR Harness & 10-Domain Manifest Runner"
    )
    parser.add_argument(
        "--manifest",
        type=pathlib.Path,
        default=DEFAULT_MANIFEST_PATH,
        help="Path to cegar_targets_50.json manifest.",
    )
    parser.add_argument(
        "--out-dir",
        type=pathlib.Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for domain_XX.json and master_summary.json.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=MAX_WORKERS,
        help=f"Maximum parallel worker processes (1..{MAX_WORKERS}, default {MAX_WORKERS}).",
    )
    parser.add_argument(
        "--timeout-override",
        type=float,
        default=None,
        help="Optional per-target timeout override in seconds.",
    )
    parser.add_argument(
        "--validate-manifest",
        action="store_true",
        help="Validate manifest schema and print manifest summary.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all domains and targets (optionally filtered by --domain).",
    )
    parser.add_argument(
        "--domain",
        type=int,
        nargs="+",
        choices=range(1, 11),
        metavar="1..10",
        help="Run one or more specific domains (1..10).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Run all 10 domains and aggregate into master_summary.json.",
    )
    parser.add_argument(
        "--aggregate",
        action="store_true",
        help="Aggregate existing domain_01.json..domain_10.json into master_summary.json.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON output.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if not any([args.validate_manifest, args.list, args.domain, args.all, args.aggregate]):
        parser.print_help()
        return 1

    manifest = load_manifest(args.manifest)
    summary = validate_manifest(manifest)

    if args.validate_manifest:
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(
                f"Manifest VALID: {summary['manifest_name']} v{summary['schema_version']} | "
                f"{summary['domain_count']} domains | {summary['target_count']} targets | "
                f"original_book_verified={summary['original_book_verified']}"
            )
            for dom in summary["domains"]:
                print(
                    f"  Domain {dom['domain_id']:02d} ({dom['domain_slug']}): "
                    f"{dom['domain_title']} -> {', '.join(dom['target_ids'])}"
                )

    if args.list:
        _print_target_list(manifest, args.domain)

    exit_code = 0
    if args.all or args.domain:
        selected = list(range(1, 11)) if args.all else sorted(set(args.domain))
        run_res = run_domains(
            manifest,
            selected,
            out_dir=args.out_dir,
            workers=args.workers,
            timeout_override=args.timeout_override,
        )
        if args.json:
            print(json.dumps(run_res, indent=2))
        else:
            print(
                f"\nExecuted {len(selected)} domain(s) in {run_res['runtime_seconds']}s "
                f"(workers={run_res['workers_used']}):"
            )
            for d in run_res["domains"]:
                print(
                    f"  Domain {d['domain_id']:02d} ({d['domain_slug']}): "
                    f"status={d['status']}, findings={d['finding_count']} -> {d['output_file']}"
                )
        if run_res["missing_domains"]:
            exit_code = 2

    if args.all or args.aggregate:
        agg = aggregate_outputs(manifest, out_dir=args.out_dir)
        if args.json:
            print(json.dumps(agg, indent=2))
        else:
            print(
                f"\nAggregated master_summary.json: "
                f"domains={len(agg['domains_reported'])}/10, "
                f"targets_covered={agg['targets_covered']}/{agg['manifest_targets_total']}, "
                f"findings={agg['total_findings']}, "
                f"confirmed_flaws={agg['confirmed_flaw_count']}, "
                f"clusters={agg['root_cause_cluster_count']}"
            )

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
