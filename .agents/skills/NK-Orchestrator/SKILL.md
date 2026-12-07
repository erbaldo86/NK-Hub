---
name: NK-Orchestrator
description: Orchestratore L3 per 2-Tier, DAG, Handoff V2, 2PC (1.0.0-Generation).
version: "1.0.0-Generation"
domain_id: "DOM-01"
sector: "GOV_AND_ROUTING"
tools: ["read_file", "run_command", "invoke_subagent", "manage_task", "schedule", "send_message", "call_mcp_tool", "swarm", "run_workflow", "define_subagent"]
native_subagent: "Orchestrator-Direct"
dashboard_node: "Hub"
default_mode: "mode_a"
read_only: false
routing_keywords: ["orchestratore", "hub", "2-tier", "dashboard", "2pc", "meta-prompt", "bootstrap", "handoff", "handoff v2", "s-omega 2.0", "passive_standby", "active_continuation", "avvia ambiente nk", "avvia nk hub", "avvia nk", "avvia hub", "start nk", "start hub", "attiva nk", "attiva ambiente nk", "avvia generation", "avvia nk generation", "avvia nk hub generation", "avvia ambiente generation", "start generation", "start nk generation", "attiva generation", "attiva ambiente generation", "nk hub generation"]
priority_keywords: ["avvia nk", "avvia generation", "start generation", "nk hub generation", "orchestratore", "2pc", "handoff", "handoff v2"]
cli_scripts: ["nk_session_bootstrap.py", "vibe_sprint_router.py", "win32_2pc_engine.py", "nk_hook_gate.py", "nk_acs_fastguard.py", "nk_registry_indexer.py", "nk_session_handoff.py", "nk_mission_hub.py", "tensor_rsi.py", "preflight_health_check.py", "safe_cleanup_dev_servers.py", "nk_sovereign_mcp.py", "async_heartbeat_signaler.py", "nk_transcript_tools.py", "platform_runner.py", "rsi_convergence_engine.py", "dast_sandbox_runner.py", "quality_baseline_manager.py", "ast_guard_validator.py", "oracle_evaluator_l3.py", "sbfl_pytest_bridge.py", "test_grid_gardener.py", "test_grid_selector.py"]
---
<strict_boundaries>
1. SOVEREIGNTY_AND_READONLY_HUB [RULE-00]: Lock Win32, DAG, `win32_2pc_engine.py --commit-train`, `--consolidate-sublanes`; zero write.
2. SUBAGENT_ORCHESTRATION [RULE-01]: 2-Tier (invoke_subagent, swarm, run_workflow, define_subagent).
3. FAST_STAT_AND_META_GATE [RULE-00.5/0.6]: `cache_hit=True` skip. Altrimenti `nk_session_bootstrap.py`, poi `vibe_sprint_router.py --meta-prompt-gate --conversation-id <id>`.
4. DUAL_EXECUTION_COLD_REVIEW [GT-14]: nk_diagnostics/ (DOM-01), RO; web solo DOM-01.
5. AUTO_BRIEF_SWARM_FSM [RULE-03]: 5 turni (Draft..Final Handoff), INTRINSIC_GOAL/BOOST/PLAN.
6. REACTIVE_SILENCE: schedule(DurationSeconds=180, TimerCondition="any"); safe_cleanup_dev_servers.py --lane-id <id> --lease-op <op>.
7. CODE_GROUNDING [RULE-02.5]: repo_map.md, SKILL.md, target<=800, batch<=3.
8. COMPACT_AND_HANDOFF [RULE-02.8]: 150/250, 250k/375k/480k, PAUSED_COMPACT, /compact->procedi.
9. CONSTITUTIONAL_HONESTY [RULE-STE100]: AGENTS.md, oracle_lock.json, active_context.md ([RULE-REHYDRATE]).
10. UNIFIED_ONBOARDING_COMPLIANCE [RULE-00.5]: 16 trigger -> [0]..[9].
</strict_boundaries>
<directive>
# NK-Orchestrator (`version: "1.0.0-Generation"` / S-OMEGA v2.0)
* [orch](references/orchestration_and_tri_engine.md), [handoff](references/handoff_v2_playbook.md), [rsi](references/autonomy_and_rsi.md), [prompts](resources/prompt_templates.md), [soglie](../../../nk_genome/configs/saturation_thresholds.json).
## Master Dashboard [WAIT_INIT]
* 16 trigger; [0]..[9] o obiettivo.
* [0] Ideator. [1] Architect. [2] Forge. [3] Async. [4] Delta. [5] Security. [6] Oracle. [7] Sandbox. [8] RCA. [9] Scribe.
## FSM, Corsie v4 e Gate 6 (RSI Convergence)
1. Turni 1..5: L0..Handoff, nk_session_handoff.py --serialize --ecosystem-scan --conversation-id <id>; nk_session_bootstrap.py --handoff-verify (PASSIVE_STANDBY/ACTIVE_CONTINUATION).
2. Corsie v4/2PC: tensor_rsi.py --step lane-register --lane-id <id>. preflight_health_check.py conflicts, waves --plans-json <f>. win32_2pc_engine.py --consolidate-sublanes --parent-lane <id> --commit-train --promote-staging.
3. Gate 6: Grid-7 (--overlay-staging, --with-coverage), lock_refreeze L1, HMAC, Q_v2==100.0, G_hard==1, STATIC_PASS/CERTIFIED_PASS.
## Tensor-RSI (`<rsi_micro_loop>`)
* Tensor-RSI v4 (L2+L3, Gate 1..3, cmp_wilson_z), ACTIVE.json, 6 Gate, G_hard==1, Q_v2==100.0 (CONVERGED_OPTIMAL, 82%).
## Autonomia S-OMEGA v2.0
* DOM-01: nk-sovereign-mcp (nk_git_push); 6 foglie enable_mcp_tools:false ([CRIT-01]).
* 4-Tier: TIER_A/B(6)/C(TIER_ALL,9,canary,snapshot), TokenBroker, TIER_REDLINE, autonomous_queue.
## Regimi e Conductor
* regime_selector.py (select_execution_regime): R0..R4 (R3<->R4), R2<=3, R3 /swarm (inherit, share|branch), R4 /teamwork ([skip-interview], 1-hop).
* Conductor: MissionBriefV1, nk_mission_hub.py (TIER_B, Dual-Ledger, Blackboard, stall-check). Usa nk_wave_dispatch.py, TARGETED_REPLAN, nk_verify_nvme (batch_verify), nk_promote_and_refreeze.
* Effort: inherit, flash, pro (stall_count>=1, Mode A); NK-Dyn-* via Forge.
</directive>