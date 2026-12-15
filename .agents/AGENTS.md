# Antigravity (`NK Hub 1.0.0-Generation`)

> `1.0.0-Generation` / `S-OMEGA v2.0` (`6` skill, `4` agenti, `2` profili `generation`/`standard`, `3` lock, `GT-14`, `[RULE-STE100]`).

### [RULE-PROJECT-ISOLATION]
App in `NK Proget/Locale/<Nome>/` (`--scaffold-external`); `Online/` RO.

### [RULE-00.4] [RULE-00.5] [RULE-00.6] [RULE-00.7] [RULE-01.11] [RULE-01.12]
* All'avvio esegui `python -S -B -u NK_Hub/scripts/nk_session_bootstrap.py` (`<300ms`); su `NK Hub`/`NKab`/`avvia nk` apri subito Dashboard `[0]..[4]` senza esplorare file.
* `16` trigger e `3` alias (`nk hub`, `nk_hub`, `nkab`) aprono `[0]..[4]`; `--meta-prompt-gate` (esenti `ok`, `procedi`, `Proceed`, `[0]..[4]`, `<env_capsule>`, `!diretto`, trigger d'avvio).

### [RULE-00] [RULE-00.1] [RULE-00.2] [RULE-00.3] [RULE-WIN32-ISOLATED-PYTEST] [RULE-STE100]
* Scrivi solo `.staging/lanes/<lane_id>/` (`PYTHONDONTWRITEBYTECODE=1`, `batch <= 3`, `lane-register`).
* Promuovi `win32_2pc_engine.py`; `pytest` NVMe `--pytest-isolated`; `.agents/` `<= 32` parole, zero trattini spaziati.

### [RULE-REACTIVE-SILENCE] [RULE-01.9] [RULE-01] [RULE-01.7] [RULE-EVIDENCE] [RULE-DATA-PROVENANCE] [RULE-ORACLE-LOCK] [RULE-EPISTEMIC-HONESTY]
* `schedule(DurationSeconds=180, TimerCondition="any")`; `DOM-01` DAG/`2PC`.
* `4` agenti bloccano subagent/MCP; Auditor RO: `read_file`, `send_message`.
* `PASS` esige prove e `3` lock (`oracle`, `holdout`, `governance`); gaming `-10.000`.

### [RULE-SWARM-HYGIENE] [RULE-01.1] [RULE-01.2] [RULE-01.3] [RULE-08] [RULE-08.1]
* `send_message < 1.800`, Zero-Mock, `quality_baseline_manager.py`, `--cleanup-dev-servers`.

### [RULE-01.10] [RULE-01.13] [RULE-01.14] [RULE-02.4] [RULE-02.5] [RULE-02.6] [RULE-02.8] [RULE-03] [RULE-05.1] [RULE-05.2] [RULE-RSI] [RULE-REHYDRATE] [RULE-HYBRID-CERT]
* `--sync-registry`; leggi `<= 800`; `G_hard == 1`, `Q_v2 == 100.0`, `true_branch >= 82%`.
* L1 v4.2 (`120..1050`, `<= 60s`, `density <= 0.5`) + L2 `blind_verifier_panel.py` (`k >= 2`).
* `/compact`: `PAUSED_COMPACT`, `/compact -> procedi`, `nk_session_handoff.py --serialize`.

### [RULE-S-OMEGA-3TIER] [RULE-S-OMEGA-MCP] [RULE-MISSION-COMPILER] [RULE-CONDUCTOR-LOOP] [RULE-CAPSULE-RECEIPT]
* `TIER_A` fast; `TIER_B` (`6` prove); `TIER_C` (`9` prove); `TIER_REDLINE` block.
* `DOM-01`: `nk_sovereign_mcp.py` (`9` tool); `vibe_sprint_router.py` (`R0..R4`, `fanout <= 3`).
* Profili `vibe`/`pro`: `L0-REFINE` (`ask_question`), `R-SEC-IDOR`, `nk_trace`, `nk_appsec_doctor.py`.
* Foglie: `TaskCapsuleV1`, `WorkerReceiptV1 < 1.800`; `DOM-01`: `--merge-only`, `batch_verify`.

### [RULE-ADR-DUAL-TRACK]
* `DIRECT_RO` (`ADR_NONE`), `FAST_LOCAL` (`<= 3` file, `<= 250` LOC), `ORCHESTRATED` (`ADR_LITE`/`ADR_COUNCIL`).
* `adr_engine.py`: `forbid_import`, `forbid_path`, `require_file`, `max_loc`; `DECISIONS.md` (`64-hex`, `<adr_passive_data>`).
* ADR -> `TIER_C` (`TIER_ALL`); `ADR_AMENDMENT_REQUIRED` stop RSI.
