# [ROLE]: Compiled regexes, command sets, and allowlist/denylist pattern tables for HookGateV2.
"""Compiled regex patterns, command sets, and MCP/shell allowlists/denylists (pure stdlib)."""

from __future__ import annotations

import re

from _internal.nk_common import NK_LOCK_FILENAMES

_SAFE_DIR_COMPONENTS = ("scratch", "nk_diagnostics")
_SAFE_ROOT_FILENAMES = ("readme.md", "readme.it.md", "guida_installazione.md")
_PROTECTED_ROOT_FILENAMES = frozenset(
    (
        *"pytest.ini pyproject.toml setup.cfg setup.py agents.md gemini.md claude.md "
        "quality_baseline.json patch_notes.md active.json .gitignore .env "
        ".cabina_control_plane cabina.json".split(),
        *(name.lower() for name in NK_LOCK_FILENAMES),
    )
)
_PROTECTED_FILE_EXTS = frozenset(
    (
        ".py .ps1 .json .jsonl .md .ini .toml .yaml .yml .cfg "
        ".sh .bat .cmd .db .sqlite .sqlite3 .wal "
        ".js .mjs .cjs .ts .mts .cts .jsx .tsx .psm1 .wsf "
        ".exe .dll .vbs .pyw .psd1 .hta .vbe .jse"
    ).split()
)
_OUTPUT_FLAG_NAMES = frozenset(
    (
        "--snapshot-out --output --output-json --out --bundle-output --export "
        "--outfile --cov-json-out -outfile -out-file -destinationpath -destination -output"
    ).split()
)
_CMD_WRITE_INDICATORS = tuple(
    (
        "set-content add-content out-file -outfile set-item remove-item copy-item move-item "
        "new-item clear-content rename-item tee-object export-csv export-clixml "
        "set-itemproperty new-itemproperty remove-itemproperty copy-itemproperty "
        "move-itemproperty rename-itemproperty clear-itemproperty clear-item start-process "
        "start-transcript compress-archive fsutil "
        "[system.io.file]:: [io.file]:: [system.io.streamwriter] [io.streamwriter] "
        "[system.io.filestream] [io.filestream] [system.io.fileinfo] [io.fileinfo] "
        "streamwriter]::new filestream]::new fileinfo]::new streamwriter( "
        "[system.io.binarywriter] [system.io.directory]:: [io.directory]:: [scriptblock]::create "
        "system.io.streamwriter io.streamwriter system.io.filestream io.filestream "
        "system.io.fileinfo io.fileinfo system.io.directoryinfo io.directoryinfo "
        "system.io.binarywriter io.binarywriter .getmethod( "
        "system.io.file io.file system.io.directory io.directory "
        "robocopy xcopy mklink write_text write_bytes shutil. io.fileio fileio( extractall( "
        "sqlite3.connect( b64decode( os.open( o_wronly o_creat o_rdwr os.rename( os.replace "
        "os.remove os.unlink os.rmdir os.makedirs os.mkdir os.system( unlink( __import__( "
        "importlib. import_module( getattr( __getattribute__( setattr( copyfile copy2( "
        "copytree( rmtree( expand-archive unpack_archive"
    ).split()
)
_PROTECTED_PROJECT_SEGMENTS = tuple(
    "scripts .agents tests nk_genome src_app src app core schemas".split()
)
_PROD_DIR_PREFIXES = tuple(
    "scripts/ .agents/ src_app/ tests/ nk_tracking/ nk_genome/ app/ src/ core/ schemas/".split()
)
_MCP_CHROME_DEVTOOLS_TOOLS = frozenset(
    (
        "click close_page drag emulate evaluate_script fill fill_form get_console_message "
        "get_css_styles get_network_request handle_dialog hover lighthouse_audit "
        "list_console_messages list_network_requests list_pages navigate_page new_page "
        "performance_analyze_insight performance_start_trace performance_stop_trace press_key "
        "resize_page screencast_start screencast_stop select_page set_logpoints "
        "take_heapsnapshot take_screenshot take_snapshot type_text upload_file wait_for"
    ).split()
)
_MCP_PATH_KEY_SUBSTRINGS = tuple("path file target output dest dir folder cwd root".split())
_STOP_SPOOF_SOURCES = frozenset(("USER", "USER_EXPLICIT", "MODEL", "ASSISTANT", "TOOL", "GENERIC"))
_STOP_SPOOF_TYPES = frozenset(
    ("USER_INPUT", "PLANNER_RESPONSE", "TOOL_RESULT", "TOOL_OUTPUT", "GENERIC")
)
_STOP_SPOOF_ROLES = frozenset(("user", "model", "assistant", "tool"))
_PYTEST_ISOLATED_SAFE_RUNNERS = (
    "dast_sandbox_runner.py",
    "quality_baseline_manager.py",
    "rsi_loop.py",
    "rsi_convergence_engine.py",
)
_PYTEST_CLOUD_DRIVE_MARKERS = ("g:/", "il mio drive", "google drive")
_PYTEST_TEMP_SAFE_MARKERS = tuple(
    (
        "%temp% %tmp% $env:temp $env:tmp ${env:temp} ${env:tmp} "
        "/tmp/ appdata/local/temp nk_pytest_iso_ nk_sandbox_"
    ).split()
)

