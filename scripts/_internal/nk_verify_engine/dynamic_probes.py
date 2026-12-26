# -*- coding: utf-8 -*-
# [ROLE]: Diff-scoped dynamic probes for NK-Verify v7 (M1 coverage, M2 mutation, Hypothesis PBT).
"""Probe dinamici diff-scoped per NK-Verify v7: M1 coverage, M2 mutation e PBT Hypothesis."""

from __future__ import annotations
import ast
import importlib
import importlib.util
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple
from _internal.nk_verify_engine.handoff_contract import wrap_untrusted_data

_DIFF_HEADER_RE = re.compile(r'^\+\+\+\s+(?:"((?:\\.|[^"\\])+)"|([^\t]+?))(?:\t.*)?\s*$')
_HUNK_HEADER_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")
_PREVIEW_MIRROR_RE = re.compile(
    r"^(?:(?:/|[A-Za-z]:/)"
    r"(?:(?!(?:nk_ap_preview_|nk_preview_|ap_preview_)[^/\r\n]+/)[^/\r\n]*+/)*+)?+"
    r"(?:nk_ap_preview_|nk_preview_|ap_preview_)[^/\r\n]++/([^\r\n]++)\Z",
    re.I,
)
_NODE_ERR_LINE_RE = re.compile(r":(\d+)(?::\d+)?\s*$")
_MAX_PBT_CANDIDATES = 50
_JS_CHECK_EXTS = frozenset((".js", ".mjs", ".cjs"))
_NON_APP_DIRS = frozenset(("tests", ".staging", ".venv", "venv", "__pycache__"))
_CODE_EXTS = frozenset(
    (
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".c",
        ".cpp",
        ".h",
        ".cs",
        ".rb",
    )
)
_IO_CALL_NAMES = frozenset(
    {
        "open",
        "print",
        "input",
        "exec",
        "eval",
        "write_text",
        "write_bytes",
        "read_text",
        "read_bytes",
        "unlink",
        "rmdir",
        "mkdir",
        "system",
        "popen",
    }
)
_IO_CALL_ROOTS = frozenset({"subprocess", "socket", "urllib", "requests", "httpx", "shutil"})
_IO_OS_ATTRS = frozenset(
    {"system", "popen", "remove", "unlink", "mkdir", "makedirs", "rmdir", "rename", "replace"}
)
_DYNAMIC_PROBE_OPT_KEYS = frozenset(
    ("mutation_runner", "test_targets", "policy_pack", "which_fn", "run_sub_fn")
)


