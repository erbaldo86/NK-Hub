# -*- coding: utf-8 -*-
# [ROLE]: Domain-agnostic worker-fence/v1 public API and PreToolUse enforcement engine.
"""Domain-agnostic worker-fence/v1 public API & PreToolUse integration (pure stdlib -I -S)."""

from __future__ import annotations

import hmac
import os
import re
import secrets
import shlex
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from _internal.nk_common.io import atomic_write_json
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_hook_gate.worker_fence_helpers import (
    FORBIDDEN_CMD_TOKENS,
    HOOKS_MUTEX_PREFIX,
    SCHEMA,
    WORKER_ENV_MARKERS,
    _FENCE_ID_RE,
    check_single_write,
    cmd_lane_write_violation,
    cmd_sibling_lane_write_violation,
    extract_rel_cmd_paths,
    has_reparse_chain,
    has_unsafe_win_segment,
    is_cmd_safe_ro,
    is_reparse_or_junc,
    is_within,
    iter_hooks_dirs,
    load_active_fences,
    load_fence_key,
    parse_owner_pid,
    resolve_hooks_dir,
    sign_fence,
    validate_issue_req,
    verify_fence_file,
)
from _internal.nk_hook_gate.worker_fence_ro_primitives import (
    has_ctrl_or_meta,
    tokenize_strict_shell,
)

_CMD_PATH_RE = re.compile(r"(?:[A-Za-z]:[/\\][^\s\"';|&<>]+|(?<![A-Za-z0-9_.:])/[^\s\"';|&<>]+)")
_QUOTED_CMD_PATH_RE = re.compile(
    r"[\"']([A-Za-z]:[/\\][^\"';|&<>]+|\.\.(?:[/\\][^\"';|&<>]*)?|/[^\"';|&<>]+)[\"']"
)
_CD_VERBS = frozenset(("cd", "chdir", "set-location", "sl", "push-location", "pushd"))
_POPD_VERBS = frozenset(("pop-location", "popd"))
_PATH_NEXT_FLAGS = frozenset(
    ("-c", "-path", "-literalpath", "-destination", "-lp", "--root", "--chdir", "-workingdirectory")
)


def is_worker_caller_env(env: Optional[Mapping[str, str]] = None) -> bool:
    src = os.environ if env is None else env
    return any(
        str(src.get(k, "")).strip() not in ("", "0", "false", "False") for k in WORKER_ENV_MARKERS
    )


def has_active_worker_fence(hooks_dir: Optional[Path] = None) -> bool:
    """Fast scan for any wf_*.json marker in hooks dirs (fail-closed True on reparse/OSError)."""
    for hdir in iter_hooks_dirs(hooks_dir):
        if is_reparse_or_junc(hdir):
            return True
        if not hdir.is_dir():
            continue
        try:
            if any(
                e.name.lower().startswith("wf_") and e.name.lower().endswith(".json")
                for e in os.scandir(hdir)
            ):
                return True
        except OSError:
            return True
    return False


def issue_worker_fence(
    repo_root: Path,
    req: Mapping[str, Any],
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_key_match: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], int]:
    """Issue an EX-06 HMAC-signed worker-fence/v1 file (fail-closed on write error or reparse)."""
    if is_worker_caller_env(env):
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_CALLER_DENIED"}, 2
    parsed = validate_issue_req(req, repo_root=repo_root)
    if parsed is None:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_BAD_REQUEST"}, 2
    raw_root = Path(repo_root)
    if has_reparse_chain(raw_root):
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_PATH_ESCAPE"}, 2
    lane_id, mode, conv_id, dropbox_dir, write_allow, ttl = parsed
    owner_pid = parse_owner_pid(req.get("owner_pid"))
    if owner_pid is None:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_BAD_REQUEST"}, 2
    root = raw_root.resolve()
    try:
        eff_hooks = resolve_hooks_dir(hooks_dir)
        key = load_fence_key(
            root, key_file, require_explicit=require_key_match, allow_create=not key_file
        )
    except PermissionError:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
    except Exception:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_KEY_INVALID"}, 2
    repo_h, now = repo_path_hash12(root), time.time()
    fence_id = f"wf_{repo_h}_{secrets.token_hex(6)}"
    doc: Dict[str, Any] = {
        "schema": SCHEMA,
        "fence_id": fence_id,
        "repo_h12": repo_h,
        "lane_id": lane_id,
        "mode": mode,
        "conv_id": conv_id,
        "owner_pid": owner_pid,
        "write_allow": write_allow,
        "dropbox_dir": dropbox_dir,
        "issued_at": now,
        "expires_at": now + ttl,
    }
    doc["hmac_sha256"] = sign_fence(key, doc)
    eff_hooks.mkdir(parents=True, exist_ok=True)
    with FailClosedNamedMutex(f"{HOOKS_MUTEX_PREFIX}{repo_h}", wait_ms=5000):
        ok_w, _err_w = atomic_write_json(
            eff_hooks / f"{fence_id}.json", doc, reparse_check=is_reparse_or_junc
        )
    if not ok_w:
        return {"ok": False, "schema": SCHEMA, "error_code": "FENCE_WRITE_FAILED"}, 2
    return {
        "ok": True,
        "schema": SCHEMA,
        "fence_id": fence_id,
        "mode": mode,
        "expires_at": doc["expires_at"],
        "owner_pid": owner_pid,
    }, 0


