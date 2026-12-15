# -*- coding: utf-8 -*-
"""Stato firmato HMAC-SHA256 dell'albero R3_SWARM/R4_TEAMWORK, TTL e helper pure-stdlib MCP/sovereign."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union
from urllib.parse import unquote

from _internal.nk_common import NK_LOCK_FILENAMES
from _internal.nk_common.host_adapter import HOST_TRANSCRIPT_FILENAME
from _internal.nk_common.io import atomic_write_json, canonical_json_bytes, is_reparse_entry, is_valid_sha256_hex, no_dup_pairs_hook, win_long_path
from _internal.nk_common.lane_registry import verify_lane_access
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex, repo_path_hash12
from _internal.nk_common.paths import get_hooks_temp_dir_common
from _internal.nk_common.session_grant_store import verify_l0_gate_hmac
from _internal.nk_hook_gate.browser_loopback_state import _try_ensure_hmac_key, _try_read_hmac_key
from _internal.nk_hook_gate.constants import _MCP_CHROME_DEVTOOLS_TOOLS, _MCP_MUTATING_TOOL_RE, _MCP_PATH_KEY_SUBSTRINGS

_VALID_MODES = frozenset(("NONE", "R3_SWARM", "R4_TEAMWORK"))
_VALID_EXEC_LANES = frozenset(("DIRECT_RO", "FAST_LOCAL", "ORCHESTRATED"))
_ORCH_TREE_DOMAIN, _MUTEX_WAIT_MS, _ORCH_TREE_TTL_SEC = b"nk-orch-tree-v1:", 5000, 1800.0
_SAFE_CID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_MCP_PROTECTED_SEGS = ("scripts", ".agents", "nk_genome", "schemas", "tests", ".wal", "nk_external_projects")
_MCP_PATH_KEY_TOKENS = frozenset(_MCP_PATH_KEY_SUBSTRINGS) | frozenset(("destination", "filename", "filepath", "workdir", "directory", "basedir", "rootdir"))
_CAMEL_KEY_TOK_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|[0-9]+")
_MCP_REL_PATH_PREFIXES = ("nk_hub/", ".staging/", "scripts/", ".agents/", "nk_genome/", "schemas/", "tests/", "nk_tracking/")
_MCP_ABS_PATH_RE = re.compile(r"^(?:[a-z]:/|\\\\|/|(?:\./|\.\./))")
_MCP_SEG_HINTS = ("/scripts/", "/.agents/", "/nk_genome/", "/schemas/", "/tests/", "/nk_hub/", "oracle_lock.json", "quality_baseline.json")
_MCP_LOCK_NAMES_LOW = frozenset(name.lower() for name in NK_LOCK_FILENAMES)
_KNOWN_MCP_EAGER_PREFIXES = (
    "mcp_tavily-mcp_", "mcp_google-docs-mcp_", "mcp_puppeteer_", "mcp_chrome-devtools-mcp_", "mcp_firebase-mcp-server_",
    "mcp_sentry_sentry_", "mcp_cloudflare_cloudflare_", "mcp_nk-gate_nk-sovereign-mcp_", "mcp_nk-sovereign-mcp_",
    "mcp_google-cloud-developer_developer-knowledge_", "mcp_google-developer-knowledge_developer-knowledge_", "mcp_developer-knowledge_",
)
_DEV_KNOWLEDGE_SERVERS, _DEV_KNOWLEDGE_RO_TOOLS = frozenset(("google-cloud-developer_developer-knowledge", "google-developer-knowledge_developer-knowledge", "developer-knowledge")), frozenset(("search_documents", "get_documents", "answer_query"))
_RO_CLOUDFLARE_SENTRY_RE = re.compile(r"^(?:get|list|find|search|read|view|show|describe|inspect|check|analyze|whois|dns)_", re.IGNORECASE)
_MCP_DENIED_CHROME_TOOLS = frozenset(("upload_file", "evaluate_script", "puppeteer_evaluate"))
_MCP_MUTATING_BROWSER_TOOLS = frozenset((
    "puppeteer_click", "puppeteer_fill", "puppeteer_select", "puppeteer_navigate",
    "click", "fill", "fill_form", "drag", "type_text", "press_key", "handle_dialog",
    "navigate_page", "new_page", "set_logpoints", "take_heapsnapshot",
))
_RO_BROWSER_MCP_TOOLS = frozenset((
    "take_snapshot", "take_screenshot", "puppeteer_screenshot", "screenshot",
    "list_console_messages", "get_console_message", "list_network_requests", "get_network_request",
    "list_pages", "hover", "wait_for", "resize_page", "emulate", "select_page", "close_page",
    "get_css_styles", "lighthouse_audit",
))
_RO_BROWSER_MCP_PREFIXES = ("performance_", "screencast_")
_CRIT01_FORBIDDEN_MCP_TOOLS = frozenset(("call_mcp_tool", "list_resources", "read_resource"))
_RESOURCE_MCP_TOOLS = frozenset(("list_resources", "read_resource"))
_RESOURCE_ALLOWED_SERVER_KEYS = frozenset(("ServerName", "server_name", "serverName"))
_SOVEREIGN_MCP_SERVERS = frozenset(("nk-sovereign-mcp", "nk-gate_nk-sovereign-mcp"))
_SOVEREIGN_MCP_TOOLS = frozenset((
    "nk_preflight_status", "nk_lane_ops", "nk_verify_nvme", "nk_promote_and_refreeze",
    "nk_tensor_rsi_step", "nk_session_grant_control", "nk_queue_and_handoff", "nk_staging_and_scribe", "nk_git_push",
))


def _default_orch_tree_state() -> Dict[str, Any]:
    """Restituisce lo stato iniziale sicuro dell'albero di orchestrazione."""
    return {"active_mode": "NONE", "owner_cid": "", "teamwork_cid": "", "active_swarm_workers": 0, "updated_at": 0.0}


