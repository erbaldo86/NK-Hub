# -*- coding: utf-8 -*-
"""Guardie di sicurezza pure stdlib: confinement %TEMP%, anti-reparse Win32, chiave HMAC e NK-Dyn-*."""

from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import tempfile
from typing import Any, Iterable, List, Mapping

from _internal.nk_common.nvme_storage_guards import resolve_local_appdata_dir
from _internal.nk_mission_hub.contracts import (
    ALLOWLISTED_SKILLS,
    ContractValidationError,
    FORBIDDEN_DYNAMIC_TOOLS,
    is_valid_dynamic_agent_name,
)

_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_STRICT_MISSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_FORBIDDEN_DYN_TOOLS_EXT = FORBIDDEN_DYNAMIC_TOOLS | frozenset({
    "list_resources", "read_resource", "search_web", "generate_image",
    "image-generator", "image_generator", "schedule",
})
MIN_HMAC_KEY_BYTES: int = 32
_FILE_ATTRIBUTE_REPARSE_POINT: int = 0x400


class SecurityConfinementError(ValueError):
    """Errore fail-closed su violazione confinement, reparse point, entropia o guardie NK-Dyn-*."""


def validate_strict_mission_id(mission_id: str) -> str:
    """Valida mission_id contro regex stretta, caratteri ADS/traversal e nomi riservati Win32."""
    raw = str(mission_id or "")
    if not raw or raw != raw.strip():
        raise SecurityConfinementError(f"Unsafe mission_id whitespace/empty: {mission_id!r}")
    if any(ch in raw for ch in ("/", "\\", ":", "..", "\x00")) or raw.endswith((".", " ")):
        raise SecurityConfinementError(f"Unsafe mission_id characters: {mission_id!r}")
    if raw.upper() in _WINDOWS_RESERVED_NAMES:
        raise SecurityConfinementError(f"Reserved Windows device name for mission_id: {mission_id!r}")
    if not _STRICT_MISSION_ID_RE.fullmatch(raw):
        raise SecurityConfinementError(f"mission_id must match ^[A-Za-z0-9][A-Za-z0-9_-]{{0,63}}$: {mission_id!r}")
    return raw


