# [ROLE]: Worker-fence CLI allowlist and leaf-subagent NK_Cabina shell write guards.
"""Pure-stdlib shell guards for worker-fence CLI denial and leaf NK_Cabina write isolation."""

from __future__ import annotations

import re
from pathlib import Path as _RuntimePath
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence

from _internal.nk_hook_gate.constants import _WORKSPACE_ROOT
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _deny_leaf_cabina_write,
    _is_any_cabina_path,
    _resolve_effective_hub_root,
    _resolve_target_path,
)
from _internal.nk_hook_gate.write_gate_targets import _extract_candidate_write_targets

if TYPE_CHECKING:
    from pathlib import Path
else:
    Path = Any

_WORKER_FENCE_CLI_RE = re.compile(
    r"(?:^|[\s\"'/\\=:,;(])(?:nk_worker_fence|worker_fence_state|worker_fence_helpers"
    r"|issue_worker_fence|revoke_worker_fence|fence-issue|fence-revoke)"
    r"(?:\.py)?(?=$|[\s\"';|&),:])",
    re.IGNORECASE,
)
_WORKER_FENCE_JOINED_RE = re.compile(
    r"(?:nk_worker_fence|worker_fence_state|worker_fence_helpers"
    r"|issue_worker_fence|revoke_worker_fence|fence-issue|fence-revoke)",
    re.IGNORECASE,
)
_WF_BAD_PY_FLAGS = frozenset(("-c", "-m", "-e", "-enc", "-encodedcommand", "-command"))
_WORKER_FENCE_RO_VERBS = frozenset(
    (
        "get-filehash",
        "get-content",
        "gc",
        "cat",
        "type",
        "select-string",
        "sls",
        "findstr",
        "rg",
        "grep",
        "get-item",
        "gi",
        "get-childitem",
        "gci",
        "dir",
        "ls",
        "test-path",
        "sha256sum",
        "shasum",
    )
)
_WF_RO_GIT_SUBS = frozenset(
    ("diff", "show", "status", "log", "blame", "ls-files", "grep", "cat-file", "rev-parse")
)
_WF_BAD_GIT_FLAGS = (
    "--ext-diff",
    "--textconv",
    "--output",
    "--exec",
    "core.pager",
    "core.fsmonitor",
    "core.sshcommand",
    "diff.external",
)
_WF_BAD_GIT_PREFIXES = (
    "--ext-d",
    "--textc",
    "--outp",
    "--exec",
    "--open-files-in-p",
    "--git-dir",
    "--work-tree",
)
_WORKER_FENCE_DENY_RES: Dict[str, Any] = {
    "decision": "deny",
    "reason_code": "WORKER_FENCE_CLI_DENIED",
    "reason": "Direct LLM invocation of nk_worker_fence fence-issue/fence-revoke is forbidden.",
}
_LEAF_CABINA_DENY_RES: Dict[str, Any] = {
    "decision": "deny",
    "reason_code": "LEAF_CABINA_WRITE_DENIED",
    "reason": (
        "Leaf subagents cannot write to NK_Cabina/*; "
        "control-plane mutations belong to top-level orchestrator."
    ),
}
_PY_EXEC_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_LEAF_ALT_CD_RE = re.compile(
    r"(?:^|\s)(?:-WorkingDirectory|--chdir|env\s+-C)(?:\s+|=|:)[\"']?([^\"'\s;|&\)]+)",
    re.IGNORECASE,
)
_WF_UNSAFE_SEG_CHARS = (">", "(", "+", "$", "`", "%", "^", "\u2013", "\u2014", "\u2015")
_WF_PIPE_UNSAFE_CHARS = (*_WF_UNSAFE_SEG_CHARS, "{", "}")
_WF_VAR_CAPTURE_SHORT = frozenset(("-ov", "-pv", "-ev", "-wv", "-iv"))
_WF_VAR_CAPTURE_PFX = (
    ("-outv", "-outvariable"),
    ("-errorv", "-errorvariable"),
    ("-warningv", "-warningvariable"),
    ("-informationv", "-informationvariable"),
)
_WF_POSIX_SEARCH_VERBS = frozenset(("rg", "grep", "findstr"))
_WF_SAFE_PIPE_TAIL_VERBS = frozenset(
    (
        "select-object",
        "select",
        "head",
        "tail",
        "measure-object",
        "measure",
        "format-table",
        "ft",
        "format-list",
        "fl",
        "out-string",
        "more",
        "wc",
        "uniq",
        "cut",
        "tr",
    )
)
_WF_PARTIAL_HINT_RE = re.compile(r"worker|fence|revoke|issue", re.IGNORECASE)
_WF_PY_BOOL_FLAGS = frozenset(("-B", "-u", "-I", "-S", "-E"))
_WF_PY_VAL_FLAGS = frozenset(("-X", "-W"))
_WF_BAD_PY_EXACT = frozenset(("-e", "-i", "-x"))
_WF_RUFF_BAD_EXACT = frozenset(("--fix", "--unsafe-fixes", "--config", "-c", "-o", "--output-file"))
_WF_RUFF_BAD_PFX = ("--config=", "-c=", "-o=", "--output-file=")
_WF_MYPY_BAD_EXACT = frozenset(
    ("--config-file", "--python-executable", "--cache-dir", "--junit-xml")
)
_WF_MYPY_BAD_PFX = ("--config-file=", "--python-executable=", "--cache-dir=", "--junit-xml=")
_WF_BANDIT_BAD_EXACT = frozenset(("-o", "--output", "-c", "--configfile", "--ini"))
_WF_BANDIT_BAD_PFX = ("-o=", "-c=", "--output=", "--configfile=", "--ini=")
_WF_FLAT_STRIP_RE = re.compile(
    r"(?:\$\{?(?:[A-Za-z0-9_]+:)?[A-Za-z0-9_]+\}?\s*=)"
    r"|\bset\s+[\"']?[A-Za-z0-9_]+\s*="
    r"|\b[A-Za-z_][A-Za-z0-9_]*\s*="
    r"|['\"+\s^;&{}]",
    re.IGNORECASE,
)


