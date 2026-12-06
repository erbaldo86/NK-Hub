"""Pattern regex compilati e costanti shell/PowerShell/MCP per HookGateV2."""

from __future__ import annotations

import re

_ARCHIVE_EXTRACT_RE = re.compile(
    r"\btar(?:\.exe)?\b(?:\s+x[vzfjc]*(?=\s)|[^\n;|&]*?(?:\s-[a-z]*x|\s--extract\b))"
    r"|\bexpand-archive\b"
    r"|\bunpack_archive\b"
    r"|\bunzip(?:\.exe)?\b(?![^\n;|&]*\s-[a-z]*(?:l|t)\b)"
    r"|\b7za?(?:\.exe)?\b\s+[xe]\b",
    re.IGNORECASE,
)

_DYN_IMPORT_REFLECT_RE = re.compile(
    r"(?:__import__|__getattribute__|getattr|setattr|import_module)\s*\("
    r"|importlib\s*\.\s*(?:import_module|util)\b"
    r"|shutil\s*\.\s*(?:copyfile|copyfileobj|copy|copy2|copytree|rmtree|move)\s*\(",
    re.IGNORECASE,
)

_CMD_WORD_WRITE_RE = re.compile(
    r"(?:^|[\s;|&,({])(?:(?<![>&])&(?!&)\s*)?[\"']?(?:del|rm|erase|cp|mv|ren|rename|rmdir|rd|sc|ac|ni|ri|si|cpi|mi|rni|clc|tee|mkdir|md|copy|move|saps|start-transcript)[\"']?(?=$|\s)"
    r"|(?:^|[;&|(\n\r]\s*|&&\s*|\|\|\s*)(?:(?<![>&])&(?!&)\s*)?[\"']?start[\"']?(?=\s)"
    r"|(?:^|[\s;|&,({\"'\\/:])(?:cmd(?:\.exe)?|%comspec%)[\"']?(?:\s+|(?=/))(?:/[a-z](?::[a-z0-9]+)?\s*)*/[ckr]\s*[\"']?(?:copy|move|ren|rename|del|erase|mkdir|md|rmdir|rd|mklink)\b"
    r"|\btar(?:\.exe)?\b(?:\s+x[vzfjc]*(?=\s)|[^\n;|&]*?(?:\s-[a-z]*x|\s--extract\b))"
    r"|\bexpand-archive\b"
    r"|\bunpack_archive\b"
    r"|\bunzip(?:\.exe)?\b(?![^\n;|&]*\s-[a-z]*(?:l|t)\b)"
    r"|\b7za?(?:\.exe)?\b\s+[xe]\b",
    re.IGNORECASE,
)

_CERT_RE = re.compile(
    r"("
    r"\bCONVERGED_OPTIMAL\b"
    r"|\b\d+\s*/\s*\d+\s+PASS(?:ED)?\b"
    r"|\b100(?:\.0+)?%\s*(?:PASS(?:ED)?|VERIFIED)\b"
    r"|\ball\s+tests?\s+pass(?:ed|ing)?\b"
    r"|\b0\s+fail(?:ed|ures?)\b"
    r"|\bEXIT[_\s]+(?:CODE\s+)?0\b"
    r")",
    re.IGNORECASE,
)

