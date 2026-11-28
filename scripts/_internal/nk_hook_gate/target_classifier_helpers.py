"""Helper per pytest isolato, Online lock e classificatori governance di target_classifier."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_common.constants import NK_LOCK_FILENAMES
from _internal.nk_hook_gate.constants import (
    _PYTEST_CLOUD_DRIVE_MARKERS,
    _PYTEST_ISOLATED_SAFE_RUNNERS,
    _PYTEST_TEMP_SAFE_MARKERS,
    _strip_wrapping_quotes,
    extract_cd_target,
)
from _internal.nk_hook_gate.constants_patterns import _CD_SHELL_VERBS, has_stdin_shell_exec
from _internal.nk_hook_gate.guard_helpers_v4 import check_unbalanced_quotes_fail_closed
from _internal.nk_hook_gate.path_safety import (
    _canonical_path,
    _cmd_mentions_nk_proget_online,
    _deny_online_readonly,
    _is_nk_proget_online_target,
    _resolve_effective_hub_root,
    _resolve_target_path,
)

_PYTEST_DIRECT_CMD_RE = re.compile(
    r"(?:^|[;&|(\n\r]\s*|&&\s*|\|\|\s*)(?:[\"']?[^\s\"';|&]*[/\\])?pytest(?:\.exe)?(?=$|\s)"
    r"|(?:^|\s)-m\s+pytest(?=$|\s)",
    re.IGNORECASE,
)
_PLATFORM_CMD_PYTEST_RE = re.compile(r"--cmd(?:=|\s+)[\"']?[^\n\"']*?\bpytest(?:\.exe)?(?=$|\s)", re.IGNORECASE)
_ONLINE_MUTATING_SCRIPT_RE = re.compile(r"\b(?:win32_2pc_engine|external_project_scaffolder)(?:\.py)?\b", re.IGNORECASE)
_ONLINE_GIT_WRITE_RE = re.compile(r"\bgit(?:\.exe)?\b[^\n;|&]*\b(?:add|commit|rm|mv|checkout|restore|reset|clean|merge|rebase|apply|stash|cherry-pick|push|pull|fetch)\b", re.IGNORECASE)
_ONLINE_ORACLE_WRITE_RE = re.compile(r"\boracle-lock\b[^\n;|&]*\b(?:freeze|create)\b", re.IGNORECASE)
_ORACLE_LOCK_FREEZE_RE = re.compile(r"\boracle-lock\b[^\n;|&]*?\b(?:freeze|create)(?=$|\s)", re.IGNORECASE)
_ORACLE_LOCK_VERIFY_RE = re.compile(r"\boracle-lock\b[^\n;|&]*?\bverify(?=$|\s)", re.IGNORECASE)
_LOCK_NAMES = tuple(name.lower() for name in NK_LOCK_FILENAMES)
_CD_SKIP_FLAGS = frozenset(("/d", "-path", "-literalpath", "-lp", "-p"))
_CD_INLINE_PREFIXES = ("-path:", "-literalpath:", "-lp:", "-path=", "-literalpath=", "-lp=")


def _find_seg_python_script(seg: str) -> Optional[tuple[List[tuple[str, str, bool]], int, str]]:
    """Individua token, indice e path normalizzato dello script Python invocato nel segmento."""
    from _internal.nk_hook_gate.shell_ast_paths import _find_invoked_script_index
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    tokens = _tokenize_shell_tokens(seg)
    if not tokens:
        return None
    words = [u for _, u, _ in tokens]
    first_idx = 1 if len(words) > 1 and words[0] == "&" else 0
    v0 = _norm_cmd_verb(words[first_idx]) if first_idx < len(words) else ""
    if v0 not in ("python", "python3", "py"):
        return None
    s_idx = _find_invoked_script_index(words, first_idx, v0)
    if s_idx is None or s_idx >= len(tokens):
        return None
    return tokens, s_idx, _strip_wrapping_quotes(words[s_idx]).replace("\\", "/").lower()


def _invoked_safe_runner_basename(seg: str) -> str:
    """Restituisce il basename esatto dello script sicuro invocato, escludendo argomenti o path Temp."""
    hit = _find_seg_python_script(seg)
    if hit is None:
        return ""
    _, _, sc_norm = hit
    if not sc_norm.endswith(".py") or any(bad in sc_norm for bad in ("..", "scratch/", "%temp%", "$env:temp", "/tmp/", "appdata/local/temp", "nk_sandbox_")):
        return ""
    if "/" in sc_norm and not (sc_norm.startswith("scripts/") or "/scripts/" in sc_norm):
        return ""
    return os.path.basename(sc_norm)


def _strip_invoked_python_script_path(cmd_text: str) -> str:
    """Esclude il path dello script Python invocato sotto scripts/ prima del controllo dir protette."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    segs = _split_shell_segments(cmd_text)
    if not segs:
        return cmd_text
    cleaned_segs: List[str] = []
    for seg in segs:
        hit = _find_seg_python_script(seg)
        if hit is not None:
            tokens, s_idx, sc_norm = hit
            if sc_norm.endswith(".py") and ".." not in sc_norm and "scratch/" not in sc_norm and (sc_norm.startswith("scripts/") or "/scripts/" in sc_norm):
                raw_toks = [raw for raw, _, _ in tokens]
                raw_toks[s_idx] = "__invoked_py_script__"
                cleaned_segs.append(" ".join(raw_toks))
                continue
        cleaned_segs.append(seg)
    return " ; ".join(cleaned_segs)