def _resolve_orch_ttl_sec() -> float:
    if raw := os.environ.get("NK_ORCH_TREE_TTL_SEC", "").strip():
        try:
            val = float(raw)
            if math.isfinite(val) and val > 0.0:
                return val
        except ValueError:
            return _ORCH_TREE_TTL_SEC
    return _ORCH_TREE_TTL_SEC


def is_orch_tree_expired(state: Mapping[str, Any], *, now: Optional[float] = None, ttl_sec: Optional[float] = None) -> bool:
    """True se un lock R3_SWARM/R4_TEAMWORK ha superato il TTL di sicurezza."""
    if state.get("active_mode") not in ("R3_SWARM", "R4_TEAMWORK"):
        return False
    updated = float(state.get("updated_at") or 0.0)
    eff_now = time.time() if now is None else float(now)
    eff_ttl = _resolve_orch_ttl_sec() if ttl_sec is None else float(ttl_sec)
    return updated <= 0.0 or (eff_now - updated) > eff_ttl


def _normalize_orch_tree_state(raw: Any) -> Dict[str, Any]:
    """Normalizza i campi dello stato rifiutando valori fuori dominio o tipi non validi."""
    base = _default_orch_tree_state()
    if not isinstance(raw, Mapping):
        return base
    mode = str(raw.get("active_mode") or "NONE").strip().upper()
    base["active_mode"] = mode if mode in _VALID_MODES else "NONE"
    base["owner_cid"] = str(raw.get("owner_cid") or "").strip()
    base["teamwork_cid"] = str(raw.get("teamwork_cid") or "").strip()
    workers = raw.get("active_swarm_workers", 0)
    if isinstance(workers, int) and not isinstance(workers, bool):
        base["active_swarm_workers"] = max(0, workers)
    updated = raw.get("updated_at", 0.0)
    if isinstance(updated, (int, float)) and not isinstance(updated, bool) and math.isfinite(float(updated)):
        base["updated_at"] = max(0.0, float(updated))
    return base


def _orch_tree_paths(project_root: Union[str, Path], *, create: bool = True) -> Tuple[Path, Path, str]:
    hooks_dir = get_hooks_temp_dir_common(create=create)
    repo_h12 = repo_path_hash12(Path(project_root).resolve())
    return hooks_dir, hooks_dir / f"orch_tree_{repo_h12}.json", repo_h12


def _compute_orch_tree_hmac(state: Mapping[str, Any], repo_h12: str, key_bytes: bytes) -> str:
    payload = {"repo_hash12": repo_h12, **_normalize_orch_tree_state(state)}
    return hmac.new(key_bytes, _ORCH_TREE_DOMAIN + canonical_json_bytes(payload), hashlib.sha256).hexdigest()


def _verify_orch_tree_hmac(raw: Mapping[str, Any], repo_h12: str, key_bytes: bytes) -> bool:
    sig_hex = raw.get("hmac_sha256")
    return is_valid_sha256_hex(sig_hex) and hmac.compare_digest(_compute_orch_tree_hmac(raw, repo_h12, key_bytes), str(sig_hex).lower())


