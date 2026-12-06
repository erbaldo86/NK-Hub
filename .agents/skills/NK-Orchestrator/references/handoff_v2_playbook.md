# Handoff V2 Playbook (`6..12`, `v1.0.0-Generation`)

> Prompt `0..5`: [`prompt_templates.md`](../resources/prompt_templates.md) | Schema: [`handoff_contracts.py`](../../../../scripts/schemas/handoff_contracts.py) (`strict=True, extra="forbid", frozen=True`).

## 1. Grounding, Win32 e Compact (`[RULE-02.8]`)
1. `2-Tier` (`[RULE-01]`, `GT-14`): Builder in `.staging/lanes/<lane_id>/`; Auditor usa `read_file`, `send_message`.
2. Grounding (`[RULE-02.5]`): leggi `implementation_plan.md` (`<=800`), target (`batch<=3`).
3. Win32 (`[RULE-01.3]`): `manage_task(Action="kill")`, `safe_cleanup_dev_servers.py --lane-id <id> --lease-op <op>`.
4. Compact (`[RULE-02.8]`): `150/250`, `250k/375k/480k`, `/compact -> procedi`, `--compact-checkpoint`, `nk_session_handoff.py --serialize --mode PASSIVE_STANDBY --conversation-id <id> --json`.

## 2. Resume & `Template 8A/8B`
* Resume: `nk_session_bootstrap.py --handoff-verify --project-root "<ROOT>" --handoff-file "<ROOT>/nk_tracking/handoff/next_session_prompt.md" --json`, `session_handoff_latest.json`, `{{MILESTONE_ANCHOR_ID}}`.
* `8A`: `$env:PYTHONDONTWRITEBYTECODE="1"`, `platform_runner.py --pytest-isolated --lane-id <id>`, `{{PROBLEM_DESCRIPTION}}`, `{{TARGET_FILES_PATHS}}`, `SKILL/plan/target<=800/.agents/AGENTS.md`, `[RULE-STE100]`, `ast_guard_validator.py`.
* `8B`: `1` `.staging/`; `2/3` `<=800`; `4` Preservation; `5` `quality_baseline_manager.py`, `dast_sandbox_runner.py`, `oracle_lock.json`; `6` `rsi_convergence_engine.py --verify` (`Delta_k=0`, `Q_v2=100.0`).

## 3. Refresh (`9..10`) & Swarm (`11`)
* `<!-- ZERO-AMNESIA -->`: `SKILL.md`, `implementation_plan.md`, target (`<=800`), `.agents/AGENTS.md`.
* `11` (`--compile-template-11`): P0 `nk_session_bootstrap.py`, `safe_cleanup_dev_servers.py`, `oracle-lock freeze`; F1 `GT-14`; F2 `.staging/`+`ast_guard_validator.py`; F3 `rsi_convergence_engine.py --verify`, `win32_2pc_engine.py --promote-staging`, `NK-Scribe-Agent`.

## 4. `NKHandoffEngine v2` (`12`) & `HANDOFF_V2`
* `vibe_sprint_router.py --meta-prompt-gate --conversation-id <id>`, `EXTERNAL_CONCURRENT`, `Win32NamedMutex`, `FAST_STAT_HIT`, `REPO_OUT_OF_SCOPE`, `AP-14..16`.
* `NKHandoffManifestV1`, `NKHandoffEnvelopeV2` (`"2.0.0"`, `envelope_sha256`), `PassiveStandbyPayloadV2`, `ActiveContinuationPayloadV2`, `RepoSnapshotV2`, `PatchNotesHeadV2`, `StagingEntryV2`, `RequirementClauseV2`.
* `PASSIVE_STANDBY`/`ACTIVE_CONTINUATION --target-repos`, `[NK-ANCHOR:START:HANDOFF_V2:PASSIVE_STANDBY]`, `--handoff-verify`.
