# Implementation Plan: `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` (`S-OMEGA v1.1`)

> **Milestone:** `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` | **ABI:** `1.0.0-Generation` | **Standard:** `[RULE-STE100]`  
> **Base:** `S-OMEGA v1.1` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, [AUDIT_EXTERNAL_S_OMEGA_V1_20261129.md](../nk_tracking/reports_and_briefs/AUDIT_EXTERNAL_S_OMEGA_V1_20261129.md))  
> **Obiettivo:** Consolidare sicurezza, purge dead-code, split `<= 350` LOC, snellimento `.agents/` e `Grid-7` `7/7 GREEN`.

---

## 1. Stato Sub-Wave `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` (`opt_nk_gen_700`)

| Sub-Wave | Scope Operativo | Deliverable Verificati in `opt_nk_gen_700` | Stato |
| :--- | :--- | :--- | :--- |
| **`Sub-Wave 1`** | Hardening `Security Core`, `nk_hook_gate` e `FastGuard`. | `handlers_schema.py`, `win32_job.py`, `broker_proofs.py`, `ipc_fallback.py`, `tier_ast_closure.py`, `anchor_reader.py` | `COMPLETED` |
| **`Sub-Wave 2`** | Purge `8` simboli, fix Router/Cache/Bootstrap/Grid, lazy CLI, `_internal/ <= 350` LOC. | `chain_anchor.py`, `session_grant_validation.py`, `commit_train_io.py`, `domain_matcher*`, `shards*`, `lookup*`, `root_hygiene*`, `cli.py` | `COMPLETED` |
| **`Sub-Wave 3`** | Snellimento `.agents/` (`-22.37%`) su `11` skill, `6` agenti, `AGENTS.md` e `6/6` twin. | `11` `SKILL.md`, `6` `agent.md`, `6` twin `nk-gate`, `AGENTS.md`, `root_bridge_AGENTS.md` | `COMPLETED` |
| **`Sub-Wave 4`** | `Grid-7` `7/7 GREEN` (`76` contratti), CI snellita, `.gitignore`, hardening `Sub-Wave 4B` e sync SSOT. | `76` contratti `C-001..C-076`, `.github/workflows/ci.yml`, `Pentad 4+1`, `DOM-00..06`, `5` manuali, pronto `Wave 5` | `COMPLETED` |

---

## 2. Architettura `S-OMEGA v1.1` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp`)

1. **Modello `3-Tier` (`tier_classifier.py` + `tier_ast_closure.py`):**
   * `TIER_A`: `NK Proget/Locale/`, `docs/`, `nk_tracking/reports/`, `nk_tracking/anchor/`, `PATCH_NOTES.md`; fast-path autonomo senza `ACTIVE.json`.
   * `TIER_B`: `scripts/`, `tests/`, `.agents/skills/`, `nk_genome/`, `quality_baseline.json` fuori `Security Core` tramite Broker.
   * `TIER_C`: `VERIFIER_ENTRYPOINTS`, lock, hook e chiusura inversa AST con blocco umano (`REQUIRES_HUMAN_TIER_C`).
2. **`nk-sovereign-mcp` (`8` Tool, solo `DOM-01`) e `TokenBroker`:**
   * `scripts/nk_sovereign_mcp.py` (`-I -S -B -u`) usa `handlers_core.py`, `handlers_exec.py`, `handlers_schema.py` e `win32_job.py`.
   * `token_broker.py` e `broker_proofs.py` verificano `6` prove RAM (grant HMAC, scope, zero `TIER_C`, `ACTIVE.json`, DAST `f_holdout==0`, RSI `Q_v2 >= 100.0`).
   * `session_grant_store.py`, `autonomous_queue.py` e `z2_and_l0.py` firmano `grant_usage` e `l0_gate`, isolando `deferred_z2` post-mutex.

---

## 3. Split `_internal/ <= 350` LOC, Dead-Code Purge e Lazy Loading

1. **Purge `8` Simboli e Lazy CLI:** Rimossi `8` simboli pubblici inutilizzati e attivato lazy loading su `win32_2pc_engine.py` e `nk_hook_gate.py`.
2. **Moduli Estratti sotto `350` LOC:**
   * `nk_common/`: `chain_anchor.py`, `session_grant_validation.py`, `commit_train_io.py`.
   * `win32_2pc_engine/`: `ipc_fallback.py`, `tier_ast_closure.py`, `promoter_broker_helpers.py`.
   * `nk_sovereign_mcp/`: `handlers_schema.py`, `win32_job.py`, `broker_proofs.py`.
   * `nk_acs_fastguard/`: `anchor_reader.py`.
   * `vibe_sprint_router/`: `domain_matcher.py`, `domain_matcher_helpers.py`.
   * `nk_registry_indexer/`: `shards.py`, `shards_helpers.py`, `lookup.py`, `lookup_helpers.py`.
   * `nk_session_bootstrap/`: `root_hygiene.py`, `root_hygiene_helpers.py`.
   * `rsi_convergence_engine/`: `cli.py`.

---

## 4. Gate Finali `Wave 5` (Certificazione Post-Wave 4)

| Controllo `Wave 5` | Criterio Bloccante | Verificatore |
| :--- | :--- | :--- |
| **1. `Grid-7` & Baseline** | `7/7 GREEN` su `76` contratti (`C-001..C-076`), `100% PASS` e floor `>= 86.0% / >= 82.0%`. | `platform_runner.py`, `quality_baseline_manager.py` |
| **2. Sync Registry & Repo-Map** | Aggiornamento `repo_map.md`, `nk_registry_manifest.json` e `7` shard JSON. | `ast_repo_mapper.py`, `nk_registry_indexer.py --sync` |
| **3. Conformità `STE100` & Vibe** | `VIBE_STATIC_PASS`, `violations: []`, `ste100_warnings: []` su `opt_nk_gen_700`. | `rsi_convergence_engine.py --vibe-check` |
| **4. Holdout & `2PC` Atomico** | `f_holdout == 0`, `G_hard == 1`, `Q_v2 == 100.0`, doppio `APPROVE` `DOM-04` e `lock_refreeze`. | `dast_sandbox_runner.py`, `win32_2pc_engine.py` |