def _read_json_dict_no_reparse(path: Path) -> Optional[Dict[str, Any]]:
    if is_reparse_entry(path.parent) or is_reparse_entry(path) or not path.is_file():
        return None
    try:
        data = json.loads(win_long_path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_verified_state_unlocked(state_path: Path, hooks_dir: Path, repo_h12: str, repo_root: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    if is_reparse_entry(hooks_dir) or is_reparse_entry(state_path) or (raw := _read_json_dict_no_reparse(state_path)) is None:
        return _default_orch_tree_state()
    if (key_bytes := _try_read_hmac_key(repo_root)) is None or not _verify_orch_tree_hmac(raw, repo_h12, key_bytes):
        return _default_orch_tree_state()
    norm = _normalize_orch_tree_state(raw)
    return _default_orch_tree_state() if is_orch_tree_expired(norm) else norm


def load_orch_tree_state(project_root: Union[str, Path]) -> Dict[str, Any]:
    """Carica e verifica lo stato orch_tree_<repo_hash12>.json sotto Named Mutex con TTL e HMAC fail-closed."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        return _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)


def _apply_mode_and_ids(nxt: Dict[str, Any], active_mode: Optional[str], owner_cid: Optional[str], teamwork_cid: Optional[str]) -> None:
    if active_mode is not None:
        mode_u = str(active_mode).strip().upper()
        if mode_u not in _VALID_MODES:
            raise ValueError(f"active_mode non valido: {active_mode!r}")
        nxt["active_mode"] = mode_u
    if owner_cid is not None:
        nxt["owner_cid"] = str(owner_cid).strip()
    if teamwork_cid is not None:
        nxt["teamwork_cid"] = str(teamwork_cid).strip()


def _apply_orch_tree_updates(
    cur: Dict[str, Any], active_mode: Optional[str], owner_cid: Optional[str],
    teamwork_cid: Optional[str], active_swarm_workers: Optional[int], swarm_delta: int, reset: bool,
) -> Dict[str, Any]:
    nxt = _default_orch_tree_state() if reset else dict(cur)
    _apply_mode_and_ids(nxt, active_mode, owner_cid, teamwork_cid)
    if active_swarm_workers is not None:
        if isinstance(active_swarm_workers, bool) or not isinstance(active_swarm_workers, int):
            raise ValueError(f"active_swarm_workers non valido: {active_swarm_workers!r}")
        nxt["active_swarm_workers"] = max(0, active_swarm_workers)
    if swarm_delta:
        nxt["active_swarm_workers"] = max(0, int(nxt["active_swarm_workers"]) + int(swarm_delta))
    if nxt["active_mode"] == "R3_SWARM" and nxt["active_swarm_workers"] <= 0 and active_mode is None:
        nxt["active_mode"], nxt["owner_cid"] = "NONE", ""
    if nxt["active_mode"] == "NONE":
        nxt["active_swarm_workers"] = 0
        nxt["owner_cid"] = "" if owner_cid is None else nxt["owner_cid"]
        nxt["teamwork_cid"] = "" if teamwork_cid is None else nxt["teamwork_cid"]
    nxt["updated_at"] = time.time()
    return _normalize_orch_tree_state(nxt)


def _write_signed_orch_state(state_path: Path, repo_h12: str, nxt: Dict[str, Any], repo_root: Optional[Union[str, Path]] = None) -> None:
    if (key_bytes := _try_ensure_hmac_key(repo_root)) is None:
        raise OSError("Chiave HMAC orch_tree non disponibile (fail-closed).")
    disk_payload: Dict[str, Any] = dict(nxt)
    disk_payload["hmac_sha256"] = _compute_orch_tree_hmac(nxt, repo_h12, key_bytes)
    ok, err = atomic_write_json(state_path, disk_payload, sort_keys=True, reparse_check=is_reparse_entry)
    if not ok:
        raise OSError(f"Scrittura orch_tree fallita: {err}")


def update_orch_tree_state(
    project_root: Union[str, Path], active_mode: Optional[str] = None, owner_cid: Optional[str] = None,
    teamwork_cid: Optional[str] = None, active_swarm_workers: Optional[int] = None, swarm_delta: int = 0, reset: bool = False,
) -> Dict[str, Any]:
    """Aggiorna atomicamente orch_tree_<repo_hash12>.json con firma HMAC-SHA256 obbligatoria."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)
        nxt = _apply_orch_tree_updates(cur, active_mode, owner_cid, teamwork_cid, active_swarm_workers, swarm_delta, reset)
        _write_signed_orch_state(state_path, repo_h12, nxt, project_root)
        return nxt


def try_acquire_orch_mode(
    project_root: Union[str, Path], *, target_mode: str, owner_cid: str = "", teamwork_cid: str = "", swarm_delta: int = 0, max_swarm_workers: int = 6,
) -> Tuple[bool, str, Dict[str, Any]]:
    """Acquisisce R3_SWARM/R4_TEAMWORK atomicamente sotto singolo Named Mutex evitando race TOCTOU."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)
        cur_mode = cur.get("active_mode", "NONE")
        if target_mode == "R4_TEAMWORK" and cur_mode == "R3_SWARM":
            return False, "ORCH_REGIME_CONFLICT", cur
        if target_mode == "R3_SWARM":
            if cur_mode == "R4_TEAMWORK":
                return False, "ORCH_REGIME_CONFLICT", cur
            if int(cur.get("active_swarm_workers") or 0) + int(swarm_delta) > max_swarm_workers:
                return False, "SWARM_ACTIVE_CAP_EXCEEDED", cur
        eff_tw = teamwork_cid or (str(cur.get("teamwork_cid") or "") if cur_mode == "R4_TEAMWORK" else "")
        nxt = _apply_orch_tree_updates(cur, target_mode, owner_cid, eff_tw if target_mode == "R4_TEAMWORK" else None, None, swarm_delta, False)
        _write_signed_orch_state(state_path, repo_h12, nxt, project_root)
        return True, "", nxt


def try_bind_teamwork_child(project_root: Union[str, Path], child_cid: str, parent_sender_cid: str) -> bool:
    """Lega atomicamente child_cid a R4_TEAMWORK attivo verificando owner sotto singolo Named Mutex."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)
        if cur.get("active_mode") != "R4_TEAMWORK" or str(cur.get("owner_cid") or "").strip() != parent_sender_cid:
            return False
        if existing := str(cur.get("teamwork_cid") or "").strip():
            return existing == child_cid
        nxt = _apply_orch_tree_updates(cur, None, None, child_cid, None, 0, False)
        _write_signed_orch_state(state_path, repo_h12, nxt, project_root)
        return True


def decrement_swarm_worker(project_root: Union[str, Path], *, owner_cid: str = "") -> Dict[str, Any]:
    """Decrementa active_swarm_workers sotto Named Mutex verificando owner_cid se impostato."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)
        cur_owner, req_owner = str(cur.get("owner_cid") or "").strip(), str(owner_cid or "").strip()
        if cur.get("active_mode") != "R3_SWARM" or (cur_owner and cur_owner != req_owner):
            return cur
        nxt = _apply_orch_tree_updates(cur, None, None, None, None, -1, False)
        _write_signed_orch_state(state_path, repo_h12, nxt, project_root)
        return nxt


def release_orch_tree_mode(project_root: Union[str, Path], *, expected_mode: Optional[str] = None, owner_cid: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
    """Rilascia in modo pulito e firmato il lock R3_SWARM/R4_TEAMWORK evitando deadlock permanenti."""
    hooks_dir, state_path, repo_h12 = _orch_tree_paths(project_root, create=True)
    with FailClosedNamedMutex(f"Local\\NK_OrchTree_{repo_h12}", wait_ms=_MUTEX_WAIT_MS):
        cur = _read_verified_state_unlocked(state_path, hooks_dir, repo_h12, project_root)
        if cur.get("active_mode") == "NONE":
            return cur
        if expected_mode is not None and cur.get("active_mode") != str(expected_mode).strip().upper():
            return cur
        cur_owner, req_owner = str(cur.get("owner_cid") or "").strip(), str(owner_cid or "").strip()
        if not force and cur_owner and cur_owner != req_owner:
            return cur
        nxt = _default_orch_tree_state()
        _write_signed_orch_state(state_path, repo_h12, nxt, project_root)
        return nxt


def _is_usable_cid(cid: Any) -> bool:
    return isinstance(cid, str) and bool(_SAFE_CID_RE.fullmatch(cid)) and not cid.lower().startswith("default_")


def _is_distinct_usable_pair(cid_a: str, cid_b: str) -> bool:
    return _is_usable_cid(cid_a) and _is_usable_cid(cid_b) and cid_a != cid_b


def is_verified_teamwork_parent(project_root: Union[str, Path], conv_id: str, owner_cid: str) -> bool:
    """Verifica senza wildcard che (conv_id, owner_cid) corrisponda al pod teamwork legato esplicitamente."""
    clean_cid, clean_owner = str(conv_id or "").strip(), str(owner_cid or "").strip()
    if not _is_distinct_usable_pair(clean_cid, clean_owner):
        return False
    state = load_orch_tree_state(project_root)
    if state.get("active_mode") != "R4_TEAMWORK" or str(state.get("owner_cid") or "").strip() != clean_owner:
        return False
    tw_cid = str(state.get("teamwork_cid") or "").strip()
    return bool(tw_cid) and tw_cid == clean_cid


def _match_epoch_key(fg: Dict[str, Any], keys: tuple[str, ...], epoch: int) -> bool:
    return any(isinstance(v := fg.get(k), int) and not isinstance(v, bool) and v == epoch for k in keys)


def get_fastguard_zone(conv_id: str, project_root: Optional[Union[str, Path]] = None) -> str:
    """Restituisce 'Z3', 'Z2' o 'Z0' da fastguard_<conv_id>.json in modo deterministico."""
    _ = project_root
    clean_cid = str(conv_id or "").strip()
    if not clean_cid or not _SAFE_CID_RE.fullmatch(clean_cid):
        return "Z0"
    try:
        fg = _read_json_dict_no_reparse(get_hooks_temp_dir_common(create=False) / f"fastguard_{clean_cid}.json")
    except ValueError:
        return "Z0"
    if fg is None:
        return "Z0"
    if fg.get("is_z3") is True:
        return "Z3"
    epoch = fg.get("compaction_epoch")
    if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 0:
        return "Z0"
    if _match_epoch_key(fg, ("z3_pre_epoch", "z3_post_epoch"), epoch):
        return "Z3"
    return "Z2" if _match_epoch_key(fg, ("z2_pre_epoch",), epoch) else "Z0"


def is_z3_active(conv_id: str, project_root: Optional[Union[str, Path]] = None) -> bool:
    """True se fastguard_<conv_id>.json indica zona critica Z3."""
    return get_fastguard_zone(conv_id, project_root) == "Z3"


def is_z2_or_z3_active(conv_id: str, project_root: Optional[Union[str, Path]] = None) -> bool:
    """Verifica da fastguard_<conv_id>.json se Z2 o Z3 risulta attivo in modo deterministico."""
    return get_fastguard_zone(conv_id, project_root) in ("Z2", "Z3")


def get_active_execution_lane(hooks_dir: Path, conv_id: str, repo_root: Optional[Union[str, Path]] = None) -> str:
    """Restituisce active_execution_lane da fastguard_<cid>.json o l0_gate_<cid>.json HMAC valido."""
    clean_cid = str(conv_id or "").strip()
    if not clean_cid or not _SAFE_CID_RE.fullmatch(clean_cid):
        return "ORCHESTRATED"
    hdir = Path(hooks_dir)
    fg = _read_json_dict_no_reparse(hdir / f"fastguard_{clean_cid}.json")
    if fg is not None and (lane := str(fg.get("active_execution_lane") or "").strip().upper()) in _VALID_EXEC_LANES:
        return lane
    l0 = _read_json_dict_no_reparse(hdir / f"l0_gate_{clean_cid}.json")
    if l0 is not None and (lane := str(l0.get("execution_lane") or "").strip().upper()) in _VALID_EXEC_LANES:
        if verify_l0_gate_hmac(l0, conv_id=clean_cid, repo_root=repo_root):
            return lane
    return "ORCHESTRATED"


def _is_mcp_path_key(key_hint: str) -> bool:
    """True se key_hint ha token word/camelCase di percorso FS (evita FP su 'profile', 'direction')."""
    return bool(key_hint) and any(tok.lower() in _MCP_PATH_KEY_TOKENS for tok in _CAMEL_KEY_TOK_RE.findall(key_hint))


def _looks_like_mcp_repo_or_fs_path(val_low: str) -> bool:
    """Riconosce stringhe MCP che puntano a path FS assoluti, relativi o del repo NK."""
    norm_low = val_low.replace("\\", "/")
    if _MCP_ABS_PATH_RE.match(norm_low) or norm_low.startswith("nk proget/") or "/nk proget/" in norm_low:
        return True
    return norm_low.startswith(_MCP_REL_PATH_PREFIXES) or any(seg in norm_low for seg in _MCP_SEG_HINTS)


def _extract_mcp_str_candidate(raw_val: str, key_hint: str, mention_fn: Any) -> List[str]:
    val = raw_val.strip()
    if not val:
        return []
    val_low = val.lower()
    if val_low.startswith(("http://", "https://", "ws://", "wss://", "about:", "data:", "blob:", "chrome://", "devtools://")):
        return []
    if val_low.startswith("file://"):
        decoded = unquote(val[8:] if val_low.startswith("file:///") else val[7:]).strip()
        return [decoded] if decoded else []
    return [val] if (_is_mcp_path_key(key_hint) or mention_fn(val) or _looks_like_mcp_repo_or_fs_path(val_low)) else []


def _extract_mcp_candidate_paths(obj: Any, key_hint: str = "", depth: int = 0) -> List[str]:
    """Estrae ricorsivamente i valori stringa candidati a rappresentare path FS negli argomenti MCP."""
    if depth > 10 or obj is None:
        return []
    if isinstance(obj, dict):
        out: List[str] = []
        for k, v in obj.items():
            out.extend(_extract_mcp_candidate_paths(v, str(k or ""), depth + 1))
        return out
    if isinstance(obj, (list, tuple)):
        out_list: List[str] = []
        for item in obj:
            out_list.extend(_extract_mcp_candidate_paths(item, key_hint, depth + 1))
        return out_list
    if isinstance(obj, str):
        from _internal.nk_hook_gate.path_safety import _cmd_mentions_protected_local_appdata
        return _extract_mcp_str_candidate(obj, key_hint, _cmd_mentions_protected_local_appdata)
    return []


def _is_mcp_protected_gov_file(cand_name_low: str) -> bool:
    """Riconosce i file di governance protetti in chiamate MCP."""
    return cand_name_low in _MCP_LOCK_NAMES_LOW or cand_name_low in ("quality_baseline.json", "patch_notes.md", "active.json") or (cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"))


def _is_mcp_gov_or_tensor_target(cand_name_low: str, cand_parts_low: List[str]) -> bool:
    """Verifica file di governance protetti, tensor_sessions o commit_train in MCP."""
    return _is_mcp_protected_gov_file(cand_name_low) or ("nk_tracking" in cand_parts_low and ("tensor_sessions" in cand_parts_low or "commit_train" in cand_parts_low))


def _resolve_eager_mcp_names(mcp_server: str, mcp_tool: str, fallback_tool_name: str) -> tuple[str, str]:
    """Risolve ServerName e ToolName per chiamate MCP dirette mcp_<server>_<tool>."""
    if mcp_tool or not fallback_tool_name.lower().startswith("mcp_"):
        return mcp_server, mcp_tool
    low_fb = fallback_tool_name.lower()
    for pref in _KNOWN_MCP_EAGER_PREFIXES:
        if low_fb.startswith(pref):
            return mcp_server or pref[4:-1], fallback_tool_name[len(pref) :]
    parts = fallback_tool_name.split("_", 2)
    return (mcp_server or parts[1], parts[2]) if len(parts) == 3 else (mcp_server, fallback_tool_name)


def _pick_lane_field(inp: Dict[str, Any], args_dict: Dict[str, Any], keys: Tuple[str, ...], fallback: str = "") -> str:
    for d in (inp, args_dict):
        for k in keys:
            if val := str(d.get(k) or "").strip():
                return val
    return fallback


def _preauth_sovereign_claim(inp: Dict[str, Any], args_dict: Dict[str, Any], arg_cid: str, conv_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    is_ref = bool(inp.get("refresh") or args_dict.get("refresh"))
    return (True, None) if (conv_id and not is_ref and _pick_lane_field(inp, args_dict, ("child_cid",), arg_cid) == conv_id) else (False, None)


def _is_sovereign_lane_op_preauthorized(args_dict: Dict[str, Any], tool_low: str, lane_id: str, arg_cid: str, conv_id: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    if tool_low != "nk_lane_ops":
        return False, None
    op = str(args_dict["action"] if args_dict.get("action") is not None else args_dict.get("op", "")).strip().lower()
    inp = args_dict["input"] if isinstance(args_dict.get("input"), dict) else {}
    if op in ("register", "lane-register"):
        owner_cid = _pick_lane_field(inp, args_dict, ("owner_cid", "parent_cid"))
        if conv_id and owner_cid and owner_cid != conv_id:
            return True, {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"MCP register owner_cid {owner_cid!r} != {conv_id!r}."}
        return True, None
    return _preauth_sovereign_claim(inp, args_dict, arg_cid, conv_id) if op in ("claim", "lane-claim") else (False, None)


def _resolve_sovereign_arg_cid(args_dict: Dict[str, Any], conv_id: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    c1, c2 = str(args_dict.get("conversation_id") or "").strip(), str(args_dict.get("conv_id") or "").strip()
    if c1 and c2 and c1 != c2:
        return "", {"decision": "deny", "reason_code": "CONVERSATION_ID_MISMATCH", "reason": f"MCP dual conversation_id/conv_id conflict: {c1!r} != {c2!r}."}
    arg_cid = c1 or c2
    if conv_id and arg_cid and arg_cid != conv_id:
        return "", {"decision": "deny", "reason_code": "CONVERSATION_ID_MISMATCH", "reason": f"MCP conversation_id {arg_cid!r} != {conv_id!r}."}
    return arg_cid, None


def _resolve_sovereign_lane_id(args_dict: Dict[str, Any], tool_low: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    inp = args_dict["input"] if isinstance(args_dict.get("input"), dict) else {}
    if tool_low == "nk_lane_ops" and (bool(args_dict.get("force")) or bool(inp.get("force"))):
        return "", {"decision": "deny", "reason_code": "LANE_FORCE_FORBIDDEN", "reason": "MCP nk_lane_ops force=True is forbidden."}
    top_lane = str(args_dict.get("lane_id") or args_dict.get("parent_lane") or "").strip()
    inp_lane = str(inp.get("lane_id") or inp.get("parent_lane") or "").strip()
    if top_lane and inp_lane and top_lane != inp_lane:
        return "", {"decision": "deny", "reason_code": "LANE_ID_MISMATCH", "reason": f"MCP lane_id conflict: {top_lane!r} != {inp_lane!r}."}
    return top_lane or inp_lane, None


def _check_sovereign_lane_and_conv(args_dict: Dict[str, Any], tool_low: str, eff_root: Path, conv_id: str) -> Optional[Dict[str, Any]]:
    arg_cid, cid_den = _resolve_sovereign_arg_cid(args_dict, conv_id)
    if cid_den is not None:
        return cid_den
    lane_id, lane_meta_den = _resolve_sovereign_lane_id(args_dict, tool_low)
    if lane_meta_den is not None:
        return lane_meta_den
    if not lane_id:
        return None
    handled, pre_den = _is_sovereign_lane_op_preauthorized(args_dict, tool_low, lane_id, arg_cid, conv_id)
    if handled:
        return pre_den
    try:
        ok, code = verify_lane_access(eff_root, lane_id, conv_id)
    except (OSError, ValueError, TimeoutError) as exc:
        ok, code = False, str(exc)
    return None if ok else {"decision": "deny", "reason_code": "LANE_OWNERSHIP_DENIED", "reason": f"Accesso negato alla lane '{lane_id}' per conversation_id={conv_id!r} ({code})."}


def _is_denied_browser_mcp(tool_low: str) -> bool:
    return tool_low in _MCP_DENIED_CHROME_TOOLS or tool_low in _MCP_MUTATING_BROWSER_TOOLS


def _is_readonly_fb_or_browser_mcp(srv_low: str, tool_low: str) -> bool:
    if _is_denied_browser_mcp(tool_low):
        return False
    if tool_low.startswith(("firebase_get_", "firebase_list_")) or tool_low in ("firebase_read_resources", "firebase_deploy_status"):
        return True
    if srv_low in ("puppeteer", "chrome-devtools-mcp"):
        return tool_low in _RO_BROWSER_MCP_TOOLS or tool_low.startswith(_RO_BROWSER_MCP_PREFIXES)
    return False


def _is_readonly_mcp_allowed(srv_low: str, tool_low: str) -> bool:
    """True per strumenti MCP esplicitamente read-only con pinning esatto server dev-knowledge/sentry/cloudflare/browser."""
    if _is_denied_browser_mcp(tool_low):
        return False
    if tool_low.startswith(("tavily_", "developerknowledge_")) or srv_low == "tavily-mcp" or tool_low == "read_google_doc" or _is_readonly_fb_or_browser_mcp(srv_low, tool_low):
        return True
    if srv_low in _DEV_KNOWLEDGE_SERVERS and tool_low in _DEV_KNOWLEDGE_RO_TOOLS:
        return True
    return srv_low in ("sentry_sentry", "sentry", "cloudflare_cloudflare", "cloudflare") and bool(_RO_CLOUDFLARE_SENTRY_RE.search(tool_low))


def _parse_raw_mcp_str_args(raw_str: str) -> Any:
    stripped_args = raw_str.strip()
    if stripped_args.startswith(("{", "[")):
        try:
            return json.loads(stripped_args)
        except Exception:
            return {"_raw": stripped_args}
    return {"_raw": stripped_args} if stripped_args else {}


def _extract_raw_mcp_args(args: Dict[str, Any], fallback_tool_name: str) -> Any:
    raw_mcp_args: Any = next((args[k] for k in ("Arguments", "arguments", "input", "params") if k in args and args[k] is not None), None)
    if isinstance(raw_mcp_args, str):
        return _parse_raw_mcp_str_args(raw_mcp_args)
    if isinstance(raw_mcp_args, (dict, list)):
        return raw_mcp_args
    fb_low = fallback_tool_name.lower()
    return args if (fb_low.startswith("mcp_") or fb_low in _RESOURCE_MCP_TOOLS) else {}


def _extract_mcp_server_and_tool(args: Dict[str, Any], fallback_tool_name: str) -> Tuple[str, str]:
    mcp_server = next((str(args[k]).strip() for k in ("ServerName", "server_name", "serverName", "server") if args.get(k)), "")
    mcp_tool = next((str(args[k]).strip() for k in ("ToolName", "tool_name", "mcp_tool_name", "mcpToolName") if args.get(k)), "")
    return _resolve_eager_mcp_names(mcp_server, mcp_tool, fallback_tool_name)


def _is_mutating_mcp_tool(tool_low: str) -> bool:
    return bool(_MCP_MUTATING_TOOL_RE.search(tool_low) or tool_low in _MCP_MUTATING_BROWSER_TOOLS)


def _is_brain_logs_subpath(rel_parts: tuple[str, ...]) -> bool:
    return len(rel_parts) >= 3 and rel_parts[1].lower() == ".system_generated" and rel_parts[2].lower() == "logs"


def _read_subagent_head_bytes(child_tp: Path) -> bytes:
    from _internal.nk_hook_gate.turbo_policy_guard import _has_reparse_in_gemini_path
    if _has_reparse_in_gemini_path(child_tp) or not child_tp.is_file():
        return b""
    try:
        with open(child_tp, "rb") as fh:
            return fh.read(16384)
    except OSError:
        return b""


def _is_valid_subagent_sender_line(raw_ln: bytes, sender_pat: re.Pattern[str], spoof_sets: tuple[Any, ...], marker_fn: Any) -> bool:
    spoof_srcs, spoof_types, spoof_roles = spoof_sets
    try:
        data = json.loads(raw_ln.decode("utf-8", errors="replace"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    if str(data.get("source") or "").strip().upper() in spoof_srcs or str(data.get("type") or "").strip().upper() in spoof_types or str(data.get("role") or "").strip().lower() in spoof_roles:
        return False
    raw_idx = data.get("step_index")
    step_idx = 1 if raw_idx is None else raw_idx
    if isinstance(step_idx, bool) or not isinstance(step_idx, int) or not (0 <= step_idx <= 2):
        return False
    content = str(data.get("content") or "")
    return marker_fn(content) and bool(sender_pat.search(content))


def _verify_parent_brain_provenance(brain_root: Path, child_conv_id: str, parent_cid: str) -> bool:
    """Verifica via transcript_guards TV-03 che il child transcript attesti sender=<parent_cid>."""
    from _internal.nk_hook_gate import _is_safe_conv_id
    if not (child_conv_id and not child_conv_id.startswith("default_") and parent_cid and not parent_cid.startswith("default_") and _is_safe_conv_id(child_conv_id) and _is_safe_conv_id(parent_cid)):
        return False
    head_bytes = _read_subagent_head_bytes(brain_root / child_conv_id / ".system_generated" / "logs" / HOST_TRANSCRIPT_FILENAME)
    if not head_bytes:
        return False
    from _internal.nk_common.transcript_guards import SPOOF_ROLES, SPOOF_SOURCES, SPOOF_TYPES, _content_has_subagent_marker, is_subagent_head_bytes
    if not is_subagent_head_bytes(head_bytes, max_non_empty=5):
        return False
    sender_pat = re.compile(rf"(?<![A-Za-z0-9_-])sender\s*=\s*{re.escape(parent_cid)}(?=$|[\s\"'<>\],;])", re.IGNORECASE)
    non_empty_lines = [ln for raw_ln in head_bytes.splitlines() if (ln := raw_ln.strip())][:5]
    return any(_is_valid_subagent_sender_line(ln, sender_pat, (SPOOF_SOURCES, SPOOF_TYPES, SPOOF_ROLES), _content_has_subagent_marker) for ln in non_empty_lines)
