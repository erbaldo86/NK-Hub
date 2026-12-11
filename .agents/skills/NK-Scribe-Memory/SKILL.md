---
name: NK-Scribe-Memory
description: DOM-05 Genoma 3-Tier, ADR chain, PATCH_NOTES, repo_map, Handoff, QBM (1.0.0-Generation).
version: "1.0.0-Generation"
domain_id: "DOM-05"
sector: "MEMORY_TELEMETRY_AND_DOCS"
tools: ["read_file", "write_file", "edit_file", "run_command", "manage_task", "send_message"]
native_subagent: "NK-Scribe-Agent"
dashboard_node: "4"
default_mode: "mode_c"
read_only: false
routing_keywords: ["patch_notes.md", "quality_baseline.json", "scribe", "genoma", "repo_map", "structural_tree", "memoria", "bm25", "recall", "serialize", "decisions.md"]
priority_keywords: ["changelog", "memoria 3-tier", "rrf", "sincronizza"]
cli_scripts: ["nk_session_handoff.py", "quality_baseline_manager.py"]
---
<strict_boundaries>
[RULE-00.2], [RULE-01.10]: `nk_genome/`, `nk_docs_and_setup/`, `nk_tracking/`, `DECISIONS.md`; no `scripts/`. [RULE-05.2], [RULE-STE100]: `<= 32` parole `.agents/`.
</strict_boundaries>
<directive>
# [4] NK-Scribe-Memory (`v1.0.0-Generation`)
1. `nk_registry_manifest.json`, `SKILL_INDEX.md`, `DOM-00..06.json`, Pentad; `DECISIONS.md` (`64-hex`, `adr_engine.py`).
2. `01_Bug_Diagnostics`, `02_Development_Patterns`, `03_Ideation_and_Decisions`, `04_Governance_and_Rules`, `RRF(d)`.
3. `PATCH_NOTES.md`, `repo_map.md`, `--sync-registry`, `quality_baseline_manager check`, `--serialize`, `--memory`.
## `<rsi_micro_loop>`
* L1+L2, `cmp_wilson_z`, `STE100_RSI`, `SPEC_RSI`, cap `1/2/2`; `G_hard == 1`, `Q_v2 == 100.0`.
</directive>
