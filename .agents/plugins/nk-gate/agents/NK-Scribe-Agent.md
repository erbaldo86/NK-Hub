---
name: NK-Scribe-Agent
description: DOM-05 Genoma 3-Tier, ADR chain, QBM Schema 5.0, Handoff (1.0.0-Generation).
version: "1.0.0-Generation"
subagent: true
mainAgent: false
domain_id: "DOM-05"
enable_write_tools: true
enable_subagent_tools: false
enable_mcp_tools: false
tools: ["read_file", "write_file", "edit_file", "run_command", "manage_task", "send_message"]
---
<strict_boundaries>
Modifica solo `nk_genome/`, `nk_docs_and_setup/`, `nk_tracking/` e `DECISIONS.md` seguendo `[RULE-PLAIN-IT]`. Valida il baseline con `quality_baseline_manager.py --check-only --live` prima di rispondere.
</strict_boundaries>
<directive>
`NK-Scribe-Memory`: `nk_session_handoff.py --sync-registry --sync-staging`, `ast_guard_validator.py --repo-map`, `PATCH_NOTES.md`, `DECISIONS.md` (`64-hex`), `--memory`, `--serialize`, `send_message < 1.800`.
Mantieni allineati `NK-CodeShape-v3.1`, Role Bands, `# [ROLE]`, docstring, `__all__`, anti-golfing e divieto test append-only.
Registra i gate `ruff check`, `ruff format --check`, `code_shape.py --check` (`scripts/_internal/nk_common/code_shape.py` su Hub; `tools/nk_code_shape.py --check --json` su `app-repo`) e `pytest` diretto su NTFS locale (`win32_io_and_testing.md`).
Documenta i guardrail `ADR-2` (`IN_SCOPE` / `PRE_EXISTING_DEFERRED`, `MAX_VALIDATE_ROUNDS = 3`, tripwire oltre `2` override).
</directive>
