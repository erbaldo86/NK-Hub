# -*- coding: utf-8 -*-
"""Low-level EX-06 key, path, reparse, glob, RO-cmd, and HMAC helpers for worker-fence/v1."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import shlex
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.io import canonical_json_bytes, is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_common.oracle_lock import resolve_queue_hmac_key_path
from _internal.nk_common.paths import (
    get_hooks_temp_dir_common, is_nk_proget_online_path, iter_hooks_temp_dir_candidates,
)

SCHEMA = "worker-fence/v1"
HMAC_DOMAIN = b"worker-fence-v1:"
MAX_TTL_SEC = 3600.0
WORKER_ENV_MARKERS = ("WORKER_FENCE_CONTEXT", "NK_IS_SUBAGENT", "ANTIGRAVITY_IS_SUBAGENT", "NK_NIGHT_WORKER_ROLE")
FORBIDDEN_CMD_TOKENS = ("nk_worker_fence", "worker_fence_state", "worker_fence_helpers", "fence-revoke", "fence-issue", "win32_2pc_engine")
PROTECTED_PATTERNS = (
    "conftest.py",
    "tests/conftest.py",
    "nk_tracking/governance_lock.json",
    "nk_tracking/oracle_lock.json",
    "nk_tracking/oracle_lock_holdout.json",
    "nk_tracking/tensor_rsi_lock.json",
    "tests/holdout/**",
    "nk_tracking/commit_train/**",
    ".agents/plugins/nk-gate/**",
)
_PROTECTED_BASES = ("conftest.py", "governance_lock.json", "oracle_lock.json", "oracle_lock_holdout.json", "tensor_rsi_lock.json", "hooks.json", "holdout", "commit_train")
_PY_INLINE_C_RE = re.compile(r"\b(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?\b[^\n;|&]*\s-[A-Za-z]*c\b", re.IGNORECASE)
_NON_PY_INLINE_RE = re.compile(r"\b(?:node(?:\.exe)?\b[^\n;|&]*\s-(?:e|p|-eval|-print)\b|(?:powershell|pwsh)(?:\.exe)?\b[^\n;|&]*\s-(?:c|co|com|comm|comma|comman|command|ec|en|enc|enco|encodedcommand)\b|(?:bash|sh|zsh|perl|ruby|php|deno|bun)(?:\.exe)?\b[^\n;|&]*\s-(?:c|e|r|-eval)\b)", re.IGNORECASE)
_PY_MUTATE_TOKENS = ("open(", ".write(", "write_text(", "write_bytes(", "unlink(", "remove(", "rmdir(", "rmtree(", "replace(", "rename(", "copy(", "copy2(", "copytree(", "move(", "os.system(", "subprocess.")
_REDIR_TARGET_RE = re.compile(r">+\s*[\"']?([^\s\"';|&]+)")
_LANE_PATH_TOK_RE = re.compile(r"[\"']?((?:[A-Za-z]:[/\\])?[^\s\"';|&]*\.staging[/\\]lanes[/\\][^\s\"';|&]+)[\"']?", re.IGNORECASE)
_RO_SIMPLE_VERBS = frozenset(("cat", "type", "gc", "get-content", "gci", "get-childitem", "dir", "ls", "rg", "grep", "findstr", "select-string", "sls", "get-filehash", "test-path", "sha256sum"))
_RO_GIT_SUBCMDS = frozenset(("status", "diff", "log", "show", "rev-parse", "cat-file", "merge-base", "ls-files"))
_BAD_GIT_PREFIXES = ("--outp", "--ext-d", "--textc", "--exec", "--open-files-in-p", "--git-dir", "--work-tree", "--attr-source", "--config-env")
_SHELL_META_CHARS = (";", "|", "&", ">", "<", "`", "$", "(", ")", "\n", "\r", "^", "%")
_MUTATE_SHELL_RE = re.compile(r"\b(?:set-content|add-content|out-file|copy-item|move-item|remove-item|new-item|ri|ac|sc|ni|cp|mv|rm|del|erase|mkdir|touch)\b|[>]", re.IGNORECASE)
_BAD_PYTEST_EXACT = frozenset(("-o", "--override-ini", "-p", "-c", "--config-file", "--rootdir", "--basetemp", "--junitxml", "--junit-xml", "--cov-config", "--log-file", "--cov-report", "--cache-clear", "--confcutdir", "--import-mode"))
_BAD_PYTEST_PREFIXES = tuple(f"{f}=" for f in _BAD_PYTEST_EXACT if f.startswith("--")) + ("-o=", "-p=", "-c=")
_REL_TRAV_RE = re.compile(r"(?:^|[\s\"'=:,;])(\.\.(?:[/\\][^\s\"';|&<>]*)?)")
_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FENCE_ID_RE = re.compile(r"^wf_[0-9a-f]{12}_[0-9a-f]{12}$")
_FENCE_FILE_RE = re.compile(r"^wf_[0-9a-f]{12}_[0-9a-f]{12}\.json$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:$")
HOOKS_MUTEX_PREFIX = r"Local\NK_WorkerFence_"


def is_reparse_or_junc(path: Path) -> bool:
    is_j = getattr(os.path, "isjunction", None)
    try:
        return is_reparse_entry(path) or bool(callable(is_j) and is_j(str(path)))
    except OSError:
        return True


def has_reparse_chain(path: Path, stop_at: Optional[Path] = None) -> bool:
    cur = Path(os.path.abspath(str(path)))
    stop_res = os.path.normcase(os.path.abspath(str(stop_at))) if stop_at is not None else None
    while True:
        if is_reparse_or_junc(cur):
            return True
        if (stop_res is not None and os.path.normcase(os.path.abspath(str(cur))) == stop_res) or cur.parent == cur:
            return False
        cur = cur.parent


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


def strip_dot_slash(raw: str) -> str:
    val = str(raw or "").replace("\\", "/")
    while val.startswith("./"):
        val = val[2:]
    return val


def has_unsafe_win_segment(raw_target: str) -> bool:
    """Reject NTFS ADS (':' after drive prefix) and trailing-dot/space path segments."""
    norm = str(raw_target or "").replace("\\", "/")
    for idx, seg in enumerate(norm.split("/")):
        if not seg or seg in (".", ".."):
            continue
        if ":" in seg and not (idx == 0 and _DRIVE_RE.fullmatch(seg)):
            return True
        if seg.endswith((".", " ")):
            return True
    return False


def _seg_glob_to_re(pat: str) -> re.Pattern[str]:
    parts = [p for p in strip_dot_slash(pat).lower().split("/") if p]
    rx_parts: List[str] = []
    for idx, p in enumerate(parts):
        if p == "**":
            rx_parts.append(r"(?:.+/)?" if idx < len(parts) - 1 else r".*")
        else:
            esc = re.escape(p).replace(r"\*", r"[^/]*").replace(r"\?", r"[^/]")
            rx_parts.append(esc + ("/" if idx < len(parts) - 1 else ""))
    return re.compile("^" + "".join(rx_parts) + "$")


def matches_any(rel_posix: str, patterns: Sequence[str]) -> bool:
    low = strip_dot_slash(rel_posix).lower()
    base = low.rsplit("/", 1)[-1]
    for pat in patterns:
        p = strip_dot_slash(pat).lower()
        if not p:
            continue
        if p in ("*", "**"):
            return True
        if p.endswith("/**") and low.startswith(p[:-2]):
            return True
        if _seg_glob_to_re(p).fullmatch(low):
            return True
        if "/" not in p and _seg_glob_to_re(p).fullmatch(base):
            return True
    return False


def matches_protected(rel_posix: str) -> bool:
    clean = strip_dot_slash(rel_posix).lower()
    return clean.rsplit("/", 1)[-1] == "conftest.py" or matches_any(clean, PROTECTED_PATTERNS)


def _has_bad_pytest_flag(low_args: Sequence[str], root: Optional[Path] = None) -> bool:
    for a in low_args:
        if a in _BAD_PYTEST_EXACT or a.startswith(_BAD_PYTEST_PREFIXES):
            return True
        if a.startswith("-") and not a.startswith("--") and len(a) > 1 and any(ch in a[1:] for ch in ("o", "p", "c")):
            return True
        if root is not None and not a.startswith("-") and (".py" in a or "/" in a or "\\" in a or (len(a) >= 2 and a[1] == ":")):
            tp = Path(a)
            if ".." in a.replace("\\", "/").split("/"):
                return True
            cand = tp if tp.is_absolute() else (root / tp)
            if not is_within(cand, root):
                return True
    return False


def is_cmd_safe_ro(cmd: str, root: Optional[Path] = None) -> bool:
    """Fail-closed allowlist of single pure read-only commands for readonly fences."""
    raw = str(cmd or "").strip()
    if not raw or any(ch in raw for ch in _SHELL_META_CHARS):
        return False
    try:
        toks = shlex.split(raw, posix=False)
    except ValueError:
        return False
    if not toks:
        return False
    verb = toks[0].strip("\"'").replace("\\", "/").rsplit("/", 1)[-1].lower()
    args = [t.strip("\"'") for t in toks[1:]]
    low_args = [a.lower() for a in args]
    if verb in ("pytest", "pytest.exe"):
        return not _has_bad_pytest_flag(low_args, root=root)
    if verb in ("python", "python3", "python.exe", "python3.exe", "py"):
        if low_args in (["-v"], ["--version"]):
            return True
        if len(low_args) >= 2 and low_args[:2] == ["-m", "pytest"]:
            return not _has_bad_pytest_flag(low_args[2:], root=root)
        if len(low_args) >= 3 and low_args[:3] == ["-b", "-m", "pytest"]:
            return not _has_bad_pytest_flag(low_args[3:], root=root)
        return False
    if verb in ("git", "git.exe"):
        if any(a == "-c" or (a.startswith("-c") and len(a) > 2) or a.lower().startswith(_BAD_GIT_PREFIXES) for a in args):
            return False
        i = 0
        while i < len(args) and args[i] in ("-C", "--no-pager"):
            i += 2 if args[i] == "-C" else 1
        if i >= len(low_args) or low_args[i] not in _RO_GIT_SUBCMDS:
            return False
        return not any(a == "-o" or a.startswith(_BAD_GIT_PREFIXES) for a in low_args[i + 1 :])
    if verb in _RO_SIMPLE_VERBS:
        if verb == "rg" and any(a in ("--pre", "--hostname-bin") or a.startswith(("--pre=", "--hostname-bin=")) for a in low_args):
            return False
        return True
    return False


def cmd_mutates_protected(cmd: str) -> bool:
    raw = str(cmd or "")
    low = raw.lower()
    if _MUTATE_SHELL_RE.search(raw) and any(base in low for base in _PROTECTED_BASES):
        return True
    if _PY_INLINE_C_RE.search(raw) and (
        any(base in low for base in _PROTECTED_BASES)
        or any(tok in low for tok in _PY_MUTATE_TOKENS)
    ):
        return True
    return False


def _extract_mut_cmd_targets(raw: str) -> List[str]:
    targets = list(_REDIR_TARGET_RE.findall(raw))
    try:
        toks = shlex.split(raw, posix=False)
    except ValueError:
        return []
    args = [t.strip("\"'") for t in toks[1:]]
    for idx, tok in enumerate(args):
        tl = tok.lower()
        if tl in ("-path", "-literalpath", "-destination", "-lp") and idx + 1 < len(args):
            targets.append(args[idx + 1])
        elif tl.startswith(("-path:", "-literalpath:", "-destination:", "-path=", "-literalpath=", "-destination=")):
            targets.append(tok.split(":", 1)[1] if ":" in tok and not (len(tok) > 2 and tok[1] == ":") else tok.split("=", 1)[1])
        elif not tok.startswith("-") and tok not in ("|", "&", ";"):
            if (idx > 0 and args[idx - 1].lower() in ("-value", "-content", "-encoding", "-itemtype", "-type")) or tok.isdigit():
                continue
            targets.append(tok)
    return list(dict.fromkeys(targets or list(_LANE_PATH_TOK_RE.findall(raw))))


def extract_rel_cmd_paths(cmd_deobf: str, proj_res: Path) -> List[Path]:
    return [(proj_res / m.strip("\"'")).resolve(strict=False) for m in _REL_TRAV_RE.findall(cmd_deobf or "")]


def cmd_lane_write_violation(root: Path, doc: Mapping[str, Any], cmd: str) -> Optional[str]:
    if cmd_mutates_protected(cmd):
        return "FENCE_PROTECTED_FILE"
    raw = str(cmd or "")
    if _NON_PY_INLINE_RE.search(raw) or _PY_INLINE_C_RE.search(raw):
        return "FENCE_WRITE_OUTSIDE_LANE" if _PY_INLINE_C_RE.search(raw) else "FENCE_CMD_FORBIDDEN"
    if _MUTATE_SHELL_RE.search(raw):
        targets = _extract_mut_cmd_targets(raw)
        if not targets:
            return "FENCE_WRITE_OUTSIDE_LANE"
        for tgt in targets:
            res, rc = check_single_write(root, doc, tgt)
            if rc != 0:
                return str(res.get("error_code") or "FENCE_SCOPE_DENIED")
    return None


def sign_fence(key: bytes, doc: Mapping[str, Any]) -> str:
    body = {k: v for k, v in doc.items() if k != "hmac_sha256"}
    return hmac.new(key, HMAC_DOMAIN + canonical_json_bytes(body), hashlib.sha256).hexdigest()


def resolve_hooks_dir(hooks_dir: Optional[Path]) -> Path:
    eff = Path(hooks_dir) if hooks_dir is not None else get_hooks_temp_dir_common()
    if has_reparse_chain(eff):
        raise OSError(f"Reparse point forbidden on hooks dir: {eff}")
    return eff


def iter_hooks_dirs(hooks_dir: Optional[Path]) -> List[Path]:
    return [Path(hooks_dir)] if hooks_dir is not None else list(iter_hooks_temp_dir_candidates())


def load_fence_key(root: Optional[Path], key_file: str = "", *, require_explicit: bool = False, allow_create: bool = False) -> bytes:
    clean_kf = str(key_file or "").strip()
    if require_explicit and not clean_kf:
        raise PermissionError("EXPLICIT_KEY_REQUIRED")
    kp = Path(clean_kf).expanduser() if clean_kf else resolve_queue_hmac_key_path(repo_root=root)
    if has_reparse_chain(kp):
        raise OSError("FENCE_KEY_REPARSE")
    if not clean_kf and not kp.exists() and allow_create:
        _create_report_key_exclusive(kp)
    raw = _read_report_key_bytes(kp.resolve() if clean_kf else kp, label="worker_fence")
    if len(raw) < 16:
        raise ValueError("FENCE_KEY_INVALID")
    return raw


def verify_fence_file(fp: Path, root: Optional[Path], key_file: str, req_exp_key: bool, *, key_root: Optional[Path] = None) -> Tuple[Dict[str, Any], str]:
    if is_reparse_or_junc(fp):
        return {}, "FENCE_HMAC_INVALID"
    try:
        doc = json.loads(fp.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
            return {}, "FENCE_HMAC_INVALID"
        key = load_fence_key(key_root if key_root is not None else root, key_file, require_explicit=req_exp_key)
    except PermissionError:
        return {}, "FENCE_REVOKE_UNAUTHORIZED"
    except Exception:
        return {}, "FENCE_HMAC_INVALID"
    got = str(doc.get("hmac_sha256") or "")
    if not got or not hmac.compare_digest(sign_fence(key, doc), got):
        return {}, "FENCE_HMAC_INVALID"
    stem = fp.stem
    parts = stem.split("_")
    lane_id = str(doc.get("lane_id") or "")
    if (
        len(parts) != 3
        or str(doc.get("fence_id") or "") != stem
        or str(doc.get("repo_h12") or "") != parts[1]
        or str(doc.get("mode") or "") not in ("lane_write", "readonly")
        or not _SLUG_RE.match(lane_id)
        or lane_id in (".", "..")
        or ".." in lane_id
        or (root is not None and str(doc.get("repo_h12") or "") != repo_path_hash12(Path(root).resolve()))
    ):
        return {}, "FENCE_HMAC_INVALID"
    exp = doc.get("expires_at")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(float(exp)) or float(exp) <= time.time():
        return doc, "FENCE_EXPIRED"
    return doc, "OK"


def load_active_fences(
    repo_root: Optional[Path] = None,
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_explicit_key: bool = False,
    want_hashes: Optional[Set[str]] = None,
    key_root: Optional[Path] = None,
) -> Tuple[List[Tuple[Path, Dict[str, Any], str]], bool]:
    """Load and verify wf_*.json fences (filtered by repo_h12 or want_hashes when provided)."""
    eff_hashes = want_hashes if want_hashes is not None else ({repo_path_hash12(Path(repo_root).resolve())} if repo_root is not None else None)
    out: List[Tuple[Path, Dict[str, Any], str]] = []
    bad = False
    for hdir in iter_hooks_dirs(hooks_dir):
        if is_reparse_or_junc(hdir):
            return out, True
        if not hdir.is_dir():
            continue
        try:
            names = sorted(e.name for e in os.scandir(hdir) if e.name.lower().startswith("wf_") and e.name.lower().endswith(".json"))
        except OSError:
            return out, True
        for name in names:
            if not _FENCE_FILE_RE.fullmatch(name):
                bad = True
                continue
            if eff_hashes is not None and name.split("_")[1] not in eff_hashes:
                continue
            fp = hdir / name
            doc, st = verify_fence_file(fp, repo_root if (repo_root is not None and want_hashes is None) else None, key_file, require_explicit_key, key_root=key_root)
            out.append((fp, doc, st))
    return out, bad


def _dropbox_is_safe(dropbox_dir: str, repo_root: Optional[Path]) -> bool:
    if is_nk_proget_online_path(dropbox_dir):
        return False
    db_path = Path(dropbox_dir)
    if has_reparse_chain(db_path):
        return False
    db_res = db_path.resolve(strict=False)
    if is_nk_proget_online_path(db_res):
        return False
    if repo_root is not None:
        rr_res = Path(repo_root).resolve(strict=False)
        if is_within(db_res, rr_res) or is_within(rr_res, db_res):
            return False
    return True


def validate_issue_req(req: Mapping[str, Any], *, repo_root: Optional[Path] = None) -> Optional[Tuple[str, str, str, str, List[str], float]]:
    lane_id = str(req.get("lane_id") or "").strip()
    mode = str(req.get("mode") or "lane_write").strip()
    conv_id = str(req.get("conv_id") or "").strip()
    dropbox_dir = str(req.get("dropbox_dir") or "").strip()
    raw_allow, raw_ttl = req.get("write_allow"), req.get("ttl_sec")
    try:
        ttl = float(raw_ttl if raw_ttl is not None else 600.0)
    except (TypeError, ValueError):
        return None
    if (
        not _SLUG_RE.match(lane_id)
        or lane_id in (".", "..")
        or ".." in lane_id
        or mode not in ("lane_write", "readonly")
        or (conv_id and not _SLUG_RE.match(conv_id))
        or isinstance(raw_ttl, bool)
        or not math.isfinite(ttl)
        or ttl <= 0
        or ttl > MAX_TTL_SEC
        or (raw_allow is not None and not (isinstance(raw_allow, list) and all(isinstance(x, str) for x in raw_allow)))
        or (dropbox_dir and not _dropbox_is_safe(dropbox_dir, repo_root))
    ):
        return None
    return lane_id, mode, conv_id, dropbox_dir, list(raw_allow or []), ttl


def check_single_write(root: Path, state: Mapping[str, Any], raw_target: str) -> Tuple[Dict[str, Any], int]:
    raw_s = str(raw_target or "")
    if not raw_s.strip() or has_unsafe_win_segment(raw_s):
        return {"ok": False, "error_code": "FENCE_PATH_ESCAPE"}, 2
    t_path = Path(raw_s) if Path(raw_s).is_absolute() else root / raw_s
    res = t_path.resolve(strict=False)
    segs = raw_s.replace("\\", "/").split("/")
    db_raw = str(state.get("dropbox_dir") or "").strip()
    if db_raw:
        db_path = Path(db_raw)
        db_res = db_path.resolve(strict=False)
        if is_within(res, db_res) and res != db_res and ".." not in segs and not has_reparse_chain(t_path):
            if not _dropbox_is_safe(db_raw, root):
                return {"ok": False, "error_code": "FENCE_PROTECTED_FILE"}, 2
            rel_db = res.relative_to(db_res).as_posix()
            if matches_protected(rel_db):
                return {"ok": False, "error_code": "FENCE_PROTECTED_FILE"}, 2
            if state.get("mode") != "readonly" or rel_db.lower().endswith(".json"):
                return {"ok": True, "decision": "ALLOW", "zone": "dropbox"}, 0
            return {"ok": False, "error_code": "FENCE_READONLY_VIOLATION"}, 2
    lane_dir = (root / ".staging" / "lanes" / str(state.get("lane_id") or "")).resolve(strict=False)
    if (".." in segs and not is_within(res, lane_dir)) or has_reparse_chain(t_path, root):
        return {"ok": False, "error_code": "FENCE_PATH_ESCAPE"}, 2
    if state.get("mode") == "readonly":
        return {"ok": False, "error_code": "FENCE_READONLY_VIOLATION"}, 2
    if not is_within(res, lane_dir) or res == lane_dir:
        return {"ok": False, "error_code": "FENCE_WRITE_OUTSIDE_LANE"}, 2
    rel = res.relative_to(lane_dir).as_posix()
    if matches_protected(rel):
        return {"ok": False, "error_code": "FENCE_PROTECTED_FILE"}, 2
    allow = [str(x) for x in (state.get("write_allow") or []) if str(x).strip()]
    if not allow or not matches_any(rel, allow):
        return {"ok": False, "error_code": "FENCE_SCOPE_DENIED"}, 2
    return {"ok": True, "decision": "ALLOW", "zone": "lane"}, 0