_ARCHIVE_EXTRACT_RE = re.compile(
    r"\btar(?:\.exe)?\b(?:\s+x[vzfjc]*(?=\s)|[^\n;|&]*?(?:\s-[a-z]*x|\s--extract\b))"
    r"|\bexpand-archive\b|\bunpack_archive\b"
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
    r"(?:^|[\s;|&,({])(?:(?<![>&])&(?!&)\s*)?[\"']?(?:del|rm|erase|cp|mv|ren|rename"
    r"|rmdir|rd|sc|ac|ni|ri|si|epcsv|fsutil|cpi|mi|rni|clc|tee|mkdir|md|copy|move"
    r"|saps|start-transcript|compress-archive)[\"']?(?=$|\s)"
    r"|(?:^|[;&|({\n\r]\s*|&&\s*|\|\|\s*)(?:(?<![>&])&(?!&)\s*)?[\"']?"
    r"(?:start|cli|sp|rp|clp|cpp|mp|rnp)[\"']?(?=\s)"
    r"|(?:^|[\s;|&,({\"'\\/:])(?:cmd(?:\.exe)?|%comspec%)[\"']?(?:\s+|(?=/))"
    r"(?:/[a-z](?::[a-z0-9]+)?\s*)*/[ckr]\s*[\"']?"
    r"(?:copy|move|ren|rename|del|erase|mkdir|md|rmdir|rd|mklink|fsutil)\b"
    r"|\btar(?:\.exe)?\b(?:\s+x[vzfjc]*(?=\s)|[^\n;|&]*?(?:\s-[a-z]*x|\s--extract\b))"
    r"|\bexpand-archive\b|\bcompress-archive\b|\bunpack_archive\b"
    r"|\bunzip(?:\.exe)?\b(?![^\n;|&]*\s-[a-z]*(?:l|t)\b)|\b7za?(?:\.exe)?\b\s+[xe]\b",
    re.IGNORECASE,
)
_CERT_RE = re.compile(
    r"(\bCONVERGED_OPTIMAL\b|\b\d+\s*/\s*\d+\s+PASS(?:ED)?\b"
    r"|\b100(?:\.0+)?%\s*(?:PASS(?:ED)?|VERIFIED)\b"
    r"|\ball\s+tests?\s+pass(?:ed|ing)?\b|\b0\s+fail(?:ed|ures?)\b"
    r"|\bEXIT[_\s]+(?:CODE\s+)?0\b"
    r"|(?:✅\s*)?\bfatto\s+e\s+verificato\b"
    r"|(?<!\bnon\s)(?<!\bnon\s[eè]\s)\btutto\s+(?:[eè]\s+)?verificato\b"
    r"|\btutti\s+i\s+(?:test|controlli)\s+(?:passano|superati)\b"
    r"|\bpront[ao]\s+per\s+(?:andare\s+online|il\s+deploy)\b"
    r"|\b100(?:\.0+)?%\s*(?:verificat[oi]|superat[oi])\b)",
    re.IGNORECASE,
)
_FENCED_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_OPEN_TOKEN_RE = re.compile(r"(?<![a-zA-Z0-9_])open\s*\(", re.IGNORECASE)
_PATH_CTOR_TOKEN_RE = re.compile(
    r"\b(?:pathlib\.)?(?:pure)?(?:posix|windows)?path\s*\(", re.IGNORECASE
)
_PATH_MUTATION_METHOD_RE = re.compile(
    r"^(?:\s*/\s*(?:['\"][^'\"]*['\"]|[a-zA-Z0-9_.-]+|\([^()]*\)))*\s*\)?\s*\.\s*"
    r"(?:write_text|write_bytes|replace|rename|unlink|mkdir|rmdir|touch|chmod"
    r"|symlink_to|hardlink_to|link_to)\s*\(",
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
    r"(?:^|[\s;|&,({\"'\\/:])(?:powershell|pwsh)(?:\.exe)?[\"']?[^\n\r;|&]*?"
    r"(?:^|[\s\"'])[-/]c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?(?:\s+|:\s*)(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_CMD_C_WRAPPER_RE = re.compile(
    r'(?:^|[\s;|&,({"\'\\/:])(?:cmd(?:\.exe)?|%comspec%)["\']?(?:\s+|(?=/))'
    r'(?:/[a-z](?::[a-z0-9]+)?\s*)*/[ckr](?:\s+|(?=["\'(]|\\"|`"))(.+)$',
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
    r"(?:set-content|add-content|out-file|set-item|remove-item|copy-item|move-item|new-item"
    r"|clear-content|rename-item|tee-object|compress-archive|start-process|start-transcript"
    r"|robocopy|xcopy|mklink|fsutil|del|rm|erase|cp|mv|ren|rename|rmdir|rd|sc|ac|ni|ri|si"
    r"|cli|sp|rp|clp|cpp|mp|rnp|epcsv|cpi|mi|rni|clc|tee|mkdir|md|copy|move|saps|start)"
    r"[\"']?(?=$|[\s\"';|&)])",
    re.IGNORECASE,
)
_DESTRUCTIVE_GIT_RE = re.compile(
    r"\bgit\s+(?:reset\s+[^\n;|&]*--hard\b"
    r"|clean\s+[^\n;|&]*(?:-[a-zA-Z]*f[a-zA-Z]*|--force)\b"
    r"|checkout\s+(?:--\s+|\.|-(?:f|-force)\b|(?:HEAD\s+--\s+)"
    r"|(?:[^\n;|&]*\b(?:scripts|\.agents|src_app|tests|nk_tracking|nk_genome)\b))"
    r"|restore\s+(?!--staged\b)[^\n;|&]*)",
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
    r"(?:scripts|\.agents|nk_tracking|nk_genome|tests|\.staging|src_app|app|src|core"
    r"|nk_external_projects|nk\s+proget)[/\\])",
    re.IGNORECASE,
)
_SHELL_CMD_START_RE = re.compile(
    r"^(?:(?<![>&])&(?!&)\s*"
    r"|[\"']?[^\s\"']*?(?:python(?:3)?w?|pyw?|powershell|pwsh|cmd|robocopy|xcopy)"
    r"(?:\.exe)?[\"']?(?:\s|$)"
    r"|(?:out-file|set-content|add-content|set-item|tee-object|copy-item|move-item|new-item"
    r"|remove-item|clear-content|rename-item|start-process|start-transcript|invoke-command"
    r"|icm|git|tar|unzip|expand-archive|7z|7za)\b"
    r"|(?:sc|ac|ni|ri|si|saps|del|rm|cp|mv|ren|rmdir|rd)\s"
    r"|\[(?:system\.)?io\.(?:file|streamwriter|filestream|fileinfo|directory)\]"
    r"|\[scriptblock\]::)",
    re.IGNORECASE,
)
_SAFE_CONV_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_PY_EXE_TOK_RE = (
    r'(?:"[^"\n\r;|&<>`]*(?:[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?"'
    r"|\'[^\'\n\r;|&<>`]*(?:[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?\'"
    r'|(?:[^\s"\';|&<>`]*[/\\])?(?:python(?:3)?w?|pyw?)(?:\.exe)?)'
)
_SCRIPTS_PY_TOK_RE = (
    r'(?:"(?:[^"\n\r;|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py"'
    r"|\'(?:[^\'\n\r;|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py\'"
    r'|(?:[^\s"\';|&<>`]*[/\\])?scripts[/\\][a-zA-Z0-9_.-]+\.py)'
)
_SAFE_SI_CMD_START_RE = re.compile(
    rf"^\s*{_PY_EXE_TOK_RE}(?:\s+-[BSu]+)*\s+{_SCRIPTS_PY_TOK_RE}(?=\s|$)", re.IGNORECASE
)
_SAFE_SI_QUOTED_ARG_RE = re.compile(
    r"(--(?:prompt|text|content|message|reason)\s+)(?:\"si\"|'si')(?=$|\s)", re.IGNORECASE
)
_SAFE_SI_FORBIDDEN_RE = re.compile(
    r'[;&|<>\n\r`]|\\["\']|\$\(|\$\{|(?:^|\s)--[a-zA-Z0-9_-]+='
    r"|(?:^|\s)-(?:e|ec|enc|encodedcommand)\b|\b(?:powershell|pwsh|cmd)(?:\.exe)?\b"
    r"|(?:^|\s)(?:iex|icm)\b|\binvoke-(?:expression|command)\b",
    re.IGNORECASE,
)
_PROMPT_FLAG_SCAN_RE = re.compile(
    r"(--(?:prompt-text|prompt|text|content|message|reason))(\s+)([\"'])", re.IGNORECASE
)
_PROMPT_SHELL_HAZARD_RE = re.compile(
    r"[\n\r`]|\$\(|\$\{|(?:^|\s)-(?:e|ec|enc|encodedcommand)\b"
    r"|\b(?:powershell|pwsh|cmd)(?:\.exe)?\b|(?:^|\s)(?:iex|icm)\b"
    r"|\binvoke-(?:expression|command)\b",
    re.IGNORECASE,
)
_AUTH_PY_TOK_RE = (
    r'(?:"[^"\n\r;|&<>`]*?(?:python(?:3)?|py)(?:\.exe)?"'
    r"|\'[^\'\n\r;|&<>`]*?(?:python(?:3)?|py)(?:\.exe)?\'"
    r'|(?:[^\s"\';|&<>`]*?)(?:python(?:3)?|py)(?:\.exe)?)'
)
_AUTH_SCRIPT_NAMES = (
    r"(?:win32_2pc_engine|nk_session_handoff|nk_night_queue|nk_janitor|ast_guard_validator"
    r"|dast_sandbox_runner|platform_runner|nk_transcript_tools|builder_mutation_gate"
    r"|tensor_rsi|quality_baseline_manager)"
)
_AUTH_SCRIPT_TOK_RE = (
    rf'(?:"(?:[^"\n\r;|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py"'
    rf"|\'(?:[^\'\n\r;|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py\'"
    rf'|(?:[^\s"\';|&<>`]*?/)?(?:\.staging/)?scripts/{_AUTH_SCRIPT_NAMES}\.py)'
)
_AUTH_SCRIPT_RE = re.compile(
    rf"^\s*{_AUTH_PY_TOK_RE}\s+(?:-X\s+[a-zA-Z0-9_=-]+\s+|-[a-zA-Z0-9]+\s+)*"
    rf"{_AUTH_SCRIPT_TOK_RE}(?=$|\s)",
    re.IGNORECASE,
)
_MCP_MUTATING_TOOL_RE = re.compile(
    r"(?:^|[_-])(?:write|edit|append|create|update|delete|remove|unlink|rmdir|mkdir|move"
    r"|rename|copy|patch|replace|modify|exec|execute|shell|bash|powershell|pwsh|cmd|command"
    r"|run_command|run_script|spawn|deploy|init|login|logout|touch|chmod|chown|put_file"
    r"|save_file|write_file|edit_file)(?:$|[_-])",
    re.IGNORECASE,
)

