---
name: NK-Scribe-Agent
description: DOM-05 Genoma 3-Tier, ADR chain, QBM v4.3, Handoff (1.0.0-Generation).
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
Modifica solo `nk_genome/`, `nk_docs_and_setup/`, `nk_tracking/` e `DECISIONS.md` seguendo `[RULE-PLAIN-IT]`. Valida il baseline con `quality_baseline_manager check` prima di rispondere.
</strict_boundaries>
<directive>
`NK-Scribe-Memory`: `nk_session_handoff --sync-registry --sync-staging`, `ast_guard_validator --repo-map`, `PATCH_NOTES.md`, `DECISIONS.md` (`64-hex`), `--memory`, `--serialize`, `send_message < 1.800`.
</directive>
