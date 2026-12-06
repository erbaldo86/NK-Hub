# Prompt Templates (`0..5`, `v1.0.0-Generation`)
> `6..12`: [`handoff_v2_playbook.md`](../references/handoff_v2_playbook.md) | `[RULE-STE100]`.
## 0. META_PROMPT_INTENT_BRIEF (`[RULE-00.6]`)
* `vibe_sprint_router.py --meta-prompt-gate --prompt "<t>" --conversation-id <id>`, L0, `implementation_plan.md` (`RequestFeedback: true`).
* `{{BRIEF_ID}}`, `AWAIT_CONFIRM`, `{{RECOMMENDED_MODE}}`, `{{PRIMARY_AGENT}}`, `{{NATIVE_SUBAGENT}}`, `{{INTENT_HASH_SHA256}}`, `{{CONCEPTUAL_MIRROR}}`, `{{REQ_1}}`.
## 1. AUTO_BRIEF_SWARM_FSM_LOOP (`[RULE-03]`)
* T1 plan; T2 RO (`GT-14`); T3 Pentad; T4 `NK-RSI-Auditor` (`AUDITED_AND_OPTIMIZED`); T5 `8A`/`11` in `.staging/lanes/<lane_id>/`.
## 2. DYNAMIC_STRESS_TEST (`GT-14`)
* `dast_sandbox_runner.py --script <t> --timeout 30 --lane-id <id> --json`, `browser`, `NK-Security-DAST-Auditor`.
## 3. RATCHET_LOOP_BUG_FIX (`[RULE-RSI]`)
* `auto_heal_pipeline.py --lane-id <id> --test-cmd "<cmd>" --target-file {{TARGET_FILE}}`, `rsi_convergence_engine.py --verify`, `win32_2pc_engine.py --promote-staging`.
## 4. DATA_MINING_TAXONOMY (`[RULE-02.4]`)
* `DOM-01` (`research`): `source_url`, `evidence_quote`, `ConfigDict(strict=True, extra="forbid")`, `deterministic_api_cache.py --health`.
## 5. ARCHITECTURAL_CHANGE (`[RULE-01]`)
* Pentad `nk_genome/`, `8A`/`11`, `rsi_convergence_engine.py --verify`, `2PC`.