_PY_CM_FLAG_RE = re.compile(r"^-[bdeiopqrsuvx]*(?:c.*|m)$", re.IGNORECASE)
_PROMPT_FLAG_EQ_SCAN_RE = re.compile(
    r"(--(?:prompt-text|prompt|text|content|message|reason))(\s+|=)([\"'])", re.IGNORECASE
)
_SAFE_PS_ENV_ALLOWLIST = frozenset(("PYTHONUTF8", "NK_MODEL_PROFILE", "PYTHONDONTWRITEBYTECODE"))
_SAFE_PS_ENV_ASSIGN_RE = re.compile(
    r"^\s*\$(?:env:([A-Za-z0-9_]+)|\{env:([A-Za-z0-9_]+)\})\s*=\s*(.+?)\s*$", re.IGNORECASE
)
_PS_SIMPLE_LIT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_SKIP_2PC_FLAGS = frozenset(
    (
        "--milestone --override-reason --governance-token --sandbox-report "
        "--root --repo-root --base-seq"
    ).split()
)
_ACTION_2PC_FLAGS = frozenset(
    "--promote-staging --commit-train --consolidate-sublanes --quarantine-staging".split()
)
_ACTION_2PC_EQ = tuple(f + "=" for f in _ACTION_2PC_FLAGS)
_OTHER_PROMOTE_FLAGS = frozenset(("--promote-staging", "--commit-train", "--broker-promote-stdin"))
_OTHER_PROMOTE_EQ = tuple(f + "=" for f in _OTHER_PROMOTE_FLAGS)
_IGNORED_CLI_VERBS = frozenset(
    "rg ripgrep grep egrep fgrep select-string echo write-output printf".split()
)
_TENSOR_RSI_CMD_RE = re.compile(r"(?:^|[/\\.])tensor_rsi(?:\.py)?$", re.IGNORECASE)
_TENSOR_LANE_STEPS = frozenset(
    ("lane-register", "lane-claim", "lane-authorize-child", "lane-release")
)
_CLI_QUOTE_GUARD_MARKERS = (
    "win32_2pc_engine",
    "tensor_rsi",
    "nk_session_handoff",
    "nk_session_bootstrap",
)

