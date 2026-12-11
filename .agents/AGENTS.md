# Antigravity (`NK Hub 1.0.0-Generation`)

> `1.0.0-Generation` / `S-OMEGA v2.0` (`6` skill, `4` agenti, `2` profili `generation`/`standard`, `3` lock, `GT-14`, `[RULE-STE100]`).

### [RULE-PROJECT-ISOLATION]
Crea app in `NK Proget/Locale/<Nome>/` con `nk_session_bootstrap.py --scaffold-external`; `Online/` resta RO.

### [RULE-00.4] [RULE-00.5] [RULE-00.6] [RULE-00.7] [RULE-01.11] [RULE-01.12]
* Salta bootstrap con `cache_hit=True`; altrimenti esegui `nk_session_bootstrap.py` (`TTL 900s`).
* `16` trigger aprono `5` nodi (`[0]..[4]`).
* Usa `vibe_sprint_router.py --meta-prompt-gate`; esenti `ok`, `procedi`, `Proceed`, `[0]..[9]`, `<env_capsule>`, `!diretto`.

### [RULE-00] [RULE-00.1] [RULE-00.2] [RULE-00.3] [RULE-WIN32-ISOLATED-PYTEST] [RULE-STE100]
* Scrivi solo in `.staging/lanes/<lane_id>/` (`PYTHONDONTWRITEBYTECODE=1`, `batch <= 3`) dopo `tensor_rsi.py --step lane-register`.
* Promuovi con `win32_2pc_engine.py`; esegui `pytest` su NVMe con `platform_runner.py --pytest-isolated`.
* `.agents/**/*.md` usa frasi attive `<= 32` parole senza trattini spaziati.

### [RULE-REACTIVE-SILENCE] [RULE-01.9] [RULE-01] [RULE-01.7] [RULE-EVIDENCE] [RULE-DATA-PROVENANCE] [RULE-ORACLE-LOCK] [RULE-EPISTEMIC-HONESTY]
* Usa `schedule(DurationSeconds=180, TimerCondition="any")` senza polling.
* `DOM-01` governa DAG e `2PC`; i `4` agenti bloccano subagent e MCP; Auditor RO usano solo `read_file`, `send_message`.
* Ogni `PASS` esige prove reali e `3` lock (`oracle_lock`, `oracle_lock_holdout`, `governance_lock`); `-10.000` su gaming.

### [RULE-SWARM-HYGIENE] [RULE-01.1] [RULE-01.2] [RULE-01.3] [RULE-08] [RULE-08.1]
* Mantieni `send_message < 1.800` char, Zero-Mock, `quality_baseline_manager.py`, `platform_runner.py --cleanup-dev-servers`.

### [RULE-01.10] [RULE-01.13] [RULE-01.14] [RULE-02.4] [RULE-02.5] [RULE-02.6] [RULE-02.8] [RULE-03] [RULE-05.1] [RULE-05.2] [RULE-RSI] [RULE-REHYDRATE]
* Sync con `nk_session_handoff.py --sync-registry`; leggi plan e target (`<= 800`).
* `Tensor-RSI v4` certifica `G_hard == 1`, `Q_v2 == 100.0`, `true_branch >= 82.0%`.
* `/compact` usa `PAUSED_COMPACT`, `/compact -> procedi`, `nk_session_handoff.py --serialize`.

### [RULE-S-OMEGA-3TIER] [RULE-S-OMEGA-MCP] [RULE-MISSION-COMPILER] [RULE-CONDUCTOR-LOOP] [RULE-CAPSULE-RECEIPT]
* `TIER_A` fast; `TIER_B` Broker (`6` prove); `TIER_C` (`TIER_ALL`, `9` prove, canary); `TIER_REDLINE` bloccato.
* Solo `DOM-01` usa `nk_sovereign_mcp.py` (`9` tool); `regime_selector.py` sceglie `R0..R4` (`fanout <= 3`).
* Foglie: `TaskCapsuleV1`, `WorkerReceiptV1 < 1.800` char; `DOM-01` usa `--merge-only` e `batch_verify`.

### [RULE-ADR-DUAL-TRACK]
* `3` lane: `DIRECT_RO` (`ADR_NONE`), `FAST_LOCAL` (`<= 3` file, `<= 250` LOC `TIER_A`, `ADR_NONE`), `ORCHESTRATED` (`R2 -> ADR_LITE`, `R3/R4/TIER_C -> ADR_COUNCIL`).
* `adr_engine.py` valida `forbid_import`, `forbid_path`, `require_file`, `max_loc` su `G_hard` in Single-Pass AST.
* `DECISIONS.md` usa catena SHA-256 `64-hex` append-only e scudo PI 5-layer (`<adr_passive_data>`).
* Edit o invarianti ADR scalano a `TIER_C` (`TIER_ALL`); `ADR_AMENDMENT_REQUIRED` arresta il loop RSI su conflitto ADR.
