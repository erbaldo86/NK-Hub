# -*- coding: utf-8 -*-
"""Framing stdio JSON-RPC 2.0, schema tool MCP, confinamento repo_root e worker broker (pure stdlib -S)."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.paths import is_nk_proget_locale_path, is_nk_proget_online_path, resolve_external_project_root

_MAX_RPC_BODY_BYTES = 16 * 1024 * 1024
_MAX_RPC_HDR_BYTES = 16384
_MAX_RPC_HEADERS = 32

_CONV_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TENSOR_FSM_STEPS = frozenset({"intake", "diagnose", "propose", "evaluate", "decide", "record", "status", "abort"})
_LANE_OPS_MAP = {
    "lane-list": "lane-list", "list": "lane-list", "lane-register": "lane-register", "register": "lane-register",
    "lane-claim": "lane-claim", "claim": "lane-claim", "lane-authorize-child": "lane-authorize-child",
    "authorize-child": "lane-authorize-child", "lane-release": "lane-release", "release": "lane-release",
}
_SAFE_PYTEST_EXACT = frozenset({
    "-q", "--quiet", "-v", "--verbose", "-x", "--exitfirst", "--no-header",
    "--tb=short", "--tb=line", "--tb=no", "--tb=auto", "--tb=long", "-ra", "-rs", "-rf", "-rA",
})
_SAFE_PYTEST_PARAM_RE = re.compile(r"^--(?:maxfail|durations)=[0-9]{1,4}$")
_SAFE_PYTEST_MARKER_RE = re.compile(r"^[A-Za-z0-9_ ]{1,64}$")
_ALLOWED_GRID_TIERS = frozenset({"T1", "T2", "T3"})
_ALLOWED_DAST_PROFILES = frozenset({"builder", "evaluator"})
_ALLOWED_RSI_PROFILES = frozenset({
    "vibe_sprint_micro_rsi", "code_rsi", "spec_rsi", "ui_ux_rsi", "ste100_rsi", "refactor_rsi",
    "p1", "p2", "p3", "p4", "p5", "p6", "code", "spec", "ste100",
})
_REPORT_FLAG_KEYS = (
    ("--dast-report", "dast_report"),
    ("--mutation-report", "mutation_report"),
    ("--coverage-report", "coverage_report"),
    ("--sast-report", "sast_report"),
    ("--blind-panel-report", "blind_panel_report"),
    ("--intake-spec", "intake_spec"),
)
_ALL_REPORT_PATH_KEYS = tuple(k for _flag, k in _REPORT_FLAG_KEYS) + ("cov_json",)
_COMMON_PROPS = {"conv_id": {"type": "string"}, "conversation_id": {"type": "string"}, "repo_root": {"type": "string"}}
_HUB_SCRIPTS_DIR = Path(__file__).resolve().parents[2]


def _schema(props: Dict[str, Any], req: Optional[List[str]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"type": "object", "properties": {**_COMMON_PROPS, **props}, "additionalProperties": False}
    return {**out, "required": req} if req else out


TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {"name": "nk_preflight_status", "description": "Verifica preflight, conflitti lane, onde Kahn e stato grant/ledger.",
     "inputSchema": _schema({"action": {"type": "string", "enum": ["conflicts", "waves", "status", "grant_status"]}, "plans_json": {"type": ["string", "array", "object"]}, "tail_limit": {"type": "integer"}, "lane_id": {"type": "string"}, "parent_lane": {"type": "string"}})},
    {"name": "nk_lane_ops", "description": "Gestisce ciclo di vita lane parallele via tensor_rsi.py.",
     "inputSchema": _schema({"action": {"type": "string", "enum": sorted(_LANE_OPS_MAP)}, "op": {"type": "string"}, "lane_id": {"type": "string"}, "parent_lane": {"type": "string"}, "input": {"type": "object"}, "owner_cid": {"type": "string"}, "parent_cid": {"type": "string"}, "child_cid": {"type": "string"}, "authorized_cid": {"type": "string"}, "authorized_cids": {"type": "array", "items": {"type": "string"}}, "declared_write_set": {"type": "array", "items": {"type": "string"}}, "claim_ttl_sec": {"type": ["number", "integer"]}, "lease_ttl_sec": {"type": ["number", "integer"]}, "base_repo_seq": {"type": "integer"}, "refresh": {"type": "boolean"}, "claim_secret": {"type": "string"}}, ["action"])},
    {"name": "nk_verify_nvme", "description": "Esegue AST Guard, pytest NVMe isolato, DAST, RSI convergence o batch_verify.",
     "inputSchema": _schema({"action": {"type": "string", "enum": ["ast_guard", "pytest_isolated", "dast_sandbox", "rsi_convergence", "batch_verify"]}, "lane_id": {"type": "string"}, "parent_lane": {"type": "string"}, "targets": {"type": "array", "items": {"type": "string"}}, "allowed_files": {"type": ["array", "string"]}, "overlay_staging": {"type": "boolean"}, "use_evidence_cache": {"type": "boolean"}, "no_cache": {"type": "boolean"}, "grid_tier": {"type": "string"}, "pytest_args": {"type": "string"}, "full_grid": {"type": "boolean"}, "profile": {"type": "string"}, "dast_profile": {"type": "string"}, "rsi_profile": {"type": "string"}, "diff_aware": {"type": "boolean"}, "with_mutation": {"type": "boolean"}, "verify_holdout": {"type": "boolean"}, "allow_governance_overlay": {"type": "boolean"}, "vibe_check": {"type": "boolean"}, "strict_verify": {"type": "boolean"}, "with_coverage": {"type": "boolean"}, "appsec": {"type": "boolean"}, "strict_appsec": {"type": "boolean"}, "polyglot_lint": {"type": "boolean"}, "browser_e2e": {"type": "boolean"}, "strict_ci": {"type": "boolean"}, "intake_trace": {"type": "boolean"}, "dast_report": {"type": "string"}, "mutation_report": {"type": "string"}, "coverage_report": {"type": "string"}, "sast_report": {"type": "string"}, "blind_panel_report": {"type": "string"}, "intake_spec": {"type": "string"}, "cov_json": {"type": "string"}, "timeout_sec": {"type": "number"}, "timeout": {"type": "number"}}, ["action"])},
    {"name": "nk_promote_and_refreeze", "description": "Promuove staging autonomo Tier A/B/C tramite TokenBroker a 6/9 prove (blocca Tier Redline).",
     "inputSchema": _schema({"lane_id": {"type": "string"}, "parent_lane": {"type": "string"}, "dry_run": {"type": "boolean"}, "dast_report": {"type": ["string", "object"]}, "rsi_report": {"type": ["string", "object"]}, "milestone": {"type": "string"}, "git_sync": {"type": "boolean"}, "verify_baseline": {"type": "boolean"}, "keep_staging": {"type": "boolean"}, "reason": {"type": "string"}})},
    {"name": "nk_tensor_rsi_step", "description": "Esegue uno step FSM Tensor-RSI (intake..abort).",
     "inputSchema": _schema({"step": {"type": "string", "enum": sorted(_TENSOR_FSM_STEPS)}, "ticket": {"type": "string"}, "input": {"type": ["object", "string"]}, "lane_id": {"type": "string"}, "parent_lane": {"type": "string"}}, ["step"])},
    {"name": "nk_session_grant_control", "description": "Interroga o revoca il session grant Tier B/All (emissione vietata).",
     "inputSchema": _schema({"action": {"type": "string", "enum": ["status", "revoke"]}, "reason": {"type": "string"}}, ["action"])},
    {"name": "nk_queue_and_handoff", "description": "Gestisce coda autonoma grant-checked o esegue checkpoint nk_session_handoff.",
     "inputSchema": _schema({
         "action": {"type": "string", "enum": [
             "queue_status", "handoff_checkpoint", "queue_init", "queue_advance", "queue_pause",
             "queue_pause_compact", "queue_resume_compact", "queue_resume", "queue_stop", "queue_clear_stop", "queue_archive",
         ]},
         "lane_id": {"type": "string"}, "parent_lane": {"type": "string"}, "milestone": {"type": "string"},
         "turn": {"type": ["integer", "string"]}, "gate_status": {"type": "string"}, "queue_id": {"type": "string"},
         "active_wave": {"type": "string"}, "pending_lanes": {"type": "array", "items": {"type": "string"}},
         "max_promotions": {"type": "integer"}, "outcome": {"type": "string"}, "max_retries": {"type": "integer"},
         "increment_promotion": {"type": "boolean"}, "reason": {"type": "string"},
         "schema_version": {"type": "string"}, "jobs": {"type": "array", "items": {"type": "object"}},
         "job_timeout_s": {"type": "integer"}, "mode": {"type": "string"}, "branch": {"type": "string"},
         "skip_lane": {"type": "boolean"}, "auto_archive": {"type": "boolean"},
     }, ["action"])},
    {"name": "nk_staging_and_scribe", "description": "Esegue quarantena staging, dry-run 2PC o sync registro.",
     "inputSchema": _schema({"action": {"type": "string", "enum": ["quarantine", "dry_run_promote", "registry_sync"]}, "lane_id": {"type": "string"}, "parent_lane": {"type": "string"}, "milestone": {"type": "string"}, "sync_staging": {"type": "boolean"}}, ["action"])},
    {"name": "nk_git_push", "description": "Esegue git push confinato e grant-checked con verifica lock e circuit breaker.",
     "inputSchema": _schema({"remote": {"type": "string"}, "branch": {"type": "string"}, "force": {"type": "boolean"}, "dry_run": {"type": "boolean"}, "push_tags": {"type": "boolean"}, "set_upstream": {"type": "boolean"}, "reason": {"type": "string"}})},
]


def _check_reparse_parts(cur: Path, parts: Tuple[str, ...], start_idx: int) -> bool:
    for part in parts[start_idx:]:
        if part in ("", "."):
            continue
        cur = cur.parent if part == ".." else (cur / part)
        if is_reparse_entry(cur):
            return True
    return False


def _has_raw_reparse(raw_p: Path) -> bool:
    raw_ps = getattr(raw_p, "_raw_paths", None)
    if not str(raw_p) or (isinstance(raw_ps, list) and all(not s for s in raw_ps)):
        return True
    p_obj = raw_p if isinstance(raw_p, Path) else Path(raw_p)
    parts, is_abs = p_obj.parts, p_obj.is_absolute()
    if is_abs and not parts:
        return True
    cur = Path(parts[0]) if is_abs else Path.cwd()
    if is_reparse_entry(cur) or any(is_reparse_entry(a) for a in cur.parents):
        return True
    return _check_reparse_parts(cur, parts, 1 if is_abs else 0)


def _is_unsafe_raw_root_token(raw_rr: str) -> bool:
    norm_s = raw_rr.replace("\\", "/")
    return "\x00" in raw_rr or ".." in norm_s.split("/") or "%" in raw_rr or is_nk_proget_online_path(raw_rr)


def _is_confined_canon_root(cand: Path, base_canon: Path) -> bool:
    if cand == base_canon:
        return True
    ext_root = resolve_external_project_root(cand, anchor_root=base_canon)
    return ext_root is not None and is_nk_proget_locale_path(cand) and Path(os.path.realpath(str(ext_root))) == cand


def _resolve_confined_repo_root(args: Mapping[str, Any], base_repo_root: Path) -> Tuple[Optional[Path], Optional[str]]:
    raw_rr = str(args.get("repo_root") or "").strip()
    if not raw_rr:
        return base_repo_root, None
    raw_p = Path(raw_rr)
    if _is_unsafe_raw_root_token(raw_rr) or _has_raw_reparse(raw_p):
        return None, f"unconfined_repo_root:{raw_rr}"
    try:
        cand = Path(os.path.realpath(str(raw_p)))
        base_canon = Path(os.path.realpath(str(base_repo_root)))
    except OSError:
        return None, f"invalid_repo_root:{raw_rr}"
    if not cand.is_dir() or is_reparse_entry(cand) or is_nk_proget_online_path(cand):
        return None, f"unconfined_repo_root:{raw_rr}"
    return (cand, None) if _is_confined_canon_root(cand, base_canon) else (None, f"unconfined_repo_root:{raw_rr}")


def _resolve_pinned_hub_script(script_name: str) -> Path:
    if any(p.lower() == ".staging" for p in _HUB_SCRIPTS_DIR.parts):
        raise ValueError(f"_HUB_SCRIPTS_DIR non puo risiedere in .staging: {_HUB_SCRIPTS_DIR}")
    if _has_raw_reparse(Path(__file__)) or _has_raw_reparse(_HUB_SCRIPTS_DIR) or is_reparse_entry(_HUB_SCRIPTS_DIR):
        raise ValueError(f"Reparse point vietato su _HUB_SCRIPTS_DIR: {_HUB_SCRIPTS_DIR}")
    script_path = _HUB_SCRIPTS_DIR / script_name
    if is_reparse_entry(script_path) or script_path.resolve().parent != _HUB_SCRIPTS_DIR.resolve():
        raise ValueError(f"Script MCP non valido o reparse: {script_path}")
    return script_path


def _py_cmd(_repo_root: Path, script_name: str, *extra: str) -> List[str]:
    from _internal.nk_sovereign_mcp.handlers_exec import tcb_no_pyc_prefix

    script_path = _resolve_pinned_hub_script(script_name)
    return [sys.executable, "-E", "-P", "-B", "-u", "-X", "utf8", "-X", f"pycache_prefix={tcb_no_pyc_prefix()}", str(script_path), *extra]


def _validate_targets_no_dash(targets: Any) -> Optional[str]:
    if targets is None:
        return None
    if not isinstance(targets, list):
        return "invalid_targets_type"
    for item in targets:
        clean = str(item).strip()
        if not clean or clean.startswith("-") or "\x00" in clean:
            return f"invalid_target:{clean!r}"
    return None


def _is_confined_temp_cov_path(raw_p: Path) -> bool:
    import tempfile
    from _internal.nk_common.governance_seal import _is_strictly_inside_tempdir, _os_temp_roots

    if not raw_p.is_absolute() or _has_raw_reparse(raw_p):
        return False
    if _is_strictly_inside_tempdir(raw_p):
        return True
    try:
        cand = raw_p.resolve()
        roots = (*_os_temp_roots(), Path(tempfile.gettempdir()).resolve())
        return any(cand != r and r in cand.parents for r in roots)
    except OSError:
        return False


def _validate_safe_report_paths(args: Mapping[str, Any]) -> Optional[str]:
    for key in _ALL_REPORT_PATH_KEYS:
        raw_v = args.get(key)
        if raw_v is None or str(raw_v).strip() == "":
            continue
        clean = str(raw_v).strip()
        if clean.startswith("-") or "\x00" in clean or ".." in clean.replace("\\", "/").split("/"):
            return f"invalid_report_path:{key}"
        cand_p = Path(clean).expanduser()
        if _has_raw_reparse(cand_p):
            return f"invalid_report_path:{key}"
        if key == "cov_json" and not _is_confined_temp_cov_path(cand_p):
            return "invalid_report_path:cov_json"
    return None


def _validate_pytest_args(raw_args: Any) -> Optional[str]:
    if raw_args is None or not str(raw_args).strip():
        return None
    try:
        tokens = shlex.split(str(raw_args))
    except ValueError as exc:
        return f"invalid_pytest_args:{exc}"
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in _SAFE_PYTEST_EXACT or _SAFE_PYTEST_PARAM_RE.fullmatch(tok):
            idx += 1
            continue
        if tok == "-m" and (idx + 1) < len(tokens) and _SAFE_PYTEST_MARKER_RE.fullmatch(tokens[idx + 1].strip()):
            idx += 2
            continue
        return f"disallowed_pytest_arg:{tok}"
    return None


def _validate_named_profile(raw_val: Any, allowed: Any, label: str) -> Optional[str]:
    if raw_val is not None and str(raw_val).strip() and str(raw_val).strip().lower() not in allowed:
        return f"disallowed_{label}:{raw_val}"
    return None


def _validate_verify_profile_and_reports(action: str, args: Mapping[str, Any]) -> Optional[str]:
    if action in ("dast_sandbox", "rsi_convergence", "batch_verify") and (rp_err := _validate_safe_report_paths(args)) is not None:
        return rp_err
    if action in ("dast_sandbox", "batch_verify") and (dp_err := _validate_named_profile(args.get("dast_profile"), _ALLOWED_DAST_PROFILES, "dast_profile")):
        return dp_err
    if action in ("rsi_convergence", "batch_verify") and (rp2_err := _validate_named_profile(args.get("rsi_profile"), _ALLOWED_RSI_PROFILES, "rsi_profile")):
        return rp2_err
    if action in ("dast_sandbox", "rsi_convergence", "batch_verify"):
        allowed = _ALLOWED_DAST_PROFILES if action in ("dast_sandbox", "batch_verify") else _ALLOWED_RSI_PROFILES
        return _validate_named_profile(args.get("profile"), allowed, "profile")
    return None


def _validate_verify_args(action: str, args: Mapping[str, Any]) -> Optional[str]:
    if action in ("ast_guard", "pytest_isolated", "batch_verify"):
        if (t_err := _validate_targets_no_dash(args.get("targets"))) is not None:
            return t_err
    if action == "pytest_isolated":
        raw_gt = args.get("grid_tier")
        if raw_gt is not None and str(raw_gt).strip() and str(raw_gt).strip().upper() not in _ALLOWED_GRID_TIERS:
            return f"disallowed_grid_tier:{raw_gt}"
        if (pa_err := _validate_pytest_args(args.get("pytest_args"))) is not None:
            return pa_err
    if _parse_clean_allowed_files(args.get("allowed_files")) is None:
        return "invalid_allowed_files"
    return _validate_verify_profile_and_reports(action, args)


def _append_opt_flags(cmd: List[str], args: Mapping[str, Any], pairs: Tuple[Tuple[str, str], ...]) -> None:
    for flag, key in pairs:
        if (val := args.get(key)) is not None and str(val) != "":
            cmd.extend([flag, str(val)])


def _append_bool_flags(cmd: List[str], args: Mapping[str, Any], pairs: Tuple[Tuple[str, str], ...]) -> None:
    for flag, key in pairs:
        if bool(args.get(key)):
            cmd.append(flag)


def _parse_clean_allowed_files(raw: Any) -> Optional[str]:
    if not raw or (isinstance(raw, str) and not raw.strip()):
        return ""
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    elif isinstance(raw, str):
        items = [seg.strip() for seg in raw.split(",") if seg.strip()]
    else:
        return None
    if not items or any(not item or "\x00" in item or item.startswith("-") for item in items):
        return None
    return ",".join(items)


def _append_allowed_files(cmd: List[str], args: Mapping[str, Any]) -> None:
    if allowed := args.get("allowed_files"):
        clean_csv = _parse_clean_allowed_files(allowed)
        if clean_csv is None:
            raise ValueError("invalid_allowed_files")
        if clean_csv:
            cmd.extend(["--allowed-files", clean_csv])


def _build_ast_base_cmd(args: Mapping[str, Any], repo_root: Path) -> List[str]:
    targets = args.get("targets")
    clean_t = [str(t).strip() for t in targets if str(t).strip()] if isinstance(targets, list) else []
    target_args = tuple(clean_t) if clean_t else ("--target", "all")
    return _py_cmd(repo_root, "ast_guard_validator.py", *target_args, "--quality-diff", "--json")


def _cmd_ast_guard(args: Mapping[str, Any], repo_root: Path, lane: str) -> List[str]:
    cmd = _build_ast_base_cmd(args, repo_root)
    if bool(args.get("overlay_staging", True)):
        stg_path = (repo_root / ".staging" / "lanes" / lane) if lane else (repo_root / ".staging")
        cmd.extend(["--overlay-staging", "--stage-dir", str(stg_path)])
    if lane:
        cmd.extend(["--lane-id", lane])
    _append_bool_flags(cmd, args, (("--appsec", "appsec"), ("--strict-appsec", "strict_appsec"), ("--polyglot-lint", "polyglot_lint")))
    _append_allowed_files(cmd, args)
    return cmd


def _cmd_pytest_isolated(args: Mapping[str, Any], repo_root: Path, lane: str) -> List[str]:
    cmd = _py_cmd(repo_root, "platform_runner.py", "--pytest-isolated", "--workspace-root", str(repo_root), "--json")
    if bool(args.get("overlay_staging", True)):
        cmd.append("--overlay-staging")
    if lane:
        cmd.extend(["--lane-id", lane])
    if bool(args.get("no_cache")):
        cmd.append("--no-cache")
    elif bool(args.get("use_evidence_cache")):
        cmd.append("--use-evidence-cache")
    _append_opt_flags(cmd, args, (("--grid-tier", "grid_tier"), ("--pytest-args", "pytest_args")))
    _append_bool_flags(cmd, args, (("--with-coverage", "with_coverage"), ("--full-grid", "full_grid")))
    if isinstance(targets := args.get("targets"), list) and targets:
        cmd.extend(["--targets", *(str(t).strip() for t in targets)])
    return cmd


def _apply_dast_profile_flags(cmd: List[str], args: Mapping[str, Any]) -> None:
    verify_ho = bool(args.get("verify_holdout"))
    raw_prof = args.get("dast_profile") or args.get("profile") or "builder"
    cmd.extend(["--profile", "evaluator" if verify_ho else str(raw_prof).strip().lower()])
    if verify_ho:
        cmd.extend(["--verify-holdout", "--no-cache"])
    elif bool(args.get("no_cache")):
        cmd.append("--no-cache")


def _cmd_dast_sandbox(args: Mapping[str, Any], repo_root: Path, lane: str) -> List[str]:
    if (rp_err := _validate_safe_report_paths(args)) is not None:
        raise ValueError(rp_err)
    cmd = _py_cmd(repo_root, "dast_sandbox_runner.py", "--overlay-staging", str(repo_root), "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    _apply_dast_profile_flags(cmd, args)
    _append_opt_flags(cmd, args, (("--sast-report", "sast_report"), ("--cov-json", "cov_json")))
    _append_bool_flags(cmd, args, (("--allow-governance-overlay", "allow_governance_overlay"), ("--with-coverage", "with_coverage"), ("--browser-e2e", "browser_e2e"), ("--strict-ci", "strict_ci")))
    raw_to = args.get("timeout_sec") if args.get("timeout_sec") is not None else args.get("timeout")
    if raw_to is not None:
        cmd.extend(["--timeout", str(float(raw_to))])
    return cmd


def _effective_rsi_args(args: Mapping[str, Any]) -> Mapping[str, Any]:
    prof_val = args.get("rsi_profile") or args.get("profile")
    return {**args, "profile": prof_val} if prof_val else args


def _cmd_rsi_convergence(args: Mapping[str, Any], repo_root: Path, lane: str) -> List[str]:
    cmd = _py_cmd(repo_root, "rsi_convergence_engine.py", "--root", str(repo_root), "--json")
    if lane:
        cmd.extend(["--lane-id", lane])
    cmd.append("--vibe-check" if bool(args.get("vibe_check")) else ("--strict-verify" if bool(args.get("strict_verify")) else "--verify"))
    _append_bool_flags(cmd, args, (("--diff-aware", "diff_aware"), ("--intake-trace", "intake_trace")))
    _append_opt_flags(cmd, _effective_rsi_args(args), (("--profile", "profile"), *_REPORT_FLAG_KEYS))
    _append_allowed_files(cmd, args)
    return cmd


class _RpcFramingError(ValueError):
    """Errore JSON-RPC/framing che preserva la modalita Content-Length rilevata."""

    def __init__(self, message: str, *, use_cl: bool = False) -> None:
        super().__init__(message)
        self.use_cl = use_cl


def _parse_cl_header_val(raw_val: bytes) -> int:
    try:
        length = int(raw_val.strip())
    except ValueError as exc:
        raise _RpcFramingError("Header Content-Length non intero.", use_cl=True) from exc
    if length <= 0 or length > _MAX_RPC_BODY_BYTES:
        raise _RpcFramingError(f"Content-Length fuori limiti: {length}", use_cl=True)
    return length


def _next_lsp_header_line(buf: Any, seen_cl: bool) -> bytes:
    nxt = buf.readline(_MAX_RPC_HDR_BYTES + 1)
    if nxt == b"":
        raise EOFError("EOF inatteso negli header Content-Length.")
    if len(nxt) > _MAX_RPC_HDR_BYTES:
        raise _RpcFramingError("Header LSP oltre il limite.", use_cl=seen_cl)
    return nxt.strip()


def _read_lsp_headers(buf: Any, first_stripped: bytes) -> int:
    length: Optional[int] = None
    cur: Optional[bytes] = first_stripped
    seen_cl, saw_blank = False, False
    for _ in range(_MAX_RPC_HEADERS):
        cur_line = cur if cur is not None else _next_lsp_header_line(buf, seen_cl)
        cur = None
        if not cur_line:
            saw_blank = True
            break
        if b":" not in cur_line:
            raise _RpcFramingError("Framing JSON-RPC non riconosciuto.", use_cl=seen_cl)
        name_b, val_b = cur_line.split(b":", 1)
        if name_b.strip().lower() == b"content-length":
            if length is not None:
                raise _RpcFramingError("Header Content-Length duplicato.", use_cl=True)
            seen_cl, length = True, _parse_cl_header_val(val_b)
    if not saw_blank or length is None:
        raise _RpcFramingError("Header Content-Length mancante o terminatore blank-line assente.", use_cl=seen_cl)
    return length


def _read_exact_body(buf: Any, length: int) -> Any:
    body = bytearray()
    while len(body) < length:
        if not (chunk := buf.read(length - len(body))):
            raise EOFError("EOF inatteso nel payload Content-Length.")
        body.extend(chunk)
    try:
        return json.loads(bytes(body).decode("utf-8"), object_pairs_hook=no_dup_pairs_hook)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _RpcFramingError(str(exc), use_cl=True) from exc


def _drain_oversized_line(buf: Any, line: bytes) -> None:
    cur = line
    while not cur.endswith(b"\n"):
        cur = buf.readline(65536)
        if not cur:
            break


def _read_rpc_message(in_stream: Any = None) -> Tuple[Optional[Any], bool]:
    src = in_stream if in_stream is not None else sys.stdin
    buf = getattr(src, "buffer", src)
    while line := buf.readline(_MAX_RPC_BODY_BYTES + 1):
        if len(line) > _MAX_RPC_BODY_BYTES:
            _drain_oversized_line(buf, line)
            raise _RpcFramingError("Riga JSON-RPC supera il limite massimo.", use_cl=False)
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith((b"{", b"[")):
            try:
                return json.loads(stripped.decode("utf-8"), object_pairs_hook=no_dup_pairs_hook), False
            except (ValueError, UnicodeDecodeError) as exc:
                raise _RpcFramingError(str(exc), use_cl=False) from exc
        length = _read_lsp_headers(buf, stripped)
        return _read_exact_body(buf, length), True
    return None, False


def _write_rpc_message(payload: Dict[str, Any], use_cl: bool, out_stream: Any = None) -> None:
    dst = out_stream if out_stream is not None else sys.stdout
    out = getattr(dst, "buffer", dst)
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    out.write((f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw) if use_cl else (raw + b"\n"))
    out.flush()


def _resolve_rpc_handlers(core: Any, ex_mod: Any) -> Tuple[Any, Any]:
    if core is not None and ex_mod is not None:
        return core, ex_mod
    from _internal.nk_sovereign_mcp import handlers_core as _hc, handlers_exec as _he

    return (core if core is not None else _hc), (ex_mod if ex_mod is not None else _he)


def _tools_list_defs(core: Any) -> List[Dict[str, Any]]:
    return core.TOOL_DEFINITIONS if core is not None else TOOL_DEFINITIONS


def _maybe_preload_handlers(req: Mapping[str, Any], core: Any, ex_mod: Any) -> Tuple[Any, Any]:
    if req.get("id") is not None and req.get("method") == "tools/call":
        return _resolve_rpc_handlers(core, ex_mod)
    return core, ex_mod


def _dispatch_rpc_tools_call(req_id: Any, params: Dict[str, Any], repo_root: Path, core: Any, ex_mod: Any) -> Dict[str, Any]:
    t_name = str(params.get("name") or "")
    try:
        receipt = core.dispatch_tool_call(t_name, params.get("arguments") or {}, repo_root)
    except Exception as exc:
        receipt = ex_mod.build_signed_mcp_receipt(
            repo_root, tool_name=t_name or "unknown", status="ERROR", conv_id="mcp_error",
            exit_code=1, reason=f"tool_dispatch_error:{exc}",
        )
    return {
        "jsonrpc": "2.0", "id": req_id,
        "result": {"content": [{"type": "text", "text": json.dumps(receipt, ensure_ascii=False)}], "structuredContent": receipt, "isError": receipt.get("status") != "OK"},
    }


def _handle_rpc_request(req: Dict[str, Any], repo_root: Path, core: Any = None, ex_mod: Any = None) -> Optional[Dict[str, Any]]:
    req_id, raw_method = req.get("id"), req.get("method")
    if req_id is None or raw_method == "notifications/initialized":
        return None
    if not isinstance(raw_method, str) or not raw_method:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request: missing method."}}
    params = req.get("params") if isinstance(req.get("params"), dict) else {}
    if raw_method == "initialize":
        proto = str(params.get("protocolVersion") or "2024-11-05")
        return {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": proto, "capabilities": {"tools": {}}, "serverInfo": {"name": "nk-sovereign-mcp", "version": "1.0.0"}}}
    if raw_method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if raw_method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tools_list_defs(core)}}
    if raw_method == "tools/call":
        eff_core, eff_ex = _resolve_rpc_handlers(core, ex_mod)
        return _dispatch_rpc_tools_call(req_id, params, repo_root, eff_core, eff_ex)
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {raw_method}"}}


def _dispatch_rpc_loop(
    repo_root: Path, core: Any = None, ex_mod: Any = None, *, in_stream: Any = None, out_stream: Any = None,
) -> None:
    while True:
        try:
            req, use_cl = _read_rpc_message(in_stream=in_stream)
        except (ValueError, UnicodeDecodeError, EOFError) as exc:
            err_cl = bool(getattr(exc, "use_cl", False))
            _write_rpc_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}, err_cl, out_stream=out_stream)
            if isinstance(exc, EOFError):
                break
            continue
        if req is None:
            break
        if not isinstance(req, dict):
            _write_rpc_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: batch arrays and non-object requests are not supported."}}, use_cl, out_stream=out_stream)
            continue
        core, ex_mod = _maybe_preload_handlers(req, core, ex_mod)
        if (resp := _handle_rpc_request(req, repo_root, core, ex_mod)) is not None:
            _write_rpc_message(resp, use_cl, out_stream=out_stream)


def run_broker_worker_dispatch(*, in_stream: Any = None, out_stream: Any = None) -> int:
    """Esegue TokenBroker.evaluate_and_promote da stdin dopo verifica lock e anti-staging."""
    src, dst = in_stream if in_stream is not None else sys.stdin, out_stream if out_stream is not None else sys.stdout
    payload = json.loads(src.read() or "{}", object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(payload, dict):
        raise ValueError("Payload worker non valido.")
    from _internal.nk_sovereign_mcp.token_broker import TokenBroker

    res = TokenBroker.evaluate_and_promote(
        payload["repo_root"], str(payload.get("conv_id") or ""),
        lane_id=payload.get("lane_id"), milestone=payload.get("milestone"),
        dast_report=payload.get("dast_report"), rsi_report=payload.get("rsi_report"),
        dry_run=bool(payload.get("dry_run", False)),
        reason=str(payload.get("reason") or "Sovereign Broker Tier B attested promotion"),
        git_sync=bool(payload.get("git_sync", False)),
        verify_baseline=bool(payload.get("verify_baseline", False)),
        keep_staging=bool(payload.get("keep_staging", False)),
    )
    dst.write(json.dumps(res, ensure_ascii=False) + "\n")
    dst.flush()
    return 0