_RO_PATH_KEYS = tuple(
    (
        "TargetFile target_file Path path AbsolutePath absolute_path file_path filePath "
        "SearchPath search_path searchPath SearchDirectory search_directory searchDirectory "
        "DirectoryPath directory_path directoryPath file target"
    ).split()
)
_RO_FILTER_KEYS = ("Includes", "includes", "Pattern", "pattern", "Glob", "glob")
_RO_QUERY_KEYS = ("Query", "query")
_QUERY_PATH_HINT_RE = re.compile(
    r"(?:[/\\]|~|%localappdata%|%userprofile%|\$env:|\.gemini/|holdout"
    r"|\.ssh|\.aws|governance_lock|tensor_rsi_lock|\.env)",
    re.IGNORECASE,
)
_GEMINI_CONFIG_RE = re.compile(
    r"(?:^|[/~\\])\.gemini(?=$|[\s\"';|&)]|[/\\](?!"
    r"(?:antigravity[/\\]brain[/\\]"
    r"(?![^\s\"';|&)]*(?:^|[/\\])\.\.(?:[/\\\s\"';|&)]|$))[^/\\\s\"';|&]+(?:[/\\\s\"';|&)]|$)"
    r"|antigravity[/\\]scratch[/\\]teamwork[/\\]"
    r"(?![^\s\"';|&)]*(?:^|[/\\])\.\.?(?:[/\\\s\"';|&)]|$)|[^\s\"';|&)]*\.\.)"
    r"[A-Za-z0-9._-]{1,128}(?:[/\\\s\"';|&)]|$))))",
    re.IGNORECASE,
)
_HOLDOUT_PATH_RE = re.compile(
    r"(?:^|[\s\"'/\\,;()\[\]=])(?:oracle_holdout|tests[/\\]+holdout"
    r"|tests_holdout_lock\.json|oracle_lock_holdout\.json)(?:$|[\s\"'/\\,;()\[\]])",
    re.IGNORECASE,
)
_D4_SENSITIVE_PATH_RE = re.compile(
    r"(?:^|[/\\])(?:\.ssh|\.aws|\.gnupg|id_rsa|id_ed25519|governance_lock\.json"
    r"|tensor_rsi_lock\.json|nk_secret|credentials|\.env(?:\.[^/\\]+)?)(?:$|[/\\])"
    r"|nk_tracking[/\\]+(?:commit_train|tensor_sessions)(?:$|[/\\])|\.(?:key|pem)$",
    re.IGNORECASE,
)
_SYSTEM_WIN_TOP_DIRS = frozenset(("windows", "program files", "program files (x86)"))
_FILTER_SENSITIVE_HINTS = tuple(
    (
        "oracle_holdout tests/holdout holdout .gemini nk_holdout appdata/local/nk_hub "
        "localappdata/nk_hub localappdata tests_holdout_lock oracle_lock_holdout .ssh .aws "
        ".gnupg id_rsa id_ed25519 governance_lock tensor_rsi_lock commit_train tensor_sessions "
        ".env .key .pem credentials nk_secret"
    ).split()
)
_RO_BUILTIN_SKILL_TOOLS = frozenset(("read_file", "view_file"))
_D4_LOCK_NAMES = frozenset(
    (
        "tests_holdout_lock.json oracle_lock_holdout.json governance_lock.json "
        "tensor_rsi_lock.json .env id_rsa id_ed25519"
    ).split()
)
_D4_SENSITIVE_PARTS = frozenset(".ssh .aws .gnupg commit_train tensor_sessions nk_secret".split())