def _norm_rel(path_str: str) -> str:
    norm = str(path_str or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _strip_mirror_prefix(raw: str, workspace_root: Optional[Path] = None) -> str:
    s = _norm_rel(raw)
    if workspace_root is not None:
        pfx = workspace_root.resolve().as_posix().rstrip("/") + "/"
        if s.lower().startswith(pfx.lower()):
            return _norm_rel(s[len(pfx) :]).lstrip("/")
    if m := _PREVIEW_MIRROR_RE.match(s):
        s = m.group(1)
    return _norm_rel(s).lstrip("/")


def _is_app_python_rel(rel: str) -> bool:
    low = rel.replace("\\", "/").lower()
    parts = [p for p in low.split("/") if p]
    name = parts[-1] if parts else ""
    return low.endswith(".py") and not (
        any(p in _NON_APP_DIRS for p in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def _norm_cov_files(
    raw_files: Mapping[str, Any], workspace_root: Optional[Path] = None
) -> Dict[str, Mapping[str, Any]]:
    return {
        _strip_mirror_prefix(str(k), workspace_root): v
        for k, v in raw_files.items()
        if isinstance(v, Mapping)
    }


def _unquote_git_path(raw: str) -> str:
    out = bytearray()
    i, n = 0, len(raw)
    escapes = {"n": 10, "r": 13, "t": 9, "\\": 92, '"': 34, "b": 8, "f": 12, "a": 7, "v": 11}
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if i + 3 < n and all(c in "01234567" for c in raw[i + 1 : i + 4]):
                out.append(int(raw[i + 1 : i + 4], 8))
                i += 4
                continue
            out.append(escapes.get(nxt, ord(nxt)))
            i += 2
            continue
        out.extend(ch.encode("utf-8"))
        i += 1
    return out.decode("utf-8", errors="replace")


def _parse_plus_header(raw_line: str) -> Optional[str]:
    m_hdr = _DIFF_HEADER_RE.match(raw_line)
    if not m_hdr:
        return None
    target = (
        _unquote_git_path(m_hdr.group(1)) if m_hdr.group(1) is not None else m_hdr.group(2).strip()
    )
    if target.startswith("b/"):
        target = target[2:]
    return None if (not target or target == "/dev/null") else _norm_rel(target)


def _consume_hunk_body_line(
    raw: str,
    cur_file: str,
    new_line: int,
    old_rem: int,
    new_rem: int,
    added: Dict[str, Set[int]],
) -> Tuple[bool, int, int, int]:
    if raw.startswith("\\"):
        return True, new_line, old_rem, new_rem
    if raw.startswith("+"):
        added.setdefault(cur_file, set()).add(new_line)
        return True, new_line + 1, old_rem, max(0, new_rem - 1)
    if raw.startswith("-"):
        return True, new_line, max(0, old_rem - 1), new_rem
    if raw.startswith(" ") or raw == "":
        return True, new_line + 1, max(0, old_rem - 1), max(0, new_rem - 1)
    return False, new_line, old_rem, new_rem


def _apply_diff_meta_line(
    raw: str,
    cur_file: Optional[str],
    new_line: Optional[int],
    old_rem: int,
    new_rem: int,
) -> Tuple[Optional[str], Optional[int], int, int]:
    if raw.startswith("diff --git "):
        return None, None, 0, 0
    if raw.startswith("--- "):
        return cur_file, None, 0, 0
    if raw.startswith("+++ "):
        return _parse_plus_header(raw), None, 0, 0
    if raw.startswith("@@ "):
        if (m_hunk := _HUNK_HEADER_RE.match(raw)) is not None:
            o_rem = int(m_hunk.group(2)) if m_hunk.group(2) is not None else 1
            n_rem = int(m_hunk.group(4)) if m_hunk.group(4) is not None else 1
            return cur_file, int(m_hunk.group(3)), o_rem, n_rem
        return cur_file, None, 0, 0
    return cur_file, new_line, old_rem, new_rem


def parse_diff_added_lines(diff_text: str) -> Dict[str, List[int]]:
    """Estrae da un unified diff le righe aggiunte o modificate usando i contatori degli hunk."""
    added: Dict[str, Set[int]] = {}
    cur_file: Optional[str] = None
    new_line: Optional[int] = None
    old_rem = new_rem = 0
    for raw in (diff_text or "").splitlines():
        if cur_file is not None and new_line is not None and (old_rem > 0 or new_rem > 0):
            handled, new_line, old_rem, new_rem = _consume_hunk_body_line(
                raw, cur_file, new_line, old_rem, new_rem, added
            )
            if handled:
                continue
        cur_file, new_line, old_rem, new_rem = _apply_diff_meta_line(
            raw, cur_file, new_line, old_rem, new_rem
        )
    return {p: sorted(ls) for p, ls in added.items() if ls}


def _match_coverage_entry(
    rel_path: str, cov_files: Mapping[str, Mapping[str, Any]]
) -> Optional[Mapping[str, Any]]:
    norm_target = _norm_rel(rel_path)
    fold = os.name == "nt"
    key_t = norm_target.lower() if fold else norm_target
    lookup = {(k.lower() if fold else k): v for k, v in cov_files.items()}
    if key_t in lookup:
        return lookup[key_t]
    suffix = "/" + key_t
    matches = [entry for ck, entry in lookup.items() if ck.endswith(suffix)]
    return matches[0] if len(matches) == 1 else None


def _tally_file_cov(
    rel_path: str, lines: Sequence[int], entry: Optional[Mapping[str, Any]]
) -> Tuple[int, int]:
    if entry is None:
        return (0, len(lines)) if Path(rel_path).suffix.lower() in _CODE_EXTS else (0, 0)
    exec_set = {int(ln) for ln in entry.get("executed_lines") or ()}
    miss_set = {int(ln) for ln in entry.get("missing_lines") or ()}
    return sum(ln in exec_set for ln in lines), sum(
        ln not in exec_set and ln in miss_set for ln in lines
    )


def _norm_added_map(added_lines: Mapping[str, Sequence[int]]) -> Dict[str, List[int]]:
    merged: Dict[str, Set[int]] = {}
    for p, ls in added_lines.items():
        clean = {int(x) for x in ls if int(x) > 0}
        if clean:
            merged.setdefault(_norm_rel(p), set()).update(clean)
    return {p: sorted(ls) for p, ls in merged.items()}


def compute_diff_coverage(
    added_lines: Mapping[str, Sequence[int]],
    coverage_data: Optional[Mapping[str, Any]],
    *,
    workspace_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Calcola M1 (`diff_coverage_pct`) sulle righe modificate di file Python applicativi."""
    norm_added = {p: ls for p, ls in _norm_added_map(added_lines).items() if _is_app_python_rel(p)}
    total_changed = sum(len(ls) for ls in norm_added.values())
    unverified = {
        "status": "UNVERIFIED",
        "diff_coverage_pct": None,
        "covered_lines": 0,
        "missed_lines": 0,
        "total_changed_lines": total_changed,
    }
    raw_files = coverage_data.get("files") if isinstance(coverage_data, Mapping) else None
    if not isinstance(raw_files, Mapping) or not raw_files or total_changed == 0:
        return unverified
    cov_files = _norm_cov_files(raw_files, workspace_root)
    pairs = [
        _tally_file_cov(p, ls, _match_coverage_entry(p, cov_files)) for p, ls in norm_added.items()
    ]
    covered, missed = sum(a for a, _ in pairs), sum(b for _, b in pairs)
    return (
        unverified
        if (denom := covered + missed) == 0
        else {
            "status": "MEASURED",
            "diff_coverage_pct": round((covered / denom) * 100.0, 2),
            "covered_lines": covered,
            "missed_lines": missed,
            "total_changed_lines": total_changed,
        }
    )


def _is_given_decorator(node: ast.expr) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return (isinstance(target, ast.Name) and target.id == "given") or (
        isinstance(target, ast.Attribute) and target.attr == "given"
    )


def _walk_func_shallow(func_node: ast.FunctionDef) -> List[ast.AST]:
    """Raccoglie nodi AST del corpo funzione senza scendere in def/async def/lambda annidati."""
    out: List[ast.AST] = []
    stack: List[ast.AST] = list(func_node.body)
    while stack:
        cur = stack.pop()
        out.append(cur)
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        stack.extend(ast.iter_child_nodes(cur))
    return out


def _is_io_call_expr(fn: ast.expr) -> bool:
    if isinstance(fn, ast.Name):
        return fn.id in _IO_CALL_NAMES
    if not isinstance(fn, ast.Attribute):
        return False
    if fn.attr in _IO_CALL_NAMES:
        return True
    return isinstance(fn.value, ast.Name) and (
        fn.value.id in _IO_CALL_ROOTS or (fn.value.id == "os" and fn.attr in _IO_OS_ATTRS)
    )


def _has_io_call(nodes: Sequence[ast.AST]) -> bool:
    return any(isinstance(node, ast.Call) and _is_io_call_expr(node.func) for node in nodes)


def _is_pure_candidate(func_node: ast.FunctionDef) -> bool:
    name = func_node.name
    if (
        name.startswith("test_")
        or name.startswith("_test_")
        or (name.startswith("__") and name.endswith("__"))
    ):
        return False
    raw_args = (*func_node.args.posonlyargs, *func_node.args.args, *func_node.args.kwonlyargs)
    if not any(a.arg not in ("self", "cls") for a in raw_args):
        return False
    shallow = _walk_func_shallow(func_node)
    has_return = any(isinstance(n, ast.Return) and n.value is not None for n in shallow)
    return has_return and not _has_io_call(shallow)


def _scan_pbt_tree(
    tree: ast.AST, norm_rel: str, candidates: List[Dict[str, Any]]
) -> Tuple[int, int]:
    given_count = 0
    total_candidates = 0
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(_is_given_decorator(d) for d in node.decorator_list):
            given_count += 1
        if isinstance(node, ast.FunctionDef) and _is_pure_candidate(node):
            total_candidates += 1
            if len(candidates) < _MAX_PBT_CANDIDATES:
                candidates.append({"file": norm_rel, "function": node.name, "lineno": node.lineno})
    return given_count, total_candidates


def probe_hypothesis_pbt(project_root: Path, changed_files: Sequence[str]) -> Dict[str, Any]:
    """Verifica disponibilita Hypothesis, test `@given` esistenti e funzioni pure candidate."""
    available = importlib.util.find_spec("hypothesis") is not None
    root = Path(project_root).resolve()
    given_count, files_scanned, parse_errors, total_candidates = 0, 0, 0, 0
    candidates: List[Dict[str, Any]] = []
    for raw_rel in changed_files:
        norm_rel = _norm_rel(raw_rel)
        if not norm_rel.lower().endswith(".py"):
            continue
        target = (root / norm_rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        files_scanned += 1
        try:
            tree = ast.parse(
                target.read_text(encoding="utf-8", errors="replace"), filename=norm_rel
            )
        except (OSError, SyntaxError, UnicodeDecodeError):
            parse_errors += 1
            continue
        g_cnt, c_cnt = _scan_pbt_tree(tree, norm_rel, candidates)
        given_count += g_cnt
        total_candidates += c_cnt
    return {
        "status": "AVAILABLE" if available else "UNAVAILABLE",
        "hypothesis_available": available,
        "existing_given_count": given_count,
        "candidate_count": total_candidates,
        "candidates": candidates,
        "files_scanned": files_scanned,
        "parse_errors": parse_errors,
    }


def _validate_kill_rate(raw_rate: Any) -> Tuple[bool, Optional[float]]:
    if raw_rate is None or isinstance(raw_rate, bool) or not isinstance(raw_rate, (int, float)):
        return False, None
    fv = float(raw_rate)
    if not math.isfinite(fv) or fv < 0.0 or fv > 100.0:
        return False, None
    return True, (round(fv / 100.0, 4) if fv > 1.0 else round(fv, 4))


def _run_default_mutation_gate(
    project_root: Path, changed_files: Sequence[str], test_targets: Sequence[str]
) -> Dict[str, Any]:
    py_targets = [_norm_rel(f) for f in changed_files if _norm_rel(f).lower().endswith(".py")]
    if not py_targets:
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "reason": "no Python target files",
        }
    try:
        mod = importlib.import_module("builder_mutation_gate")
        fn = getattr(mod, "run_mutation_gate", None)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "reason": f"builder_mutation_gate unavailable: {type(exc).__name__}",
        }
    if not callable(fn):
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "reason": "run_mutation_gate unavailable",
        }
    total_m = killed_m = 0
    for rel in py_targets:
        try:
            rep = fn(project_root, rel, list(test_targets))
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "UNVERIFIED",
                "diff_mutation_kill_rate": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
        total_m += int(getattr(rep, "mutants_total", 0) or 0)
        killed_m += int(getattr(rep, "mutants_killed", 0) or 0)
    if total_m <= 0:
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "killed": 0,
            "total_mutants": 0,
            "reason": "0 mutants executed",
        }
    return {
        "status": "MEASURED",
        "diff_mutation_kill_rate": round(killed_m / total_m, 4),
        "killed": killed_m,
        "total_mutants": total_m,
    }


def _eval_custom_mutation_runner(
    project_root: Path,
    changed_files: Sequence[str],
    mutation_runner: Callable[..., Any],
) -> Dict[str, Any]:
    try:
        res = mutation_runner(project_root=project_root, changed_files=list(changed_files))
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "error": f"{type(exc).__name__}: {exc}",
        }
    if not isinstance(res, Mapping):
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "error": "invalid mutation_runner output",
        }
    raw_rate, total_m = (
        res.get("diff_mutation_kill_rate", res.get("kill_rate")),
        int(res.get("total_mutants", 0) or 0),
    )
    killed = int(res.get("killed", 0) or 0)
    if total_m <= 0:
        out: Dict[str, Any] = {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "killed": killed,
            "total_mutants": total_m,
        }
        for k in ("reason", "error"):
            if res.get(k):
                out[k] = str(res[k])
        return out
    ok_rate, norm_rate = _validate_kill_rate(raw_rate)
    if not ok_rate:
        return {
            "status": "UNVERIFIED",
            "diff_mutation_kill_rate": None,
            "killed": killed,
            "total_mutants": total_m,
            "error": f"invalid kill_rate: {raw_rate!r}",
        }
    return {
        "status": str(res.get("status") or "MEASURED"),
        "diff_mutation_kill_rate": norm_rate,
        "killed": killed,
        "total_mutants": total_m,
    }


def _probe_mutation_unavailable_reason() -> str:
    try:
        mod = importlib.import_module("builder_mutation_gate")
        return (
            "no mutation_runner or test_targets supplied"
            if hasattr(mod, "run_mutation_gate")
            else "run_mutation_gate unavailable"
        )
    except Exception as exc:  # noqa: BLE001
        return f"builder_mutation_gate unavailable: {type(exc).__name__}"


def _run_mutation_probe(
    project_root: Path,
    changed_files: Sequence[str],
    *,
    with_mutation: bool,
    mutation_runner: Optional[Callable[..., Any]],
    test_targets: Sequence[str] = (),
) -> Dict[str, Any]:
    if not with_mutation:
        return {
            "status": "SKIPPED",
            "diff_mutation_kill_rate": None,
            "killed": 0,
            "total_mutants": 0,
        }
    if mutation_runner is not None:
        return _eval_custom_mutation_runner(project_root, changed_files, mutation_runner)
    if test_targets:
        return _run_default_mutation_gate(project_root, changed_files, test_targets)
    return {
        "status": "UNVERIFIED",
        "diff_mutation_kill_rate": None,
        "reason": _probe_mutation_unavailable_reason(),
    }


def _parse_node_err_line(err_text: str) -> int:
    first = (err_text or "").splitlines()[0] if (err_text or "").splitlines() else ""
    m = _NODE_ERR_LINE_RE.search(first.strip())
    return int(m.group(1)) if m else 1


def _default_run_sub(cmd: Sequence[str], *, cwd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(cmd),
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15.0,
        shell=False,
        check=False,
    )  # noqa: S603


def _collect_js_targets(root: Path, changed_files: Sequence[str]) -> List[str]:
    return [
        rel
        for f in changed_files
        if Path(rel := _norm_rel(f)).suffix.lower() in _JS_CHECK_EXTS
        and (cand := (root / rel).resolve()).is_relative_to(root)
        and cand.is_file()
    ]


def _make_js_finding(tool_name: str, use_eslint: bool, rel: str, err: str) -> Dict[str, Any]:
    return {
        "tool": tool_name,
        "rule_id": "ESLINT" if use_eslint else "NODE-SYNTAX",
        "file": rel,
        "line": _parse_node_err_line(err),
        "severity": "HIGH",
        "message": err.strip()[:240],
        "origin": "deterministic_sarif",
    }


def _run_js_batch(
    root: Path,
    js_files: Sequence[str],
    tool_name: str,
    bin_path: str,
    use_eslint: bool,
    runner: Any,
) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    logs: List[str] = []
    for rel in js_files[:200]:
        cmd = (
            [bin_path, "--format", "json", "--", rel]
            if use_eslint
            else [bin_path, "--check", "--", rel]
        )
        try:
            proc = runner(cmd, cwd=str(root))
        except (OSError, subprocess.SubprocessError) as exc:
            return {
                "status": "UNVERIFIED",
                "tool": tool_name,
                "executed_tools": [],
                "findings": findings,
                "untrusted_log": wrap_untrusted_data(str(exc)),
            }
        if getattr(proc, "returncode", 0) != 0:
            err = str(getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "")
            logs.append(err)
            findings.append(_make_js_finding(tool_name, use_eslint, rel, err))
    return {
        "status": "FAIL" if findings else "PASS",
        "tool": tool_name,
        "executed_tools": [tool_name],
        "findings": findings,
        "untrusted_log": wrap_untrusted_data("\n".join(logs)),
    }


def run_js_linter_probe(
    project_root: Path,
    changed_files: Sequence[str],
    *,
    policy_pack: Optional[Mapping[str, Any]] = None,
    which_fn: Any = None,
    run_sub_fn: Any = None,
) -> Dict[str, Any]:
    """Esegue eslint o fallback node --check su file JS/MJS/CJS secondo policy_pack.js_linter."""
    root, finder, runner = (
        Path(project_root).resolve(),
        (which_fn or shutil.which),
        (run_sub_fn or _default_run_sub),
    )
    mode = str((policy_pack or {}).get("js_linter") or "auto").strip().lower()
    if not (js_files := _collect_js_targets(root, changed_files)):
        return {
            "status": "SKIPPED",
            "tool": None,
            "executed_tools": [],
            "findings": [],
            "untrusted_log": wrap_untrusted_data(""),
        }
    use_eslint = mode == "eslint" or (mode == "auto" and bool(finder("eslint")))
    tool_name = "eslint" if use_eslint else "node_check"
    if not (bin_path := finder(tool_name if use_eslint else "node")):
        return {
            "status": "TOOL_MISSING",
            "tool": tool_name,
            "executed_tools": [],
            "findings": [],
            "untrusted_log": wrap_untrusted_data(f"{tool_name} missing"),
        }
    return _run_js_batch(root, js_files, tool_name, bin_path, use_eslint, runner)


def run_dynamic_probes(
    project_root: Path,
    *,
    changed_files: Sequence[str] = (),
    diff_text: str = "",
    coverage_json: Optional[Mapping[str, Any]] = None,
    with_mutation: bool = False,
    with_pbt: bool = True,
    **options: Any,
) -> Dict[str, Any]:
    """Esegue i probe dinamici diff-scoped: M1 coverage, M2 mutation, PBT e js_linter opzionale."""
    if unknown := set(options) - _DYNAMIC_PROBE_OPT_KEYS:
        raise TypeError(f"run_dynamic_probes() got unexpected keyword arguments: {sorted(unknown)}")
    mutation_runner = options.get("mutation_runner")
    test_targets = options.get("test_targets", ())
    policy_pack = options.get("policy_pack")
    added_lines = parse_diff_added_lines(diff_text) if diff_text else {}
    m1 = compute_diff_coverage(added_lines, coverage_json, workspace_root=project_root)
    m2 = _run_mutation_probe(
        project_root,
        changed_files,
        with_mutation=with_mutation,
        mutation_runner=mutation_runner,
        test_targets=test_targets,
    )
    pbt = (
        probe_hypothesis_pbt(project_root, changed_files)
        if with_pbt
        else {
            "status": "SKIPPED",
            "hypothesis_available": None,
            "existing_given_count": 0,
            "candidate_count": 0,
            "candidates": [],
        }
    )
    out: Dict[str, Any] = {
        "m1_diff_coverage": m1,
        "diff_coverage_pct": m1["diff_coverage_pct"],
        "m2_mutation": m2,
        "diff_mutation_kill_rate": m2.get("diff_mutation_kill_rate"),
        "pbt": pbt,
        "changed_files": list(changed_files),
        "added_line_files": sorted(added_lines.keys()),
        "untrusted_diff": wrap_untrusted_data(diff_text),
    }
    if policy_pack is not None:
        js_res = run_js_linter_probe(
            project_root,
            changed_files,
            policy_pack=policy_pack,
            which_fn=options.get("which_fn"),
            run_sub_fn=options.get("run_sub_fn"),
        )
        out["js_linter"], out["executed_tools"] = js_res, list(js_res["executed_tools"])
    return out


__all__ = [
    "compute_diff_coverage",
    "parse_diff_added_lines",
    "probe_hypothesis_pbt",
    "run_dynamic_probes",
    "run_js_linter_probe",
]
