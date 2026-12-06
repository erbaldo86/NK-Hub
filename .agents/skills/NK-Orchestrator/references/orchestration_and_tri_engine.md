# Orchestrazione 2-Tier, R0..R4 e Tri-Engine (`v1.0.0-Generation`)

> **Ambito:** Dispatch `DOM-01`, Conductor, CLI (`[RULE-01]`, `[RULE-STE100]`).

## 1. Routing `2-Tier`
* `DOM-01` (`NK-Orchestrator`): `browser`, `research`, `image-generator`.
* `DOM-02`: `NK-Arch-Specifier` (`[0]` RO), `NK-Specifier-Agent` (`[1]` RW no CLI).
* `DOM-03`: `NK-Builder-Agent` (`[2],[3],[4]` RW+CLI).
* `DOM-04`: `NK-Security-DAST-Auditor` (`[5],[7],[8]` RO), `NK-RSI-Auditor` (`[6]` RO).
* `DOM-05`: `NK-Scribe-Agent` (`[9]` RW+CLI).

## 2. Regimi `R0..R4` (`regime_selector.py`)
`scripts/_internal/vibe_sprint_router/regime_selector.py` (`select_execution_regime`):
1. `R0` (`Mode D`, `files<=3`, `phases<2`): RO, zero sub-agenti.
2. `R1` Leaf: `invoke_subagent`, `TaskCapsuleV1` in `.staging/lanes/<lane_id>/`.
3. `R2` DAG: `run_workflow` su `.agents/workflows/nk_wave_dispatch.py` (`tasks<=3`, `workspace:"inherit"`).
4. `R3` `/swarm` (`phases>=2`, `files>=4`, `skills>=3`, post-L0/`RSI Gate 1`): `inherit` (`NK_Hub`), `share|branch` (`NK Proget/Locale/`), `n<=4`, `max_writers:3`, `max_ro:4`.
5. `R4` `/teamwork` (`tier_c`, `files<=8`): `TypeName="teamwork"`, `[skip-interview]`, `1-hop`, `1` pod (`R3_SWARM <-> R4_TEAMWORK` vietato).

## 3. Template `R1..R4`
* `R1`: `{"type_name":"NK-Builder-Agent","effort":"inherit","capsule":{"mission_id":"<id>","node_id":"N1","wave_idx":0,"agent_role":"NK-Builder-Agent","skill":"NK-Python-Async-Builder","lane_id":"<id>","read_only":false,"declared_write_set":["scripts/nk_mission_hub.py"],"summary":"<lt_1800c>"}}`
* `R2`: `ScriptPath:"NK_Hub/.agents/workflows/nk_wave_dispatch.py"`, `Args:{"mission_id":"<id>","wave_id":"wave-0","workspace":"inherit","tasks":[{"type_name":"NK-Builder-Agent","prompt":"[<id>/N1]","role":"wave-0:NK-Builder-Agent:1","model":"inherit"}]}`
* `R3`/`R4`: `@<worker> Lane:<id> Workspace:inherit|share|branch Skill:<s> | TaskCapsuleV1 batch<=3 (R4:[skip-interview],1-hop) -> WorkerReceiptV1 <1.800c.`

## 4. Conductor, Effort e CLI
1. **Conductor:** `NK-Ideator` (`MissionBriefV1 <1.800B`), `nk_mission_hub.py` (`--action validate|dispatch|record|stall-check|emit-workflow|factory-spec`), `TARGETED_REPLAN`, `nk_verify_nvme` (`batch_verify`), `ACTIVE.json`, `nk_promote_and_refreeze`, `win32_2pc_engine.py`.
2. **Effort & `NK-Dyn-*`:** `inherit`, `flash`, `pro` (`stall_count>=1`, `Mode A`). `NK-Dyn-*` (`define_subagent`, no MCP/subagent/swarm/workflow) con `NK-Agent-Instruction-Forge`, `nk_registry_indexer.py`.
3. **CLI:** `nk_session_bootstrap.py`, `vibe_sprint_router.py --meta-prompt-gate --conversation-id <id>`, `preflight_health_check.py`, `nk_transcript_tools.py oracle-lock freeze`, `platform_runner.py --pytest-isolated --overlay-staging --lane-id <id>`, `win32_2pc_engine.py --consolidate-sublanes --commit-train --promote-staging`, `quality_baseline_manager.py check --check-only --live --with-coverage`.
4. **Compact:** `150/250`, `/compact -> procedi`, `PAUSED_COMPACT`, `NK_RepoBatchLock`, `nk_tracking/active_context.md`.
