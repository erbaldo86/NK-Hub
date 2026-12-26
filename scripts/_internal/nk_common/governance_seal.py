# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib SSOT for gov-manifest-v2, off-repo EX-06 gov-seal-v1, and TCB allowlist.
"""SSOT pure-stdlib per manifest gov-manifest-v2, sigillo off-repo EX-06 gov-seal-v1 e sibling TCB
allowlist.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from _internal.nk_common.command_ledger import _create_report_key_exclusive, _read_report_key_bytes
from _internal.nk_common.io import (
    atomic_write_json,
    atomic_write_text,
    canonical_json_bytes,
    is_reparse_entry,
    is_valid_sha256_hex,
    no_dup_pairs_hook,
)
from _internal.nk_common.nvme_storage_guards import (
    FailClosedNamedMutex,
    ensure_ex06_dir_permissions,
    repo_path_hash12,
    resolve_local_appdata_dir,
)

GOV_MANIFEST_SCHEMA_VERSION = "gov-manifest-v2"
GOV_SEAL_SCHEMA_VERSION = "gov-seal-v1"
GOV_SEAL_HMAC_DOMAIN = b"nk-governance-seal-v1:"
GOV_LOCK_EXTRA_REPO_FILES: Tuple[str, ...] = (
    "../.agents/AGENTS.md",
    "../.agents/plugins.json",
    "../.agents/skills.json",
    "../.agents/plugins/nk-gate/hooks.json",
    "../.agents/plugins/nk-gate/mcp_config.json",
    "../.agents/plugins/nk-gate/plugin.json",
    "../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md",
    "../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md",
    "../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md",
    "../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md",
    "../.agents/rules/code_shape_and_hygiene.md",
    "../.agents/rules/rsi_and_sovereign_cli.md",
    "../.agents/rules/win32_io_and_testing.md",
    "../.agents/skills/NK-Oracle-Evaluator/SKILL.md",
    "../.agents/skills/NK-Oracle-Evaluator/references/mode_oracle_gate.md",
    "../.agents/skills/NK-Orchestrator/SKILL.md",
    "../.agents/skills/NK-Python-Async-Builder/SKILL.md",
    "../.agents/skills/NK-Scribe-Memory/SKILL.md",
    "../.agents/skills/NK-Security-Auditor/SKILL.md",
    "../.agents/skills/NK-Security-Auditor/references/mode_sast_audit.md",
    "../.agents/skills/NK-Security-Auditor/references/mode_validate_cleanroom.md",
    "../.agents/skills/NK-System-Architect/SKILL.md",
    "../.agents/workflows/adr.md",
    "../.agents/workflows/nk_wave_dispatch.py",
    "../.agents/workflows/rsi.md",
    "../.agents/workflows/swarm.md",
    "../.agents/workflows/teamwork.md",
    "../.agents/workflows/validate.md",
    "../.github/workflows/ci.yml",
    "../nk_genome/configs/code_shape_policy.json",
    "../nk_genome/configs/presets/ruff_nk_v3.toml",
    "../pytest.ini",
    "../ruff.toml",
)


def is_extra_governance_tcb_rel(rel: str) -> bool:
    """Verifica se il percorso relativo appartiene alla allowlist sibling TCB."""
    norm = str(rel or "").replace("\\", "/").strip()
    return bool(norm) and norm in GOV_LOCK_EXTRA_REPO_FILES


FORBIDDEN_INLINE_HMAC_KEYS = frozenset({"hmac_sha256", "hmac_required", "require_hmac"})
GOV_LOCK_KEY_MUTEX = "Local\\NK_GovernanceHmacKey"
GOV_SEAL_MUTEX_PREFIX = "Local\\NK_GovernanceSeal"


def _has_reparse_chain(path: Path) -> bool:
    if is_reparse_entry(path):
        return True
    return any(is_reparse_entry(anc) for anc in path.parents)


def _os_temp_roots() -> Tuple[Path, ...]:
    """Risolve le radici TEMP dell'OS (SHGetFolderPathW / /tmp) senza fidarsi di env o mock di
    conftest.
    """
    if sys.platform == "win32":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            if (
                ctypes.WinDLL("shell32", use_last_error=True).SHGetFolderPathW(
                    None, 0x001C, None, 0, buf
                )
                == 0
                and buf.value.strip()
            ):
                return ((Path(buf.value.strip()).resolve() / "Temp").resolve(),)
        except (OSError, AttributeError, ValueError):
            pass
        return (Path(tempfile.gettempdir()).resolve(),)
    return tuple(
        Path(p).resolve()
        for p in ("/tmp", "/var/tmp", "/private/tmp", "/private/var/folders")
        if Path(p).exists()
    )


def _is_strictly_inside_tempdir(path: Path) -> bool:
    try:
        if _has_reparse_chain(path):
            return False
        cand = path.resolve()
        return any(cand != r and r in cand.parents for r in _os_temp_roots())
    except OSError:
        return False


def resolve_temp_only_env_override(
    env_var: str,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Optional[Path]:
    """Risolve env override solo se punta a tempdir privo di reparse in contesto test/temp."""
    raw = os.environ.get(env_var, "").strip()
    if not raw:
        return None
    cand = Path(raw).expanduser()
    if not _is_strictly_inside_tempdir(cand):
        raise OSError(f"{env_var} deve risiedere in tempdir privo di reparse: {cand}")
    if repo_root is not None:
        return cand.resolve() if _is_strictly_inside_tempdir(Path(repo_root)) else None
    if _is_strictly_inside_tempdir(Path.cwd()):
        return cand.resolve()
    try:
        return cand.resolve() if _is_strictly_inside_tempdir(resolve_local_appdata_dir()) else None
    except OSError:
        return None


def resolve_ex06_hub_root(repo_root: Optional[Union[str, Path]] = None) -> Path:
    """Risolve la directory EX-06 nk_hub; NK_TEST_EX06_ROOT e ammesso solo sotto tempdir per repo in
    tempdir.
    """
    if raw_env := os.environ.get("NK_TEST_EX06_ROOT", "").strip():
        cand = Path(raw_env).expanduser()
        if not _is_strictly_inside_tempdir(cand):
            raise OSError(f"NK_TEST_EX06_ROOT deve risiedere in tempdir privo di reparse: {cand}")
        if repo_root is not None and _is_strictly_inside_tempdir(Path(repo_root)):
            return cand.resolve()
    hub_dir = resolve_local_appdata_dir() / "nk_hub"
    if _has_reparse_chain(hub_dir):
        raise OSError(f"Reparse point vietato su directory EX-06 nk_hub: {hub_dir}")
    return hub_dir.resolve()


def resolve_governance_hmac_key_path(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve il percorso della chiave HMAC governance EX-06 senza env
    override di percorso chiave.
    """
    if key_path is not None and str(key_path).strip():
        cand = Path(str(key_path).strip()).expanduser()
    else:
        cand = resolve_ex06_hub_root(repo_root) / "governance_hmac.key"
    if _has_reparse_chain(cand):
        raise OSError(f"Reparse point vietato su chiave HMAC governance: {cand}")
    return cand.resolve()


