# -*- coding: utf-8 -*-
"""Costanti, pattern regex compilati, risolutori root e helper shell/cd per HookGateV2 (pure stdlib)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from _internal.nk_common import HALLUCINATED_SCRIPT_DENYLIST, NK_LOCK_FILENAMES
from _internal.nk_common.paths import resolve_scripts_dir  # noqa: F401
from _internal.nk_hook_gate import (  # noqa: F401
    _DELEGATION_TOOLS, _ENV_EXPAND_RE, _HUB_ROOT as _CORE_HUB_ROOT, _IS_WIN, _READ_ONLY_TOOLS, _REPARSE_ATTR_MASK,
    _RETRY_WINERRORS, _SCRIPT_DIR as _CORE_SCRIPT_DIR, _WORKSPACE_ROOT as _CORE_WORKSPACE_ROOT,
    _env_flag_takes_value, _expand_sensitive_path, _has_exempt_before_hub, _is_brain_subpath_allowed, _is_env_assign_tok, _is_plugin_skill_ro, _is_safe_conv_id, _is_shell_meta_tok,
    _is_teamwork_subpath_allowed, _lookup_env_placeholder, _lookup_home_or_la, _strip_quotes, is_allowed_gemini_ro_cand, is_protected_temp_runtime_dir,
    is_ro_gemini_allowlisted_str, is_safe_teamwork_run_id,
)


def __dir__() -> list[str]:
    return sorted(globals())


def __getattr__(name: str) -> Any:
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_SCRIPT_DIR = Path(_CORE_SCRIPT_DIR)
_HUB_ROOT = Path(_CORE_HUB_ROOT)
_WORKSPACE_ROOT = Path(_CORE_WORKSPACE_ROOT)


def pre_command_gate(cmd: str) -> Dict[str, Any]:
    """Blocca qualsiasi comando che invochi uno degli script allucinati nella denylist."""
    cmd_low = (cmd or "").replace("\\", "/").lower()
    for h_script in HALLUCINATED_SCRIPT_DENYLIST:
        if h_script.lower() in cmd_low:
            return {"decision": "deny", "reason_code": "HALLUCINATED_SCRIPT_BLOCKED", "reason": f"Blocked hallucinated script invocation: {h_script}"}
    return {}


_SAFE_DIR_COMPONENTS = ("scratch", "nk_diagnostics")
_SAFE_ROOT_FILENAMES = ("readme.md", "readme.it.md", "guida_installazione.md")
_PROTECTED_ROOT_FILENAMES = frozenset((
    "pytest.ini", "pyproject.toml", "setup.cfg", "setup.py", "agents.md", "gemini.md", "claude.md",
    "quality_baseline.json", "patch_notes.md", "active.json", ".gitignore", ".env",
    ".cabina_control_plane", "cabina.json", *(name.lower() for name in NK_LOCK_FILENAMES),
))
_PROTECTED_FILE_EXTS = frozenset((
    ".py", ".ps1", ".json", ".jsonl", ".md", ".ini", ".toml", ".yaml", ".yml", ".cfg",
    ".sh", ".bat", ".cmd", ".db", ".sqlite", ".sqlite3", ".wal",
    ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx", ".psm1", ".wsf",
    ".exe", ".dll", ".vbs", ".pyw", ".psd1", ".hta", ".vbe", ".jse",
))
_OUTPUT_FLAG_NAMES = frozenset(("--snapshot-out", "--output", "--output-json", "--out", "--bundle-output", "--export", "--outfile", "--cov-json-out", "-outfile", "-out-file", "-destinationpath", "-destination", "-output"))
_CMD_WRITE_INDICATORS = (
    "set-content", "add-content", "out-file", "-outfile", "set-item", "remove-item", "copy-item", "move-item", "new-item", "clear-content", "rename-item", "tee-object", "export-csv", "export-clixml", "set-itemproperty", "new-itemproperty", "remove-itemproperty", "copy-itemproperty", "move-itemproperty", "rename-itemproperty", "clear-itemproperty", "clear-item", "start-process", "start-transcript", "compress-archive", "fsutil",
    "[system.io.file]::", "[io.file]::", "[system.io.streamwriter]", "[io.streamwriter]", "[system.io.filestream]", "[io.filestream]", "[system.io.fileinfo]", "[io.fileinfo]", "streamwriter]::new", "filestream]::new", "fileinfo]::new", "streamwriter(", "[system.io.binarywriter]", "[system.io.directory]::", "[io.directory]::", "[scriptblock]::create",
    "system.io.streamwriter", "io.streamwriter", "system.io.filestream", "io.filestream", "system.io.fileinfo", "io.fileinfo", "system.io.directoryinfo", "io.directoryinfo", "system.io.binarywriter", "io.binarywriter", ".getmethod(",
    "system.io.file", "io.file", "system.io.directory", "io.directory",
    "robocopy", "xcopy", "mklink", "write_text", "write_bytes", "shutil.", "io.fileio", "fileio(", "extractall(", "sqlite3.connect(", "b64decode(", "os.open(", "o_wronly", "o_creat", "o_rdwr", "os.rename(", "os.replace", "os.remove", "os.unlink", "os.rmdir", "os.makedirs", "os.mkdir", "os.system(", "unlink(", "__import__(", "importlib.", "import_module(", "getattr(", "__getattribute__(", "setattr(", "copyfile", "copy2(", "copytree(", "rmtree(", "expand-archive", "unpack_archive",
)
_PROTECTED_PROJECT_SEGMENTS = ("scripts", ".agents", "tests", "nk_genome", "src_app", "src", "app", "core", "schemas")
_PROD_DIR_PREFIXES = ("scripts/", ".agents/", "src_app/", "tests/", "nk_tracking/", "nk_genome/", "app/", "src/", "core/", "schemas/")
_MCP_CHROME_DEVTOOLS_TOOLS = frozenset((
    "click", "close_page", "drag", "emulate", "evaluate_script", "fill", "fill_form", "get_console_message", "get_css_styles", "get_network_request", "handle_dialog", "hover", "lighthouse_audit", "list_console_messages", "list_network_requests", "list_pages", "navigate_page", "new_page", "performance_analyze_insight", "performance_start_trace", "performance_stop_trace", "press_key", "resize_page", "screencast_start", "screencast_stop", "select_page", "set_logpoints", "take_heapsnapshot", "take_screenshot", "take_snapshot", "type_text", "upload_file", "wait_for",
))
_MCP_PATH_KEY_SUBSTRINGS = ("path", "file", "target", "output", "dest", "dir", "folder", "cwd", "root")
_STOP_SPOOF_SOURCES = frozenset(("USER", "USER_EXPLICIT", "MODEL", "ASSISTANT", "TOOL", "GENERIC"))
_STOP_SPOOF_TYPES = frozenset(("USER_INPUT", "PLANNER_RESPONSE", "TOOL_RESULT", "TOOL_OUTPUT", "GENERIC"))
_STOP_SPOOF_ROLES = frozenset(("user", "model", "assistant", "tool"))
_PYTEST_ISOLATED_SAFE_RUNNERS = ("dast_sandbox_runner.py", "quality_baseline_manager.py", "rsi_loop.py", "rsi_convergence_engine.py")
_PYTEST_CLOUD_DRIVE_MARKERS = ("g:/", "il mio drive", "google drive")
_PYTEST_TEMP_SAFE_MARKERS = ("%temp%", "%tmp%", "$env:temp", "$env:tmp", "${env:temp}", "${env:tmp}", "/tmp/", "appdata/local/temp", "nk_pytest_iso_", "nk_sandbox_")

_ARCHIVE_EXTRACT_RE = re.compile(
    r"\btar(?:\.exe)?\b(?:\s+x[vzfjc]*(?=\s)|[^\n;|&]*?(?:\s-[a-z]*x|\s--extract\b))"
    r"|\bexpand-archive\b|\bunpack_archive\b|\bunzip(?:\.exe)?\b(?![^\n;|&]*\s-[a-z]*(?:l|t)\b)|\b7za?(?:\.exe)?\b\s+[xe]\b",
    re.IGNORECASE,
)
_DYN_IMPORT_REFLECT_RE = re.compile(
    r"(?:__import__|__getattribute__|getattr|setattr|import_module)\s*\("
    r"|importlib\s*\.\s*(?:import_module|util)\b"
    r"|shutil\s*\.\s*(?:copyfile|copyfileobj|copy|copy2|copytree|rmtree|move)\s*\(",
    re.IGNORECASE,
)
_CMD_WORD_WRITE_RE = re.compile(
    r"(?:^|[\s;|&,({])(?:(?<![>&])&(?!&)\s*)?[\"']?(?:del|rm|erase|cp|mv|ren|rename|rmdir|rd|sc|ac|ni|ri|si|epcsv|fsutil|cpi|mi|rni|clc|tee|mkdir|md|copy|move|saps|start-transcript|compress-archive)[\"']?(?=$|\s)"
    r"|(?:^|[;&|({\n\r]\s*|&&\s*|\|\|\s*)(?:(?<![>&])&(?!&)\s*)?[\"']?(?:start|cli|sp|rp|clp|cpp|mp|rnp)[\"']?(?=\s)"
    r"|(?:^|[\s;|&,({\"'\\/:])(?:cmd(?:\.exe)?|%comspec%)[\"']?(?:\s+|(?=/))(?:/[a-z](?::[a-z0-9]+)?\s*)*/[ckr]\s*[\"']?(?:copy|move|ren|rename|del|erase|mkdir|md|rmdir|rd|mklink|fsutil)\b"
    r"|\btar(?:\.exe)?\b(?:\s+x[vzfjc]*(?=\s)|[^\n;|&]*?(?:\s-[a-z]*x|\s--extract\b))"
    r"|\bexpand-archive\b|\bcompress-archive\b|\bunpack_archive\b|\bunzip(?:\.exe)?\b(?![^\n;|&]*\s-[a-z]*(?:l|t)\b)|\b7za?(?:\.exe)?\b\s+[xe]\b",
    re.IGNORECASE,
)
_CERT_RE = re.compile(
    r"(\bCONVERGED_OPTIMAL\b|\b\d+\s*/\s*\d+\s+PASS(?:ED)?\b|\b100(?:\.0+)?%\s*(?:PASS(?:ED)?|VERIFIED)\b"
    r"|\ball\s+tests?\s+pass(?:ed|ing)?\b|\b0\s+fail(?:ed|ures?)\b|\bEXIT[_\s]+(?:CODE\s+)?0\b"
    r"|(?:✅\s*)?\bfatto\s+e\s+verificato\b"
    r"|(?<!\bnon\s)(?<!\bnon\s[eè]\s)\btutto\s+(?:[eè]\s+)?verificato\b"
    r"|\btutti\s+i\s+(?:test|controlli)\s+(?:passano|superati)\b"
    r"|\bpront[ao]\s+per\s+(?:andare\s+online|il\s+deploy)\b"
    r"|\b100(?:\.0+)?%\s*(?:verificat[oi]|superat[oi])\b)",
    re.IGNORECASE,
)
_FENCED_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_OPEN_TOKEN_RE = re.compile(r"(?<![a-zA-Z0-9_])open\s*\(", re.IGNORECASE)
_PATH_CTOR_TOKEN_RE = re.compile(r"\b(?:pathlib\.)?(?:pure)?(?:posix|windows)?path\s*\(", re.IGNORECASE)
_PATH_MUTATION_METHOD_RE = re.compile(
    r"^(?:\s*/\s*(?:['\"][^'\"]*['\"]|[a-zA-Z0-9_.-]+|\([^()]*\)))*\s*\)?\s*\.\s*"
    r"(?:write_text|write_bytes|replace|rename|unlink|mkdir|rmdir|touch|chmod|symlink_to|hardlink_to|link_to)\s*\(",
    re.IGNORECASE,
)
_CHAINED_FILE_WRITE_RE = re.compile(r"^\s*\.\s*(?:write|writelines|truncate)\s*\(", re.IGNORECASE)
_READONLY_OPEN_TAIL_RE = re.compile(r"^\s*(?:(?:mode\s*=\s*)?['\"]r[bt]?['\"]\s*)?(?:,\s*(?:encoding|errors|newline)\s*=\s*['\"][^'\"]*['\"]\s*)*$", re.IGNORECASE)
_ENCODED_CMD_RE = re.compile(
    r"(?:^|[\s\"';|&])-(?:encodedcommand|enc|ec)\b"
    r"|\b(?:powershell|pwsh)(?:\.exe)?\b[^\n\r;|&]*?(?:^|[\s\"'])[-/](?:e|ec|en(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?)?)?)?)?)?)?)\b",
    re.IGNORECASE,
)
_PS_COMMAND_WRAPPER_RE = re.compile(
    r"(?:^|[\s;|&,({\"'\\/:])(?:powershell|pwsh)(?:\.exe)?[\"']?[^\n\r;|&]*?(?:^|[\s\"'])[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?(?:\s+|:\s*)(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CMD_C_WRAPPER_RE = re.compile(
    r'(?:^|[\s;|&,({"\'\\/:])(?:cmd(?:\.exe)?|%comspec%)["\']?(?:\s+|(?=/))(?:/[a-z](?::[a-z0-9]+)?\s*)*/[ckr](?:\s+|(?=["\'(]|\\"|`"))(.+)$',
    re.IGNORECASE | re.DOTALL,
)
_DYNAMIC_PS_EXEC_RE = re.compile(
    r"(?:^|[\s;|&({])(?:invoke-expression|iex|invoke-command|icm)(?:\s+|\(|[\"'])"
    r"|\[(?:system\.management\.automation\.)?scriptblock\]::create\b"
    r"|(?<![A-Za-z0-9_])\$[a-zA-Z_][a-zA-Z0-9_]*::[a-zA-Z_]|(?:^|[\s;|({])(?<![>&])&(?!&)\s*(?:\(|\$[a-zA-Z_{])",
    re.IGNORECASE,
)
_PS_CALL_WRITE_RE = re.compile(
    r"(?:^|[\s;|({])(?<![>&])&(?!&)\s*[\"']?"
    r"(?:set-content|add-content|out-file|set-item|remove-item|copy-item|move-item|new-item|clear-content|rename-item|tee-object|compress-archive|"
    r"start-process|start-transcript|robocopy|xcopy|mklink|fsutil|del|rm|erase|cp|mv|ren|rename|rmdir|rd|sc|ac|ni|ri|si|cli|sp|rp|clp|cpp|mp|rnp|epcsv|cpi|mi|rni|clc|tee|mkdir|md|copy|move|saps|start)[\"']?(?=$|[\s\"';|&)])",
    re.IGNORECASE,
)
_DESTRUCTIVE_GIT_RE = re.compile(
    r"\bgit\s+(?:reset\s+[^\n;|&]*--hard\b|clean\s+[^\n;|&]*(?:-[a-zA-Z]*f[a-zA-Z]*|--force)\b"
    r"|checkout\s+(?:--\s+|\.|-(?:f|-force)\b|(?:HEAD\s+--\s+)|(?:[^\n;|&]*\b(?:scripts|\.agents|src_app|tests|nk_tracking|nk_genome)\b))"
    r"|restore\s+(?!--staged\b)[^\n;|&]*)",
    re.IGNORECASE,
)
_PROTECTED_DIR_CMD_RE = re.compile(
    r"(?:^|[\s\"'/\\,;()\[\]=])(?:scripts|\.agents|nk_genome|schemas)(?:$|[\s\"'/\\,;()\[\]])"
    r"|(?:^|[\s\"'/\\,;()\[\]=])(?:agents|gemini)\.md(?:$|[\s\"'/\\,;()\[\]])",
    re.IGNORECASE,
)
_UNSTAGE_CODE_DIR_CMD_RE = re.compile(
    r"(?:^|[\s\"'/\\,;()\[\]=])(?:src_app|tests|app|src|core)(?:$|[\s\"'/\\,;()\[\]])|checkpoint_|patch_notes\.md|quality_baseline\.json",
    re.IGNORECASE,
)
_FS_PATH_PREFIX_RE = re.compile(
    r"^(?:[a-zA-Z]:[/\\]|/|\\|\./|\.\\|\.\./|\.\.\\|(?:scripts|\.agents|nk_tracking|nk_genome|tests|\.staging|src_app|app|src|core|nk_external_projects|nk\s+proget)[/\\])",
    re.IGNORECASE,
)
_SHELL_CMD_START_RE = re.compile(
    r"^(?:(?<![>&])&(?!&)\s*|[\"']?[^\s\"']*?(?:python(?:3)?w?|pyw?|powershell|pwsh|cmd|robocopy|xcopy)(?:\.exe)?[\"']?(?:\s|$)|"
    r"(?:out-file|set-content|add-content|set-item|tee-object|copy-item|move-item|new-item|remove-item|clear-content|rename-item|start-process|start-transcript|invoke-command|icm|git|tar|unzip|expand-archive|7z|7za)\b|"
    r"(?:sc|ac|ni|ri|si|saps|del|rm|cp|mv|ren|rmdir|rd)\s|\[(?:system\.)?io\.(?:file|streamwriter|filestream|fileinfo|directory)\]|\[scriptblock\]::)",
    re.IGNORECASE,
)
_SAFE_CONV_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_PY_EXE_TOK_RE = r'(?:"[^"\n\r;|&<>`]*(?:[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?"|\'[^\'\n\r;|&<>`]*(?:[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?\'|(?:[^\s"\';|&<>`]*[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?)'
_SCRIPTS_PY_TOK_RE = r'(?:"(?:[^"\n\r;|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py"|\'(?:[^\'\n\r;|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py\'|(?:[^\s"\';|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py)'
_SAFE_SI_CMD_START_RE = re.compile(rf"^\s*{_PY_EXE_TOK_RE}(?:\s+-[BSu]+)*\s+{_SCRIPTS_PY_TOK_RE}(?=\s|$)", re.IGNORECASE)
_SAFE_SI_QUOTED_ARG_RE = re.compile(r"(--(?:prompt|text|content|message|reason)\s+)(?:\"si\"|'si')(?=$|\s)", re.IGNORECASE)
_SAFE_SI_FORBIDDEN_RE = re.compile(
    r'[;&|<>\n\r`]|\\["\']|\$\(|\$\{|(?:^|\s)--[a-zA-Z0-9_-]+=|(?:^|\s)-(?:e|ec|enc|encodedcommand)\b|\b(?:powershell|pwsh|cmd)(?:\.exe)?\b|(?:^|\s)(?:iex|icm)\b|\binvoke-(?:expression|command)\b',
    re.IGNORECASE,
)
_PROMPT_FLAG_SCAN_RE = re.compile(r"(--(?:prompt-text|prompt|text|content|message|reason))(\s+)([\"'])", re.IGNORECASE)
_PROMPT_SHELL_HAZARD_RE = re.compile(
    r"[\n\r`]|\$\(|\$\{|(?:^|\s)-(?:e|ec|enc|encodedcommand)\b|\b(?:powershell|pwsh|cmd)(?:\.exe)?\b|(?:^|\s)(?:iex|icm)\b|\binvoke-(?:expression|command)\b",
    re.IGNORECASE,
)
_AUTH_PY_TOK_RE = r'(?:"[^"\n\r;|&<>`]*?(?:python(?:3)?|py)(?:\.exe)?"|\'[^\'\n\r;|&<>`]*?(?:python(?:3)?|py)(?:\.exe)?\'|(?:[^\s"\';|&<>`]*?)(?:python(?:3)?|py)(?:\.exe)?)'
_AUTH_SCRIPT_NAMES = (
    r"(?:win32_2pc_engine|nk_session_handoff|nk_night_queue|nk_janitor|ast_guard_validator|dast_sandbox_runner|"
    r"platform_runner|nk_transcript_tools|vibe_sprint_router|builder_mutation_gate|tensor_rsi|quality_baseline_manager)"
)
_AUTH_SCRIPT_TOK_RE = rf'(?:"(?:[^"\n\r;|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py"|\'(?:[^\'\n\r;|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py\'|(?:[^\s"\';|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py)'
_AUTH_SCRIPT_RE = re.compile(rf"^\s*{_AUTH_PY_TOK_RE}\s+(?:-X\s+[a-zA-Z0-9_=-]+\s+|-[a-zA-Z0-9]+\s+)*{_AUTH_SCRIPT_TOK_RE}(?=$|\s)", re.IGNORECASE)
_MCP_MUTATING_TOOL_RE = re.compile(
    r"(?:^|[_-])(?:write|edit|append|create|update|delete|remove|unlink|rmdir|mkdir|move|rename|copy|patch|replace|modify|exec|execute|shell|bash|powershell|pwsh|"
    r"cmd|command|run_command|run_script|spawn|deploy|init|login|logout|touch|chmod|chown|put_file|save_file|write_file|edit_file)(?:$|[_-])",
    re.IGNORECASE,
)
_WIN32_2PC_CMD_RE = re.compile(r"(?:^|[/\\.])win32_2pc_engine(?:\.py)?$", re.IGNORECASE)
_PROMOTE_VALUE_FLAGS = frozenset(("--milestone", "--repo-root", "--staging-dir", "--override-reason", "--governance-token", "--sandbox-report", "--root", "--lane-id", "--parent-lane", "--base-seq"))
_PROMOTE_VALUE_EQ = tuple(f + "=" for f in _PROMOTE_VALUE_FLAGS)
_PROMOTE_ACTION_FLAGS = frozenset(("--promote-staging", "--commit-train", "--consolidate-sublanes", "--broker-promote-stdin"))
_PROMOTE_ACTION_EQ = ("--promote-staging=", "--commit-train=", "--consolidate-sublanes=", "--broker-promote-stdin=")
_PROMOTE_IGNORED_VERBS = frozenset(("rg", "ripgrep", "grep", "egrep", "fgrep", "select-string", "echo", "write-output", "printf"))
_PS_VALUE_FLAGS = frozenset(("-executionpolicy", "-ep", "-ex", "/executionpolicy", "/ep", "-windowstyle", "-w", "-win", "/windowstyle", "/w", "-inputformat", "-if", "-inp", "-outputformat", "-of", "-out", "-workingdirectory", "-wd", "-configurationname", "-config", "-settingsfile", "-custompipename", "-psconsolefile", "-version", "-v"))
_PS_VALUE_FLAG_PREFIXES: tuple[tuple[str, int], ...] = (
    ("executionpolicy", 2), ("windowstyle", 1), ("workingdirectory", 2),
    ("inputformat", 3), ("outputformat", 1), ("configurationname", 4),
    ("configurationfile", 4), ("settingsfile", 2), ("custompipename", 2),
    ("psconsolefile", 2), ("version", 1), ("encodedarguments", 8),
)
_PS_VALUE_FLAG_ALIASES = frozenset(("ep", "wd", "if", "of", "ea"))


def _is_ps_value_flag(low_tok: str) -> bool:
    if not low_tok or low_tok[0] not in ("-", "/"):
        return False
    name = low_tok[1:]
    if not name:
        return False
    if name in _PS_VALUE_FLAG_ALIASES:
        return True
    return any(len(name) >= min_len and full.startswith(name) for full, min_len in _PS_VALUE_FLAG_PREFIXES)


_PS_CMD_FLAG_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?$", re.IGNORECASE)
_PS_CMD_STDIN_RE = re.compile(r"^[-/](?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?|f(?:i(?:l(?:e)?)?)?)[:=]-$", re.IGNORECASE)
_PS_FILE_FLAG_RE = re.compile(r"^[-/]f(?:i(?:l(?:e)?)?)?$", re.IGNORECASE)
_PS_COLON_CMD_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?:", re.IGNORECASE)
_PY_STDIN_VERBS = frozenset(("python", "python3", "py", "pythonw", "pyw", "python3w"))
_PY_STDIN_VALUE_FLAGS = frozenset(("-w", "-x", "--check-hash-based-pycs"))
_PY_STDIN_CM_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*(?:c|m)", re.IGNORECASE)
_STDIN_SHELL_VERBS = _PY_STDIN_VERBS | frozenset(("powershell", "pwsh", "cmd", "%comspec%", "node", "bash", "sh", "zsh", "wsl"))
_HERE_STRING_START_RE = re.compile(r"@(['\"])[ \t]*(?:\r\n|\r|\n)")
_CD_SHELL_VERBS = frozenset(("cd", "chdir", "pushd", "push-location", "set-location", "sl"))
_SHELL_SEP_TOKENS = frozenset(("&&", "||", "|", ";", "&"))


def _match_here_string_open(text: str, idx: int) -> Optional[tuple[int, str]]:
    """Se idx apre una here-string PowerShell @' o @\", restituisce (body_start, quote_char)."""
    if idx + 2 >= len(text) or text[idx] != "@" or text[idx + 1] not in ("'", '"'):
        return None
    m = _HERE_STRING_START_RE.match(text, idx)
    return (m.end(), m.group(1)) if m else None


