# [ROLE]: Pure-stdlib schema ops, CAS/session helpers, NoveltyGate, and conservation checks.
"""Helper puri di supporto a schemas.py: chiave HMAC, CAS, validazione stato, NoveltyGate e ops."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import math as _math
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple


def write_new_key_exclusive(
    resolved: Path, secret_bytes: bytes, atomic_fn: Any, exc_cls: Any
) -> bytes:
    resolved.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(resolved), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, secret_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)
        return secret_bytes
    except FileExistsError:
        if not (raw := resolved.read_bytes().strip()):
            raise exc_cls(f"Chiave HMAC Tensor-RSI vuota: {resolved}")
        return raw
    except OSError as exc:
        ok, err = atomic_fn(resolved, secret_bytes, ensure_parent=True, fsync_data=True)
        if not ok:
            raise exc_cls(
                f"Impossibile creare chiave HMAC esterna ({resolved}): {err or exc}"
            ) from exc
        return secret_bytes


def check_state_cas(
    state_path: Path,
    step_seq: int,
    sid: str,
    expected_sha: Optional[str],
    strict_loads: Any,
    exc_cls: Any,
) -> None:
    if expected_sha is not None:
        if not state_path.is_file():
            raise exc_cls(f"TICKET_CAS_CONFLICT: stato assente per {sid}.")
        cur = strict_loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(cur, dict) or not hmac.compare_digest(
            str(cur.get("active_ticket_sha256", "")), str(expected_sha)
        ):
            raise exc_cls("TICKET_CAS_CONFLICT: stato sessione modificato concorrentemente.")
    elif step_seq == 1 and state_path.is_file():
        cur = strict_loads(state_path.read_text(encoding="utf-8"))
        if isinstance(cur, dict) and not cur.get("closed"):
            raise exc_cls(f"ACTIVE_SESSION_CONFLICT: sessione {sid!r} gia attiva.")


def validate_session_record(
    state_path: Path,
    ticket: Any,
    raw_sha: str,
    allow_closed: bool,
    allow_exp_closed: bool,
    eff_now: int,
    strict_loads: Any,
    exc_cls: Any,
) -> Dict[str, Any]:
    if not state_path.is_file():
        raise exc_cls(f"Stato sessione assente per {ticket.session_id}.")
    state = strict_loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or (state.get("closed") and not allow_closed):
        raise exc_cls("Sessione Tensor-RSI chiusa o stato corrotto.")
    if (
        allow_exp_closed
        and (eff_now - ticket.issued_at > ticket.ttl_seconds)
        and not state.get("closed")
    ):
        raise exc_cls("State-Ticket fuori finestra temporale (TTL).")
    if int(state.get("active_step_seq", -1)) != ticket.step_seq or not hmac.compare_digest(
        str(state.get("active_ticket_sha256", "")), raw_sha
    ):
        raise exc_cls("TICKET_REPLAY_DETECTED: step_seq o ticket_sha256 non attivo.")
    if (
        state.get("baseline_state_sha256") != ticket.baseline_state_sha256
        or state.get("policy_cell_hash") != ticket.policy_cell_hash
    ):
        raise exc_cls("Baseline SHA-256 o PolicyCell alterati tra i turni.")
    return state


def parse_verified_active_file(
    active_path: Path,
    key_path: Any,
    allow_expired: bool,
    verify_fn: Any,
    unlink_fn: Any,
    strict_loads: Any,
    exc_cls: Any,
) -> Optional[Dict[str, Any]]:
    try:
        payload = strict_loads(active_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise exc_cls(
            f"ACTIVE_SESSION_CONFLICT: ACTIVE.json illeggibile o corrotto ({exc})."
        ) from exc
    if not isinstance(payload, dict):
        raise exc_cls("ACTIVE_SESSION_CONFLICT: ACTIVE.json deve contenere un oggetto JSON.")
    verify_fn(payload, key_path)
    if (
        not allow_expired
        and int(time.time()) > int(payload["expires_at"])
        and payload.get("accepted") is False
    ):
        unlink_fn(active_path, raise_on_error=False)
        return None
    return payload


def next_ledger_prev_hash(ledger_p: Path, read_last_fn: Any, exc_cls: Any) -> str:
    if not (ledger_p.is_file() and ledger_p.stat().st_size > 0):
        return "0" * 64
    last = read_last_fn(ledger_p)
    if not isinstance(last, dict) or not str(last.get("record_hash", "")).strip():
        raise exc_cls("LEDGER_CHAIN_CORRUPT: coda tensor_rsi_ledger.jsonl invalida.")
    return str(last["record_hash"])


def validate_segment_id(session_id: str, candidate_id: str, id_re: Any) -> Tuple[str, str]:
    c_sid, c_cid = str(session_id or "").strip(), str(candidate_id or "").strip()
    for seg in (c_sid, c_cid):
        if seg in ("", ".", "..") or seg.endswith(".") or ".." in seg or not id_re.fullmatch(seg):
            raise ValueError(
                f"Identificativo session/candidate non valido: {session_id!r}/{candidate_id!r}"
            )
    return c_sid, c_cid


def _ensure_safe_subdir(sub: Path, dn: str, reparse_fn: Any) -> bool:
    if reparse_fn(sub):
        raise ValueError(f"Sottodirectory candidato symlink/reparse vietata: {sub}")
    return dn != "__pycache__"


def scan_cand_tree(
    cand_dir: Path, ignored_suffixes: Tuple[str, ...], reparse_fn: Any, val_rel_fn: Any
) -> Dict[str, bytes]:
    payloads: Dict[str, bytes] = {}
    for dp, dns, fns in os.walk(cand_dir, followlinks=False):
        dp_p = Path(dp)
        if "__pycache__" in dp_p.parts:
            dns[:] = []
            continue
        dns[:] = [dn for dn in sorted(dns) if _ensure_safe_subdir(dp_p / dn, dn, reparse_fn)]
        for fn in sorted(fns):
            fp = dp_p / fn
            if reparse_fn(fp):
                raise ValueError(f"File candidato symlink/reparse vietato: {fp}")
            if fp.suffix.lower() not in ignored_suffixes:
                payloads[val_rel_fn(fp.relative_to(cand_dir).as_posix())] = fp.read_bytes()
    return payloads


def acs_spike_match(
    cur_tok: int, prev_tok: int, steps: int, acs: Dict[str, Any], fg_data: Dict[str, Any]
) -> bool:
    epoch, z3_pre, z3_post = (
        int(fg_data.get("compaction_epoch", 0)),
        int(fg_data.get("z3_pre_epoch", -1)),
        int(fg_data.get("z3_post_epoch", -1)),
    )
    if (z3_pre >= 0 and z3_pre == epoch) or (z3_post >= 0 and z3_post == epoch):
        return True
    last_vel, direct_vel = (
        max(0, int(fg_data.get("last_velocity_delta", 0))),
        (max(0, cur_tok - prev_tok) if prev_tok > 0 else 0),
    )
    jump = int(acs.get("velocity_jump", acs.get("vel_delta", 60_000)))
    v_floor = int(acs.get("velocity_floor", acs.get("vel_cur", 375_000)))
    s_floor = int(acs.get("velocity_step_floor", acs.get("vel_steps", 185)))
    return (cur_tok >= v_floor or steps >= s_floor) and (last_vel >= jump or direct_vel >= jump)


def resolve_fg_numbers(
    tok_ov: Optional[int], stp_ov: Optional[int], fg_data: Dict[str, Any]
) -> Tuple[int, int, int]:
    cur_tok = max(0, int(tok_ov if tok_ov is not None else fg_data.get("last_actual_tokens", 0)))
    prev_tok = int(fg_data.get("prev_actual_tokens", 0)) if tok_ov is None else 0
    steps = max(
        0,
        int(
            stp_ov
            if stp_ov is not None
            else (fg_data.get("steps") or fg_data.get("fallback_steps", 0))
        ),
    )
    return cur_tok, prev_tok, steps


def select_cell_ops(
    zone: str, intent: str, track: str, file_count: int, track_ops: Tuple[str, ...]
) -> Tuple[str, ...]:
    if zone == "Z3" or intent == "AUDIT_RO":
        return ()
    if track == "DOC_TRACK":
        return ("OP_DOC_ALIGN",) if (not track_ops or "OP_DOC_ALIGN" in track_ops) else ()
    if zone in ("Z1", "Z2") or file_count >= 3:
        preferred = ("ISOLATED_SUBAGENT_SLICE", "SURGICAL_LOCAL_PATCH", "TEST_PORTFOLIO_OPTIMIZE")
        return tuple(o for o in preferred if not track_ops or o in track_ops)
    return track_ops or (
        "SURGICAL_LOCAL_PATCH",
        "DECOMPOSITION_HELPER_EXTRACT",
        "TEST_PORTFOLIO_OPTIMIZE",
        "ISOLATED_SUBAGENT_SLICE",
    )


def evaluate_tier1_pairs(
    base_pairs: Tuple[Tuple[str, float], ...], curr_pairs: Tuple[Tuple[str, float], ...]
) -> Tuple[List[str], bool]:
    regressions, improved = [], False
    for (name, b_val), (_, c_val) in zip(base_pairs, curr_pairs):
        if not (_math.isfinite(b_val) and _math.isfinite(c_val)):
            regressions.append(f"{name}:non_finite")
        elif c_val + 1e-12 < b_val:
            regressions.append(f"{name}:{b_val:.4f}->{c_val:.4f}")
        elif c_val > b_val + 1e-12:
            improved = True
    return regressions, improved


class NoveltyGate:
    """Filtro hash strutturale AST per evitare iterazioni duplicate in RSI."""

    def __init__(self, initial_hashes: Optional[Any] = None) -> None:
        self._seen: set[str] = set(initial_hashes or ())

    def fingerprint(self, files_map: Dict[str, str]) -> str:
        parts = []
        for k, txt in sorted(files_map.items()):
            try:
                digest = (
                    hashlib.sha256(
                        ast.dump(ast.parse(txt), include_attributes=False).encode("utf-8")
                    ).hexdigest()
                    if (k.endswith(".py") or not k)
                    else hashlib.sha256(txt.replace("\r\n", "\n").encode("utf-8")).hexdigest()
                )
            except SyntaxError:
                digest = hashlib.sha256(txt.replace("\r\n", "\n").encode("utf-8")).hexdigest()
            parts.append(f"{k}:{digest}")
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

    def is_novel(self, files_map: Dict[str, str], *, register: bool = True) -> Tuple[bool, str]:
        fp = self.fingerprint(files_map)
        if fp in self._seen:
            return False, fp
        if register:
            self._seen.add(fp)
        return True, fp


def _read_fastguard_for_policy(conversation_id: Optional[str]) -> Dict[str, Any]:
    from _internal.nk_common.io import is_reparse_entry
    from _internal.nk_common.paths import get_hooks_temp_dir_common

    raw_cid = str(conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not raw_cid or len(raw_cid) > 64 or not all(ch.isalnum() or ch in "_-" for ch in raw_cid):
        return {}
    fg_p = get_hooks_temp_dir_common(create=False) / f"fastguard_{raw_cid}.json"
    if not fg_p.is_file() or is_reparse_entry(fg_p):
        return {}
    try:
        parsed = json.loads(fg_p.read_text(encoding="utf-8-sig"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def select_prior_signature(
    *,
    sast_critical: int = 0,
    tests_failed: int = 0,
    cc_or_loc_issue: bool = False,
    k_mut: float = 1.0,
    c_branch: float = 1.0,
    acs_zone: Literal["Z0", "Z1", "Z2", "Z3"] = "Z0",
    file_count: int = 1,
    is_doc_track: bool = False,
) -> str:
    if is_doc_track:
        return "doc_track"
    if acs_zone in ("Z1", "Z2") or file_count >= 3:
        return "high_context_or_multifile"
    if sast_critical > 0 or tests_failed > 0:
        return "sast_or_test_local"
    if cc_or_loc_issue:
        return "complexity_or_loc"
    return "coverage_or_mutation" if (k_mut < 0.85 or c_branch < 0.82) else "sast_or_test_local"


def check_conservation_invariants(
    base_counts: Dict[str, int], curr_counts: Dict[str, int], *, approved_reduction: bool = False
) -> Tuple[bool, Tuple[str, ...]]:
    if approved_reduction:
        return True, ()
    comp_ok = (
        "contracts_covered" in curr_counts
        and int(curr_counts.get("contracts_covered", 0))
        >= int(base_counts.get("contracts_covered", 0))
        and int(curr_counts.get("tests_total", 0)) >= 35
    )
    keys: Tuple[str, ...] = (
        ("doc_link_count", "skill_count")
        if comp_ok
        else ("tests_total", "assert_count", "doc_link_count", "skill_count")
    )
    dropped = [
        f"{k}:{base_counts.get(k, 0)}->{curr_counts.get(k, 0)}"
        for k in keys
        if int(curr_counts.get(k, 0)) < int(base_counts.get(k, 0))
    ]
    return (not dropped), tuple(dropped)


__all__ = [
    "NoveltyGate",
    "_ensure_safe_subdir",
    "_read_fastguard_for_policy",
    "acs_spike_match",
    "check_conservation_invariants",
    "check_state_cas",
    "evaluate_tier1_pairs",
    "next_ledger_prev_hash",
    "parse_verified_active_file",
    "resolve_fg_numbers",
    "scan_cand_tree",
    "select_cell_ops",
    "select_prior_signature",
    "validate_segment_id",
    "validate_session_record",
    "write_new_key_exclusive",
]