def _is_temp_root_path(path: Path) -> bool:
    """Verifica se il percorso risiede sotto TEMP locale o directory pytest-of-*."""
    canon_str = _canonical_path(path).as_posix().lower().rstrip("/") + "/"
    if any(m in canon_str for m in ("/appdata/local/temp/", "/tmp/", "/pytest-of-")):
        return True
    temp_cands = [tempfile.gettempdir()]
    for k in ("TEMP", "TMP", "TMPDIR"):
        if val := os.environ.get(k, "").strip():
            temp_cands.append(val)
    if la := os.environ.get("LOCALAPPDATA", "").strip():
        temp_cands.append(os.path.join(la, "Temp"))
    p_canon = _canonical_path(path)
    return any((tc_c := _canonical_path(tc)) == p_canon or tc_c in p_canon.parents for tc in temp_cands)


def _is_non_temp_pytest_token(tok: str, prev_tok: Optional[str], markers: Tuple[str, ...]) -> Optional[bool]:
    """Valuta un singolo token pytest: False=fuori temp, True=temp confermato, None=neutro."""
    if tok.startswith("--rootdir="):
        val = tok.split("=", 1)[1].strip("\"'")
        return any(m in val for m in markers)
    if tok.startswith("-") or tok in ("pytest", "pytest.exe", "python", "python.exe", "python3", "py"):
        return None
    if prev_tok in ("-m", "-p", "-o", "-k", "--basetemp", "--cov", "--cov-report"):
        return None
    if tok.startswith("basetemp="):
        return None
    if "tests" in tok or tok.endswith(".py") or ".py::" in tok or "/" in tok:
        return any(m in tok for m in markers)
    return None


def _segment_targets_temp_isolated(seg_low: str, temp_sys: str) -> bool:
    """Verifica che tutti i target di pytest nel segmento siano confinati in TEMP/sandbox."""
    raw_tokens = re.findall(r'"[^"]*"|\'[^\']*\'|\S+', seg_low)
    tokens = [tok.strip("\"'()[]{}") for tok in raw_tokens if tok.strip("\"'()[]{}")]
    markers = _PYTEST_TEMP_SAFE_MARKERS + ((temp_sys,) if len(temp_sys) > 3 else ())
    has_temp_target = False
    for idx, tok in enumerate(tokens):
        verdict = _is_non_temp_pytest_token(tok, tokens[idx - 1] if idx > 0 else None, markers)
        if verdict is False:
            return False
        if verdict is True:
            has_temp_target = True
    return has_temp_target


def _is_seg_isolated_pytest_violation(
    cmd_str: str, seg: str, proj_is_temp: bool, proj_markers: set[str], temp_sys: str
) -> bool:
    """Valuta un singolo segmento shell contro [RULE-WIN32-ISOLATED-PYTEST]."""
    from _internal.nk_hook_gate.shell_write_detector import _mask_balanced_prompt_payloads, _strip_readonly_search_patterns

    seg_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_str, seg))
    seg_low = seg_clean.replace("\\", "/").lower()
    is_pr_cmd = "platform_runner.py" in seg_low and "--pytest-isolated" not in seg_low and bool(_PLATFORM_CMD_PYTEST_RE.search(seg_low))
    if not (_PYTEST_DIRECT_CMD_RE.search(seg_low) or is_pr_cmd):
        return False
    invoked_runner = _invoked_safe_runner_basename(seg_clean)
    if (invoked_runner == "platform_runner.py" and "--pytest-isolated" in seg_low.split()) or invoked_runner in _PYTEST_ISOLATED_SAFE_RUNNERS:
        return False
    has_cloud = any(m in seg_low for m in _PYTEST_CLOUD_DRIVE_MARKERS)
    has_proj = (not proj_is_temp) and any(pm in seg_low for pm in proj_markers)
    return has_cloud or has_proj or ((not proj_is_temp) and not _segment_targets_temp_isolated(seg_low, temp_sys))


