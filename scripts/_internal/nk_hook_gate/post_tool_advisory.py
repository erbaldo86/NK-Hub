# [ROLE]: PostToolUse pure-stdlib code-shape advisory evaluator (-I -S safe).
"""Real-time non-blocking PostToolUse code-shape advisory (pure stdlib)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common.io import is_reparse_entry

__all__ = ["evaluate_post_tool_advisory", "handle_post_tool_use_cli"]

_MAX_FILE_BYTES = 256 * 1024
_CODESHAPE_SCHEMA_VERSION = "nk-code-shape-v3.1"
_LEGACY_V1_POLICY = "NK-DeepModule-v1"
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


def _resolve_valid_py_target(raw_path: str, project_root: Path) -> Optional[Path]:
    if "\x00" in raw_path:
        return None
    joined = Path(raw_path) if os.path.isabs(raw_path) else (project_root / raw_path)
    norm_target = Path(os.path.normpath(os.path.abspath(str(joined))))
    if norm_target.suffix.lower() != ".py":
        return None
    norm_proj = Path(os.path.normpath(os.path.abspath(str(project_root))))
    repo_root = _resolve_repo_root(norm_target, norm_proj)
    stop_root = norm_proj if _is_strict_ancestor(norm_proj, repo_root) else repo_root
    if _has_reparse_in_chain(norm_target, stop_at=stop_root):
        return None
    if not norm_target.is_file() or norm_target.stat().st_size > _MAX_FILE_BYTES:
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


def _normalize_safe_baseline_rel(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    clean = raw.strip().replace("\\", "/")
    if not clean or clean.startswith("/") or clean.endswith("/"):
        return None
    if ":" in clean or "\x00" in clean:
        return None
    parts = clean.split("/")
    if any(part in ("", ".", "..") or part.endswith((".", " ")) for part in parts):
        return None
    return "/".join(parts)


def _read_project_baseline_rel(repo_root: Path) -> tuple[bool, Optional[str]]:
    proj_path = repo_root / "nk_project.json"
    if _has_reparse_in_chain(proj_path, stop_at=repo_root):
        return True, None
    if not proj_path.is_file():
        return False, None
    try:
        proj_data = json.loads(proj_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return True, None
    if not isinstance(proj_data, dict):
        return True, None
    cs_cfg = proj_data.get("code_shape")
    raw_bl = cs_cfg.get("baseline") if isinstance(cs_cfg, dict) else None
    if raw_bl is None or (isinstance(raw_bl, str) and not raw_bl.strip()):
        return False, None
    return True, _normalize_safe_baseline_rel(raw_bl)


def _resolve_baseline_path(repo_root: Path) -> Optional[Path]:
    configured, safe_rel = _read_project_baseline_rel(repo_root)
    if not configured:
        default_path = repo_root / "nk_tracking" / "arch_baseline.json"
        return None if _has_reparse_in_chain(default_path, stop_at=repo_root) else default_path
    if safe_rel is None:
        return None
    cand = repo_root.joinpath(*safe_rel.split("/"))
    try:
        if _has_reparse_in_chain(cand, stop_at=repo_root) or not cand.resolve().is_relative_to(
            repo_root.resolve()
        ):
            return None
    except (OSError, ValueError):
        return None
    return cand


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
    if (
        str(data.get("policy") or "") == _LEGACY_V1_POLICY
        and str(data.get("schema_version") or "") != _CODESHAPE_SCHEMA_VERSION
    ):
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
    has_app = (repo_root / "nk_project.json").is_file()
    is_hub = (repo_root / ".agents" / "skills").is_dir()
    profile = "app-repo" if (has_app and not is_hub) else "control-plane"
    rel_path = _compute_rel_path(norm_target, repo_root)
    raw_bytes = norm_target.read_bytes()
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