_PS_HS_COMMENT_PREV = " \t;|({)}]'\"@\r\n"


def _find_sq_here_string_close(text: str, body_start: int) -> int:
    n, pos = len(text), body_start
    while pos < n:
        hit = text.find("'@", pos)
        if hit == -1:
            return -1
        if hit > 0 and text[hit - 1] in ("\n", "\r"):
            return hit + 2
        pos = hit + 1
    return -1


def _skip_ps_hs_comment(text: str, idx: int, n: int, aggressive_hash: bool = False) -> Optional[int]:
    if not (aggressive_hash or idx == 0 or text[idx - 1] in _PS_HS_COMMENT_PREV):
        return None
    if text.startswith("<#", idx):
        end = text.find("#>", idx + 2)
        return (end + 2) if end != -1 else n
    if text[idx] == "#":
        j = idx + 1
        while j < n and text[j] not in ("\n", "\r"):
            j += 1
        return (j + 1) if j < n else n
    return None


def _advance_hs_single_q(text: str, open_idx: int, n: int) -> int:
    j = open_idx + 1
    while j < n:
        if text[j] == "'":
            if j + 1 < n and text[j + 1] == "'":
                j += 2
                continue
            return j + 1
        j += 1
    return n


def _is_dq_hs_close(text: str, j: int, n: int, top: str) -> bool:
    return top == '@"' and text[j] == '"' and j + 1 < n and text[j + 1] == "@" and j > 0 and text[j - 1] in ("\n", "\r")