def _classify_isolated_pytest_violation(cmd_str: str, cmd_deobf: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Blocca pytest diretto su Drive FS o Hub fuori %TEMP% ([RULE-WIN32-ISOLATED-PYTEST])."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments, _unwrap_shell_subcommands

    proj_canon, eff_root = _canonical_path(project_root), _resolve_effective_hub_root(project_root)
    proj_is_temp = _is_temp_root_path(proj_canon) and _is_temp_root_path(eff_root)
    proj_markers = {proj_canon.as_posix().lower(), eff_root.as_posix().lower(), str(project_root).replace("\\", "/").lower()} - {"", "/"}
    temp_sys = _canonical_path(tempfile.gettempdir()).as_posix().lower()

    for cand in [cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str)]:
        for seg in _split_shell_segments(cand) or [cand]:
            if _is_seg_isolated_pytest_violation(cmd_str, seg, proj_is_temp, proj_markers, temp_sys):
                return {"decision": "deny", "reason": "[RULE-WIN32-ISOLATED-PYTEST] Direct pytest execution on Drive FS / Hub outside %TEMP% is blocked; use python -B -u scripts/platform_runner.py --pytest-isolated --targets ..."}
    return None


def _segments_cd_into_online(cand: str, project_root: Path) -> bool:
    """Traccia cd/cd/d/Set-Location nei segmenti per rilevare ingressi relativi in NK Proget/Online/."""
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens
    cwd = project_root
    for seg in _split_shell_segments(cand) or [cand]:
        toks = _tokenize_shell_tokens(seg)
        if toks is None:
            if "online" in seg.lower():
                return True
            continue
        if not toks:
            continue
        if cd_arg := extract_cd_target(toks, _norm_cmd_verb, _CD_SHELL_VERBS, _CD_SKIP_FLAGS, _CD_INLINE_PREFIXES):
            cwd = _resolve_target_path(cd_arg, cwd)
            if _is_nk_proget_online_target(cwd):
                return True
    return False


def _has_online_mut_trigger(cand_clean: str, has_mut: bool) -> bool:
    """Verifica trigger di scrittura su Online per segmento gia ripulito."""
    return has_mut or bool(_ONLINE_MUTATING_SCRIPT_RE.search(cand_clean) or _ONLINE_GIT_WRITE_RE.search(cand_clean) or _ONLINE_ORACLE_WRITE_RE.search(cand_clean))