def _is_wf_bad_git_tok(tok: str) -> bool:
    return tok.startswith(_WF_BAD_GIT_PREFIXES) or any(bad in tok for bad in _WF_BAD_GIT_FLAGS)


def _is_wf_ro_git(low: List[str]) -> bool:
    for idx, tok in enumerate(low):
        if tok == "-c" or (tok.startswith("-c") and len(tok) > 2) or _is_wf_bad_git_tok(tok):
            return False
        if tok.startswith("--"):
            continue
        return tok in _WF_RO_GIT_SUBS and not any(_is_wf_bad_git_tok(w) for w in low[idx + 1 :])
    return False


def _is_wf_ro_ruff(low: List[str]) -> bool:
    if not low or low[0] != "check":
        return False
    return not any(w in _WF_RUFF_BAD_EXACT or w.startswith(_WF_RUFF_BAD_PFX) for w in low[1:])


def _is_wf_ro_mypy(low: List[str]) -> bool:
    for word in low:
        if word in _WF_MYPY_BAD_EXACT or word.startswith(_WF_MYPY_BAD_PFX):
            return False
        if word.endswith("-report") or "-report=" in word:
            return False
    return True


def _is_wf_ro_bandit(low: List[str]) -> bool:
    return not any(w in _WF_BANDIT_BAD_EXACT or w.startswith(_WF_BANDIT_BAD_PFX) for w in low)


def _is_wf_ro_linter(verb: str, low: List[str]) -> bool:
    if verb == "ruff":
        return _is_wf_ro_ruff(low)
    if verb == "mypy":
        return _is_wf_ro_mypy(low)
    return verb == "bandit" and _is_wf_ro_bandit(low)


def _wf_canonical_roots(project_root: Optional[Path]) -> List[Path]:
    candidates = (
        _resolve_effective_hub_root(project_root) if project_root else None,
        _canonical_path(project_root) if project_root else None,
        _canonical_path(_WORKSPACE_ROOT),
        _canonical_path(_WORKSPACE_ROOT) / "NK_Hub",
    )
    return [root for root in candidates if root is not None]


def _is_wf_canonical_script(
    script_arg: str,
    rel_suffix: str,
    project_root: Optional[Path] = None,
    cwd_path: Optional[Path] = None,
) -> bool:
    norm = script_arg.replace("\\", "/")
    if ".." in norm.split("/"):
        return False
    roots = _wf_canonical_roots(project_root)
    if norm == rel_suffix:
        if cwd_path is None:
            return True
        rel_res = (_RuntimePath(cwd_path) / script_arg).resolve(strict=False)
        return any(rel_res == (root / rel_suffix).resolve(strict=False) for root in roots)
    path_obj = _RuntimePath(script_arg)
    if not path_obj.is_absolute():
        return False
    resolved = path_obj.resolve(strict=False)
    return any(resolved == (root / rel_suffix).resolve(strict=False) for root in roots)