def _step_dq_hs_str(text: str, j: int, n: int, stack: list[str]) -> int:
    ch, top = text[j], stack[-1]
    if _is_dq_hs_close(text, j, n, top):
        stack.pop()
        return j + 2
    if ch == "`" and j + 1 < n and (top != '@"' or text[j + 1] not in ("\n", "\r")):
        return j + 2
    if top == '"' and ch == '"' and j + 1 < n and text[j + 1] == '"':
        return j + 2
    if ch == "$" and j + 1 < n and text[j + 1] == "(":
        stack.append("(")
        return j + 2
    if top == '"' and ch == '"':
        stack.pop()
    return j + 1


def _step_dq_hs_nested_open(text: str, j: int, stack: list[str]) -> Optional[int]:
    if (hs := _match_here_string_open(text, j)) is None:
        return None
    if hs[1] == '"':
        stack.append('@"')
        return hs[0]
    return _find_sq_here_string_close(text, hs[0])


def _step_dq_hs_paren(text: str, j: int, n: int, stack: list[str], aggressive_hash: bool) -> int:
    if (cmt_end := _skip_ps_hs_comment(text, j, n, aggressive_hash)) is not None:
        return cmt_end
    ch = text[j]
    if ch == "`" and j + 1 < n:
        return j + 2
    if ch == "@" and (hs_nxt := _step_dq_hs_nested_open(text, j, stack)) is not None:
        return hs_nxt
    if ch == "'":
        return _advance_hs_single_q(text, j, n)
    if ch in ('"', "("):
        stack.append(ch)
    elif ch == ")":
        stack.pop()
    return j + 1