def _check_cmd_online_mutation(cmd_str: str, cmd_deobf: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Blocca mutazioni shell, redirezioni, 2PC, scaffolder, git write o oracle-lock freeze verso Online/."""
    from _internal.nk_hook_gate.shell_parser import _extract_archive_targets, _extract_output_flag_targets, _extract_redirection_targets, _norm_cmd_verb, _split_shell_segments, _tokenize_shell_tokens, _unwrap_shell_subcommands
    from _internal.nk_hook_gate.shell_search_mask import _strip_readonly_search_patterns
    from _internal.nk_hook_gate.shell_write_detector import _has_non_redirection_write_indicator, _mask_balanced_prompt_payloads
    cands = (cmd_str, cmd_deobf, *_unwrap_shell_subcommands(cmd_str))
    all_rt: List[str] = []
    for cand in cands:
        all_rt.extend(_extract_redirection_targets(cand) + _extract_output_flag_targets(cand) + _extract_archive_targets(cand))
    for rt in all_rt:
        if _cmd_mentions_nk_proget_online(rt) or _is_nk_proget_online_target(_resolve_target_path(rt, project_root)):
            return _deny_online_readonly()
    has_non_null_redir = any(_strip_wrapping_quotes(rt).replace("\\", "/").lower() not in ("nul", "/dev/null", "$null") for rt in all_rt)
    has_mut = _has_non_redirection_write_indicator(cmd_str) or has_non_null_redir or any(has_stdin_shell_exec(c, _split_shell_segments, _tokenize_shell_tokens, _norm_cmd_verb) for c in cands)
    for cand in cands:
        cand_clean = _strip_readonly_search_patterns(_mask_balanced_prompt_payloads(cmd_str, cand))
        if (_cmd_mentions_nk_proget_online(cand_clean) or _segments_cd_into_online(cand, project_root)) and _has_online_mut_trigger(cand_clean, has_mut):
            return _deny_online_readonly()
    return None


def _check_online_or_malformed_quotes(cmd_str: str, cmd_deobf: str, project_root: Path) -> Optional[Dict[str, Any]]:
    """Verifica Online lock prioritario e quindi quote shell non bilanciate."""
    return _check_cmd_online_mutation(cmd_str, cmd_deobf, project_root) or check_unbalanced_quotes_fail_closed(cmd_deobf)


def _classify_gov_target_artifact(cand: Path, cand_parts_low: List[str], cand_name_low: str) -> Optional[Dict[str, Any]]:
    """Blocca scritture dirette fuori .staging/ verso lock, tensor_sessions, commit_train, baseline e checkpoint."""
    if cand_name_low in _LOCK_NAMES:
        return {"decision": "deny", "reason": f"Direct write to {cand.name} outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."}
    if "nk_tracking" in cand_parts_low and ("tensor_sessions" in cand_parts_low or cand_name_low == "active.json"):
        return {"decision": "deny", "reason": "Direct write to nk_tracking/tensor_sessions/ or ACTIVE.json outside .staging/ is forbidden."}
    if "nk_tracking" in cand_parts_low and "commit_train" in cand_parts_low:
        return {"decision": "deny", "reason": "Direct write to nk_tracking/commit_train/ outside .staging/ is forbidden."}
    if cand_name_low == "quality_baseline.json":
        return {"decision": "deny", "reason": "Direct write to quality_baseline.json outside .staging/ is forbidden."}
    if cand_name_low.startswith("checkpoint_") and cand_name_low.endswith(".json"):
        return {"decision": "deny", "reason": "Direct write or creation of checkpoint_*.json outside .staging/ is forbidden (D-02)."}
    return None


def _classify_oracle_lock_seg(seg_low: str, seg_has_write_ind: bool) -> Optional[Dict[str, Any]]:
    """Valuta un singolo segmento shell per nk_transcript_tools.py oracle-lock."""
    if "nk_transcript_tools.py" not in seg_low or "oracle-lock" not in seg_low:
        return None
    if _ORACLE_LOCK_FREEZE_RE.search(seg_low):
        if "holdout" in seg_low or "tests_holdout_lock" in seg_low:
            return {"decision": "deny", "reason": "Mutating holdout oracle lock via CLI is forbidden ([RULE-ORACLE-LOCK])."}
        return {"decision": "ask", "reason": "Re-freezing oracle_lock.json requires explicit user approval ([RULE-ORACLE-LOCK])."}
    if _ORACLE_LOCK_VERIFY_RE.search(seg_low):
        return {} if not seg_has_write_ind else None
    return None


def _pick_oracle_lock_verdict(results: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for dec in ("deny", "ask"):
        if (hit := next((r for r in results if r.get("decision") == dec), None)) is not None:
            return hit
    return {} if any(r == {} for r in results) else None


def _classify_oracle_lock_cli_cmd(cmd_low: str, has_write_ind: bool) -> Optional[Dict[str, Any]]:
    """Gestisce il gate CLI nk_transcript_tools.py oracle-lock (verify/freeze/create) per segmento."""
    from _internal.nk_hook_gate.shell_parser import _split_shell_segments

    results = [res for seg in (_split_shell_segments(cmd_low) or [cmd_low]) if (res := _classify_oracle_lock_seg(seg, has_write_ind)) is not None]
    return _pick_oracle_lock_verdict(results)


def _classify_shell_gov_artifact_write(sanitized_cmd: str) -> Optional[Dict[str, Any]]:
    """Blocca scritture shell dirette su lock, tensor_sessions, commit_train, quality_baseline e PATCH_NOTES."""
    if any(lf in sanitized_cmd for lf in _LOCK_NAMES):
        return {"decision": "deny", "reason": "Direct write to oracle_lock.json outside .staging/ is forbidden ([RULE-ORACLE-LOCK])."}
    if "tensor_sessions" in sanitized_cmd or ("nk_tracking" in sanitized_cmd and "active.json" in sanitized_cmd):
        return {"decision": "deny", "reason": "Direct write to nk_tracking/tensor_sessions/ or ACTIVE.json outside .staging/ is forbidden."}
    if "commit_train" in sanitized_cmd:
        return {"decision": "deny", "reason": "Direct write to nk_tracking/commit_train/ outside .staging/ is forbidden."}
    if "quality_baseline.json" in sanitized_cmd:
        return {"decision": "deny", "reason": "Direct shell write to quality_baseline.json outside .staging/ is forbidden."}
    if "patch_notes.md" in sanitized_cmd:
        return {"decision": "deny", "reason": "Destructive shell write to PATCH_NOTES.md is forbidden; use prepend-only edit_file."}
    return None