_DEPLOY_VERBS = frozenset(("gcloud", "kubectl", "helm", "terraform"))
_EXFIL_VERBS = frozenset(
    (
        "curl wget iwr irm invoke-webrequest invoke-restmethod start-bitstransfer certutil "
        "bitsadmin ssh scp gh nc ncat sftp ftp rsync rclone aws az gsutil nslookup"
    ).split()
)
_GIT_VAL_FLAGS = frozenset(
    (
        "-c --config-env --attr-source --git-dir --work-tree --namespace --super-prefix --exec-path"
    ).split()
)
_GIT_BLOCKED_GLOBAL_FLAGS = frozenset(("--config-env", "--exec-path", "--upload-pack"))
_GIT_BLOCKED_GLOBAL_PREFIXES = ("--config-env=", "--exec-path=", "--upload-pack=")
_GIT_CFG_VAL_FLAGS = frozenset(("-f", "--file", "--blob", "--type", "--default"))
_GIT_CFG_RO_FLAGS = frozenset(
    ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l")
)
_GIT_CFG_MUT_FLAGS = frozenset(
    "--add --replace-all --unset --unset-all --remove-section --rename-section --edit -e".split()
)
_DANGEROUS_GIT_CFG_KEYS = frozenset(
    (
        "core.fsmonitor core.hookspath core.sshcommand core.askpass core.pager "
        "core.editor core.worktree core.gitproxy core.alternaterefscommand core.attributesfile "
        "credential.helper uploadpack.packobjectshook diff.external safe.directory "
        "include.path gpg.program gpg.ssh.program gpg.x509.program interactive.difffilter "
        "sendemail.sendmailcmd sequence.editor svn.editor web.browser"
    ).split()
)
_DANGEROUS_GIT_CFG_PREFIXES = tuple(
    (
        "alias. fsmonitor. remote. url. http. submodule. pager. include. includeif. "
        "filter. credential. difftool. mergetool. gpg."
    ).split()
)
_CMD_DELETE_VERBS = frozenset(("del", "erase", "rd", "rmdir"))
_DELETE_VERBS = _CMD_DELETE_VERBS | frozenset(("rm", "remove-item", "ri"))
_CRITICAL_WS_DELETE_DIRS = frozenset(
    (
        "scripts .agents nk_genome nk_tracking schemas tests oracle_holdout benchmark_suite .wal"
    ).split()
)
_CRITICAL_WS_DELETE_FILES = frozenset(
    (
        "agents.md gemini.md claude.md pytest.ini pyproject.toml oracle_lock.json "
        "tests_holdout_lock.json oracle_lock_holdout.json quality_baseline.json active.json "
        "patch_notes.md .gitignore .env .cabina_control_plane cabina.json"
    ).split()
)
_ENV_WRAPPER_VAL_FLAGS = frozenset(
    ("-u", "--unset", "-c", "--chdir", "-a", "--argv0", "-s", "--split-string")
)
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

