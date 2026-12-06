# Regolamento Sistema: Antigravity (`NK Hub Generation 1.0.0-Generation`)

> **Versione:** `1.0.0-Generation` / `S-OMEGA v2.0` (`11` skill, `6` agenti Single-SSOT, `GT-14`).  
> **Milestone:** `NK-GEN-9.1.0-CLEAN-CHECKPOINT` | **Regole:** `.agents/rules/` | **Standard:** `[RULE-STE100]`.

## 0. Hard Gate, Progetti e Staging

### [RULE-PROJECT-ISOLATION] PROGETTI
* Vieta app in `NK_Hub`; usa `NK Proget/Locale/<Nome>/` (`Online/` RO) con `external_project_scaffolder.py`.

### [RULE-00.4] BOOTSTRAP
* Salta bootstrap con `cache_hit=True`; altrimenti usa `nk_session_bootstrap.py` (`TTL 900s`, `generation`).

### [RULE-00.5] DASHBOARD
* I `16` trigger (`8` legacy, `8` generation) aprono la Dashboard a `10` nodi `[0]..[9]`.

### [RULE-00.6] / [RULE-00.7] / [RULE-01.11] / [RULE-01.12] GATE_L0
* Su prompt non esenti usa `vibe_sprint_router.py --meta-prompt-gate --conversation-id`.
* Esenzioni: `ok`, `procedi`, `Proceed`, `[0]..[9]`, `<env_capsule>`, `!diretto`, trigger d'avvio.
* `Mode D` resta RO; `Mode C` (`<= 150` LOC) usa `.staging/lanes/<lane_id>/`.

### [RULE-00] / [RULE-00.1] / [RULE-00.2] / [RULE-00.3] / [RULE-WIN32-ISOLATED-PYTEST] STAGING_2PC
* Scrivi in `.staging/lanes/<lane_id>/` (`PYTHONDONTWRITEBYTECODE=1`, `batch <= 3`) con `tensor_rsi.py --step lane-register`.
* Promuovi con `win32_2pc_engine.py`; usa `pytest` su NVMe via `platform_runner.py --pytest-isolated`.

### [RULE-STE100] CHIAREZZA
* Testi `.md` italiani usano frasi attive `<= 20` parole senza trattini spaziati.

## 1. Topologia 2-Tier, `GT-14` e RSI

### [RULE-REACTIVE-SILENCE] / [RULE-01.9] ATTESE
* Vieta polling; usa `schedule(DurationSeconds=180, TimerCondition="any")`, `async_heartbeat_signaler.py` (`45s`).

### [RULE-01] / [RULE-01.7] TOPOLOGIA
* `DOM-01` governa DAG, onde e `2PC`; i `6` agenti (`.agents/plugins/nk-gate/agents/*.md`) bloccano subagent e MCP.
* Gli Auditor RO usano solo `read_file` e `send_message`.

### [RULE-EVIDENCE] / [RULE-DATA-PROVENANCE] / [RULE-ORACLE-LOCK] / [RULE-EPISTEMIC-HONESTY]
* Ogni `PASS` esige prove reali e `4` lock (`oracle-lock freeze`, `lock_refreeze`).
* Matrice `100x`: `+100` fix reale, `0` `report-conflict`, `-10.000` test-gaming.

### [RULE-SWARM-HYGIENE] / [RULE-01.1] / [RULE-01.2] / [RULE-01.3] / [RULE-08] / [RULE-08.1]
* Mantieni `send_message < 1.800` char, Zero-Mock, `quality_baseline_manager.py`, `safe_cleanup_dev_servers.py`, `deterministic_api_cache.py`.

### [RULE-01.10] / [RULE-01.13] / [RULE-01.14] / [RULE-02.4] / [RULE-02.5] / [RULE-02.6] / [RULE-02.8] / [RULE-03] / [RULE-05.1] / [RULE-05.2] / [RULE-RSI] PENTAD_RSI
* Allinea con `nk_registry_indexer.py --sync`; leggi plan e target (`<= 800`) prima di scrivere.
* `Tensor-RSI v4` certifica `G_hard == 1`, `Q_v2(S_k) == 100.0`, `true_branch >= 82.0%` (`5` turni).

### [RULE-REHYDRATE] COMPACT
* `/compact` usa `compaction_epoch`, `PAUSED_COMPACT`, `/compact -> procedi`, `nk_session_handoff.py --serialize`.

## 2. Autonomia Sovrana `S-OMEGA v2.0`

### [RULE-S-OMEGA-3TIER] MATRICE_4TIER
* `TIER_A` fast-path; `TIER_B` Broker (`6` prove, `ACTIVE.json`).
* `TIER_C` autonomo (`TIER_ALL`, `9` prove, canary, rollback); `TIER_REDLINE` immutabile.

### [RULE-S-OMEGA-MCP] MCP_9_TOOL
* Solo `DOM-01` invoca `nk_sovereign_mcp.py` (`9` tool, `nk_git_push`); `git push` shell attiva `TURBO_GIT_DENIED`.

### [RULE-MISSION-COMPILER] COMPILATORE_L0
* `Stage 1` (`<= 350ms`); `Stage 2` compila DAG via `NK-Ideator` con `l0_gate_<cid>.json`.

### [RULE-CONDUCTOR-LOOP] REGIMI_R0_R4
* `regime_selector.py` sceglie `R0..R4` (`/swarm` `R3`, `/teamwork` `R4` `[skip-interview]`, `R3 <-> R4` esclusivi).
* `nk_mission_hub.py` governa `fanout <= 3` e `7200s`; `Z3` o `stall` attivano `pro` o handoff.

### [RULE-CAPSULE-RECEIPT] CAPSULE
* Foglie: `TaskCapsuleV1`, `WorkerReceiptV1 < 1.800` char; `DOM-01` usa `--merge-only` e `batch_verify`.