def ensure_governance_lock_hmac_key(
    key_path: Optional[Union[str, Path]] = None,
    *,
    repo_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Crea o verifica la chiave HMAC governance EX-06 sotto Named Mutex e
    chmod 0o700/0o600 POSIX.
    """
    resolved = resolve_governance_hmac_key_path(key_path, repo_root=repo_root)
    with FailClosedNamedMutex(GOV_LOCK_KEY_MUTEX, wait_ms=5000):
        ensure_ex06_dir_permissions(resolved.parent)
        _read_report_key_bytes(resolved) if resolved.exists() else _create_report_key_exclusive(
            resolved
        )
        if sys.platform != "win32" and resolved.is_file():
            os.chmod(resolved, 0o600)
        return resolved


def resolve_governance_seal_path(
    repo_root: Union[str, Path],
    *,
    key_path: Optional[Union[str, Path]] = None,
    ex06_root: Optional[Union[str, Path]] = None,
) -> Path:
    """Risolve <ex06_root>/seals/governance_lock_<repo_h12>.hmac.json fuori dal repository."""
    if ex06_root is not None:
        base = Path(ex06_root).expanduser()
        if _has_reparse_chain(base):
            raise OSError(f"Reparse point vietato su ex06_root: {base}")
        base_res = base.resolve()
    elif key_path is not None and str(key_path).strip():
        base_res = resolve_governance_hmac_key_path(key_path, repo_root=repo_root).parent
    else:
        base_res = resolve_ex06_hub_root(repo_root)
    h12 = repo_path_hash12(Path(repo_root).resolve())
    seals_dir = base_res / "seals"
    seal_p = seals_dir / f"governance_lock_{h12}.hmac.json"
    if _has_reparse_chain(seals_dir) or _has_reparse_chain(seal_p):
        raise OSError(f"Reparse point vietato su sigillo governance: {seal_p}")
    return seal_p


def has_forbidden_inline_hmac(data: Mapping[str, Any]) -> bool:
    """True se governance_lock.json contiene campi HMAC/require inline vietati
    in gov-manifest-v2.
    """
    return any(k in data for k in FORBIDDEN_INLINE_HMAC_KEYS)


def requires_governance_hmac(
    repo_root: Union[str, Path], lock_path: Optional[Union[str, Path]] = None
) -> bool:
    """Verifica se il lock richiede sigillo HMAC off-repo EX-06."""
    _ = repo_root
    return lock_path is None or Path(lock_path).name.lower() == "governance_lock.json"


def _lf_sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def collect_extra_governance_tcb_hashes(repo_root: Union[str, Path]) -> Dict[str, str]:
    """Calcola gli hash SHA-256 LF dei file sibling allowlist (es. hooks.json) sotto scripts/."""
    res_repo = Path(repo_root).resolve()
    scripts_dir = res_repo / "scripts"
    extra_hashes: Dict[str, str] = {}
    for rel in GOV_LOCK_EXTRA_REPO_FILES:
        if not is_extra_governance_tcb_rel(rel):
            continue
        raw_p = scripts_dir / rel
        if _has_reparse_chain(raw_p):
            raise ValueError(f"Reparse point vietato su TCB extra {rel}")
        cand = raw_p.resolve()
        if not cand.is_relative_to(res_repo):
            raise ValueError(f"Escape fuori repo su TCB extra {rel}")
        if cand.is_file():
            extra_hashes[rel] = _lf_sha256_bytes(cand.read_bytes())
    return extra_hashes


def build_governance_manifest_dict(
    lock_file: Union[str, Path],
    target_root: Union[str, Path],
    files_map: Mapping[str, str],
) -> Dict[str, Any]:
    """Costruisce manifest gov-manifest-v2 puro SHA-256 senza campi HMAC inline."""
    lock_p, res_target = Path(lock_file), Path(target_root).resolve()
    try:
        rel_target = os.path.relpath(res_target, lock_p.parent.resolve()).replace("\\", "/")
    except ValueError:
        rel_target = res_target.as_posix()
    sorted_files = {str(k).replace("\\", "/"): str(v) for k, v in sorted(files_map.items())}
    comb = hashlib.sha256(json.dumps(sorted_files, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "schema_version": GOV_MANIFEST_SCHEMA_VERSION,
        "target": rel_target,
        "files": sorted_files,
        "combined_sha256": comb,
    }


def compute_governance_seal_hmac(seal_body: Mapping[str, Any], key_bytes: bytes) -> str:
    """Calcola HMAC-SHA256 canonico del sigillo off-repo gov-seal-v1."""
    unsigned = {k: v for k, v in seal_body.items() if k != "hmac_sha256"}
    return hmac.new(
        key_bytes, GOV_SEAL_HMAC_DOMAIN + canonical_json_bytes(unsigned), hashlib.sha256
    ).hexdigest()


def _parse_pure_manifest_bytes(raw_bytes: bytes) -> Tuple[Dict[str, Any], str, str]:
    data = json.loads(raw_bytes.decode("utf-8-sig"), object_pairs_hook=no_dup_pairs_hook)
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict) or not data["files"]:
        raise ValueError("governance_lock.json privo di mappa 'files' valida.")
    if has_forbidden_inline_hmac(data):
        raise ValueError("forbidden_inline_hmac_in_manifest")
    comb = data.get("combined_sha256")
    if not is_valid_sha256_hex(comb):
        raise ValueError("governance_lock.json combined_sha256 assente o non valido.")
    exp_comb = hashlib.sha256(json.dumps(data["files"], sort_keys=True).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(str(comb).lower(), exp_comb):
        raise ValueError("governance_lock.json combined_sha256 mismatch.")
    return data, str(comb).lower(), _lf_sha256_bytes(raw_bytes)


def write_governance_lock_seal(
    repo_root: Union[str, Path],
    lock_file: Optional[Union[str, Path]] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
    ex06_root: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Sigilla in EX-06 off-repo il manifest governance_lock.json corrente (gov-seal-v1)."""
    res_repo = Path(repo_root).resolve()
    lp = (
        Path(lock_file)
        if lock_file is not None
        else (res_repo / "nk_tracking" / "governance_lock.json")
    )
    if _has_reparse_chain(lp) or not lp.is_file():
        return {"status": "ERROR", "passed": False, "error": f"governance_lock_missing:{lp}"}
    try:
        _, comb_hex, man_sha = _parse_pure_manifest_bytes(lp.read_bytes())
        eff_key_p = ensure_governance_lock_hmac_key(key_path, repo_root=res_repo)
        key_bytes = _read_report_key_bytes(eff_key_p)
        seal_p = resolve_governance_seal_path(res_repo, key_path=key_path, ex06_root=ex06_root)
    except (OSError, ValueError, UnicodeDecodeError, TimeoutError) as exc:
        return {"status": "ERROR", "passed": False, "error": str(exc)}
    h12 = repo_path_hash12(res_repo)
    body: Dict[str, Any] = {
        "schema_version": GOV_SEAL_SCHEMA_VERSION,
        "repo_hash12": h12,
        "combined_sha256": comb_hex,
        "manifest_sha256": man_sha,
        "sealed_at": time.time(),
    }
    body["hmac_sha256"] = compute_governance_seal_hmac(body, key_bytes)
    with FailClosedNamedMutex(f"{GOV_SEAL_MUTEX_PREFIX}_{h12}", wait_ms=5000):
        ensure_ex06_dir_permissions(seal_p.parent)
        ok, err = atomic_write_json(
            seal_p,
            body,
            sort_keys=True,
            ensure_parent=True,
            fsync_data=True,
            reparse_check=is_reparse_entry,
        )
        if not ok:
            return {"status": "ERROR", "passed": False, "error": f"seal_write_failed:{err}"}
        if sys.platform != "win32" and seal_p.is_file():
            os.chmod(seal_p, 0o600)
    return {
        "status": "SEALED",
        "passed": True,
        "seal_path": str(seal_p),
        "repo_hash12": h12,
        "combined_sha256": comb_hex,
        "manifest_sha256": man_sha,
    }


def verify_governance_lock_seal(
    repo_root: Union[str, Path],
    manifest_data: Mapping[str, Any],
    lock_file: Optional[Union[str, Path]] = None,
    *,
    key_path: Optional[Union[str, Path]] = None,
    ex06_root: Optional[Union[str, Path]] = None,
    require_seal: bool = True,
) -> Tuple[bool, str]:
    """Verifica gov-manifest-v2 + sigillo off-repo EX-06 gov-seal-v1; fail-closed su inline HMAC o
    assenza.
    """
    if has_forbidden_inline_hmac(manifest_data):
        return False, "forbidden_inline_hmac_in_manifest"
    if not require_seal:
        return True, "UNVERIFIED_MANIFEST_ONLY"
    res_repo = Path(repo_root).resolve()
    try:
        seal_p = resolve_governance_seal_path(res_repo, key_path=key_path, ex06_root=ex06_root)
    except OSError as exc:
        return False, (
            "reparse_seal_path" if "reparse" in str(exc).lower() else "invalid_seal_path"
        )
    if not seal_p.is_file():
        return False, "missing_seal"
    try:
        seal = json.loads(
            seal_p.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup_pairs_hook
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return False, "corrupt_seal"
    if not isinstance(seal, dict) or seal.get("schema_version") != GOV_SEAL_SCHEMA_VERSION:
        return False, "invalid_seal_schema"
    if seal.get("repo_hash12") != repo_path_hash12(res_repo):
        return False, "seal_repo_mismatch"
    if (
        str(seal.get("combined_sha256") or "").lower()
        != str(manifest_data.get("combined_sha256") or "").lower()
    ):
        return False, "seal_combined_sha256_mismatch"
    lp = (
        Path(lock_file)
        if lock_file is not None
        else (res_repo / "nk_tracking" / "governance_lock.json")
    )
    if lp.is_file() and str(seal.get("manifest_sha256") or "").lower() != _lf_sha256_bytes(
        lp.read_bytes()
    ):
        return False, "seal_manifest_sha256_mismatch"
    sig = seal.get("hmac_sha256")
    if not is_valid_sha256_hex(sig):
        return False, "invalid_hmac_format"
    try:
        key_bytes = _read_report_key_bytes(
            resolve_governance_hmac_key_path(key_path, repo_root=res_repo)
        )
    except (OSError, ValueError):
        return False, "missing_hmac_key"
    return (
        (True, "ok")
        if hmac.compare_digest(compute_governance_seal_hmac(seal, key_bytes), str(sig).lower())
        else (False, "hmac_mismatch")
    )


def load_verified_governance_lock_files(
    repo_root: Path,
    *,
    require_seal: bool = True,
    key_path: Optional[Union[str, Path]] = None,
    ex06_root: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str, Optional[Dict[str, str]]]:
    """Verifica in sola stdlib schema, reparse, combined_sha256 e sigillo EX-06 di
    governance_lock.json.
    """
    try:
        res_repo = Path(repo_root).resolve()
    except OSError as exc:
        return False, str(exc), None
    nk_dir = res_repo / "nk_tracking"
    lp = nk_dir / "governance_lock.json"
    if _has_reparse_chain(nk_dir) or _has_reparse_chain(lp):
        return False, "reparse_governance_lock", None
    if not lp.is_file():
        return False, f"governance_lock_missing:{lp}", None
    try:
        data, _, _ = _parse_pure_manifest_bytes(lp.read_bytes())
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return False, str(exc), None
    if data.get("schema_version") not in (None, GOV_MANIFEST_SCHEMA_VERSION):
        return False, "invalid_manifest_schema", None
    files_map = data["files"]
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in files_map.items()):
        return False, "invalid_files_entry", None
    ok_seal, seal_reason = verify_governance_lock_seal(
        res_repo,
        data,
        lp,
        key_path=key_path,
        ex06_root=ex06_root,
        require_seal=require_seal,
    )
    if not ok_seal:
        return False, seal_reason, None
    return True, "ok", {str(k): str(v) for k, v in files_map.items()}


def backup_governance_seal(
    repo_root: Union[str, Path], *, ex06_root: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """Salva copia di backup atomica .bak del sigillo EX-06 prima di co-swap 2PC."""
    res_repo = Path(repo_root).resolve()
    seal_p = resolve_governance_seal_path(res_repo, ex06_root=ex06_root)
    bak_p = seal_p.with_suffix(seal_p.suffix + ".bak")
    with FailClosedNamedMutex(
        f"{GOV_SEAL_MUTEX_PREFIX}_{repo_path_hash12(res_repo)}", wait_ms=5000
    ):
        if not seal_p.is_file():
            return {"existed": False, "seal_path": str(seal_p), "bak_path": str(bak_p)}
        raw = seal_p.read_bytes().decode("utf-8")
        ok, err = atomic_write_text(bak_p, raw, reparse_check=is_reparse_entry)
        if not ok:
            raise OSError(f"Backup sigillo EX-06 fallito: {err}")
        return {"existed": True, "seal_path": str(seal_p), "bak_path": str(bak_p)}


def restore_governance_seal_backup(
    repo_root: Union[str, Path], backup_state: Optional[Mapping[str, Any]]
) -> None:
    """Ripristina il sigillo EX-06 dallo stato .bak durante il rollback 2PC."""
    if not backup_state:
        return
    res_repo, seal_p = Path(repo_root).resolve(), Path(str(backup_state["seal_path"]))
    bak_p = Path(str(backup_state["bak_path"]))
    with FailClosedNamedMutex(
        f"{GOV_SEAL_MUTEX_PREFIX}_{repo_path_hash12(res_repo)}", wait_ms=5000
    ):
        if backup_state.get("existed") and bak_p.is_file():
            atomic_write_text(
                seal_p, bak_p.read_text(encoding="utf-8"), reparse_check=is_reparse_entry
            )
        elif not backup_state.get("existed") and seal_p.is_file() and not is_reparse_entry(seal_p):
            seal_p.unlink(missing_ok=True)
        if bak_p.is_file() and not is_reparse_entry(bak_p):
            bak_p.unlink(missing_ok=True)


def cleanup_governance_seal_backup(backup_state: Optional[Mapping[str, Any]]) -> None:
    """Elimina il file .bak dopo commit 2PC finalizzato."""
    if not backup_state or not backup_state.get("bak_path"):
        return
    bak_p = Path(str(backup_state["bak_path"]))
    if bak_p.is_file() and not is_reparse_entry(bak_p):
        bak_p.unlink(missing_ok=True)


__all__ = [
    "FORBIDDEN_INLINE_HMAC_KEYS",
    "GOV_LOCK_EXTRA_REPO_FILES",
    "GOV_LOCK_KEY_MUTEX",
    "GOV_MANIFEST_SCHEMA_VERSION",
    "GOV_SEAL_HMAC_DOMAIN",
    "GOV_SEAL_MUTEX_PREFIX",
    "GOV_SEAL_SCHEMA_VERSION",
    "backup_governance_seal",
    "build_governance_manifest_dict",
    "cleanup_governance_seal_backup",
    "collect_extra_governance_tcb_hashes",
    "compute_governance_seal_hmac",
    "ensure_governance_lock_hmac_key",
    "has_forbidden_inline_hmac",
    "is_extra_governance_tcb_rel",
    "load_verified_governance_lock_files",
    "requires_governance_hmac",
    "resolve_ex06_hub_root",
    "resolve_governance_hmac_key_path",
    "resolve_governance_seal_path",
    "resolve_temp_only_env_override",
    "restore_governance_seal_backup",
    "verify_governance_lock_seal",
    "write_governance_lock_seal",
]