def _find_dq_here_string_close(text: str, body_start: int, aggressive_hash: bool = False) -> int:
    stack, j, n = ['@"'], body_start, len(text)
    while j < n and stack:
        nxt = _step_dq_hs_str(text, j, n, stack) if stack[-1] in ('@"', '"') else _step_dq_hs_paren(text, j, n, stack, aggressive_hash)
        if nxt < 0:
            return -1
        j = nxt
    return j if not stack else -1


def _find_here_string_close(text: str, body_start: int, q_char: str, aggressive_hash: bool = False) -> int:
    """Restituisce l'indice dopo '@ o \"@ di chiusura here-string (nesting-aware su @\"...\"@), oppure -1."""
    if q_char == '"':
        return _find_dq_here_string_close(text, body_start, aggressive_hash)
    return _find_sq_here_string_close(text, body_start)


def _consume_here_string_raw(cmd_str: str, idx: int, n: int, aggressive_hash: bool = False) -> Optional[int]:
    if cmd_str[idx] != "@":
        return None
    hs = _match_here_string_open(cmd_str, idx)
    if hs is None:
        return None
    close_i = _find_here_string_close(cmd_str, hs[0], hs[1], aggressive_hash)
    return close_i if close_i != -1 else n


def _strip_markdown_code_spans(text: str) -> str:
    """Rimuove blocchi di codice fenced prima della verifica claim (preserva backtick inline e blockquote)."""
    return _FENCED_CODE_BLOCK_RE.sub(" ", text or "")


def _strip_wrapping_quotes(raw_str: str) -> str:
    """Rimuove un'eventuale coppia simmetrica di virgolette esterne attorno al percorso."""
    s = raw_str.strip()
    return s[1:-1].strip() if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"') else s


def _cd_verb_start_and_inline(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any, cd_verbs: Any) -> tuple[int, str, bool]:
    """Individua l'indice comando cd/chdir/Set-Location e l'eventuale path incollato (cd/d, chdir..)."""
    idx = 0
    while idx < len(tokens) and _is_shell_meta_tok(tokens[idx][1]):
        idx += 1
    if idx >= len(tokens):
        return -1, "", False
    raw_t0 = tokens[idx][1].lstrip("&({$@")
    low_r = raw_t0.lower()
    if low_r.startswith(("cd/d", "chdir/d")):
        return idx, _strip_wrapping_quotes(raw_t0[4 if low_r.startswith("cd/d") else 7 :].rstrip(")}")), True
    if low_r.startswith(("cd.", "cd\\", 'cd"', "cd'", "chdir.", "chdir\\", 'chdir"', "chdir'")):
        return idx, _strip_wrapping_quotes(raw_t0[2 if low_r.startswith("cd") else 5 :].rstrip(")}")), True
    return (idx, "", True) if norm_verb_fn(_strip_wrapping_quotes(raw_t0).strip("\"'")) in cd_verbs else (-1, "", False)


