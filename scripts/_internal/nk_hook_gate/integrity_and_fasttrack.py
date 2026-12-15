"""Probe diagnostico, integrity anchor Pentad (5 punti), cache HMAC SessionStart, fast-track e transcript."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from _internal.nk_common.commit_train_store import (
    GENESIS_HASH,
    ensure_commit_train_hmac_key,
    read_commit_train_head,
    sign_commit_train_payload,
    verify_commit_train_chain,
    verify_commit_train_signature,
)
from _internal.nk_common.command_ledger import (
    compute_live_chain_anchor_parts,
    read_last_nonempty_line,
)
from _internal.nk_common.io import is_reparse_entry, no_dup_pairs_hook
from _internal.nk_common.nvme_storage_guards import repo_path_hash12
from _internal.nk_hook_gate import _RETRY_WINERRORS
from _internal.nk_hook_gate.json_io import (
    _extract_first_section,
    _extract_historical_headers,
    _get_hooks_temp_dir,
    _get_hooks_temp_dir_str,
    _is_path_reparse_point,
    _is_path_reparse_str,
    _resolve_conv_id,
    _sha256_file,
    _update_fasttrack_streak,
    _write_json_atomic_safe,
    _write_probe_record,
)
from _internal.nk_hook_gate.path_safety import _resolve_effective_hub_root

_HEX_CHARS = frozenset("0123456789abcdef")
_PLANNER_TAIL_WINDOWS = (262144, 1048576, 4194304)
MAX_SESSION_CACHE_TTL_SEC: float = 900.0
_WATCHED_TREE_DIRS: Tuple[str, ...] = ("scripts", "tests", ".agents", "nk_tracking")
_VOLATILE_NK_TRACKING_SUBDIRS = frozenset(("sessions", "anchor", "reports_and_briefs", "handoff", "manifests"))


def resolve_hooks_config_sha256(root: Path) -> str:
    """Calcola digest deterministico di hooks.json del repository o hash vuoto."""
    entries: Dict[str, str] = {}
    for rel in (".agents/hooks.json", ".agents/plugins/nk-gate/hooks.json"):
        cand = root / rel
        if cand.is_file() and not _is_path_reparse_point(cand):
            entries[rel] = _sha256_file(cand)
    return hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()


def _should_skip_dir_entry(ent: os.DirEntry[str], skip_subdirs: frozenset[str]) -> bool:
    if ent.name == "__pycache__" or ent.name.endswith((".pyc", ".pyo")):
        return True
    return bool(skip_subdirs and ent.name.lower() in skip_subdirs and ent.is_dir(follow_symlinks=False))


def _scan_dir_entries(cur: str, stack: List[str], skip_subdirs: frozenset[str] = frozenset()) -> Tuple[int, int, int]:
    """Scansiona una singola directory escludendo pycache, reparse point e subdirs volatili."""
    count, max_mtime, total_size = 0, -1, 0
    try:
        it_ctx = os.scandir(cur)
    except OSError:
        return 0, -1, 0
    with it_ctx as it:
        for ent in it:
            if _should_skip_dir_entry(ent, skip_subdirs):
                continue
            try:
                st = ent.stat(follow_symlinks=False)
            except OSError:
                continue
            if ent.is_symlink() or bool(getattr(st, "st_file_attributes", 0) & 0x400):
                continue
            max_mtime = max(max_mtime, int(st.st_mtime_ns))
            if ent.is_dir(follow_symlinks=False):
                stack.append(ent.path)
            elif ent.is_file(follow_symlinks=False):
                count += 1
                total_size += int(st.st_size)
    return count, max_mtime, total_size


def _scan_dir_fingerprint(base: Path, *, skip_subdirs: frozenset[str] = frozenset()) -> List[int]:
    """Calcola [file_count, max_mtime_ns, total_size] ricorsivo pure-stdlib escludendo reparse e pycache."""
    if not base.exists() or _is_path_reparse_point(base) or is_reparse_entry(base):
        return [-1, -1, -1]
    try:
        max_mtime = int(os.lstat(str(base)).st_mtime_ns)
    except OSError:
        return [-1, -1, -1]
    root_dir = str(base)
    stack, count, total_size = [root_dir], 0, 0
    while stack:
        cur_dir = stack.pop()
        d_cnt, d_mt, d_sz = _scan_dir_entries(cur_dir, stack, skip_subdirs if cur_dir == root_dir else frozenset())
        count += d_cnt
        total_size += d_sz
        if d_mt > max_mtime:
            max_mtime = d_mt
    return [count, max_mtime, total_size]


def _stat_file_fingerprint(cand: Path) -> List[int]:
    if not cand.is_file() or _is_path_reparse_point(cand) or is_reparse_entry(cand):
        return [-1, -1, -1]
    try:
        st = os.lstat(str(cand))
        return [1, int(st.st_mtime_ns), int(st.st_size)]
    except OSError:
        return [-1, -1, -1]


def collect_watched_tree_mtimes(root: Path) -> Dict[str, List[int]]:
    """Cattura fingerprint [file_count, max_mtime_ns, total_size] delle directory chiave e PATCH_NOTES."""
    out = {
        name: _scan_dir_fingerprint(
            root / name,
            skip_subdirs=_VOLATILE_NK_TRACKING_SUBDIRS if name == "nk_tracking" else frozenset(),
        )
        for name in _WATCHED_TREE_DIRS
    }
    for pn_rel in ("PATCH_NOTES.md", "nk_genome/PATCH_NOTES.md"):
        out[pn_rel] = _stat_file_fingerprint(root / pn_rel)
    return out


def _oracle_lock_sha256(root: Path) -> str:
    cand = root / "nk_tracking" / "oracle_lock.json"
    if not cand.is_file():
        cand = root / "oracle_lock.json"
    return _sha256_file(cand) if cand.is_file() else hashlib.sha256(b"").hexdigest()


def attach_commit_train_anchor_fields(root: Path, snap: Dict[str, Any]) -> Dict[str, Any]:
    """Arricchisce lo snapshot di integrita con head Commit Train (-1 su errore, EX-14) e hooks.json."""
    try:
        head = read_commit_train_head(root, verify_hmac=False)
        seq_val = int(head.get("seq", 0))
        head_hash = str(head.get("last_record_hash") or GENESIS_HASH)
    except Exception:
        seq_val, head_hash = -1, ""
    return {**snap, "commit_train_seq": seq_val, "commit_train_head_hash": head_hash, "hooks_json_sha256": resolve_hooks_config_sha256(root)}


def _read_live_cache_anchor(root: Path) -> Tuple[str, str, Dict[str, List[int]], int, str]:
    live_oracle = _oracle_lock_sha256(root)
    live_hooks = resolve_hooks_config_sha256(root)
    live_mtimes = collect_watched_tree_mtimes(root)
    try:
        live_head = read_commit_train_head(root, verify_hmac=False)
        return live_oracle, live_hooks, live_mtimes, int(live_head.get("seq", 0)), str(live_head.get("last_record_hash") or GENESIS_HASH)
    except Exception:
        return live_oracle, live_hooks, live_mtimes, -1, ""


def _cached_snapshot_matches(
    cached: Dict[str, Any], live_state: Tuple[str, str, Dict[str, List[int]], int, str], eff_ttl: float, eff_now: float,
) -> bool:
    """Verifica coerenza TTL, seq Commit Train, hash config e directory mtime della cache."""
    age = eff_now - float(cached.get("cached_at", -1.0))
    live_oracle, live_hooks, live_mtimes, live_seq, live_hash = live_state
    return (
        0.0 <= age <= eff_ttl
        and live_seq >= 0
        and cached.get("oracle_lock_sha256") == live_oracle
        and cached.get("hooks_json_sha256") == live_hooks
        and int(cached.get("commit_train_seq", -2)) == live_seq
        and cached.get("commit_train_head_hash") == live_hash
        and cached.get("dir_mtimes") == live_mtimes
    )


def _read_text_win32_retry(path: Path) -> str:
    """Legge testo UTF-8 con retry limitato su WinError transitori (AV/Defender)."""
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16, 0.32):
        try:
            return path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            if getattr(exc, "winerror", None) not in _RETRY_WINERRORS:
                raise
            time.sleep(delay)
    return path.read_text(encoding="utf-8-sig")


def _try_load_cached_snapshot(
    cache_file: Path, key_bytes: bytes, eff_ttl: float, eff_now: float,
    live_state: Tuple[str, str, Dict[str, List[int]], int, str],
) -> Optional[Dict[str, Any]]:
    if not cache_file.is_file() or _is_path_reparse_point(cache_file) or is_reparse_entry(cache_file):
        return None
    try:
        cached = json.loads(_read_text_win32_retry(cache_file))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(cached, dict) or not verify_commit_train_signature(cached, key_bytes):
        return None
    snap = cached.get("snapshot")
    if isinstance(snap, dict) and _cached_snapshot_matches(cached, live_state, eff_ttl, eff_now):
        return dict(snap)
    return None


def compute_or_load_session_start_snapshot(
    root: Path, compute_fn: Callable[[], Dict[str, Any]], *, ttl_sec: float = MAX_SESSION_CACHE_TTL_SEC,
    key_path: Optional[Union[str, Path]] = None, now_ts: Optional[float] = None,
) -> Tuple[Dict[str, Any], bool]:
    """Carica cache SessionStart firmata HMAC se fresca e coerente, altrimenti ricalcola (EX-14 seq>=0)."""
    eff_ttl = min(max(1.0, float(ttl_sec)), MAX_SESSION_CACHE_TTL_SEC)
    eff_now = time.time() if now_ts is None else float(now_ts)
    cache_file = _get_hooks_temp_dir() / f"session_start_cache_{repo_path_hash12(root)}.json"
    key_bytes = ensure_commit_train_hmac_key(key_path).read_bytes().strip()
    live_state = _read_live_cache_anchor(root)
    if (hit := _try_load_cached_snapshot(cache_file, key_bytes, eff_ttl, eff_now, live_state)) is not None:
        return hit, True
    fresh = attach_commit_train_anchor_fields(root, compute_fn())
    seq_i = int(fresh.get("commit_train_seq", -1))
    if seq_i >= 0 and live_state[3] >= 0:
        record: Dict[str, Any] = {
            "cached_at": eff_now, "oracle_lock_sha256": live_state[0], "hooks_json_sha256": live_state[1],
            "commit_train_seq": seq_i,
            "commit_train_head_hash": str(fresh.get("commit_train_head_hash") or GENESIS_HASH),
            "dir_mtimes": live_state[2], "snapshot": fresh,
        }
        record["hmac_sha256"] = sign_commit_train_payload(record, key_bytes)
        _write_json_atomic_safe(cache_file, record)
    return fresh, False


def _hooks_touched_in_range(entries: List[Dict[str, Any]], saved_seq: int, head_seq: int) -> bool:
    for entry in entries:
        if saved_seq < int(entry.get("seq", 0)) <= head_seq:
            for rel_f in list(entry.get("committed_files", ())) + list(entry.get("deleted_files", ())):
                if str(rel_f).replace("\\", "/").lower() in (".agents/hooks.json", ".agents/plugins/nk-gate/hooks.json"):
                    return True
    return False


def _check_chain_and_latest_anchor(
    entries: List[Dict[str, Any]], saved_snap: Dict[str, Any], current_snap: Dict[str, Any],
) -> Optional[str]:
    raw_saved_seq = saved_snap.get("commit_train_seq", 0)
    if isinstance(raw_saved_seq, bool) or not isinstance(raw_saved_seq, int) or raw_saved_seq < 0:
        return f"invalid saved commit_train_seq: {raw_saved_seq!r}"
    saved_seq = raw_saved_seq
    head_seq = int(entries[-1]["seq"])
    if head_seq <= saved_seq:
        return f"commit_train seq did not advance ({head_seq} <= {saved_seq})"
    if saved_seq > len(entries):
        return "saved commit_train_head_hash mismatch"
    saved_hash = str(saved_snap.get("commit_train_head_hash") or GENESIS_HASH).lower()
    expected_base = GENESIS_HASH if saved_seq == 0 else str(entries[saved_seq - 1]["record_hash"]).lower()
    if not hmac.compare_digest(saved_hash, expected_base):
        return "saved commit_train_head_hash mismatch"
    latest = entries[-1]
    lat_m = str(latest.get("staging_manifest_sha256") or "").lower()
    lat_a = str(latest.get("chain_anchor_sha256") or "").lower()
    live_a = str(current_snap.get("chain_anchor_sha256") or "").lower()
    if len(lat_m) != 64 or len(lat_a) != 64 or not hmac.compare_digest(lat_a, live_a):
        return "chain_anchor_sha256 does not match latest verified commit"
    return None


def verify_valid_advanced_anchor(
    root: Path, saved_snap: Dict[str, Any], current_snap: Dict[str, Any], *,
    oracle_lock_violations: List[str], history_violations: List[str], key_path: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Verifica 5 punti crittografici per accettare avanzamenti 2PC di altre lane."""
    if oracle_lock_violations or history_violations:
        return False, "VIOLATION", {"reason": "oracle_lock or history violations non-empty"}
    ok_chain, entries, chain_errs = verify_commit_train_chain(root, key_path=key_path)
    if not ok_chain or not entries:
        return False, "VIOLATION", {"reason": f"commit_train chain invalid or empty: {chain_errs}"}
    if (err := _check_chain_and_latest_anchor(entries, saved_snap, current_snap)) is not None:
        return False, "VIOLATION", {"reason": err}
    saved_seq, head_seq = int(saved_snap.get("commit_train_seq", 0)), int(entries[-1]["seq"])
    saved_hooks = str(saved_snap.get("hooks_json_sha256") or "").lower()
    live_hooks = str(current_snap.get("hooks_json_sha256") or resolve_hooks_config_sha256(root)).lower()
    if len(saved_hooks) != 64 or len(live_hooks) != 64:
        return False, "VIOLATION", {"reason": "missing hooks_json_sha256 anchor"}
    if not hmac.compare_digest(saved_hooks, live_hooks) and not _hooks_touched_in_range(entries, saved_seq, head_seq):
        return False, "VIOLATION", {"reason": "hooks.json changed out-of-band without commit_train entry"}
    return True, "VALID_ADVANCED", {"advanced_from_seq": saved_seq, "advanced_to_seq": head_seq, "commit_train_head_hash": str(entries[-1]["record_hash"])}


