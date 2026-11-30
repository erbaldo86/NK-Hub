# Autonomia Sovrana `S-OMEGA v1.1` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)

> **Ambito:** Controllo `DOM-01` per classificazione `3-Tier`, `TokenBroker`, `nk-sovereign-mcp` e coda autonoma (`[RULE-STE100]`).

## 1. Modello `3-Tier`, Fast-Path `TIER_A` e Chiusura Inversa AST
`scripts/_internal/win32_2pc_engine/tier_classifier.py` classifica `.staging/` tramite `classify_staging_tier`:
- **`TIER_A`:** `NK Proget/Locale/`, `docs/`, `nk_docs_and_setup/`, `nk_tracking/reports/`, `nk_tracking/reports_and_briefs/`, `nk_tracking/anchor/`, `PATCH_NOTES.md`, `nk_genome/PATCH_NOTES.md`. Fast-path autonomo senza `TokenBroker` né `ACTIVE.json`.
- **`TIER_B`:** `scripts/`, `tests/`, `.agents/skills/`, `nk_genome/`, `nk_tracking/quality_baseline.json` fuori `Security Core`. Autonomo via `nk-sovereign-mcp` con `SessionAuthGrantV1` e `TokenBroker`.
- **`TIER_C`:** `VERIFIER_ENTRYPOINTS`, `TIER_C_EXACT`, `TIER_C_BASENAMES`, `TIER_C_PREFIXES`, path invalidi e `compute_verifier_ast_closure`. Blocco umano fail-closed (`REQUIRES_HUMAN_TIER_C`).

## 2. Server `nk-sovereign-mcp` e Regola `[CRIT-01]`
- Solo `DOM-01` (`NK-Orchestrator`, `call_mcp_tool`) invoca `nk-sovereign-mcp`. Tutte le `6` foglie mantengono `enable_mcp_tools: false` e `enable_subagent_tools: false`.
- `NK_Hub/scripts/nk_sovereign_mcp.py` parte con `python -I -S -B -u`, verifica `governance_lock.json`, vieta import `.staging/` (`_AntiStagingFinder`) ed esegue in `Win32 Job Object` (`shell=False`).
- Ogni chiamata emette `SovereignMCPReceiptV1` firmata `HMAC-SHA256` su `command_ledger.py`:
  - `nk_preflight_status` (`conflicts`, `status`, `grant_status`), `nk_lane_ops` (`lane-list`, `lane-register`, `lane-claim`, `lane-authorize-child`, `lane-release`),
  - `nk_verify_nvme` (`ast_guard`, `pytest_isolated`, `dast_sandbox`, `rsi_convergence` con `evidence_cache.py`), `nk_promote_and_refreeze` (`dry_run`, `TIER_A`, `TokenBroker` `TIER_B`),
  - `nk_tensor_rsi_step` (`intake`..`abort`), `nk_session_grant_control` (`status`, `revoke`), `nk_queue_and_handoff` (`queue_status`, coda, `handoff_checkpoint`), `nk_staging_and_scribe` (`quarantine`, `dry_run_promote`, `registry_sync`).

## 3. `SessionAuthGrantV1`, `TokenBroker` (`6` Prove) e Coda Autonoma
1. **Grant & L0 HMAC:** L'host emette `SessionAuthGrantV1` (`session_grant_store.py`, `ttl_sec <= 43200`, `max_promotions <= 20`). `grant_usage_<gid>.json` e `l0_gate_<cid>.json` usano firma `HMAC-SHA256` fail-closed.
2. **Sei Prove RAM (`token_broker.py`):** `1)` HMAC grant e `grant_usage`. `2)` `scope_prefixes`. `3)` zero `TIER_C` e `reverse_closure_hits`. `4)` `ACTIVE.json` (`accepted == True`, `strict_verified == True`, `staging_manifest_sha256`). `5)` DAST HMAC `PASS` (`f_holdout == 0`). `6)` `g_hard == 1`, `q_v2 >= 100.0`, ratchet baseline e `governance_lock.json`.
3. **Promozione & Coda:** Il Broker conia `v2-bound:` (`ttl <= 60s`) ed esegue `win32_2pc_engine.py --broker-promote-stdin`. `autonomous_queue.py` prosegue su `Stop` solo con grant valido e `Z3` inattivo (`stop_evidence_cli.py`). `deferred_z2_<conv_id>.json` esegue flush post-mutex.
4. **Halt Umano:** `TIER_C`, `f_holdout > 0` e comandi `Turbo` bloccati fermano subito l'esecuzione (`git push`, `branch -D`, `tag -d`, delete esterne, esfiltrazione). Lo stesso vale per `issue` MCP, lettura holdout/`.gemini` o HMAC invalida.