def _extract_wf_py_positional(raw_args: List[str]) -> List[str]:
    idx = 0
    while idx < len(raw_args):
        tok = raw_args[idx]
        if tok in _WF_PY_BOOL_FLAGS:
            idx += 1
            continue
        if tok in _WF_PY_VAL_FLAGS and idx + 1 < len(raw_args):
            idx += 2
            continue
        return raw_args[idx:]
    return []


def _is_wf_bad_py_flag(arg: str) -> bool:
    if arg == "-E":
        return False
    return arg in _WF_BAD_PY_EXACT or arg.lower() in _WF_BAD_PY_FLAGS


def _is_wf_ro_fence_script(
    pos: List[str], project_root: Optional[Path], cwd_path: Optional[Path] = None
) -> bool:
    if len(pos) < 2 or not _is_wf_canonical_script(
        pos[0], "scripts/nk_worker_fence.py", project_root, cwd_path
    ):
        return False
    sub = pos[1].lower()
    if sub in ("-h", "--help"):
        return len(pos) == 2
    tail = pos[2:]
    valid_root = len(tail) == 2 and tail[0].lower() == "--root" and bool(tail[1])
    return sub == "fence-status" and (not tail or valid_root)


def _is_wf_ro_python_args(
    raw_args: List[str], project_root: Optional[Path], cwd_path: Optional[Path] = None
) -> bool:
    if any(_is_wf_bad_py_flag(arg) for arg in raw_args):
        return False
    pos = _extract_wf_py_positional(raw_args)
    if not pos:
        return False
    rest_low = [item.lower() for item in pos[1:]]
    if _is_wf_canonical_script(pos[0], "scripts/nk_verify_engine.py", project_root, cwd_path):
        has_ro_flag = "--run-deterministic" in rest_low or "--doctor" in rest_low
        return has_ro_flag and "--run-prover" not in rest_low
    if _is_wf_canonical_script(pos[0], "scripts/ast_guard_validator.py", project_root, cwd_path):
        return not any(flag.startswith(("--output", "--snapshot-out")) for flag in rest_low)
    return _is_wf_ro_fence_script(pos, project_root, cwd_path)


def _has_unsafe_rg_wf_flag(low: List[str]) -> bool:
    for word in low:
        if word in ("--pre", "--hostname-bin") or word.startswith(("--pre=", "--hostname-bin=")):
            return True
    return False


def _has_wf_var_capture_flag(low: Sequence[str], *, allow_pi: bool = True) -> bool:
    pi_min = "-pi" if allow_pi else "-pipe"
    for word in low:
        flag = word.split(":", 1)[0].split("=", 1)[0]
        if flag in _WF_VAR_CAPTURE_SHORT:
            return True
        if flag.startswith(pi_min) and "-pipelinevariable".startswith(flag):
            return True
        if any(flag.startswith(mp) and full.startswith(flag) for mp, full in _WF_VAR_CAPTURE_PFX):
            return True
    return False


def _is_wf_ro_verb(
    verb: str,
    raw_args: List[str],
    project_root: Optional[Path],
    cwd_path: Optional[Path] = None,
) -> bool:
    low = [word.lower() for word in raw_args]
    if _has_wf_var_capture_flag(low, allow_pi=verb not in _WF_POSIX_SEARCH_VERBS):
        return False
    if verb == "rg" and _has_unsafe_rg_wf_flag(low):
        return False
    if verb in _WORKER_FENCE_RO_VERBS:
        return True
    if verb == "git":
        return _is_wf_ro_git(low)
    if verb in ("ruff", "mypy", "bandit"):
        return _is_wf_ro_linter(verb, low)
    return verb in _PY_EXEC_VERBS and _is_wf_ro_python_args(raw_args, project_root, cwd_path)


def _is_wf_safe_pipe_tail(seg: str) -> bool:
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens
    from _internal.nk_hook_gate.shell_ps_posix import _norm_cmd_verb

    if any(ch in seg for ch in _WF_PIPE_UNSAFE_CHARS) or _WF_PARTIAL_HINT_RE.search(seg):
        return False
    toks = _tokenize_shell_tokens(seg)
    if not toks:
        return False
    words = [unquoted for _, unquoted, _ in toks]
    if not words or words[0] == "&":
        return False
    low = [word.lower() for word in words[1:]]
    return _norm_cmd_verb(words[0]) in _WF_SAFE_PIPE_TAIL_VERBS and not _has_wf_var_capture_flag(
        low
    )