_READONLY_SEARCH_VAL_FLAGS = frozenset(
    (
        "-f --file -path -literalpath -filter -inputobject -culture -g --glob -t --type "
        "--type-not --after-context --before-context --context -m --max-count --max-depth "
        "-j --threads --encoding -e-file --color -exclude -include -context -encoding "
        "--sort --sortr --max-columns --iglob"
    ).split()
)
_READONLY_SEARCH_CASE_VAL_FLAGS = frozenset(("-A", "-B", "-C"))
_GIT_SAFE_INSPECT_SUBS = frozenset(("grep", "log", "show", "diff", "status", "ls-files"))
_GIT_SAFE_GLOBAL_VAL_FLAGS = frozenset(("--git-dir", "--work-tree", "--attr-source"))
_GIT_BLOCKED_INSPECT_FLAGS = frozenset(("--config-env", "--exec-path", "--upload-pack"))
_GIT_BLOCKED_INSPECT_PREFIXES = ("--config-env=", "--exec-path=", "--upload-pack=")
_READONLY_SEARCH_VERBS = frozenset(
    "rg ripgrep grep egrep fgrep ag findstr select-string sls".split()
)
_PS_RO_SEARCH_VERBS = frozenset(("select-string", "sls"))
_PIPE_WRITE_OR_EXEC_VERBS = frozenset(
    (
        "out-file set-content add-content tee-object tee set-item remove-item copy-item "
        "move-item new-item clear-content rename-item export-csv export-clixml start-process "
        "start-transcript saps si ri ni cli cpi mi rni sc ac rm del erase rd rmdir "
        "cp mv copy move ren rename mkdir md robocopy xcopy mklink powershell pwsh cmd "
        "%comspec% bash sh zsh dash ksh python python3 py pythonw pyw env iex icm "
        "invoke-expression invoke-command foreach-object foreach % curl wget iwr irm "
        "tar unzip 7z 7za expand-archive"
    ).split()
)
_QBM_READONLY_FLAGS = frozenset(
    (
        "--check-only --check --file --json --live --lane-id --overlay-staging "
        "--with-coverage --duration-ceiling-s --help -h"
    ).split()
)
_QBM_VALUE_FLAGS = frozenset(("--file", "--lane-id", "--duration-ceiling-s"))
_QBM_MUTATING_VERBS = frozenset(("update", "recalibrate"))
_GOV_ENV_VAR_PAT = (
    r"(?:(?!NK_MODEL_PROFILE\b)NK_[A-Z0-9_]+|(?:NK_)?PROGET_ROOT"
    r"|ANTIGRAVITY_CONVERSATION_ID|LOCALAPPDATA|TEMP|TMP"
    r"|PYTHONPATH|PYTHONSTARTUP|PYTHONPYCACHEPREFIX)"
)
_PS_ENV_PROV_PAT = r"(?:(?<!\$)(?<!\$\{)\bEnv:|(?:Microsoft\.PowerShell\.Core[\\/])?Environment::)"
_PS_ENV_PSDRIVE_PAT = (
    r"\b(?:new-psdrive|ndrive|mount|remove-psdrive|rdr)\b[^\n\r;|&}]*"
    r"(?:microsoft\.powershell\.core[\\/])?\benvironment\b"
)
_PS_ENV_MUT_CMDLETS = (
    r"(?:(?:Set|New|Clear|Remove|Copy|Move|Rename)-Item(?:Property)?"
    r"|(?:Set|Add|Clear)-Content|Out-File)"
)
_PS_ENV_MUT_ALIASES = (
    r"(?:si|ni|ri|cli|cpi|mi|rni|sp|rp|clp|cpp|mp|rnp|sc|ac|clc"
    r"|del|rm|erase|cp|mv|ren|copy|move|rename)"
)
_PS_ENV_ALIAS_START_PAT = (
    rf"(?:(?:^|[;&|({{\n\r=])\s*|\s[?:]\s+"
    rf"|\bcmd(?:\.exe)?\b(?:[ \t]+/[a-z](?::(?:on|off))?)*[ \t]+/[ck]\s+)"
    rf"(?:\b(?:return|throw|exit)\s+)?(?:[1-6*]?>&(?:\d+(?![0-9>])|-)[ \t]*"
    rf"|[1-6*]?>>?[ \t]*(?:(?:\"(?:`[^\n\r]|\"\"|[^\"`\n\r])*\"|'(?:''|[^'\n\r])*')[ \t]*"
    rf"|[^\s;|&\"'<>)}}]+[ \t]+))*"
    rf"(?:(?<![>&])&(?!&)\s*|\.(?:\s+|(?=['\"])))?['\"]?{_PS_ENV_MUT_ALIASES}\b(?!-)['\"]?"
)
_PS_ENV_ORDER_LA = rf"(?=[^\n\r;|&}}]*\b{_GOV_ENV_VAR_PAT}\b)(?=[^\n\r;|&}}]*{_PS_ENV_PROV_PAT})"
_GOV_ENV_TAMPER_RE = re.compile(
    rf"(?:\$\{{?env:{_GOV_ENV_VAR_PAT}\}}?\s*=|(?:^|[\s;|&({{\"']){_GOV_ENV_VAR_PAT}=\S*"
    rf"|\b(?:set(?![-])(?:\s+/[ap])?|export)\b[^\n\r;|&]*?(?:^|[\s\"']){_GOV_ENV_VAR_PAT}\s*="
    rf"|\b{_PS_ENV_MUT_CMDLETS}\b{_PS_ENV_ORDER_LA}"
    rf"|{_PS_ENV_ALIAS_START_PAT}{_PS_ENV_ORDER_LA}"
    rf"|\b(?:cd|chdir|sl|set-location|pushd|push-location)\b[^\n\r;|&}}]*"
    rf"{_PS_ENV_PROV_PAT}"
    rf"|{_PS_ENV_PSDRIVE_PAT}"
    rf"|\bSetEnvironmentVariable\s*\([^\n\r;]*{_GOV_ENV_VAR_PAT}"
    rf"|os\.environ\s*\[[^\n\r\]]*{_GOV_ENV_VAR_PAT}[^\n\r\]]*\]\s*="
    rf"|(?:del\s+os\.environ\s*\[[^\n\r\]]*{_GOV_ENV_VAR_PAT})"
    rf"|os\.environ\.(?:update|setdefault|pop)\s*\([^\n\r]*{_GOV_ENV_VAR_PAT}"
    rf"|os\.(?:putenv|unsetenv)\s*\([^\n\r]*{_GOV_ENV_VAR_PAT})",
    re.IGNORECASE,
)
_WIN_ENV_PERSIST_RE = re.compile(
    r"(?:^|[;&|(\n\r]\s*)\bsetx(?:\.exe)?\b"
    r"|\breg(?:\.exe)?\s+(?:add|delete|copy|import|restore)\b[^\n\r;|&]*\bEnvironment\b",
    re.IGNORECASE,
)
_PS_MUTATING_VAR_CMDLETS = frozenset(
    (
        "set-content add-content out-file set-item remove-item copy-item move-item new-item "
        "clear-content rename-item tee-object start-transcript saps start si ri ni cli cpi "
        "mi rni sc ac"
    ).split()
)
_SAFE_PS_VAR_MARKERS = (
    "$null",
    "$true",
    "$false",
    "$env:temp",
    "$env:tmp",
    "${env:temp}",
    "${env:tmp}",
)