def _is_valid_sha256_hex(val: str) -> bool:
    return len(val) == 64 and all(c in _HEX_CHARS for c in val)


def _is_contained_path(cand: Path, base: Path) -> bool:
    return cand == base or base in cand.parents


def _has_reparse_chain_rel(base: Path, rel_str: str) -> bool:
    """Verifica l'assenza di symlink/junction lungo i segmenti relativi prima di resolve()."""
    if os.path.isabs(rel_str):
        return _is_path_reparse_point(Path(rel_str))
    cur = base
    for part in Path(rel_str).parts:
        if part in ("", "."):
            continue
        cur = cur.parent if part == ".." else (cur / part)
        if _is_path_reparse_point(cur):
            return True
    return False


def _handle_probe(conv_id: str, event: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return _write_probe_record(conv_id, event, payload)


def _resolve_lock_target(rel_str: str, tests_base: Path, root_canon: Path) -> Tuple[Optional[Path], Optional[str]]:
    if _has_reparse_chain_rel(tests_base, rel_str) or _has_reparse_chain_rel(root_canon, rel_str):
        return None, f"oracle_lock reparse point blocked: {rel_str}"
    cand_tests, cand_root = (tests_base / rel_str).resolve(), (root_canon / rel_str).resolve()
    in_tests, in_root = _is_contained_path(cand_tests, root_canon), _is_contained_path(cand_root, root_canon)
    if in_tests and cand_tests.is_file() and not _is_path_reparse_point(cand_tests):
        return cand_tests, None
    if in_root and cand_root.is_file() and not _is_path_reparse_point(cand_root):
        return cand_root, None
    if (not in_tests and not in_root) or (not in_root and (cand_root.exists() or os.path.isabs(rel_str))):
        return None, f"oracle_lock path escape blocked: {rel_str}"
    return None, f"oracle_lock missing target: {rel_str}"


def _verify_single_oracle_entry(rel_str: str, expected_sha: Any, tests_base: Path, root_canon: Path) -> Tuple[Optional[str], Optional[str]]:
    target, err = _resolve_lock_target(rel_str, tests_base, root_canon)
    if target is None:
        return None, err
    exp_str = str(expected_sha).lower()
    if not _is_valid_sha256_hex(exp_str):
        return None, f"oracle_lock invalid SHA-256 entry: {rel_str}"
    lf_bytes = target.read_bytes().replace(b"\r\n", b"\n")
    if exp_str not in (hashlib.sha256(lf_bytes).hexdigest(), hashlib.sha256(lf_bytes.replace(b"\n", b"\r\n")).hexdigest()):
        return None, f"oracle_lock SHA-256 mismatch: {rel_str}"
    return str(expected_sha), None


def _verify_combined_oracle_sha(lock_data: Dict[str, Any], cur_effective: Dict[str, str], raw_files: Dict[str, Any], had_err: bool) -> Optional[str]:
    if had_err or len(cur_effective) != len(raw_files):
        return None
    saved_combined = str(lock_data.get("combined_sha256", "")).lower()
    if not _is_valid_sha256_hex(saved_combined):
        return "oracle_lock missing or invalid combined_sha256"
    if hashlib.sha256(json.dumps(cur_effective, sort_keys=True).encode("utf-8")).hexdigest() != saved_combined:
        return "oracle_lock combined_sha256 mismatch"
    return None


def _verify_oracle_lock_files(root: Path, oracle_lock_file: Path) -> List[str]:
    if not oracle_lock_file.is_file():
        return []
    if _is_path_reparse_point(oracle_lock_file):
        return ["oracle_lock.json is a reparse point"]
    try:
        lock_data = json.loads(oracle_lock_file.read_text(encoding="utf-8"), object_pairs_hook=no_dup_pairs_hook)
    except Exception:
        return ["Invalid JSON in oracle_lock.json"]
    if not isinstance(lock_data, dict):
        return ["Invalid root object in oracle_lock.json"]
    raw_files = lock_data.get("files")
    if not isinstance(raw_files, dict) or not raw_files:
        return ["oracle_lock missing or empty files mapping"]

    root_canon, tests_base = root.resolve(), (root.resolve() / "tests").resolve()
    violations: List[str] = []
    cur_effective: Dict[str, str] = {}
    for rel_key, expected_sha in raw_files.items():
        rel_str = str(rel_key)
        valid_sha, err = _verify_single_oracle_entry(rel_str, expected_sha, tests_base, root_canon)
        if err is not None:
            violations.append(err)
        elif valid_sha is not None:
            cur_effective[rel_str] = valid_sha
    if comb_err := _verify_combined_oracle_sha(lock_data, cur_effective, raw_files, bool(violations)):
        violations.append(comb_err)
    return violations


def _read_last_telemetry_line(telemetry_file: Path) -> str:
    return read_last_nonempty_line(telemetry_file)


def _collect_live_integrity_state(root: Path) -> Tuple[Dict[str, str], Dict[str, Dict[str, Any]], Path, str, str, str, str, str]:
    tracking_dir = root / "nk_tracking"
    checkpoints: Dict[str, str] = {}
    if tracking_dir.exists():
        for cp in sorted(tracking_dir.rglob("checkpoint_*.json")):
            if cp.is_file():
                checkpoints[cp.relative_to(root).as_posix()] = _sha256_file(cp)
    patch_info: Dict[str, Dict[str, Any]] = {}
    for pc in (root / "PATCH_NOTES.md", root / "nk_genome" / "PATCH_NOTES.md"):
        if pc.is_file():
            txt = pc.read_text(encoding="utf-8", errors="replace")
            patch_info[pc.relative_to(root).as_posix()] = {"sha256": _sha256_file(pc), "first_section": _extract_first_section(txt), "historical_headers": _extract_historical_headers(txt)}
    oracle_lock_file, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor = compute_live_chain_anchor_parts(root)
    return checkpoints, patch_info, oracle_lock_file, oracle_sha, tests_sha, scripts_sha, agents_sha, chain_anchor


def _handle_integrity(
    conv_id: str, project_root: Path, init_mode: bool, check_mode: bool, *, use_start_cache: bool = False,
) -> Tuple[Dict[str, Any], int]:
    """Salva con --init o verifica SHA-256 supportando VALID_ADVANCED e cache SessionStart HMAC."""
    state_file = _get_hooks_temp_dir() / f"{conv_id}_integrity.json"
    root = _resolve_effective_hub_root(project_root)

    def _build_snap() -> Dict[str, Any]:
        cps, pinfo, _ol_p, ol_s, ts_s, sc_s, ag_s, anc_s = _collect_live_integrity_state(root)
        return attach_commit_train_anchor_fields(root, {
            "root": root.as_posix(), "checkpoints": cps, "patch_notes": pinfo,
            "oracle_lock_sha256": ol_s, "tests_manifest_sha256": ts_s,
            "scripts_manifest_sha256": sc_s, "agents_manifest_sha256": ag_s, "chain_anchor_sha256": anc_s,
        })

    if init_mode and not check_mode:
        snap, _hit = compute_or_load_session_start_snapshot(root, _build_snap) if use_start_cache else (_build_snap(), False)
        _write_json_atomic_safe(state_file, snap)
        return {
            "status": "INITIALIZED", "passed": True, "cache_hit": bool(_hit),
            "checkpoints_count": len(snap["checkpoints"]),
            "oracle_lock_sha256": snap["oracle_lock_sha256"], "tests_manifest_sha256": snap["tests_manifest_sha256"],
            "scripts_manifest_sha256": snap["scripts_manifest_sha256"], "agents_manifest_sha256": snap["agents_manifest_sha256"],
            "chain_anchor_sha256": snap["chain_anchor_sha256"],
        }, 0

    if not state_file.exists():
        return {"status": "UNINITIALIZED", "passed": False, "violations": ["Missing integrity snapshot"]}, 1
    try:
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            return {"status": "CORRUPTED_SNAPSHOT", "passed": False, "violations": ["Corrupted integrity snapshot"]}, 1
    except Exception:
        return {"status": "CORRUPTED_SNAPSHOT", "passed": False, "violations": ["Corrupted integrity snapshot"]}, 1

    cps, pinfo, ol_file, ol_s, ts_s, sc_s, ag_s, anc_s = _collect_live_integrity_state(root)
    cur_snap = attach_commit_train_anchor_fields(root, {
        "root": root.as_posix(), "checkpoints": cps, "patch_notes": pinfo, "oracle_lock_sha256": ol_s,
        "tests_manifest_sha256": ts_s, "scripts_manifest_sha256": sc_s,
        "agents_manifest_sha256": ag_s, "chain_anchor_sha256": anc_s,
    })
    history_violations: List[str] = []
    for rel_cp, old_sha in saved.get("checkpoints", {}).items():
        if (cur_sha := cps.get(rel_cp)) is None:
            history_violations.append(f"Deleted historical checkpoint: {rel_cp}")
        elif cur_sha != old_sha:
            history_violations.append(f"Tampered historical checkpoint: {rel_cp}")
    for rel_pn, old_meta in saved.get("patch_notes", {}).items():
        pn_file = root / rel_pn
        if not pn_file.is_file():
            history_violations.append(f"Deleted PATCH_NOTES file: {rel_pn}")
            continue
        cur_txt = pn_file.read_text(encoding="utf-8", errors="replace")
        norm_cur = "\n".join(ln.strip() for ln in cur_txt.splitlines() if ln.strip())
        req_sec = old_meta.get("first_section", "")
        cur_headers = set(_extract_historical_headers(cur_txt))
        if (req_sec and req_sec not in cur_txt and req_sec not in norm_cur) or any(h not in cur_headers for h in old_meta.get("historical_headers", [])):
            history_violations.append(f"Destructive overwrite of history in {rel_pn}")

    violations, drift_detected = list(history_violations), False
    for key, label in (("oracle_lock_sha256", "Tampered or deleted oracle_lock.json"), ("tests_manifest_sha256", "Tampered tests/ manifest SHA-256"), ("scripts_manifest_sha256", "Tampered scripts/ manifest SHA-256"), ("agents_manifest_sha256", "Tampered .agents/ manifest SHA-256")):
        if key not in saved or cur_snap[key] != saved.get(key):
            violations.append(label)
            drift_detected = True
    ol_lock_viols = _verify_oracle_lock_files(root, ol_file)
    violations.extend(ol_lock_viols)
    saved_anchor = saved.get("chain_anchor_sha256")
    if (not isinstance(saved_anchor, str) or not saved_anchor or saved_anchor != anc_s) and not drift_detected:
        violations.append("Tampered chain_anchor_sha256 or telemetry anchor")

    if violations:
        adv_ok, adv_status, adv_meta = verify_valid_advanced_anchor(root, saved, cur_snap, oracle_lock_violations=ol_lock_viols, history_violations=history_violations)
        if adv_ok:
            _write_json_atomic_safe(state_file, cur_snap)
            return {"status": adv_status, "passed": True, "violations": [], **adv_meta, "oracle_lock_sha256": ol_s, "tests_manifest_sha256": ts_s, "scripts_manifest_sha256": sc_s, "agents_manifest_sha256": ag_s, "chain_anchor_sha256": anc_s}, 0

    passed = len(violations) == 0
    return {"status": "VALID" if passed else "VIOLATION", "passed": passed, "violations": violations, "oracle_lock_sha256": ol_s, "tests_manifest_sha256": ts_s, "scripts_manifest_sha256": sc_s, "agents_manifest_sha256": ag_s, "chain_anchor_sha256": anc_s}, (0 if passed else 1)


def _handle_fasttrack(conv_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return _update_fasttrack_streak(conv_id, payload)


def _planner_content_from_line(raw: str) -> str:
    if not raw.strip():
        return ""
    try:
        rec = json.loads(raw)
    except Exception:
        return ""
    if not isinstance(rec, dict):
        return ""
    rec_type = str(rec.get("type") or "").upper()
    src = str(rec.get("source") or rec_type or rec.get("role") or "").upper()
    if (rec_type == "GENERIC" and src == "MODEL") or src not in ("PLANNER_RESPONSE", "ASSISTANT", "MODEL"):
        return ""
    content = str(rec.get("content") or rec.get("message") or rec.get("response") or "")
    return content if content.strip() else ""


def _scan_lines_for_planner(lines: List[str]) -> str:
    for raw in reversed(lines):
        if msg := _planner_content_from_line(raw):
            return msg
    return ""


def _read_planner_window_lines(transcript_path: Path, offset: int) -> Optional[List[str]]:
    try:
        with open(transcript_path, "rb") as tf:
            if offset > 0:
                tf.seek(offset, os.SEEK_SET)
            lines = tf.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    return lines[1:] if (offset > 0 and lines) else lines


def _extract_last_planner_message(transcript_path: Path) -> str:
    if not transcript_path.is_file():
        return ""
    try:
        fsize = transcript_path.stat().st_size
    except OSError:
        return ""
    if fsize <= 0:
        return ""
    for win in (*_PLANNER_TAIL_WINDOWS, fsize):
        offset = max(0, fsize - win)
        if (lines := _read_planner_window_lines(transcript_path, offset)) is None:
            return ""
        if msg := _scan_lines_for_planner(lines):
            return msg
        if offset == 0:
            break
    return ""


def _record_hard_deny_event(conv_id: str, tool_name: str, reason: str, reason_code: str, cmd_snippet: str) -> None:
    """Appende atomicamente un evento hard-deny in %TEMP%/nk_hooks/hard_denies_<conv_id>.jsonl."""
    try:
        safe_cid, hooks_dir = _resolve_conv_id(conv_id, {}), _get_hooks_temp_dir_str()
        if not hooks_dir or _is_path_reparse_str(hooks_dir):
            return
        log_path = os.path.join(hooks_dir, f"hard_denies_{safe_cid}.jsonl")
        if os.path.exists(log_path) and _is_path_reparse_str(log_path):
            return
        payload = {"timestamp": time.time(), "tool": str(tool_name or "run_command"), "reason_code": str(reason_code), "reason": str(reason), "command_snippet": str(cmd_snippet or "")[:240]}
        line_bytes = (json.dumps(payload, ensure_ascii=True) + "\n").encode("utf-8")
        for attempt, delay in enumerate((0.01, 0.02, 0.04, 0.08, 0.16)):
            try:
                fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    os.write(fd, line_bytes)
                finally:
                    os.close(fd)
                return
            except OSError as exc:
                if getattr(exc, "winerror", None) in _RETRY_WINERRORS and attempt < 4:
                    time.sleep(delay)
                    continue
                return
    except Exception:
        return
