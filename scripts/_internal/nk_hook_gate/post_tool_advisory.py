# [ROLE]: PostToolUse pure-stdlib code-shape advisory evaluator (-I -S safe).
"""Real-time non-blocking PostToolUse code-shape advisory (pure stdlib)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common.io import is_reparse_entry
from _internal.nk_common.nk_project_contract import (
    is_legacy_v1_baseline,
    load_project_contract,
    resolve_baseline_path,
)
from _internal.nk_common.paths import is_nk_proget_online_path

__all__ = ["evaluate_post_tool_advisory", "handle_post_tool_use_cli"]

_MAX_FILE_BYTES = 256 * 1024
_STAGING_PREFIX_RE = re.compile(r"^(?:.*/)?\.staging/(?:lanes/[^/]+/)?", re.IGNORECASE)
_WRITE_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "multi_edit",
    }
)
_TARGET_KEYS = (
    "TargetFile",
    "target_file",
    "Path",
    "path",
    "file_path",
    "filePath",
    "AbsolutePath",
    "absolute_path",
    "file",
    "target",
)
_NESTED_LIST_KEYS = ("edits", "files", "targets", "changes", "operations", "patches")


def _extract_tool_name(payload: Dict[str, Any]) -> str:
    tool_call = payload.get("tool_call") or payload.get("toolCall")
    raw_name = (
        payload.get("tool_name")
        or payload.get("toolName")
        or (tool_call.get("name") if isinstance(tool_call, dict) else None)
    )
    return raw_name.strip().lower() if isinstance(raw_name, str) else ""


def _extract_args_dict(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tool_call = payload.get("tool_call") or payload.get("toolCall")
    sources = (payload, tool_call) if isinstance(tool_call, dict) else (payload,)
    for container in sources:
        for key in ("tool_input", "toolInput", "arguments", "args", "input"):
            if isinstance(candidate := container.get(key), dict):
                return candidate
    return None


def _collect_paths(source: Any, collected: list[str]) -> None:
    if isinstance(source, str):
        if (cleaned := source.strip()) and cleaned not in collected:
            collected.append(cleaned)
    elif isinstance(source, dict):
        for key in _TARGET_KEYS:
            _collect_paths(source.get(key), collected)


def _extract_target_paths(tool_args: Dict[str, Any]) -> list[str]:
    collected: list[str] = []
    _collect_paths(tool_args, collected)
    for list_key in _NESTED_LIST_KEYS:
        if isinstance(items := tool_args.get(list_key), list):
            for entry in items:
                _collect_paths(entry, collected)
    return collected


def _has_reparse_in_chain(path_obj: Path, stop_at: Optional[Path] = None) -> bool:
    norm_path = Path(os.path.normpath(os.path.abspath(str(path_obj))))
    if stop_at is None:
        return any(is_reparse_entry(node) for node in (norm_path, *norm_path.parents))
    norm_root_key = os.path.normcase(os.path.normpath(os.path.abspath(str(stop_at))))
    nodes: list[Path] = []
    for node in (norm_path, *norm_path.parents):
        nodes.append(node)
        if os.path.normcase(str(node)) == norm_root_key:
            break
    return any(is_reparse_entry(node) for node in nodes)


def _is_strict_ancestor(candidate: Path, descendant: Path) -> bool:
    cand_key = os.path.normcase(str(candidate))
    return any(os.path.normcase(str(parent)) == cand_key for parent in descendant.parents)


def _realpath_if_safe_py(norm_target: Path) -> Optional[Path]:
    if norm_target.suffix.lower() != ".py" or is_nk_proget_online_path(norm_target):
        return None
    try:
        real_target = Path(os.path.realpath(str(norm_target)))
    except OSError:
        return None
    if real_target.suffix.lower() != ".py" or is_nk_proget_online_path(real_target):
        return None
    return real_target


def _resolve_valid_py_target(raw_path: str, project_root: Path) -> Optional[Path]:
    if "\x00" in raw_path:
        return None
    joined = Path(raw_path) if os.path.isabs(raw_path) else (project_root / raw_path)
    norm_target = Path(os.path.normpath(os.path.abspath(str(joined))))
    real_target = _realpath_if_safe_py(norm_target)
    if real_target is None:
        return None
    norm_proj = Path(os.path.normpath(os.path.abspath(str(project_root))))
    repo_root = _resolve_repo_root(norm_target, norm_proj)
    stop_root = norm_proj if _is_strict_ancestor(norm_proj, repo_root) else repo_root
    if _has_reparse_in_chain(norm_target, stop_at=stop_root):
        return None
    if not real_target.is_file() or real_target.stat().st_size > _MAX_FILE_BYTES:
        return None
    return norm_target


def _resolve_repo_root(norm_target: Path, project_root: Path) -> Path:
    parts_low = [part.lower() for part in norm_target.parts]
    stg_idx = parts_low.index(".staging") if ".staging" in parts_low else -1
    start_dir = Path(*norm_target.parts[:stg_idx]) if stg_idx > 0 else norm_target.parent
    for candidate in (start_dir, *start_dir.parents):
        if (
            (candidate / "nk_tracking" / "arch_baseline.json").is_file()
            or (candidate / "nk_genome" / "configs" / "code_shape_policy.json").is_file()
            or (candidate / "nk_project.json").is_file()
            or (candidate / ".git").exists()
        ):
            return candidate
    return Path(os.path.normpath(os.path.abspath(str(project_root))))


def _compute_rel_path(norm_target: Path, repo_root: Path) -> str:
    try:
        raw_rel = norm_target.relative_to(repo_root).as_posix()
    except ValueError:
        raw_rel = norm_target.name
    return _STAGING_PREFIX_RE.sub("", raw_rel).lstrip("/") or norm_target.name


def _resolve_baseline_path(repo_root: Path) -> Optional[Path]:
    contract = load_project_contract(
        repo_root, reparse_fn=is_reparse_entry, check_root_ancestors=False
    )
    return resolve_baseline_path(repo_root, contract=contract, reparse_fn=is_reparse_entry)


def _load_baseline_dict(repo_root: Path) -> Optional[Dict[str, Any]]:
    base_path = _resolve_baseline_path(repo_root)
    if base_path is None or not base_path.is_file():
        return None
    try:
        data = json.loads(base_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if is_legacy_v1_baseline(data):
        return None
    return data


def _format_advisory(rel_path: str, findings: list[Dict[str, Any]]) -> Dict[str, Any]:
    items = "; ".join(
        f"{item.get('rule_id', 'CS-SHAPE')}:{item.get('message', '')}" for item in findings[:3]
    )
    return {
        "overwriteResult": (
            f"Write succeeded ({rel_path}). [SHAPE-ADVISORY] {items} "
            f"(run code_shape.py --single-file {rel_path} for details)"
        )
    }


def _evaluate_python_file(norm_target: Path, project_root: Path) -> Optional[Dict[str, Any]]:
    from _internal.nk_common import code_shape

    repo_root = _resolve_repo_root(norm_target, project_root)
    contract = load_project_contract(
        repo_root, reparse_fn=is_reparse_entry, check_root_ancestors=False
    )
    if contract.online_readonly:
        return None
    profile = contract.profile
    rel_path = _compute_rel_path(norm_target, repo_root)
    try:
        real_target = Path(os.path.realpath(str(norm_target)))
        real_repo = Path(os.path.realpath(str(repo_root)))
    except OSError:
        return None
    if is_nk_proget_online_path(real_target) or is_nk_proget_online_path(real_repo):
        return None
    raw_bytes = real_target.read_bytes()
    policy = code_shape.load_code_shape_policy(workspace_root=repo_root)
    report = code_shape.evaluate_file_shape(
        rel_path, raw_bytes.decode("utf-8-sig"), policy=policy, profile=profile
    )
    report["bytes"] = len(raw_bytes)
    baseline = _load_baseline_dict(repo_root)
    findings = (
        code_shape.evaluate_baseline_ratchet(report, baseline, policy=policy)["regressions"]
        if baseline is not None
        else report["violations"]
    )
    return _format_advisory(rel_path, findings) if findings else None


def _evaluate_payload_shape(payload: Dict[str, Any], project_root: Path) -> Dict[str, Any]:
    if not isinstance(payload, dict) or (
        "error" in payload and payload.get("error") not in (None, False)
    ):
        return {}
    if _extract_tool_name(payload) not in _WRITE_TOOLS:
        return {}
    if (tool_args := _extract_args_dict(payload)) is None:
        return {}
    for raw_path in _extract_target_paths(tool_args):
        if (norm_target := _resolve_valid_py_target(raw_path, project_root)) is None:
            continue
        if (advisory := _evaluate_python_file(norm_target, project_root)) is not None:
            return advisory
    return {}


def evaluate_post_tool_advisory(payload: Dict[str, Any], project_root: Path) -> Dict[str, Any]:
    """Valuta la code-shape sui file .py scritti in PostToolUse (strettamente non-blocking)."""
    try:
        return _evaluate_payload_shape(payload, project_root)
    except Exception:
        return {}


def handle_post_tool_use_cli(
    payload: Dict[str, Any], stdin_parse_error: bool, project_root: Path
) -> int:
    """Gestisce il sottocomando post-tool-use emettendo {} o overwriteResult sempre con RC=0."""
    try:
        advisory = {} if stdin_parse_error else evaluate_post_tool_advisory(payload, project_root)
        out = json.dumps(advisory, ensure_ascii=True) if advisory else "{}"
    except Exception:
        out = "{}"
    print(out)
    return 0