def _matching_fences(
    repo_root: Path, conv_id: str, hooks_dir: Optional[Path], key_file: str
) -> Tuple[List[Tuple[Path, Dict[str, Any], str]], bool]:
    entries, bad = load_active_fences(repo_root, hooks_dir=hooks_dir, key_file=key_file)
    matched = [
        (fp, doc, st)
        for fp, doc, st in entries
        if st != "OK" or not doc.get("conv_id") or not conv_id or doc.get("conv_id") == conv_id
    ]
    return matched, bad


def check_worker_fence_write(
    repo_root: Path,
    target_path: str,
    *,
    conv_id: str = "",
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
) -> Tuple[Dict[str, Any], int]:
    """Validate a target write path against all active fences for repo_root."""
    root = Path(repo_root).resolve()
    hits, bad = _matching_fences(root, conv_id, hooks_dir, key_file)
    if bad:
        return {"ok": False, "error_code": "FENCE_HMAC_INVALID"}, 2
    if not hits:
        return {"ok": True, "decision": "ALLOW", "note": "FENCE_INACTIVE"}, 0
    last: Tuple[Dict[str, Any], int] = ({"ok": True, "decision": "ALLOW"}, 0)
    for _, doc, st in hits:
        if st != "OK":
            return {"ok": False, "error_code": st}, 2
        if (chk := check_single_write(root, doc, str(target_path or "")))[1] != 0:
            return chk
        last = chk
    return last


def check_worker_fence_cmd(
    repo_root: Path,
    cmd: str,
    *,
    conv_id: str = "",
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
) -> Tuple[Dict[str, Any], int]:
    """Validate a shell command against all active fences for repo_root."""
    root = Path(repo_root).resolve()
    hits, bad = _matching_fences(root, conv_id, hooks_dir, key_file)
    if bad:
        return {"ok": False, "error_code": "FENCE_HMAC_INVALID"}, 2
    if not hits:
        return {"ok": True, "decision": "ALLOW", "note": "FENCE_INACTIVE"}, 0
    return _eval_cmd_against_docs(
        cmd,
        [d for _, d, s in hits if s == "OK"],
        next((s for _, _, s in hits if s != "OK"), "OK"),
        default_root=root,
    )


