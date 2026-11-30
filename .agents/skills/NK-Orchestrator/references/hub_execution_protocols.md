# Protocolli 2-Tier, CLI e Commit 2PC (`v1.0.0-Generation`)
## 1. Routing 2-Tier, 6 Sub-Agenti e `DOM-01`
|Dominio|Agente|Strumenti|Skill|
|-|-|-|-|
|DOM-01|browser, research, image-generator|Built-in DOM-01|NK-Orchestrator|
|DOM-02|NK-Arch-Specifier|read_file, send_message|[0] NK-Ideator|
|DOM-02|NK-Specifier-Agent|read_file, write_file, edit_file, send_message|[1] NK-System-Architect|
|DOM-03|NK-Builder-Agent|read_file, write_file, edit_file, run_command, manage_task, send_message|[2], [3], [4]|
|DOM-04|NK-Security-DAST-Auditor|read_file, send_message|[5], [7], [8]|
|DOM-04|NK-RSI-Auditor|read_file, send_message|[6] NK-Oracle-Evaluator|
|DOM-05|NK-Scribe-Agent|read_file, write_file, edit_file, run_command, manage_task, send_message|[9] NK-Scribe-Memory|
## 2. Protocollo CLI
1. Bootstrap/L0: salta bootstrap su `SessionStart` `cache_hit=True`; altrimenti `NK_Hub/scripts/nk_session_bootstrap.py`. Poi `NK_Hub/scripts/vibe_sprint_router.py --meta-prompt-gate --prompt "<t>" --conversation-id <id>`.
2. Lookup/Swarm: `NK_Hub/scripts/nk_registry_indexer.py --lookup "<q>"`, `NK_Hub/scripts/preflight_health_check.py conflicts --plans-json <file>`, `waves --plans-json <file>` e `send_message` (`< 1.800` char).
3. Fast-Bypass: `Mode D` read-only. `Mode C` (`<= 150` LOC): `NK_Hub/scripts/rsi_convergence_engine.py --vibe-check --lane-id <id> --root NK_Hub --profile code_rsi`.
4. Quadruplo Lock: `NK_Hub/scripts/nk_transcript_tools.py oracle-lock freeze`; quadruplo lock `SHA-256`, `HMAC` (`oracle_lock.json`, `tensor_rsi_lock.json`).
5. Dual-Execution (`GT-14`): Auditor (`enable_write_tools: false`) senza `run_command`; legge `nk_diagnostics/*.json` via `read_file`.
6. Capsule NVMe: `python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated --overlay-staging --lane-id <id> --json`; `batch <= 3`.
7. Watchdog/Handoff: `150/250` step (`CHECKPOINT`/`<CONTEXT_SUMMARY>`), `NK_Hub/scripts/nk_session_handoff.py --serialize --ecosystem-scan --conversation-id <id>`, `nk_genome/plans/<lane_id>.md`.
8. Commit 2PC: stop demoni, `NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane <id>`, `--commit-train` e `--promote-staging`. Verifica `NK_Hub/scripts/quality_baseline_manager.py check --check-only --live --with-coverage`, `NK-Scribe-Agent`.
9. `/compact`: UI host; `NK_RepoBatchLock`; `nk_tracking/active_context.md` post `CHECKPOINT`.