_FENCED_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_INLINE_CODE_SPAN_RE = re.compile(r"(`{1,3})([^`\n]+?)\1")
_OPEN_TOKEN_RE = re.compile(r"(?<![a-zA-Z0-9_])open\s*\(", re.IGNORECASE)
_PATH_CTOR_TOKEN_RE = re.compile(r"\b(?:pathlib\.)?(?:pure)?(?:posix|windows)?path\s*\(", re.IGNORECASE)
_PATH_MUTATION_METHOD_RE = re.compile(
    r"^(?:\s*/\s*(?:['\"][^'\"]*['\"]|[a-zA-Z0-9_.-]+|\([^()]*\)))*\s*\)?\s*\.\s*"
    r"(?:write_text|write_bytes|replace|rename|unlink|mkdir|rmdir|touch|chmod|symlink_to|hardlink_to|link_to)\s*\(",
    re.IGNORECASE,
)
_CHAINED_FILE_WRITE_RE = re.compile(r"^\s*\.\s*(?:write|writelines|truncate)\s*\(", re.IGNORECASE)
_READONLY_OPEN_TAIL_RE = re.compile(
    r"^\s*(?:(?:mode\s*=\s*)?['\"]r[bt]?['\"]\s*)?"
    r"(?:,\s*(?:encoding|errors|newline)\s*=\s*['\"][^'\"]*['\"]\s*)*$",
    re.IGNORECASE,
)
_ENCODED_CMD_RE = re.compile(
    r"(?:^|[\s\"';|&])-(?:encodedcommand|enc|ec)\b"
    r"|\b(?:powershell|pwsh)(?:\.exe)?\b[^\n\r;|&]*?(?:^|[\s\"'])[-/]"
    r"(?:e|ec|en(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?)?)?)?)?)?)?)\b",
    re.IGNORECASE,
)
_PS_COMMAND_WRAPPER_RE = re.compile(
    r"(?:^|[\s;|&,({\"'\\/:])(?:powershell|pwsh)(?:\.exe)?[\"']?[^\n\r;|&]*?(?:^|[\s\"'])[-/]"
    r"c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?(?:\s+|:\s*)(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CMD_C_WRAPPER_RE = re.compile(
    r'(?:^|[\s;|&,({"\'\\/:])(?:cmd(?:\.exe)?|%comspec%)["\']?(?:\s+|(?=/))(?:/[a-z](?::[a-z0-9]+)?\s*)*/[ckr](?:\s+|(?=["\'(]|\\"|`"))(.+)$',
    re.IGNORECASE | re.DOTALL,
)
_DYNAMIC_PS_EXEC_RE = re.compile(
    r"(?:^|[\s;|&({])(?:invoke-expression|iex|invoke-command|icm)(?:\s+|\(|[\"'])"
    r"|\[(?:system\.management\.automation\.)?scriptblock\]::create\b"
    r"|(?<![A-Za-z0-9_])\$[a-zA-Z_][a-zA-Z0-9_]*::[a-zA-Z_]"
    r"|(?:^|[\s;|({])(?<![>&])&(?!&)\s*(?:\(|\$[a-zA-Z_{])",
    re.IGNORECASE,
)
_PS_CALL_WRITE_RE = re.compile(
    r"(?:^|[\s;|({])(?<![>&])&(?!&)\s*[\"']?"
    r"(?:set-content|add-content|out-file|set-item|remove-item|copy-item|move-item|"
    r"new-item|clear-content|rename-item|tee-object|start-process|start-transcript|"
    r"robocopy|xcopy|mklink|del|rm|erase|cp|mv|ren|rename|rmdir|rd|sc|ac|ni|ri|si|"
    r"cpi|mi|rni|clc|tee|mkdir|md|copy|move|saps|start)[\"']?(?=$|[\s\"';|&)])",
    re.IGNORECASE,
)
_DESTRUCTIVE_GIT_RE = re.compile(
    r"\bgit\s+(?:"
    r"reset\s+[^\n;|&]*--hard\b"
    r"|clean\s+[^\n;|&]*(?:-[a-zA-Z]*f[a-zA-Z]*|--force)\b"
    r"|checkout\s+(?:--\s+|\.|-(?:f|-force)\b|(?:HEAD\s+--\s+)|(?:[^\n;|&]*\b(?:scripts|\.agents|src_app|tests|nk_tracking|nk_genome)\b))"
    r"|restore\s+(?!--staged\b)[^\n;|&]*"
    r")",
    re.IGNORECASE,
)
_PROTECTED_DIR_CMD_RE = re.compile(
    r"(?:^|[\s\"'/\\,;()\[\]=])(?:scripts|\.agents|nk_genome|schemas)(?:$|[\s\"'/\\,;()\[\]])"
    r"|(?:^|[\s\"'/\\,;()\[\]=])(?:agents|gemini)\.md(?:$|[\s\"'/\\,;()\[\]])",
    re.IGNORECASE,
)
_UNSTAGE_CODE_DIR_CMD_RE = re.compile(
    r"(?:^|[\s\"'/\\,;()\[\]=])(?:src_app|tests|app|src|core)(?:$|[\s\"'/\\,;()\[\]])"
    r"|checkpoint_|patch_notes\.md|quality_baseline\.json",
    re.IGNORECASE,
)
_FS_PATH_PREFIX_RE = re.compile(
    r"^(?:[a-zA-Z]:[/\\]|/|\\|\./|\.\\|\.\./|\.\.\\|"
    r"(?:scripts|\.agents|nk_tracking|nk_genome|tests|\.staging|src_app|app|src|core|nk_external_projects|nk\s+proget)[/\\])",
    re.IGNORECASE,
)
_SHELL_CMD_START_RE = re.compile(
    r"^(?:(?<![>&])&(?!&)\s*|[\"']?[^\s\"']*?(?:python(?:3)?w?|pyw?|powershell|pwsh|cmd|robocopy|xcopy)(?:\.exe)?[\"']?(?:\s|$)|"
    r"(?:out-file|set-content|add-content|set-item|tee-object|copy-item|move-item|new-item|"
    r"remove-item|clear-content|rename-item|start-process|start-transcript|invoke-command|icm|"
    r"git|tar|unzip|expand-archive|7z|7za)\b|"
    r"(?:sc|ac|ni|ri|si|saps|del|rm|cp|mv|ren|rmdir|rd)\s|"
    r"\[(?:system\.)?io\.(?:file|streamwriter|filestream|fileinfo|directory)\]|\[scriptblock\]::)",
    re.IGNORECASE,
)
_SAFE_CONV_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_PY_EXE_TOK_RE = (
    r'(?:"[^"\n\r;|&<>`]*(?:[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?"|'
    r"'[^'\n\r;|&<>`]*(?:[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?'|"
    r"(?:[^\s\"';|&<>`]*[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?)"
)
_SCRIPTS_PY_TOK_RE = (
    r'(?:"(?:[^"\n\r;|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py"|'
    r"'(?:[^'\n\r;|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py'|"
    r"(?:[^\s\"';|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py)"
)
_SAFE_SI_CMD_START_RE = re.compile(
    rf"^\s*{_PY_EXE_TOK_RE}(?:\s+-[BSu]+)*\s+{_SCRIPTS_PY_TOK_RE}(?=\s|$)",
    re.IGNORECASE,
)
_SAFE_SI_QUOTED_ARG_RE = re.compile(
    r"(--(?:prompt|text|content|message|reason)\s+)(?:\"si\"|'si')(?=$|\s)",
    re.IGNORECASE,
)
_SAFE_SI_FORBIDDEN_RE = re.compile(
    r"[;&|<>\n\r`]|"
    r"\$\(|\$\{|"
    r'\\["\']|'
    r"(?:^|\s)--[a-zA-Z0-9_-]+=|"
    r"(?:^|\s)-(?:e|ec|enc|encodedcommand)\b|"
    r"\b(?:powershell|pwsh|cmd)(?:\.exe)?\b|"
    r"(?:^|\s)(?:iex|icm)\b|\binvoke-(?:expression|command)\b",
    re.IGNORECASE,
)
_PROMPT_FLAG_SCAN_RE = re.compile(
    r"(--(?:prompt-text|prompt|text|content|message|reason))(\s+)([\"'])",
    re.IGNORECASE,
)
_PROMPT_SHELL_HAZARD_RE = re.compile(
    r"[\n\r`]|"
    r"\$\(|\$\{|"
    r"(?:^|\s)-(?:e|ec|enc|encodedcommand)\b|"
    r"\b(?:powershell|pwsh|cmd)(?:\.exe)?\b|"
    r"(?:^|\s)(?:iex|icm)\b|\binvoke-(?:expression|command)\b",
    re.IGNORECASE,
)
_AUTH_PY_TOK_RE = (
    r'(?:"[^"\n\r;|&<>`]*?(?:python(?:3)?|py)(?:\.exe)?"|'
    r"'[^'\n\r;|&<>`]*?(?:python(?:3)?|py)(?:\.exe)?'|"
    r"(?:[^\s\"';|&<>`]*?)(?:python(?:3)?|py)(?:\.exe)?)"
)
_AUTH_SCRIPT_NAMES = (
    r"(?:win32_2pc_engine|nk_registry_indexer|healing_snapshot_rollback|"
    r"ast_repo_mapper|ast_guard_validator|dast_sandbox_runner|platform_runner|"
    r"nk_transcript_tools|vibe_sprint_router|external_project_scaffolder|builder_mutation_gate|tensor_rsi|"
    r"quality_baseline_manager)"
)
_AUTH_SCRIPT_TOK_RE = (
    rf'(?:"(?:[^"\n\r;|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py"|'
    rf"'(?:[^'\n\r;|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py'|"
    rf"(?:[^\s\"';|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py)"
)
_AUTH_SCRIPT_RE = re.compile(
    rf"^\s*{_AUTH_PY_TOK_RE}\s+(?:-X\s+[a-zA-Z0-9_=-]+\s+|-[a-zA-Z0-9]+\s+)*{_AUTH_SCRIPT_TOK_RE}(?=$|\s)",
    re.IGNORECASE,
)
_MCP_MUTATING_TOOL_RE = re.compile(
    r"(?:^|[_-])(?:write|edit|append|create|update|delete|remove|unlink|rmdir|mkdir|"
    r"move|rename|copy|patch|replace|modify|exec|execute|shell|bash|powershell|pwsh|"
    r"cmd|command|run_command|run_script|spawn|deploy|init|login|logout|touch|chmod|chown|"
    r"put_file|save_file|write_file|edit_file)(?:$|[_-])",
    re.IGNORECASE,
)
_WIN32_2PC_CMD_RE = re.compile(r"(?:^|[/\\.])win32_2pc_engine(?:\.py)?$", re.IGNORECASE)
_PROMOTE_VALUE_FLAGS = frozenset((
    "--milestone", "--repo-root", "--staging-dir", "--override-reason", "--governance-token",
    "--sandbox-report", "--root", "--lane-id", "--parent-lane", "--base-seq",
))
_PROMOTE_VALUE_EQ = tuple(f + "=" for f in _PROMOTE_VALUE_FLAGS)
_PROMOTE_ACTION_FLAGS = frozenset(("--promote-staging", "--commit-train", "--consolidate-sublanes", "--broker-promote-stdin"))
_PROMOTE_ACTION_EQ = ("--promote-staging=", "--commit-train=", "--consolidate-sublanes=", "--broker-promote-stdin=")
_PROMOTE_IGNORED_VERBS = frozenset((
    "rg", "ripgrep", "grep", "egrep", "fgrep", "select-string", "echo", "write-output", "printf",
))
_PS_VALUE_FLAGS = frozenset((
    "-executionpolicy", "-ep", "-ex", "/executionpolicy", "/ep",
    "-windowstyle", "-w", "-win", "/windowstyle", "/w",
    "-inputformat", "-if", "-inp", "-outputformat", "-of", "-out",
    "-workingdirectory", "-wd", "-configurationname", "-config",
    "-settingsfile", "-custompipename", "-psconsolefile", "-version", "-v",
))
_PS_CMD_FLAG_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?$", re.IGNORECASE)
_PS_CMD_STDIN_RE = re.compile(r"^[-/](?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?|f(?:i(?:l(?:e)?)?)?)[:=]-$", re.IGNORECASE)
_PS_FILE_FLAG_RE = re.compile(r"^[-/]f(?:i(?:l(?:e)?)?)?$", re.IGNORECASE)
_PS_COLON_CMD_RE = re.compile(r"^[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?:", re.IGNORECASE)
_STDIN_SHELL_VERBS = frozenset(("powershell", "pwsh", "cmd", "%comspec%"))
_CD_SHELL_VERBS = frozenset(("cd", "chdir", "pushd", "push-location", "set-location", "sl"))
_SHELL_SEP_TOKENS = frozenset(("&&", "||", "|", ";", "&"))