def _eval_cmd_against_docs(
    cmd: str,
    docs: Sequence[Mapping[str, Any]],
    bad_st: str,
    *,
    root_by_h: Optional[Mapping[str, Path]] = None,
    default_root: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    if bad_st != "OK":
        return {"ok": False, "error_code": bad_st}, 2
    cmd_low = str(cmd or "").lower()
    for doc in docs:
        if any(tok in cmd_low for tok in FORBIDDEN_CMD_TOKENS):
            return {"ok": False, "error_code": "FENCE_CMD_FORBIDDEN"}, 2
        if doc.get("mode") == "readonly" and not is_cmd_safe_ro(
            cmd,
            root=(
                root_by_h.get(str(doc.get("repo_h12") or ""), default_root)
                if root_by_h is not None
                else default_root
            ),
        ):
            return {"ok": False, "error_code": "FENCE_CMD_FORBIDDEN"}, 2
        if doc.get("mode") == "lane_write":
            eff_root = (
                root_by_h.get(str(doc.get("repo_h12") or ""), default_root)
                if root_by_h is not None
                else default_root
            )
            if eff_root is not None and (viol := cmd_lane_write_violation(eff_root, doc, cmd)):
                return {"ok": False, "error_code": viol}, 2
    return {"ok": True, "decision": "ALLOW"}, 0


def revoke_worker_fence(
    repo_root: Path,
    req: Mapping[str, Any],
    *,
    hooks_dir: Optional[Path] = None,
    key_file: str = "",
    require_key_match: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], int]:
    """
    Revoke one fence by exact repo-scoped fence_id under mutex with sovereign key verification.
    """
    if is_worker_caller_env(env):
        return {"ok": False, "error_code": "FENCE_CALLER_DENIED"}, 2
    raw_root = Path(repo_root)
    if has_reparse_chain(raw_root):
        return {"ok": False, "error_code": "FENCE_PATH_ESCAPE"}, 2
    req_fid = str(req.get("fence_id") or "").strip()
    root = raw_root.resolve()
    repo_h = repo_path_hash12(root)
    if not _FENCE_ID_RE.fullmatch(req_fid) or not req_fid.startswith(f"wf_{repo_h}_"):
        return {"ok": False, "error_code": "FENCE_ID_MISMATCH"}, 2
    try:
        load_fence_key(root, key_file, require_explicit=require_key_match)
        eff_hooks = resolve_hooks_dir(hooks_dir)
    except Exception:
        return {"ok": False, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
    fp = eff_hooks / f"{req_fid}.json"
    with FailClosedNamedMutex(f"{HOOKS_MUTEX_PREFIX}{repo_h}", wait_ms=5000):
        if not os.path.lexists(fp):
            return {"ok": True, "removed": False}, 0
        if is_reparse_or_junc(fp):
            return {"ok": False, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
        doc, st = verify_fence_file(fp, root, key_file, require_key_match)
        if st in ("FENCE_HMAC_INVALID", "FENCE_REVOKE_UNAUTHORIZED"):
            return {"ok": False, "error_code": "FENCE_REVOKE_UNAUTHORIZED"}, 2
        if str(doc.get("repo_h12") or "") != repo_h or not hmac.compare_digest(
            req_fid, str(doc.get("fence_id") or "")
        ):
            return {"ok": False, "error_code": "FENCE_ID_MISMATCH"}, 2
        fp.unlink(missing_ok=True)
    return {"ok": True, "removed": True, "fence_id": req_fid}, 0


def status_worker_fence(
    repo_root: Path, *, hooks_dir: Optional[Path] = None, key_file: str = ""
) -> Dict[str, Any]:
    entries, bad = load_active_fences(
        Path(repo_root).resolve(), hooks_dir=hooks_dir, key_file=key_file
    )
    fences = [
        {
            "fence_id": d.get("fence_id", ""),
            "lane_id": d.get("lane_id", ""),
            "mode": d.get("mode", ""),
            "owner_pid": d.get("owner_pid"),
            "status": st,
        }
        for _, d, st in entries
    ]
    return {"ok": not bad, "active": bool(entries), "count": len(entries), "fences": fences}


def _strip_flag_val(tok: str) -> str:
    if tok.startswith("--") and "=" in tok:
        return tok.partition("=")[2]
    if tok.startswith("-") and ":" in tok and not (len(tok) > 2 and tok[1] == ":"):
        return tok.partition(":")[2]
    if tok.startswith("-") and "=" in tok:
        return tok.partition("=")[2]
    return tok


def _should_keep_cmd_tok(clean: str, prev_low: str, base_dir: Path) -> bool:
    if "/" in clean or "\\" in clean or clean.startswith("..") or prev_low in _PATH_NEXT_FLAGS:
        return True
    if clean.startswith("-"):
        return False
    try:
        return os.path.lexists(base_dir / clean)
    except OSError:
        return False


def _extract_token_paths(cmd: str, base_dir: Path) -> List[Path]:
    try:
        toks = shlex.split(cmd, posix=False)
    except ValueError:
        toks = cmd.split()
    out: List[Path] = []
    prev_low = ""
    for raw_t in toks:
        clean = _strip_flag_val(raw_t.strip("\"'")).strip("\"'").lstrip(">")
        bad_ch = (
            not clean or "\x00" in clean or any(ch in clean for ch in (";", "|", "&", "<", ">"))
        )
        if not bad_ch and _should_keep_cmd_tok(clean, prev_low, base_dir):
            p = Path(clean)
            out.append(p if p.is_absolute() else (base_dir / p))
        prev_low = raw_t.strip("\"'").lower()
    return out


def _extract_cmd_paths(cmd: str, base_dir: Path) -> List[Path]:
    raw_hits = [r.strip("\"'") for r in _CMD_PATH_RE.findall(cmd or "")]
    raw_hits.extend(_QUOTED_CMD_PATH_RE.findall(cmd or ""))
    paths: List[Path] = []
    for raw in raw_hits:
        p = Path(raw)
        paths.append(p if p.is_absolute() else (base_dir / p))
    paths.extend(extract_rel_cmd_paths(cmd, base_dir))
    paths.extend(_extract_token_paths(cmd, base_dir))
    return paths


def _add_path_ancestors(roots_by_h: Dict[str, Path], cand: Path) -> None:
    try:
        res = cand.resolve(strict=False)
    except OSError:
        return
    for anc in (res, *res.parents):
        roots_by_h.setdefault(repo_path_hash12(anc), anc)


def _collect_roots_by_h(proj_res: Path, targets: Sequence[str], cmd_deobf: str) -> Dict[str, Path]:
    roots_by_h: Dict[str, Path] = {repo_path_hash12(proj_res): proj_res}
    for t in targets:
        tp = Path(t) if Path(t).is_absolute() else (proj_res / t)
        _add_path_ancestors(roots_by_h, tp)
    if cmd_deobf:
        for cp in _extract_cmd_paths(cmd_deobf, proj_res):
            _add_path_ancestors(roots_by_h, cp)
    return roots_by_h


def _is_conv_bound(doc: Mapping[str, Any], conv_id: str) -> bool:
    return bool(doc.get("conv_id")) and bool(conv_id) and doc.get("conv_id") == conv_id


def _fence_applies_to_target(
    doc: Mapping[str, Any],
    eff_root: Path,
    raw_t: str,
    proj_res: Path,
    proj_h12: str,
    conv_bound: bool,
) -> bool:
    if conv_bound or not str(raw_t or "").strip() or has_unsafe_win_segment(raw_t):
        return True
    tp = Path(raw_t) if Path(raw_t).is_absolute() else (proj_res / raw_t)
    t_res = tp.resolve(strict=False)
    if is_within(t_res, eff_root):
        return True
    db_raw = str(doc.get("dropbox_dir") or "").strip()
    if db_raw and is_within(t_res, Path(db_raw).resolve(strict=False)):
        return True
    is_local = str(doc.get("repo_h12") or "") == proj_h12
    return (
        is_local
        and not Path(raw_t).is_absolute()
        and ".." in str(raw_t).replace("\\", "/").split("/")
    )


def _eval_targets_pretool(
    targets: Sequence[str],
    proj_res: Path,
    proj_h12: str,
    conv_id: str,
    roots_by_h: Mapping[str, Path],
    matched: Sequence[Tuple[Dict[str, Any], str]],
) -> Optional[Dict[str, Any]]:
    for doc, st in matched:
        eff_root = roots_by_h.get(str(doc.get("repo_h12") or ""), proj_res)
        conv_bound = _is_conv_bound(doc, conv_id)
        for t in targets:
            if not _fence_applies_to_target(doc, eff_root, t, proj_res, proj_h12, conv_bound):
                continue
            if st != "OK":
                return {
                    "decision": "deny",
                    "reason_code": st,
                    "reason": f"worker-fence/v1 denied: {st}",
                }
            res, rc = check_single_write(eff_root, doc, t)
            if rc != 0:
                return {
                    "decision": "deny",
                    "reason_code": res["error_code"],
                    "reason": f"worker-fence/v1 denied write: {res['error_code']}",
                }
    return None


def _flush_cmd_seg(segs: List[str], buf: List[str]) -> None:
    seg = "".join(buf).strip()
    if seg:
        segs.append(seg)
    buf.clear()


def _split_cmd_segments(cmd: str) -> List[str]:
    if not cmd.strip() or '\\"' in cmd or "`" in cmd or "$(" in cmd:
        return [cmd]
    segs: List[str] = []
    buf: List[str] = []
    quote = ""
    for ch in cmd:
        if quote:
            buf.append(ch)
            quote = "" if ch == quote else quote
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch in (";", "|", "&", "\n", "\r"):
            _flush_cmd_seg(segs, buf)
        else:
            buf.append(ch)
    if quote:
        return [cmd]
    _flush_cmd_seg(segs, buf)
    return segs or [cmd]


def _extract_cd_target_arg(args: Sequence[str]) -> Optional[str]:
    targets: List[str] = []
    idx = 0
    while idx < len(args):
        tok = args[idx]
        low = tok.lower()
        if low in ("/d", "-path", "-literalpath", "-lp"):
            idx += 1
            continue
        if low.startswith(("-path:", "-literalpath:", "-path=", "-literalpath=")):
            rhs = tok.partition(":")[2] if ":" in tok else tok.partition("=")[2]
            targets.append(rhs.strip("\"'"))
            idx += 1
            continue
        if tok.startswith("-"):
            return None
        targets.append(tok.strip("\"'"))
        idx += 1
    return targets[0] if len(targets) == 1 and targets[0] else None


def _step_cd_dir(seg: str, dir_stack: List[Path]) -> Tuple[bool, bool]:
    """Return (is_pure_cd_seg, is_ambiguous_cd) and update dir_stack on pure cd/Set-Location."""
    try:
        toks = [] if (">" in seg or "<" in seg) else shlex.split(seg, posix=False)
    except ValueError:
        toks = []
    if not toks:
        return False, False
    verb = toks[0].strip("\"'").lower()
    if verb in _POPD_VERBS and len(toks) == 1:
        if len(dir_stack) > 1:
            dir_stack.pop()
        return True, False
    if verb not in _CD_VERBS:
        return False, False
    raw_dir = _extract_cd_target_arg(toks[1:])
    if not raw_dir or any(ch in raw_dir for ch in ("$", "%", "`", "*", "?")):
        return False, True
    nxt = (Path(raw_dir) if Path(raw_dir).is_absolute() else (dir_stack[-1] / raw_dir)).resolve(
        strict=False
    )
    if verb in ("push-location", "pushd"):
        dir_stack.append(nxt)
    else:
        dir_stack[-1] = nxt
    return True, False


def _resolve_rel_tok_in_root(tok: str, cur_dir: Path, eff_root: Path) -> Optional[str]:
    cand = cur_dir / tok
    if has_reparse_chain(cand):
        return None
    res = cand.resolve(strict=False)
    if not is_within(res, eff_root):
        return None
    res_s = str(res)
    return f'"{res_s}"' if " " in res_s else res_s


def _rewrite_rel_toks_for_root(seg: str, cur_dir: Path, eff_root: Path) -> Optional[str]:
    toks = None if (cur_dir == eff_root or has_ctrl_or_meta(seg)) else tokenize_strict_shell(seg)
    if not toks:
        return None
    changed, out = False, []
    for tok in toks:
        is_rel = not tok.startswith("-") and ".." in tok.replace("\\", "/").split("/")
        if not is_rel:
            out.append(f'"{tok}"' if " " in tok else tok)
            continue
        resolved_tok = _resolve_rel_tok_in_root(tok, cur_dir, eff_root)
        if resolved_tok is None:
            return None
        out.append(resolved_tok)
        changed = True
    return " ".join(out) if changed else None


def _is_seg_safe_ro_for_sibling(seg: str, cur_dir: Path, eff_root: Path) -> bool:
    if is_cmd_safe_ro(seg, root=eff_root):
        return True
    rewritten = _rewrite_rel_toks_for_root(seg, cur_dir, eff_root)
    return bool(rewritten and is_cmd_safe_ro(rewritten, root=eff_root))


def _eval_sibling_non_ro_seg(
    seg: str,
    doc: Mapping[str, Any],
    st: str,
    cur_dir: Path,
    eff_root: Path,
    seg_paths: Sequence[Path],
) -> Optional[str]:
    if st != "OK":
        return st
    if doc.get("mode") == "readonly":
        return "FENCE_CMD_FORBIDDEN"
    if doc.get("mode") == "lane_write":
        return cmd_sibling_lane_write_violation(eff_root, doc, seg, cur_dir, seg_paths)
    return "FENCE_CMD_FORBIDDEN"


def _eval_sibling_cmd(
    cmd_deobf: str,
    doc: Mapping[str, Any],
    st: str,
    proj_res: Path,
    eff_root: Path,
) -> Optional[str]:
    if any(tok in str(cmd_deobf or "").lower() for tok in FORBIDDEN_CMD_TOKENS):
        return "FENCE_CMD_FORBIDDEN"
    dir_stack: List[Path] = [proj_res]
    ambiguous_cd = False
    for seg in _split_cmd_segments(cmd_deobf):
        is_cd, dyn_cd = _step_cd_dir(seg, dir_stack)
        if is_cd:
            continue
        if dyn_cd:
            ambiguous_cd = True
        cur_dir = dir_stack[-1]
        seg_paths = _extract_cmd_paths(seg, cur_dir)
        touches = (
            ambiguous_cd
            or is_within(cur_dir, eff_root)
            or any(is_within(p, eff_root) for p in seg_paths)
        )
        if not touches or _is_seg_safe_ro_for_sibling(seg, cur_dir, eff_root):
            continue
        if err_code := _eval_sibling_non_ro_seg(seg, doc, st, cur_dir, eff_root, seg_paths):
            return err_code
    return None


def _partition_matched_fences(
    entries: Sequence[Tuple[Path, Dict[str, Any], str]],
    conv_id: str,
    proj_h12: str,
    roots_by_h: Mapping[str, Path],
) -> Tuple[Optional[str], List[Tuple[Dict[str, Any], str]], List[Tuple[Dict[str, Any], str]]]:
    bound_or_local: List[Tuple[Dict[str, Any], str]] = []
    sibling: List[Tuple[Dict[str, Any], str]] = []
    for _, doc, st in entries:
        if st not in ("OK", "FENCE_EXPIRED"):
            return st, [], []
        if _is_conv_bound(doc, conv_id):
            bound_or_local.append((doc, st))
            continue
        if doc.get("repo_h12") not in roots_by_h or (doc.get("conv_id") and conv_id):
            continue
        if str(doc.get("repo_h12") or "") == proj_h12:
            bound_or_local.append((doc, st))
        else:
            sibling.append((doc, st))
    return None, bound_or_local, sibling


def evaluate_worker_fence_pretool(
    conv_id: str,
    targets: Sequence[str],
    cmd_deobf: str,
    project_root: Path,
    *,
    hooks_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """
    In-band PreToolUse enforcement with cross-repo parallel scoping for targets and shell commands.
    """
    proj_res = Path(project_root).resolve()
    proj_h12 = repo_path_hash12(proj_res)
    entries, bad = load_active_fences(repo_root=None, hooks_dir=hooks_dir, key_root=proj_res)
    if bad:
        return {
            "decision": "deny",
            "reason_code": "FENCE_HMAC_INVALID",
            "reason": "worker-fence/v1 corrupt/reparse marker",
        }
    roots_by_h = _collect_roots_by_h(proj_res, targets, cmd_deobf)
    hard_st, bound_or_local, sibling = _partition_matched_fences(
        entries, conv_id, proj_h12, roots_by_h
    )
    if hard_st is not None:
        return {
            "decision": "deny",
            "reason_code": hard_st,
            "reason": f"worker-fence/v1 denied: {hard_st}",
        }
    if not bound_or_local and not sibling:
        return None
    if (local_bad := next((st for _, st in bound_or_local if st != "OK"), "OK")) != "OK":
        return {
            "decision": "deny",
            "reason_code": local_bad,
            "reason": f"worker-fence/v1 denied: {local_bad}",
        }
    if targets:
        if tgt_den := _eval_targets_pretool(
            targets, proj_res, proj_h12, conv_id, roots_by_h, bound_or_local + sibling
        ):
            return tgt_den
    if cmd_deobf.strip():
        if bound_or_local:
            res_c, rc_c = _eval_cmd_against_docs(
                cmd_deobf,
                [d for d, _ in bound_or_local],
                "OK",
                root_by_h=roots_by_h,
                default_root=proj_res,
            )
            if rc_c != 0:
                return {
                    "decision": "deny",
                    "reason_code": res_c["error_code"],
                    "reason": f"worker-fence/v1 denied cmd: {res_c['error_code']}",
                }
        for doc, st in sibling:
            eff_root = roots_by_h.get(str(doc.get("repo_h12") or ""), proj_res)
            if sib_err := _eval_sibling_cmd(cmd_deobf, doc, st, proj_res, eff_root):
                return {
                    "decision": "deny",
                    "reason_code": sib_err,
                    "reason": f"worker-fence/v1 denied cmd: {sib_err}",
                }
    return None


__all__ = [
    "SCHEMA",
    "check_worker_fence_cmd",
    "check_worker_fence_write",
    "evaluate_worker_fence_pretool",
    "has_active_worker_fence",
    "is_worker_caller_env",
    "issue_worker_fence",
    "revoke_worker_fence",
    "status_worker_fence",
]