def is_reparse_point(path: Path) -> bool:
    """Rileva symlink o Win32 reparse point/junction (st_file_attributes & 0x400)."""
    try:
        if path.is_symlink():
            return True
        st = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def assert_no_reparse_chain(target: Path) -> None:
    """Verifica l'assenza di symlink/reparse point sul target e su ogni antenato esistente."""
    cur = Path(os.path.abspath(str(target)))
    while True:
        if is_reparse_point(cur):
            raise SecurityConfinementError(f"Reparse point or symlink forbidden: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _is_under_dir(path: Path, base: Path) -> bool:
    try:
        return path.resolve(strict=False).is_relative_to(base.resolve(strict=False))
    except OSError:
        return False


def _validate_temp_root() -> Path:
    raw_temp = Path(tempfile.gettempdir())
    assert_no_reparse_chain(raw_temp)
    resolved_temp = raw_temp.resolve(strict=False)
    gemini_dir = Path.home().resolve(strict=False) / ".gemini"
    if any(p.lower() == ".gemini" for p in resolved_temp.parts) or _is_under_dir(resolved_temp, gemini_dir):
        raise SecurityConfinementError(f"TEMP cannot point inside .gemini: {resolved_temp}")

    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        la_res = Path(local_app).resolve(strict=False)
        if resolved_temp == la_res or _is_under_dir(resolved_temp, la_res / "nk_hub"):
            raise SecurityConfinementError(f"EX-06 violation: TEMP cannot point to LOCALAPPDATA root or nk_hub: {resolved_temp}")
    return resolved_temp


def get_confined_base_dir() -> Path:
    """Restituisce %TEMP%/nk_mission_hub verificando assenza EX-06 e reparse points."""
    temp_root = _validate_temp_root()
    base = temp_root / "nk_mission_hub"
    assert_no_reparse_chain(base)
    return base


def get_mission_hmac_key_dir() -> Path:
    """Restituisce directory chiave HMAC: parent di NK_MISSION_HMAC_KEY_PATH oppure %LOCALAPPDATA%/nk_hub."""
    env_path = os.environ.get("NK_MISSION_HMAC_KEY_PATH", "").strip()
    key_dir = Path(env_path).expanduser().parent if env_path else (resolve_local_appdata_dir() / "nk_hub")
    assert_no_reparse_chain(key_dir)
    return key_dir


def validate_confined_mission_path(base_dir: Path, target: Path) -> Path:
    """Verifica confinement in %TEMP%/nk_mission_hub e assenza reparse su target e antenati."""
    assert_no_reparse_chain(target)
    resolved_base = base_dir.resolve(strict=False)
    resolved_target = target.resolve(strict=False)
    if not resolved_target.is_relative_to(resolved_base):
        raise SecurityConfinementError(f"Path escapes %TEMP%/nk_mission_hub confinement: {resolved_target}")
    return resolved_target


def _validate_key_confinement(base_dir: Path, key_path: Path) -> None:
    assert_no_reparse_chain(base_dir)
    assert_no_reparse_chain(key_path)
    if not key_path.resolve(strict=False).is_relative_to(base_dir.resolve(strict=False)):
        raise SecurityConfinementError(f"Key path escapes base_dir confinement: {key_path}")


def validate_cli_input_path(input_path: Path) -> Path:
    """Valida il percorso --input rifiutando reparse point, ~/.gemini e %LOCALAPPDATA% (fuori %TEMP%)."""
    assert_no_reparse_chain(input_path)
    resolved = input_path.resolve(strict=False)
    gemini_dir = Path.home().resolve(strict=False) / ".gemini"
    if any(p.lower() == ".gemini" for p in resolved.parts) or _is_under_dir(resolved, gemini_dir):
        raise SecurityConfinementError(f"--input path under .gemini is forbidden: {resolved}")

    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        la_res = Path(local_app).resolve(strict=False)
        temp_res = _validate_temp_root()
        in_nk_hub_la = _is_under_dir(resolved, la_res / "nk_hub")
        in_la_outside_temp = _is_under_dir(resolved, la_res) and not _is_under_dir(resolved, temp_res)
        if in_nk_hub_la or in_la_outside_temp:
            raise SecurityConfinementError(f"EX-06: --input path under LOCALAPPDATA is forbidden: {resolved}")
    return resolved


def load_or_create_key_atomic(base_dir: Path, lock_ctx_factory: Any) -> bytes:
    """Crea o legge .mission_hmac.key sotto lock atomico con O_EXCL e >= 32 byte."""
    key_path = base_dir / ".mission_hmac.key"
    _validate_key_confinement(base_dir, key_path)
    with lock_ctx_factory(base_dir):
        _validate_key_confinement(base_dir, key_path)
        base_dir.mkdir(parents=True, exist_ok=True)
        if key_path.is_file():
            raw = key_path.read_bytes().strip()
            if len(raw) < MIN_HMAC_KEY_BYTES:
                raise SecurityConfinementError("HMAC keyfile entropy < 32 bytes")
            return raw
        try:
            fd = os.open(str(key_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
            try:
                secret_bytes = secrets.token_hex(32).encode("ascii")
                os.write(fd, secret_bytes)
                os.fsync(fd)
            finally:
                os.close(fd)
            return secret_bytes
        except FileExistsError:
            raw = key_path.read_bytes().strip()
            if len(raw) < MIN_HMAC_KEY_BYTES:
                raise SecurityConfinementError("HMAC keyfile entropy < 32 bytes")
            return raw


def _is_forbidden_dyn_tool(tool_name: str) -> bool:
    low = str(tool_name or "").strip().lower()
    if not low or low in _FORBIDDEN_DYN_TOOLS_EXT:
        return True
    return any(tok in low for tok in ("mcp", "subagent", "swarm", "workflow"))


def _extract_tool_entries(key: Any, val: Any, errors: List[str]) -> List[str]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Iterable):
        errors.append(f"{key} must be a sequence of tool names")
        return []
    entries: List[str] = []
    for item in val:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{key} contains invalid tool entry")
        else:
            entries.append(item.strip())
    return entries


def _validate_dyn_tools_and_flags(raw: Mapping[str, Any], errors: List[str]) -> None:
    collected_tools: List[str] = []
    for key, val in raw.items():
        norm_k = str(key).lower().replace("_", "")
        if norm_k in ("enablemcptools", "enablesubagenttools") and val is not False:
            errors.append(f"Privilege flag {key} must be strictly False")
        elif norm_k in ("allowedtools", "tools"):
            collected_tools.extend(_extract_tool_entries(key, val, errors))
    if not collected_tools:
        errors.append("tools/allowed_tools must be non-empty")
    for tool in collected_tools:
        if _is_forbidden_dyn_tool(tool):
            errors.append(f"Forbidden tool in DynamicAgentSpecV1: {tool!r}")


def _validate_dyn_criteria_and_runs(raw: Mapping[str, Any], errors: List[str]) -> None:
    crit = raw.get("graduation_criteria")
    if not isinstance(crit, (list, tuple)) or not [c for c in crit if isinstance(c, str) and c.strip()]:
        errors.append("graduation_criteria must contain at least one criterion")
    try:
        runs = raw.get("min_successful_runs", 3)
        if isinstance(runs, bool) or int(runs) < 1:
            errors.append("min_successful_runs must be >= 1")
    except (TypeError, ValueError, ContractValidationError):
        errors.append("min_successful_runs must be an integer >= 1")


def validate_dynamic_spec_mapping(raw: Mapping[str, Any]) -> List[str]:
    """Valida una mappa DynamicAgentSpecV1 su regex stretta, chiavi privilegio e tool vietati."""
    errors: List[str] = []
    name = str(raw.get("name") or "").strip()
    if not is_valid_dynamic_agent_name(name):
        errors.append(f"Invalid dynamic agent name {name!r}: must match ^NK-Dyn-[A-Za-z0-9][A-Za-z0-9_-]{{0,39}}$")
    skill = str(raw.get("skill") or "").strip()
    if skill not in ALLOWLISTED_SKILLS:
        errors.append(f"Disallowed skill {skill!r}")
    _validate_dyn_tools_and_flags(raw, errors)
    _validate_dyn_criteria_and_runs(raw, errors)
    return errors