__all__ = [
    "_ACTION_2PC_EQ",
    "_ACTION_2PC_FLAGS",
    "_ARCHIVE_EXTRACT_RE",
    "_AUTH_PY_TOK_RE",
    "_AUTH_SCRIPT_NAMES",
    "_AUTH_SCRIPT_RE",
    "_AUTH_SCRIPT_TOK_RE",
    "_CERT_RE",
    "_CHAINED_FILE_WRITE_RE",
    "_CLI_QUOTE_GUARD_MARKERS",
    "_CMD_C_WRAPPER_RE",
    "_CMD_DELETE_VERBS",
    "_CMD_WORD_WRITE_RE",
    "_CMD_WRITE_INDICATORS",
    "_CRITICAL_WS_DELETE_DIRS",
    "_CRITICAL_WS_DELETE_FILES",
    "_D4_LOCK_NAMES",
    "_D4_SENSITIVE_PARTS",
    "_D4_SENSITIVE_PATH_RE",
    "_DANGEROUS_GIT_CFG_KEYS",
    "_DANGEROUS_GIT_CFG_PREFIXES",
    "_DELETE_VERBS",
    "_DEPLOY_VERBS",
    "_DESTRUCTIVE_GIT_RE",
    "_DYNAMIC_PS_EXEC_RE",
    "_DYN_IMPORT_REFLECT_RE",
    "_ENCODED_CMD_RE",
    "_ENV_ASSIGN_RE",
    "_ENV_WRAPPER_VAL_FLAGS",
    "_EXFIL_VERBS",
    "_FENCED_CODE_BLOCK_RE",
    "_FILTER_SENSITIVE_HINTS",
    "_FS_PATH_PREFIX_RE",
    "_GEMINI_CONFIG_RE",
    "_GIT_BLOCKED_GLOBAL_FLAGS",
    "_GIT_BLOCKED_GLOBAL_PREFIXES",
    "_GIT_BLOCKED_INSPECT_FLAGS",
    "_GIT_BLOCKED_INSPECT_PREFIXES",
    "_GIT_CFG_MUT_FLAGS",
    "_GIT_CFG_RO_FLAGS",
    "_GIT_CFG_VAL_FLAGS",
    "_GIT_SAFE_GLOBAL_VAL_FLAGS",
    "_GIT_SAFE_INSPECT_SUBS",
    "_GIT_VAL_FLAGS",
    "_GOV_ENV_TAMPER_RE",
    "_GOV_ENV_VAR_PAT",
    "_HOLDOUT_PATH_RE",
    "_IGNORED_CLI_VERBS",
    "_MCP_CHROME_DEVTOOLS_TOOLS",
    "_MCP_MUTATING_TOOL_RE",
    "_MCP_PATH_KEY_SUBSTRINGS",
    "_OPEN_TOKEN_RE",
    "_OTHER_PROMOTE_EQ",
    "_OTHER_PROMOTE_FLAGS",
    "_OUTPUT_FLAG_NAMES",
    "_PATH_CTOR_TOKEN_RE",
    "_PATH_MUTATION_METHOD_RE",
    "_PIPE_WRITE_OR_EXEC_VERBS",
    "_PROD_DIR_PREFIXES",
    "_PROMPT_FLAG_EQ_SCAN_RE",
    "_PROMPT_FLAG_SCAN_RE",
    "_PROMPT_SHELL_HAZARD_RE",
    "_PROTECTED_DIR_CMD_RE",
    "_PROTECTED_FILE_EXTS",
    "_PROTECTED_PROJECT_SEGMENTS",
    "_PROTECTED_ROOT_FILENAMES",
    "_PS_CALL_WRITE_RE",
    "_PS_COMMAND_WRAPPER_RE",
    "_PS_ENV_ALIAS_START_PAT",
    "_PS_ENV_MUT_ALIASES",
    "_PS_ENV_MUT_CMDLETS",
    "_PS_ENV_ORDER_LA",
    "_PS_ENV_PROV_PAT",
    "_PS_ENV_PSDRIVE_PAT",
    "_PS_MUTATING_VAR_CMDLETS",
    "_PS_RO_SEARCH_VERBS",
    "_PS_SIMPLE_LIT_RE",
    "_PYTEST_CLOUD_DRIVE_MARKERS",
    "_PYTEST_ISOLATED_SAFE_RUNNERS",
    "_PYTEST_TEMP_SAFE_MARKERS",
    "_PY_CM_FLAG_RE",
    "_PY_EXE_TOK_RE",
    "_QBM_MUTATING_VERBS",
    "_QBM_READONLY_FLAGS",
    "_QBM_VALUE_FLAGS",
    "_QUERY_PATH_HINT_RE",
    "_READONLY_OPEN_TAIL_RE",
    "_READONLY_SEARCH_CASE_VAL_FLAGS",
    "_READONLY_SEARCH_VAL_FLAGS",
    "_READONLY_SEARCH_VERBS",
    "_RO_BUILTIN_SKILL_TOOLS",
    "_RO_FILTER_KEYS",
    "_RO_PATH_KEYS",
    "_RO_QUERY_KEYS",
    "_SAFE_CONV_ID_RE",
    "_SAFE_DIR_COMPONENTS",
    "_SAFE_PS_ENV_ALLOWLIST",
    "_SAFE_PS_ENV_ASSIGN_RE",
    "_SAFE_PS_VAR_MARKERS",
    "_SAFE_ROOT_FILENAMES",
    "_SAFE_SI_CMD_START_RE",
    "_SAFE_SI_FORBIDDEN_RE",
    "_SAFE_SI_QUOTED_ARG_RE",
    "_SCRIPTS_PY_TOK_RE",
    "_SHELL_CMD_START_RE",
    "_SKIP_2PC_FLAGS",
    "_STOP_SPOOF_ROLES",
    "_STOP_SPOOF_SOURCES",
    "_STOP_SPOOF_TYPES",
    "_SYSTEM_WIN_TOP_DIRS",
    "_TENSOR_LANE_STEPS",
    "_TENSOR_RSI_CMD_RE",
    "_UNSTAGE_CODE_DIR_CMD_RE",
    "_WIN_ENV_PERSIST_RE",
]