def _is_ro_worker_fence_seg(
    seg: str, project_root: Optional[Path] = None, cwd_path: Optional[Path] = None
) -> bool:
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens
    from _internal.nk_hook_gate.shell_ps_posix import _norm_cmd_verb

    if any(ch in seg for ch in _WF_UNSAFE_SEG_CHARS):
        return False
    toks = _tokenize_shell_tokens(seg)
    if not toks:
        return False
    words = [unquoted for _, unquoted, _ in toks]
    if not words or words[0] == "&":
        return False
    return _is_wf_ro_verb(_norm_cmd_verb(words[0]), words[1:], project_root, cwd_path)


def _seg_hits_worker_fence(
    seg: str, project_root: Optional[Path], cwd_path: Optional[Path] = None
) -> bool:
    joined = re.sub(r"['\"+\s^]", "", seg)
    mentions = bool(_WORKER_FENCE_CLI_RE.search(seg) or _WORKER_FENCE_JOINED_RE.search(joined))
    return mentions and not _is_ro_worker_fence_seg(seg, project_root, cwd_path)


def _check_wf_candidate(
    cand: str, project_root: Optional[Path], base_dir: Optional[Path]
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments
    from _internal.nk_hook_gate.shell_tokenize import is_safe_ps_env_assignment_seg

    decaret = cand.replace("^", "")
    segs = _split_shell_segments(decaret) or [decaret]
    cur_cwd = base_dir
    all_ro_or_pipe = True
    for seg in segs:
        if cur_cwd is not None:
            cur_cwd = _advance_leaf_cd_dir(seg, cur_cwd)
        if _seg_hits_worker_fence(seg, project_root, cur_cwd):
            return dict(_WORKER_FENCE_DENY_RES)
        is_ok_seg = (
            _is_ro_worker_fence_seg(seg, project_root, cur_cwd)
            or _is_wf_safe_pipe_tail(seg)
            or is_safe_ps_env_assignment_seg(seg)
        )
        if not is_ok_seg:
            all_ro_or_pipe = False
    flat = _WF_FLAT_STRIP_RE.sub("", decaret)
    if _WORKER_FENCE_JOINED_RE.search(flat) and not all_ro_or_pipe:
        return dict(_WORKER_FENCE_DENY_RES)
    return None


def _check_worker_fence_cli_deny(
    cmd_deobf: str, project_root: Optional[Path] = None, cwd_path: Optional[Path] = None
) -> Dict[str, Any]:
    """Blocca invocazioni shell LLM dirette o offuscate di nk_worker_fence e moduli interni."""
    from _internal.nk_hook_gate.shell_parser import _unwrap_shell_subcommands

    base_dir = cwd_path if cwd_path is not None else (project_root or _WORKSPACE_ROOT)
    for cand in (cmd_deobf, *_unwrap_shell_subcommands(cmd_deobf)):
        if den := _check_wf_candidate(cand, project_root, base_dir):
            return den
    return {}


def _seg_executes_cabina_script(seg: str, cur_dir: Path, project_root: Path) -> bool:
    from _internal.nk_hook_gate import _advance_inline_py_idx, _is_py_inline_verb
    from _internal.nk_hook_gate.shell_parser import _tokenize_shell_tokens

    if not (toks := _tokenize_shell_tokens(seg)):
        return False
    words = [unquoted for _, unquoted, _ in toks]
    idx = _advance_inline_py_idx(words)
    if idx >= len(words):
        return False
    cands = words[idx + 1 :] if _is_py_inline_verb(words[idx]) else [words[idx]]
    for tok in cands:
        low = tok.replace("\\", "/").lower()
        if low.endswith((".py", ".ps1", ".bat", ".cmd")) and (
            "nk_cabina" in low
            or _is_any_cabina_path(_resolve_target_path(tok, cur_dir), project_root)
        ):
            return True
    return False


def _advance_leaf_cd_dir(seg: str, cur_dir: Path) -> Path:
    from _internal.nk_hook_gate.constants import _CD_SHELL_VERBS, extract_cd_target
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens
    from _internal.nk_hook_gate.target_classifier import _CD_INLINE_PREFIXES, _CD_SKIP_FLAGS

    toks = _tokenize_shell_tokens(seg)
    if not toks:
        return cur_dir
    cd_arg = extract_cd_target(
        toks, _norm_cmd_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES
    )
    return _resolve_target_path(cd_arg, cur_dir) if cd_arg else cur_dir


def _deny_leaf_cabina_seg_targets(
    seg: str, cur_dir: Path, project_root: Path
) -> Optional[Dict[str, Any]]:
    for target_cand in _extract_candidate_write_targets(seg, cur_dir):
        if den := _deny_leaf_cabina_write(
            _resolve_target_path(target_cand, cur_dir), project_root, is_leaf=True
        ):
            return den
    return None


def _leaf_seg_mutates_cabina(seg: str, cur_dir: Path, project_root: Path, conv_id: str) -> bool:
    from _internal.nk_hook_gate.shell_write_detector import _has_cmd_write_indicator
    from _internal.nk_hook_gate.turbo_policy_guard import _is_safe_ro_git_seg, _split_verb_rest

    touches_cab = "nk_cabina" in seg.replace("\\", "/").lower() or _is_any_cabina_path(
        cur_dir, project_root
    )
    if not touches_cab:
        return False
    verb, rest = _split_verb_rest(seg)
    if verb == "git" and not _is_safe_ro_git_seg(rest):
        return True
    if _has_cmd_write_indicator(seg, cur_dir, conv_id=conv_id, check_temp_scripts=False):
        return True
    return _seg_executes_cabina_script(seg, cur_dir, project_root)


def _check_leaf_cabina_candidate(
    cand: str, base_dir: Path, project_root: Path, conv_id: str
) -> Optional[Dict[str, Any]]:
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    cur_dir = base_dir
    for seg in _split_shell_segments(cand) or [cand]:
        cur_dir = _advance_leaf_cd_dir(seg, cur_dir)
        if den := _deny_leaf_cabina_seg_targets(seg, cur_dir, project_root):
            return den
        if _leaf_seg_mutates_cabina(seg, cur_dir, project_root, conv_id):
            return dict(_LEAF_CABINA_DENY_RES)
    return None


def _collect_leaf_base_dirs(
    cmd: str, project_root: Path, extra_base_dirs: Sequence[Path]
) -> List[Path]:
    base_dirs: List[Path] = [project_root]
    for extra_dir in extra_base_dirs:
        if extra_dir not in base_dirs:
            base_dirs.append(extra_dir)
    for alt_match in _LEAF_ALT_CD_RE.finditer(cmd):
        alt_dir = _resolve_target_path(alt_match.group(1), project_root)
        if alt_dir not in base_dirs:
            base_dirs.append(alt_dir)
    return base_dirs


def _check_leaf_shell_cabina_write(
    cmd: str,
    project_root: Path,
    conv_id: str,
    *,
    is_leaf: bool = False,
    extra_base_dirs: Sequence[Path] = (),
) -> Dict[str, Any]:
    """Blocca scritture shell, git non-RO o script su NK_Cabina/* solo per sub-agenti foglia."""
    if not is_leaf:
        return {}
    from _internal.nk_hook_gate.shell_parser import _unwrap_shell_subcommands

    base_dirs = _collect_leaf_base_dirs(cmd, project_root, extra_base_dirs)
    cands = (cmd, *_unwrap_shell_subcommands(cmd))
    for base_dir in base_dirs:
        for cand in cands:
            if den := _check_leaf_cabina_candidate(cand, base_dir, project_root, conv_id):
                return den
    return {}


__all__ = [
    "_LEAF_ALT_CD_RE",
    "_LEAF_CABINA_DENY_RES",
    "_PY_EXEC_VERBS",
    "_WF_BAD_GIT_FLAGS",
    "_WF_BAD_PY_FLAGS",
    "_WF_RO_GIT_SUBS",
    "_WORKER_FENCE_CLI_RE",
    "_WORKER_FENCE_DENY_RES",
    "_WORKER_FENCE_JOINED_RE",
    "_WORKER_FENCE_RO_VERBS",
    "_check_leaf_shell_cabina_write",
    "_check_worker_fence_cli_deny",
    "_is_ro_worker_fence_seg",
    "_is_wf_canonical_script",
    "_is_wf_ro_git",
    "_is_wf_ro_linter",
    "_seg_executes_cabina_script",
]