def _extract_cd_arg_token(clean_u: str, low: str, was_q: bool, inline_prefixes: tuple[str, ...]) -> Optional[str]:
    for pfx in inline_prefixes:
        if low.startswith(pfx):
            return _strip_wrapping_quotes(clean_u[len(pfx) :])
    if was_q or not low.startswith("-"):
        return _strip_wrapping_quotes(clean_u[2:] if low.startswith("/d") and not was_q and len(clean_u) > 2 else clean_u)
    return None


def extract_cd_target(
    tokens: list[tuple[str, str, bool]], norm_verb_fn: Any, cd_verbs: Any, skip_flags: Any, inline_prefixes: tuple[str, ...],
) -> str:
    """Estrae il path target da cd/cd/d/chdir/Set-Location inclusi prefissi incollati."""
    idx, inline_tgt, matched = _cd_verb_start_and_inline(tokens, norm_verb_fn, cd_verbs)
    if not matched or inline_tgt:
        return inline_tgt if matched else ""
    for _, unq, was_q in tokens[idx + 1 :]:
        clean_u = unq if was_q else unq.rstrip(")}")
        low = clean_u.lower()
        if clean_u and (was_q or low not in skip_flags):
            if (found := _extract_cd_arg_token(clean_u, low, was_q, inline_prefixes)) is not None:
                return found
    return ""


def has_win32_2pc_promote_tokens(words: list[str]) -> bool:
    """Riconosce invocazioni reali di win32_2pc_engine con --promote-staging, --commit-train o --consolidate-sublanes."""
    idx = 1 if len(words) > 1 and words[0] == "&" else 0
    if idx >= len(words) or words[idx].replace("\\", "/").rsplit("/", 1)[-1].lower() in _PROMOTE_IGNORED_VERBS:
        return False
    saw_eng, saw_prom, skip_next = False, False, False
    for tok in words[idx:]:
        if skip_next:
            skip_next = False
            continue
        low = tok.replace("\\", "/").lower()
        if low in _PROMOTE_VALUE_FLAGS:
            skip_next = True
            continue
        if not low.startswith(_PROMOTE_VALUE_EQ):
            saw_eng = saw_eng or bool(_WIN32_2PC_CMD_RE.search(low))
            saw_prom = saw_prom or low in _PROMOTE_ACTION_FLAGS or low.startswith(_PROMOTE_ACTION_EQ)
    return saw_eng and saw_prom


def _skip_env_tok_prefix(tokens: list[tuple[str, str, bool]], idx: int) -> int:
    n = len(tokens)
    while idx < n:
        u = tokens[idx][1]
        ul = u.lower()
        if ul == "--":
            return idx + 1
        if _env_flag_takes_value(ul):
            idx += 2
        elif ul.startswith("-") or _is_env_assign_tok(u):
            idx += 1
        else:
            return idx
    return idx


