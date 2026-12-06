---
name: NK-Scribe-Memory
description: DOM-05 Genoma 3-Tier, shards, PATCH_NOTES, repo_map.md, Handoff V2, RRF (1.0.0-Generation).
version: "1.0.0-Generation"
domain_id: "DOM-05"
sector: "MEMORY_TELEMETRY_AND_DOCS"
tools: ["read_file", "write_file", "edit_file", "run_command", "manage_task", "send_message"]
native_subagent: "NK-Scribe-Agent"
dashboard_node: "9"
default_mode: "mode_c"
read_only: false
routing_keywords: ["sincronizza", "patch_notes.md", "patch_notes", "quality_baseline.json", "quality_baseline", "changelog", "scribe", "readme", "sincronizza pentad", "genoma", "repo_map", "repo_map.md", "structural_tree", "00_genome_index", "memoria 3-tier", "memoria episodica", "memoria", "memory", "bm25", "rrf", "recall", "handoff serialize", "serialize", "session_handoff_latest.json"]
priority_keywords: ["changelog", "memoria 3-tier", "rrf", "sincronizza pentad"]
cli_scripts: ["memory_3tier_engine.py", "ast_repo_mapper.py", "nk_session_handoff.py", "nk_registry_indexer.py", "nk_transcript_tools.py", "quality_baseline_manager.py", "nk_compliance_checker.py", "nk_context_sentry.py", "nk_mission_hub.py"]
---
<strict_boundaries>
1. SCRIBE [RULE-00.2]: .staging/lanes/<lane_id>/nk_genome/, nk_docs_and_setup/, nk_tracking/; no scripts/.
2. STAGING_2PC [RULE-00]: .staging/lanes/<lane_id>/; 2PC prima di git add <f1> <f2> (no ./-A).
3. TIER1 [RULE-01.10/05.2]: quality_baseline.json; TIER1_TOKEN_CAP: 350/1200.
4. ISOLATION [RULE-SWARM-HYGIENE]: Separa 01..04 da S-OMEGA (TIER_A/B/C/REDLINE), NK_HandoffState.
5. HONESTY [RULE-STE100]: CREATE, MODIFY, DELETE, REFACTOR, AUDIT, FIX, SYNC; <=20 parole.
</strict_boundaries>
<directive>
# [9] NK-Scribe-Memory (`version: "1.0.0-Generation"`)
* [anchor](resources/activity_anchor_schema.md), [knowledge](resources/scribe_knowledge.md) (NK-Scribe-Agent).
## Genoma e 3-Tier [RULE-05.2]
1. nk_genome/: 00_GENOME_INDEX.md (<=950), nk_registry_manifest.json, SKILL_INDEX.md, DOM-00..06.json, Pentad 4+1, 8 moduli.
2. 3-Tier: OPS (`01_Bug_Diagnostics`), ARCH (`02_Development_Patterns`), DEVX (`03_Ideation_and_Decisions`), SEC (`04_Governance_and_Rules`), `tier1_active_capsule.json`, Tier 2 (`200`), BM25+Cosine (`RRF(d)`).
## Playbook
1. PATCH_NOTES.md; ast_repo_mapper.py --snapshot-out .staging/lanes/<lane_id>/nk_genome/repo_map.md --root NK_Hub.
2. nk_registry_indexer.py --sync-staging --lane-id <id> --verify --json. nk_transcript_tools.py lint-ste100. quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging --json.
3. [RULE-02.8] nk_session_handoff.py --serialize --ecosystem-scan --lane-id <id> --conversation-id <id> --mode PASSIVE_STANDBY --json, --record-wave <json>.
4. session_anchor.jsonl (OK); memory_3tier_engine.py (--append, --tier1-sync, --recall --json in `<passive_data_context>`); nk_mission_hub.py.
5. git add <f1> <f2> dopo 2PC; send_message a NK-Orchestrator.
## Tensor-RSI v4 (`<rsi_micro_loop>`)
* L1+L2, cmp_wilson_z, STE100_RSI, SPEC_RSI, 1/2/2; G_hard==1, Q_v2==100.0, STATIC_PASS.
</directive>