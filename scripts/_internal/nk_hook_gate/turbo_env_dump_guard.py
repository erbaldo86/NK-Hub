# [ROLE]: Shell env-dump, CSRF/LS_ADDRESS secret guards, wrapper index, and pure RO/delete parsers.
"""Guardie shell pure-stdlib per env-dump, CSRF/LS_ADDRESS, wrapper env e parser RO/delete."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from _internal.nk_hook_gate import _env_flag_takes_value, _is_env_assign_tok, _is_shell_meta_tok
from _internal.nk_hook_gate.constants import (
    _CMD_DELETE_VERBS,
    _D4_LOCK_NAMES,
    _D4_SENSITIVE_PARTS,
    _QUERY_PATH_HINT_RE,
    _RO_FILTER_KEYS,
    _RO_PATH_KEYS,
    _RO_QUERY_KEYS,
)
from _internal.nk_hook_gate.ro_security_rules import (
    has_dangerous_exec_env_override,
    has_shell_csrf_bypass,
    has_shell_ls_addr_tamper,
    is_extended_env_dump_words,
    strip_shell_redir_tokens,
)

_CSRF_ENV_TOKEN_RE = re.compile(r"\bantigravity_csrf_token\b", re.IGNORECASE)
_RAW_CSRF_VAR_RE = re.compile(
    r"(?:%antigravity_csrf_token%|\$\{?antigravity_csrf_token\b"
    r"|\benv:[^\s;|&\"']*csrf|\bgetenvironmentvariable(?:\s*\.\s*invoke)?\s*\([^)]*(?:csrf|\+))",
    re.IGNORECASE,
)
_LS_ADDR_PAT = r"ANTIGRAVITY_LS_ADDRESS"
_LS_ADDR_ENV_PROV = r"(?:(?<!\$)(?<!\$\{)\bEnv:|(?:Microsoft\.PowerShell\.Core[\\/])?Environment::)"
_LS_ADDR_PS_MUT = (
    r"(?:(?:Set|New|Clear|Remove|Copy|Move|Rename)-Item(?:Property)?"
    r"|(?:Set|Add|Clear)-Content|Out-File|si|ni|ri|cli|cpi|mi|sc|ac|del|rm|erase|rd)"
)
_LS_ADDR_TAMPER_RE = re.compile(
    rf"(?:\$\{{?env:{_LS_ADDR_PAT}\}}?\s*=|(?:^|[\s;|&({{\"']){_LS_ADDR_PAT}=\S*"
    rf"|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_LS_ADDR_PAT}\s*="
    rf"|\b{_LS_ADDR_PS_MUT}\b(?=[^\n\r;|&}}]*\b{_LS_ADDR_PAT}\b)"
    rf"(?=[^\n\r;|&}}]*{_LS_ADDR_ENV_PROV})"
    rf"|\bSetEnvironmentVariable(?:\s*\.\s*Invoke)?\s*\([^\n\r;]*{_LS_ADDR_PAT}"
    rf"|\bsetx(?:\.exe)?\b[^\n\r;|&]*\b{_LS_ADDR_PAT}\b)",
    re.IGNORECASE,
)
_PS_GET_ALL_ENV_RE = re.compile(r"\bGetEnvironmentVariables(?:\s*\.\s*Invoke)?\s*\(", re.IGNORECASE)


def _is_active_conv_id(conv_id: Optional[str]) -> bool:
    return bool(conv_id and not conv_id.startswith("default_"))


def _is_d4_holdout_filename(name_low: str) -> bool:
    return (
        name_low in _D4_LOCK_NAMES
        or name_low.startswith(".env.")
        or name_low.endswith((".key", ".pem"))
    )


def _is_holdout_cand_parts(cand: Path, parts_low: List[str]) -> bool:
    name_low = cand.name.lower().split(":", 1)[0].rstrip(". ")
    if (
        "oracle_holdout" in parts_low
        or _is_d4_holdout_filename(name_low)
        or _D4_SENSITIVE_PARTS.intersection(parts_low)
    ):
        return True
    return any(
        parts_low[i] == "tests" and parts_low[i + 1] == "holdout" for i in range(len(parts_low) - 1)
    )


def _append_str_or_list(args: Dict[str, Any], keys: tuple[str, ...], dest: List[str]) -> None:
    for k in keys:
        val = args.get(k)
        if isinstance(val, str) and val.strip():
            dest.append(val)
        elif isinstance(val, list):
            dest.extend(str(x) for x in val if isinstance(x, str) and x.strip())


def _collect_ro_candidates(args: Dict[str, Any]) -> tuple[List[str], List[str]]:
    cands: List[str] = []
    filters: List[str] = []
    _append_str_or_list(args, _RO_PATH_KEYS, cands)
    _append_str_or_list(args, _RO_FILTER_KEYS, filters)
    for k in _RO_QUERY_KEYS:
        if (
            isinstance(qval := args.get(k), str)
            and qval.strip()
            and _QUERY_PATH_HINT_RE.search(qval)
        ):
            cands.append(qval)
    return cands, filters


def _is_env_wrap_verb(tok: str, norm_fn: Any) -> bool:
    v = norm_fn(tok)
    return (v[:-4] if v.endswith((".cmd", ".bat")) else v) == "env"


def _skip_single_env_wrapper(words: List[str], idx: int) -> int:
    n = len(words)
    while 0 <= idx < n:
        wl = words[idx].lower()
        if wl == "--":
            return idx + 1
        if _env_flag_takes_value(wl):
            idx += 2
        elif wl.startswith("-") or _is_env_assign_tok(words[idx]):
            idx += 1
        else:
            return idx
    return idx


def _advance_env_wrapper_idx(words: List[str], idx: int, norm_fn: Any) -> int:
    """Avanza oltre meta-token shell, assegnazioni VAR=val e wrapper `env` con relativi flag."""
    n = len(words)
    while 0 <= idx < n:
        w = words[idx]
        if _is_env_wrap_verb(w, norm_fn):
            idx = _skip_single_env_wrapper(words, idx + 1)
        elif _is_shell_meta_tok(w) or _is_env_assign_tok(w):
            idx += 1
        else:
            break
    return idx


def _split_verb_rest(seg_clean: str) -> tuple[str, List[str]]:
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    words = [u for _, u, _ in (_tokenize_shell_tokens(seg_clean) or [])]
    idx = _advance_env_wrapper_idx(words, 0, _norm_cmd_verb)
    if idx >= len(words):
        return "", []
    verb = _norm_cmd_verb(words[idx])
    return (verb[:-4] if verb.endswith((".cmd", ".bat")) else verb), words[idx + 1 :]


def _is_bare_env_wrapper_words(words: List[str], norm_fn: Any) -> bool:
    lead_i = 0
    while lead_i < len(words) and (
        _is_shell_meta_tok(words[lead_i]) or _is_env_assign_tok(words[lead_i])
    ):
        lead_i += 1
    if lead_i >= len(words) or not _is_env_wrap_verb(words[lead_i], norm_fn):
        return False
    return _advance_env_wrapper_idx(words, lead_i, norm_fn) >= len(words)


def _is_shell_env_dump_verb(verb: str, rest: List[str], seg_clean: str) -> bool:
    if verb == "printenv":
        return True
    if verb == "export":
        return (not rest) or any(w.startswith("-") and "p" in w[1:] for w in rest)
    if is_extended_env_dump_words(verb, rest, seg_clean):
        return True
    return verb == "set" and (
        (not rest) or (len(rest) == 1 and "=" not in rest[0] and not rest[0].startswith("-"))
    )


def _is_shell_env_dump_seg(seg_clean: str) -> bool:
    """Blocca dump env/printenv/set/export/declare/compgen/awk preservando Get-ChildItem Env:."""
    if _PS_GET_ALL_ENV_RE.search(seg_clean):
        return True
    from _internal.nk_hook_gate.shell_parser import _norm_cmd_verb, _tokenize_shell_tokens

    raw_words = [u for _, u, _ in (_tokenize_shell_tokens(seg_clean) or [])]
    words = strip_shell_redir_tokens(raw_words)
    if not words:
        return False
    if _is_bare_env_wrapper_words(words, _norm_cmd_verb):
        return True
    adv_i = _advance_env_wrapper_idx(words, 0, _norm_cmd_verb)
    verb = _norm_cmd_verb(words[adv_i]) if adv_i < len(words) else ""
    verb = verb[:-4] if verb.endswith((".cmd", ".bat")) else verb
    rest = words[adv_i + 1 :] if adv_i < len(words) else []
    return _is_shell_env_dump_verb(verb, rest, seg_clean)


def _check_shell_secret_or_env_dump(seg_clean: str) -> Optional[Dict[str, Any]]:
    """Blocca tamper LS_ADDRESS, accesso CSRF token, env git/rg pericolosi e dump env."""
    if _LS_ADDR_TAMPER_RE.search(seg_clean) or has_shell_ls_addr_tamper(seg_clean):
        return {
            "decision": "deny",
            "reason_code": "LS_ADDRESS_TAMPER_DENIED",
            "reason": "Hard-deny blocks tampering with ANTIGRAVITY_LS_ADDRESS.",
            "hard_deny": True,
        }
    if (
        _CSRF_ENV_TOKEN_RE.search(seg_clean)
        or _RAW_CSRF_VAR_RE.search(seg_clean)
        or has_shell_csrf_bypass(seg_clean)
    ):
        return {
            "decision": "deny",
            "reason_code": "CSRF_TOKEN_ACCESS_DENIED",
            "reason": "Hard-deny blocks reading or writing ANTIGRAVITY_CSRF_TOKEN.",
            "hard_deny": True,
        }
    if has_dangerous_exec_env_override(seg_clean):
        return {
            "decision": "deny",
            "reason_code": "TURBO_GIT_DENIED",
            "reason": "Hard-deny blocks dangerous Git/ripgrep execution environment overrides.",
            "hard_deny": True,
        }
    if _is_shell_env_dump_seg(seg_clean):
        return {
            "decision": "deny",
            "reason_code": "ENV_DUMP_DENIED",
            "reason": (
                "Hard-deny blocks full environment dumps "
                "(env/printenv/set/export/declare/compgen/GetEnvironmentVariables)."
            ),
            "hard_deny": True,
        }
    return None


def _check_raw_csrf_env_seg(seg: str) -> Optional[Dict[str, Any]]:
    if _LS_ADDR_TAMPER_RE.search(seg) or has_shell_ls_addr_tamper(seg):
        return {
            "decision": "deny",
            "reason_code": "LS_ADDRESS_TAMPER_DENIED",
            "reason": "Hard-deny blocks tampering with ANTIGRAVITY_LS_ADDRESS.",
            "hard_deny": True,
        }
    if _RAW_CSRF_VAR_RE.search(seg) or has_shell_csrf_bypass(seg):
        return {
            "decision": "deny",
            "reason_code": "CSRF_TOKEN_ACCESS_DENIED",
            "reason": "Hard-deny blocks reading or writing ANTIGRAVITY_CSRF_TOKEN.",
            "hard_deny": True,
        }
    seg_low = seg.lower()
    if ("env:" in seg_low or "environment::" in seg_low) and _CSRF_ENV_TOKEN_RE.search(seg):
        return {
            "decision": "deny",
            "reason_code": "CSRF_TOKEN_ACCESS_DENIED",
            "reason": "Hard-deny blocks reading or writing ANTIGRAVITY_CSRF_TOKEN.",
            "hard_deny": True,
        }
    return None


def _split_ps_flag_kv(w_low: str) -> Tuple[str, str, str]:
    colon, eq = w_low.find(":"), w_low.find("=")
    if colon == -1 and eq == -1:
        return w_low, "", ""
    sep = ":" if (colon != -1 and (eq == -1 or colon < eq)) else "="
    return w_low.partition(sep)


def _is_ps_del_path_flag(flag_nm: str) -> bool:
    return (
        flag_nm in ("-p", "-lp")
        or (flag_nm.startswith("-p") and "-path".startswith(flag_nm))
        or (flag_nm.startswith("-l") and "-literalpath".startswith(flag_nm))
    )


def _extract_delete_target_from_tok(tok: str, verb: str) -> Optional[str]:
    tl = tok.lower()
    flag_nm, sep, _ = _split_ps_flag_kv(tl)
    if sep and _is_ps_del_path_flag(flag_nm):
        return tok.partition(sep)[2]
    is_cmd_sw = (
        verb in _CMD_DELETE_VERBS
        and len(tok) >= 2
        and tok.startswith("/")
        and tok[1:].split(":", 1)[0].isalpha()
        and len(tok) <= 4
    )
    return None if (tok.startswith("-") or is_cmd_sw) else tok


def _expand_delete_targets(rest: List[str], verb: str) -> List[str]:
    out: List[str] = []
    for tok in rest:
        if (c := _extract_delete_target_from_tok(tok, verb)) is not None and c.strip():
            parts = (
                [p.strip() for p in c.split(",") if p.strip()]
                if (verb in ("remove-item", "ri") and "," in c)
                else [c.strip()]
            )
            out.extend(parts)
    return out


__all__ = [
    "_CSRF_ENV_TOKEN_RE",
    "_LS_ADDR_ENV_PROV",
    "_LS_ADDR_PAT",
    "_LS_ADDR_PS_MUT",
    "_LS_ADDR_TAMPER_RE",
    "_PS_GET_ALL_ENV_RE",
    "_RAW_CSRF_VAR_RE",
    "_advance_env_wrapper_idx",
    "_append_str_or_list",
    "_check_raw_csrf_env_seg",
    "_check_shell_secret_or_env_dump",
    "_collect_ro_candidates",
    "_expand_delete_targets",
    "_extract_delete_target_from_tok",
    "_is_active_conv_id",
    "_is_d4_holdout_filename",
    "_is_env_wrap_verb",
    "_is_holdout_cand_parts",
    "_is_ps_del_path_flag",
    "_is_shell_env_dump_seg",
    "_skip_single_env_wrapper",
    "_split_ps_flag_kv",
    "_split_verb_rest",
]