def _skip_shell_verb_prefixes(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> int:
    idx, n = 0, len(tokens)
    while idx < n:
        u = tokens[idx][1]
        if _is_shell_meta_tok(u) or _is_env_assign_tok(u):
            idx += 1
        elif (v := norm_verb_fn(u.lstrip("&({$@").rstrip(")}").strip("\"'"))) and (v[:-4] if v.endswith((".cmd", ".bat")) else v) == "env":
            idx = _skip_env_tok_prefix(tokens, idx + 1)
        else:
            break
    return idx


def _shell_verb_from_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> tuple[int, str]:
    """Restituisce indice e nome normalizzato del comando (gestendo &, (, {, VAR=val, env e %comspec%)."""
    idx = _skip_shell_verb_prefixes(tokens, norm_verb_fn)
    if idx >= len(tokens):
        return -1, ""
    raw_verb = tokens[idx][1].lstrip("&({$@").rstrip(")}").strip("\"'")
    return (idx, "%comspec%") if raw_verb.lower() == "%comspec%" else (idx, norm_verb_fn(raw_verb))


def _is_explicit_ps_cmd_or_file(low_t: str) -> bool:
    """Riconosce flag espliciti powershell/pwsh -Command/-File o separatore stdin '-'."""
    if low_t == "-" or _PS_CMD_FLAG_RE.match(low_t) or _PS_CMD_STDIN_RE.match(low_t) or _PS_FILE_FLAG_RE.match(low_t):
        return True
    return any(low_t.startswith(p) for p in ("-f:", "-file:", "-f=", "-file=", "-c:", "-command:", "/c:", "/command:"))


def _collect_ps_arg_tokens(tokens: list[tuple[str, str, bool]], start_idx: int) -> list[tuple[str, str, bool]]:
    """Raccoglie i token argomento fino al primo separatore shell non quotato."""
    collected: list[tuple[str, str, bool]] = []
    for tok in tokens[start_idx:]:
        if not tok[2] and tok[1] in _SHELL_SEP_TOKENS:
            break
        collected.append(tok)
    return collected


def _format_ps_payload_tokens(arg_toks: list[tuple[str, str, bool]], prefix_arg: str = "") -> tuple[str, bool]:
    """Unisce gli argomenti multipli PowerShell o preserva il singolo token quotato."""
    if prefix_arg:
        parts = [prefix_arg, *(t[1] for t in arg_toks)]
        return (parts[0], False) if len(parts) == 1 else (" ".join(parts).strip(), True)
    if not arg_toks:
        return "", False
    if len(arg_toks) == 1:
        return arg_toks[0][0], False
    joined = " ".join(t[1] for t in arg_toks).strip()
    return (joined[1:-1].strip() if joined.startswith("{") and joined.endswith("}") else joined), True


_PS_PATH_VALUE_FLAGS = frozenset(("wd", "workingdirectory", "settingsfile", "configurationfile", "psconsolefile"))


def _is_ps_flag_tok(low_tok: str) -> bool:
    if len(low_tok) < 2:
        return False
    if low_tok[0] == "-":
        return True
    if low_tok[0] != "/":
        return False
    head = low_tok[1:].split(":", 1)[0].split("=", 1)[0]
    if "/" in low_tok[1:] or "\\" in low_tok[1:]:
        return head in _PS_PATH_VALUE_FLAGS
    return bool(head) and ((head.isascii() and head.isalpha()) or head == "?")


def _is_cmd_switch_tok(low_tok: str) -> bool:
    if len(low_tok) < 2 or low_tok[0] != "/" or "/" in low_tok[1:] or "\\" in low_tok[1:] or "." in low_tok[1:]:
        return False
    head = low_tok[1:].split(":", 1)[0]
    return len(head) == 1 and (head.isalpha() or head == "?")


def _advance_ps_payload_start(tokens: list[tuple[str, str, bool]], start_idx: int) -> tuple[int, str, bool]:
    """Avanza oltre i flag powershell/pwsh e restituisce (indice_arg, prefix_col, ok)."""
    i = start_idx
    while i < len(tokens):
        raw_t, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if not raw_t.startswith(('"', "'")) and _PS_COLON_CMD_RE.match(low_t):
            val = unq_t.split(":", 1)[1].strip()
            return (0, "", False) if val == "-" else (i + 1, val.strip("\"'"), True)
        if was_q or (low_t != "-" and not _is_ps_flag_tok(low_t)):
            return i, "", True
        if low_t == "--" or _PS_CMD_FLAG_RE.match(low_t):
            return i + 1, "", True
        if _is_explicit_ps_cmd_or_file(low_t):
            return 0, "", False
        i += 2 if _is_ps_value_flag(low_t) else 1
    return i, "", True


def extract_ps_command_payload(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> tuple[str, bool]:
    """Estrae il payload posizionale o multi-argomento da powershell/pwsh."""
    idx, verb = _shell_verb_from_tokens(tokens, norm_verb_fn)
    if verb not in ("powershell", "pwsh"):
        return "", False
    start_i, prefix_arg, ok = _advance_ps_payload_start(tokens, idx + 1)
    if not ok:
        return "", False
    arg_toks = _collect_ps_arg_tokens(tokens, start_i)
    if not prefix_arg and arg_toks and not arg_toks[0][2] and arg_toks[0][1] == "-":
        return "", False
    return _format_ps_payload_tokens(arg_toks, prefix_arg=prefix_arg)


def extract_ps_positional_payload(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> str:
    """Estrae il comando posizionale o -Command da powershell/pwsh (compatibilita)."""
    return extract_ps_command_payload(tokens, norm_verb_fn)[0]


def has_ps_stdin_flag_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> bool:
    """Rileva esecuzione stdin PowerShell via -Command -, -File - o - finale."""
    idx, verb = _shell_verb_from_tokens(tokens, norm_verb_fn)
    if verb not in ("powershell", "pwsh"):
        return False
    i = idx + 1
    while i < len(tokens):
        _, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if (not was_q and low_t == "-") or _PS_CMD_STDIN_RE.match(low_t):
            return True
        if _PS_CMD_FLAG_RE.match(low_t) or _PS_FILE_FLAG_RE.match(low_t):
            return i + 1 < len(tokens) and tokens[i + 1][1].rstrip(")}") == "-"
        if was_q or not _is_ps_flag_tok(low_t) or low_t == "--":
            return False
        i += 2 if _is_ps_value_flag(low_t) else 1
    return False


def has_py_stdin_flag_tokens(tokens: list[tuple[str, str, bool]], norm_verb_fn: Any) -> bool:
    """True se python/py viene invocato leggendo script da stdin (- standalone)."""
    idx, verb = _shell_verb_from_tokens(tokens, norm_verb_fn)
    if verb not in _PY_STDIN_VERBS:
        return False
    i = idx + 1
    while i < len(tokens):
        _, unq_t, was_q = tokens[i]
        low_t = unq_t.rstrip(")}").lower()
        if not was_q and low_t == "-":
            return True
        if was_q or not low_t.startswith("-") or low_t == "--" or _PY_STDIN_CM_FLAG_RE.match(low_t):
            return False
        i += 2 if low_t in _PY_STDIN_VALUE_FLAGS else 1
    return False


def _step_quoted_scan(text: str, idx: int, n: int, in_q: str) -> tuple[int, str]:
    ch = text[idx]
    if in_q == '"' and ((ch == "\\" and idx + 1 < n and text[idx + 1] in ('"', "\\")) or (ch == "`" and idx + 1 < n)):
        return idx + 2, in_q
    if in_q == "'" and ch == "'" and idx + 1 < n and text[idx + 1] == "'":
        return idx + 2, in_q
    return idx + 1, "" if ch == in_q else in_q


def _step_unquoted_scan(
    text: str, idx: int, n: int, in_q: str, target_ch: str, positions: list[int],
    aggressive_hash: bool = False, *, skip_ps_comments: bool = False,
) -> tuple[int, str]:
    if in_q:
        return _step_quoted_scan(text, idx, n, in_q)
    if skip_ps_comments and (cmt_end := _skip_ps_hs_comment(text, idx, n, aggressive_hash)) is not None:
        return cmt_end, in_q
    ch = text[idx]
    if ch == "@" and (hs_end := _consume_here_string_raw(text, idx, n, aggressive_hash)) is not None:
        return hs_end, in_q
    if ch in ('"', "'"):
        return idx + 1, ch
    if ch == target_ch:
        positions.append(idx)
    return idx + 1, in_q


def _iter_unquoted_char_positions_single(
    text: str, target_ch: str, aggressive_hash: bool = False, *, skip_ps_comments: bool = False,
) -> list[int]:
    positions, in_q, idx, n = [], "", 0, len(text)
    while idx < n:
        idx, in_q = _step_unquoted_scan(text, idx, n, in_q, target_ch, positions, aggressive_hash, skip_ps_comments=skip_ps_comments)
    return positions


def _iter_unquoted_char_positions(text: str, target_ch: str) -> list[int]:
    """Trova le posizioni non quotate di un carattere operatore (| o <) rispettando quote, here-string e commenti PS."""
    pos = _iter_unquoted_char_positions_single(text, target_ch, False, skip_ps_comments=False)
    if "#" not in text:
        return pos
    merged = set(pos)
    for agg in (False, True):
        merged.update(_iter_unquoted_char_positions_single(text, target_ch, agg, skip_ps_comments=True))
    return sorted(merged)


def _strip_ps_comments_raw(text: str, aggressive_hash: bool = False) -> str:
    out, in_q, idx, n = [], "", 0, len(text)
    while idx < n:
        if in_q:
            nxt, in_q = _step_quoted_scan(text, idx, n, in_q)
            out.append(text[idx:nxt])
            idx = nxt
            continue
        if (cmt_end := _skip_ps_hs_comment(text, idx, n, aggressive_hash)) is not None:
            keep_nl = text[cmt_end - 1] if (text[idx] == "#" and cmt_end > idx and text[cmt_end - 1] in ("\n", "\r")) else " "
            out.append(keep_nl)
            idx = cmt_end
            continue
        if text[idx] == "@" and (hs_end := _consume_here_string_raw(text, idx, n, aggressive_hash)) is not None:
            out.append(text[idx:hs_end])
            idx = hs_end
            continue
        if text[idx] in ('"', "'"):
            in_q = text[idx]
        out.append(text[idx])
        idx += 1
    return "".join(out)


def _rhs_triggers_stdin_verb(rhs: str, split_fn: Any, tokenize_fn: Any, norm_verb_fn: Any) -> bool:
    cands = [rhs]
    if "#" in rhs:
        for agg in (False, True):
            s = _strip_ps_comments_raw(rhs, agg)
            if s not in cands:
                cands.append(s)
    for cand in cands:
        toks = tokenize_fn((split_fn(cand) or [cand])[0])
        if toks and _shell_verb_from_tokens(toks, norm_verb_fn)[1] in _STDIN_SHELL_VERBS:
            return True
    return False


def _iter_unquoted_pipe_rhs(text: str) -> list[str]:
    """Estrae i lati destri delle pipe singole non quotate (ignorando ||)."""
    return [
        text[pos + 1 :].strip()
        for pos in _iter_unquoted_char_positions(text, "|")
        if not ((pos > 0 and text[pos - 1] == "|") or (pos + 1 < len(text) and text[pos + 1] == "|"))
    ]


def _seg_has_stdin_exec(seg: str, tokenize_fn: Any, norm_verb_fn: Any) -> bool:
    if not (toks := tokenize_fn(seg)):
        return False
    _, verb = _shell_verb_from_tokens(toks, norm_verb_fn)
    return (verb in ("powershell", "pwsh") and has_ps_stdin_flag_tokens(toks, norm_verb_fn)) or (verb in _PY_STDIN_VERBS and has_py_stdin_flag_tokens(toks, norm_verb_fn)) or (verb in _STDIN_SHELL_VERBS and bool(_iter_unquoted_char_positions(seg, "<")))


def has_stdin_shell_exec(cmd_text: str, split_fn: Any, tokenize_fn: Any, norm_verb_fn: Any) -> bool:
    """Rileva pipe verso shell/interprete interattiva, redirezione < o flag stdin (-)."""
    if any(_rhs_triggers_stdin_verb(rhs, split_fn, tokenize_fn, norm_verb_fn) for rhs in _iter_unquoted_pipe_rhs(cmd_text)):
        return True
    return any(_seg_has_stdin_exec(seg, tokenize_fn, norm_verb_fn) for seg in (split_fn(cmd_text) or [cmd_text]))


_PY_CM_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*(?:c.*|m)$", re.IGNORECASE)
_PROMPT_FLAG_EQ_SCAN_RE = re.compile(r"(--(?:prompt-text|prompt|text|content|message|reason))(\s+|=)([\"'])", re.IGNORECASE)
_SAFE_PS_ENV_ALLOWLIST = frozenset(("PYTHONUTF8", "NK_MODEL_PROFILE", "PYTHONDONTWRITEBYTECODE"))
_SAFE_PS_ENV_ASSIGN_RE = re.compile(r"^\s*\$(?:env:([A-Za-z0-9_]+)|\{env:([A-Za-z0-9_]+)\})\s*=\s*(.+?)\s*$", re.IGNORECASE)
_PS_SIMPLE_LIT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_SKIP_2PC_FLAGS = frozenset(("--milestone", "--override-reason", "--governance-token", "--sandbox-report", "--root", "--repo-root", "--base-seq"))
_ACTION_2PC_FLAGS = frozenset(("--promote-staging", "--commit-train", "--consolidate-sublanes", "--quarantine-staging"))
_ACTION_2PC_EQ = tuple(f + "=" for f in _ACTION_2PC_FLAGS)
_OTHER_PROMOTE_FLAGS = frozenset(("--promote-staging", "--commit-train", "--broker-promote-stdin"))
_OTHER_PROMOTE_EQ = tuple(f + "=" for f in _OTHER_PROMOTE_FLAGS)
_IGNORED_CLI_VERBS = frozenset(("rg", "ripgrep", "grep", "egrep", "fgrep", "select-string", "echo", "write-output", "printf"))
_TENSOR_RSI_CMD_RE = re.compile(r"(?:^|[/\\.])tensor_rsi(?:\.py)?$", re.IGNORECASE)
_TENSOR_LANE_STEPS = frozenset(("lane-register", "lane-claim", "lane-authorize-child", "lane-release"))
_CLI_QUOTE_GUARD_MARKERS = ("win32_2pc_engine", "tensor_rsi", "nk_session_handoff", "nk_session_bootstrap")

_RO_PATH_KEYS = ("TargetFile", "target_file", "Path", "path", "AbsolutePath", "absolute_path", "file_path", "filePath", "SearchPath", "search_path", "searchPath", "SearchDirectory", "search_directory", "searchDirectory", "DirectoryPath", "directory_path", "directoryPath", "file", "target")
_RO_FILTER_KEYS, _RO_QUERY_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob"), ("Query", "query")
_QUERY_PATH_HINT_RE = re.compile(r"(?:[/\\]|~|%localappdata%|%userprofile%|\$env:|\.gemini/|holdout|\.ssh|\.aws|governance_lock|tensor_rsi_lock|\.env)", re.IGNORECASE)
_GEMINI_CONFIG_RE = re.compile(
    r"(?:^|[/~\\])\.gemini(?=$|[\s\"';|&)]|[/\\](?!"
    r"(?:antigravity[/\\]brain[/\\](?![^\s\"';|&)]*(?:^|[/\\])\.\.(?:[/\\\s\"';|&)]|$))[^/\\\s\"';|&]+(?:[/\\\s\"';|&)]|$)"
    r"|antigravity[/\\]scratch[/\\]teamwork[/\\](?![^\s\"';|&)]*(?:^|[/\\])\.\.?(?:[/\\\s\"';|&)]|$)|[^\s\"';|&)]*\.\.)[A-Za-z0-9._-]{1,128}(?:[/\\\s\"';|&)]|$))))",
    re.IGNORECASE,
)
_HOLDOUT_PATH_RE = re.compile(r"(?:^|[\s\"'/\\,;()\[\]=])(?:oracle_holdout|tests[/\\]+holdout|tests_holdout_lock\.json|oracle_lock_holdout\.json)(?:$|[\s\"'/\\,;()\[\]])", re.IGNORECASE)
_D4_SENSITIVE_PATH_RE = re.compile(r"(?:^|[/\\])(?:\.ssh|\.aws|\.gnupg|id_rsa|id_ed25519|governance_lock\.json|tensor_rsi_lock\.json|nk_secret|credentials|\.env(?:\.[^/\\]+)?)(?:$|[/\\])|nk_tracking[/\\]+(?:commit_train|tensor_sessions)(?:$|[/\\])|\.(?:key|pem)$", re.IGNORECASE)
_SYSTEM_WIN_TOP_DIRS = frozenset(("windows", "program files", "program files (x86)"))
_FILTER_SENSITIVE_HINTS = ("oracle_holdout", "tests/holdout", "holdout", ".gemini", "nk_holdout", "appdata/local/nk_hub", "localappdata/nk_hub", "localappdata", "tests_holdout_lock", "oracle_lock_holdout", ".ssh", ".aws", ".gnupg", "id_rsa", "id_ed25519", "governance_lock", "tensor_rsi_lock", "commit_train", "tensor_sessions", ".env", ".key", ".pem", "credentials", "nk_secret")
_RO_BUILTIN_SKILL_TOOLS = frozenset(("read_file", "view_file"))
_D4_LOCK_NAMES = frozenset({"tests_holdout_lock.json", "oracle_lock_holdout.json", "governance_lock.json", "tensor_rsi_lock.json", ".env", "id_rsa", "id_ed25519"})
_D4_SENSITIVE_PARTS = frozenset({".ssh", ".aws", ".gnupg", "commit_train", "tensor_sessions", "nk_secret"})

_DEPLOY_VERBS = frozenset(("gcloud", "kubectl", "helm", "terraform"))
_EXFIL_VERBS = frozenset(("curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod", "start-bitstransfer", "certutil", "bitsadmin", "ssh", "scp", "gh", "nc", "ncat", "sftp", "ftp", "rsync", "rclone", "aws", "az", "gsutil", "nslookup"))
_GIT_VAL_FLAGS = frozenset(("-c", "--config-env", "--attr-source", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--exec-path"))
_GIT_BLOCKED_GLOBAL_FLAGS, _GIT_BLOCKED_GLOBAL_PREFIXES = frozenset(("--config-env", "--exec-path", "--upload-pack")), ("--config-env=", "--exec-path=", "--upload-pack=")
_GIT_CFG_VAL_FLAGS, _GIT_CFG_RO_FLAGS = frozenset(("-f", "--file", "--blob", "--type", "--default")), frozenset(("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"))
_GIT_CFG_MUT_FLAGS = frozenset(("--add", "--replace-all", "--unset", "--unset-all", "--remove-section", "--rename-section", "--edit", "-e"))
_DANGEROUS_GIT_CFG_KEYS = frozenset((
    "core.fsmonitor", "core.hookspath", "core.sshcommand", "core.askpass", "core.pager",
    "core.editor", "core.worktree", "core.gitproxy", "core.alternaterefscommand", "core.attributesfile",
    "credential.helper", "uploadpack.packobjectshook", "diff.external", "safe.directory",
    "include.path", "gpg.program", "gpg.ssh.program", "gpg.x509.program", "interactive.difffilter",
    "sendemail.sendmailcmd", "sequence.editor", "svn.editor", "web.browser",
))
_DANGEROUS_GIT_CFG_PREFIXES = (
    "alias.", "fsmonitor.", "remote.", "url.", "http.", "submodule.",
    "pager.", "include.", "includeif.", "filter.",
    "credential.", "difftool.", "mergetool.", "gpg.",
)
_CMD_DELETE_VERBS = frozenset(("del", "erase", "rd", "rmdir"))
_DELETE_VERBS = _CMD_DELETE_VERBS | frozenset(("rm", "remove-item", "ri"))
_CRITICAL_WS_DELETE_DIRS = frozenset(("scripts", ".agents", "nk_genome", "nk_tracking", "schemas", "tests", "oracle_holdout", "benchmark_suite", ".wal"))
_CRITICAL_WS_DELETE_FILES = frozenset((
    "agents.md", "gemini.md", "claude.md", "pytest.ini", "pyproject.toml", "oracle_lock.json",
    "tests_holdout_lock.json", "oracle_lock_holdout.json", "quality_baseline.json", "active.json",
    "patch_notes.md", ".gitignore", ".env", ".cabina_control_plane", "cabina.json",
))
_ENV_WRAPPER_VAL_FLAGS = frozenset(("-u", "--unset", "-c", "--chdir", "-a", "--argv0", "-s", "--split-string"))
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

_READONLY_SEARCH_VAL_FLAGS = frozenset(("-f", "--file", "-path", "-literalpath", "-filter", "-inputobject", "-culture", "-g", "--glob", "-t", "--type", "--type-not", "--after-context", "--before-context", "--context", "-m", "--max-count", "--max-depth", "-j", "--threads", "--encoding", "-e-file", "--color", "-exclude", "-include", "-context", "-encoding", "--sort", "--sortr", "--max-columns", "--iglob"))
_READONLY_SEARCH_CASE_VAL_FLAGS, _GIT_SAFE_INSPECT_SUBS = frozenset(("-A", "-B", "-C")), frozenset(("grep", "log", "show", "diff", "status", "ls-files"))
_GIT_SAFE_GLOBAL_VAL_FLAGS = frozenset(("--git-dir", "--work-tree", "--attr-source"))
_GIT_BLOCKED_INSPECT_FLAGS, _GIT_BLOCKED_INSPECT_PREFIXES = frozenset(("--config-env", "--exec-path", "--upload-pack")), ("--config-env=", "--exec-path=", "--upload-pack=")
_READONLY_SEARCH_VERBS, _PS_RO_SEARCH_VERBS = frozenset(("rg", "ripgrep", "grep", "egrep", "fgrep", "ag", "findstr", "select-string", "sls")), frozenset(("select-string", "sls"))
_PIPE_WRITE_OR_EXEC_VERBS = frozenset((
    "out-file", "set-content", "add-content", "tee-object", "tee", "set-item", "remove-item", "copy-item", "move-item", "new-item", "clear-content", "rename-item", "export-csv", "export-clixml", "start-process", "start-transcript", "saps", "si", "ri", "ni", "cli", "cpi", "mi", "rni", "sc", "ac", "rm", "del", "erase", "rd", "rmdir",
    "cp", "mv", "copy", "move", "ren", "rename", "mkdir", "md", "robocopy", "xcopy", "mklink", "powershell", "pwsh", "cmd", "%comspec%", "bash", "sh", "zsh", "dash", "ksh", "python", "python3", "py", "pythonw", "pyw", "env", "iex", "icm", "invoke-expression", "invoke-command", "foreach-object", "foreach", "%", "curl", "wget", "iwr", "irm", "tar", "unzip", "7z", "7za", "expand-archive",
))
_PS_FLAGS_WITH_ARG = _PS_VALUE_FLAGS
_QBM_READONLY_FLAGS = frozenset(("--check-only", "--check", "--file", "--json", "--live", "--lane-id", "--overlay-staging", "--with-coverage", "--duration-ceiling-s", "--help", "-h"))
_QBM_VALUE_FLAGS, _QBM_MUTATING_VERBS = frozenset(("--file", "--lane-id", "--duration-ceiling-s")), frozenset(("update", "recalibrate"))
_GOV_ENV_VAR_PAT = r"(?:(?!NK_MODEL_PROFILE\b)NK_[A-Z0-9_]+|(?:NK_)?PROGET_ROOT|ANTIGRAVITY_CONVERSATION_ID|LOCALAPPDATA|TEMP|TMP|PYTHONPATH|PYTHONSTARTUP|PYTHONPYCACHEPREFIX)"
_PS_ENV_PROV_PAT = r"(?:(?<!\$)(?<!\$\{)\bEnv:|(?:Microsoft\.PowerShell\.Core[\\/])?Environment::)"
_PS_ENV_PSDRIVE_PAT = r"\b(?:new-psdrive|ndrive|mount|remove-psdrive|rdr)\b[^\n\r;|&}]*(?:microsoft\.powershell\.core[\\/])?\benvironment\b"
_PS_ENV_MUT_CMDLETS = r"(?:(?:Set|New|Clear|Remove|Copy|Move|Rename)-Item(?:Property)?|(?:Set|Add|Clear)-Content|Out-File)"
_PS_ENV_MUT_ALIASES = r"(?:si|ni|ri|cli|cpi|mi|rni|sp|rp|clp|cpp|mp|rnp|sc|ac|clc|del|rm|erase|cp|mv|ren|copy|move|rename)"
_PS_ENV_ALIAS_START_PAT = (
    rf"(?:(?:^|[;&|({{\n\r=])\s*|\s[?:]\s+|\bcmd(?:\.exe)?\b(?:[ \t]+/[a-z](?::(?:on|off))?)*[ \t]+/[ck]\s+)"
    rf"(?:\b(?:return|throw|exit)\s+)?(?:[1-6*]?>&(?:\d+(?![0-9>])|-)[ \t]*|[1-6*]?>>?[ \t]*(?:(?:\"(?:`[^\n\r]|\"\"|[^\"`\n\r])*\"|'(?:''|[^'\n\r])*')[ \t]*|[^\s;|&\"'<>)}}]+[ \t]+))*"
    rf"(?:(?<![>&])&(?!&)\s*|\.(?:\s+|(?=['\"])))?['\"]?{_PS_ENV_MUT_ALIASES}\b(?!-)['\"]?"
)
_PS_ENV_ORDER_LA = rf"(?=[^\n\r;|&}}]*\b{_GOV_ENV_VAR_PAT}\b)(?=[^\n\r;|&}}]*{_PS_ENV_PROV_PAT})"
_GOV_ENV_TAMPER_RE = re.compile(
    rf"(?:\$\{{?env:{_GOV_ENV_VAR_PAT}\}}?\s*=|(?:^|[\s;|&({{\"']){_GOV_ENV_VAR_PAT}=\S*"
    rf"|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_GOV_ENV_VAR_PAT}\s*="
    rf"|\b{_PS_ENV_MUT_CMDLETS}\b{_PS_ENV_ORDER_LA}"
    rf"|{_PS_ENV_ALIAS_START_PAT}{_PS_ENV_ORDER_LA}"
    rf"|\b(?:cd|chdir|sl|set-location|pushd|push-location)\b[^\n\r;|&}}]*{_PS_ENV_PROV_PAT}"
    rf"|{_PS_ENV_PSDRIVE_PAT}"
    rf"|\bSetEnvironmentVariable\s*\([^\n\r;]*{_GOV_ENV_VAR_PAT}"
    rf"|os\.environ\s*\[[^\n\r\]]*{_GOV_ENV_VAR_PAT}[^\n\r\]]*\]\s*=|(?:del\s+os\.environ\s*\[[^\n\r\]]*{_GOV_ENV_VAR_PAT})"
    rf"|os\.environ\.(?:update|setdefault|pop)\s*\([^\n\r]*{_GOV_ENV_VAR_PAT}|os\.(?:putenv|unsetenv)\s*\([^\n\r]*{_GOV_ENV_VAR_PAT})",
    re.IGNORECASE,
)
_WIN_ENV_PERSIST_RE = re.compile(r"(?:^|[;&|(\n\r]\s*)\bsetx(?:\.exe)?\b|\breg(?:\.exe)?\s+(?:add|delete|copy|import|restore)\b[^\n\r;|&]*\bEnvironment\b", re.IGNORECASE)
_PS_MUTATING_VAR_CMDLETS = frozenset(("set-content", "add-content", "out-file", "set-item", "remove-item", "copy-item", "move-item", "new-item", "clear-content", "rename-item", "tee-object", "start-transcript", "saps", "start", "si", "ri", "ni", "cli", "cpi", "mi", "rni", "sc", "ac"))
_SAFE_PS_VAR_MARKERS = ("$null", "$true", "$false", "$env:temp", "$env:tmp", "${env:temp}", "${env:tmp}")
