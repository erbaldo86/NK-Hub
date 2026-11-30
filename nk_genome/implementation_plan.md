# Implementation Plan: `NK-GEN-7.0.0` & `Wave 7.1` (`S-OMEGA v1.1`)

> **Milestone:** `NK-GEN-7.1.0-INDEX-AND-HARDENING` | **ABI:** `1.0.0-Generation` | **Standard:** `[RULE-STE100]`  
> **Base:** `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` ([AUDIT_EXTERNAL_S_OMEGA_V1_20261129.md](../nk_tracking/reports_and_briefs/AUDIT_EXTERNAL_S_OMEGA_V1_20261129.md))

---

## 1. Stato Sub-Wave `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` (`opt_nk_gen_700`)

| Sub-Wave | Scope Operativo | Deliverable Verificati | Stato |
| :--- | :--- | :--- | :--- |
| **`Sub-Wave 1`** | Hardening `Security Core`, `nk_hook_gate` e `FastGuard`. | `handlers_schema`, `win32_job`, `broker_proofs`, `ipc_fallback`, `tier_ast_closure`, `anchor_reader` | `COMPLETED` |
| **`Sub-Wave 2`** | Purge `8` simboli, fix Router/Cache/Bootstrap/Grid, lazy CLI, `<= 350` LOC. | `chain_anchor`, `session_grant_validation`, `commit_train_io`, `domain_matcher*`, `shards*`, `lookup*`, `root_hygiene*`, `cli` | `COMPLETED` |
| **`Sub-Wave 3`** | Snellimento `.agents/` (`-22.37%`) su `11` skill, `6` agenti e `6/6` twin. | `11` `SKILL.md`, `6` `agent.md`, `6` twin `nk-gate`, `AGENTS.md`, `root_bridge_AGENTS.md` | `COMPLETED` |
| **`Sub-Wave 4`** | `Grid-7` `7/7 GREEN` (`76` contratti), CI snellita, `.gitignore` e sync SSOT. | `C-001..C-076`, `ci.yml`, `Pentad 4+1`, `DOM-00..06`, manuali | `COMPLETED` |

---

## 2. Architettura `S-OMEGA v1.1` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp`)

1. **Modello `3-Tier` (`tier_classifier.py` + `tier_ast_closure.py`):**
   * `TIER_A`: `NK Proget/Locale/`, `docs/`, `nk_tracking/reports/`, `nk_tracking/anchor/`, `PATCH_NOTES.md` senza `ACTIVE.json`.
   * `TIER_B`: `scripts/`, `tests/`, `.agents/skills/`, `nk_genome/`, `quality_baseline.json` fuori `Security Core` via Broker.
   * `TIER_C`: `VERIFIER_ENTRYPOINTS`, lock, hook e chiusura inversa AST con blocco umano (`REQUIRES_HUMAN_TIER_C`).
2. **`nk-sovereign-mcp` (`8` Tool, solo `DOM-01`) e `TokenBroker`:**
   * `nk_sovereign_mcp.py` (`-I -S -B -u`) usa `handlers_core`, `handlers_exec`, `handlers_schema` e `win32_job`.
   * `token_broker.py` e `broker_proofs.py` verificano `6` prove RAM. `z2_and_l0.py` isola `deferred_z2` post-mutex.

---

## 3. Split `_internal/ <= 350` LOC e Lazy Loading

1. **Purge `8` Simboli:** Rimossi `8` simboli morti e attivato lazy CLI su `win32_2pc_engine.py` e `nk_hook_gate.py`.
2. **Moduli Estratti (`<= 350` LOC):**
   * `nk_common/` (`chain_anchor`, `session_grant_validation`, `commit_train_io`) e `win32_2pc_engine/` (`ipc_fallback`, `tier_ast_closure`, `promoter_broker_helpers`).
   * `nk_sovereign_mcp/` (`handlers_schema`, `win32_job`, `broker_proofs`), `nk_acs_fastguard/` (`anchor_reader`) e `vibe_sprint_router/` (`domain_matcher*`).
   * `nk_registry_indexer/` (`shards*`, `lookup*`), `nk_session_bootstrap/` (`root_hygiene*`) e `rsi_convergence_engine/` (`cli.py`).

---

## 4. Gate `Wave 5` (`CLOSED` in `NK-GEN-7.0.0`)

| Controllo `Wave 5` | Risultato Verificato | Verificatore | Stato |
| :--- | :--- | :--- | :--- |
| **1. `Grid-7` & Baseline** | `577/577 PASS` (`23.09s`), `90.77%` stmt, `82.33%` branch, `88.37%` combined | `platform_runner.py`, `quality_baseline_manager.py` | `CLOSED` |
| **2. Sync Registry & Map** | Snapshot `repo_map.md`, `nk_registry_manifest.json` e `7` shard allineati | `ast_repo_mapper.py`, `nk_registry_indexer.py` | `CLOSED` |
| **3. `STE100` & Vibe** | `VIBE_STATIC_PASS`, `violations: []`, `ste100_warnings: []` | `rsi_convergence_engine.py --vibe-check` | `CLOSED` |
| **4. Holdout & `2PC`** | `f_holdout == 0`, `G_hard == 1`, `Q_v2 == 100.0`, `2PC` e `lock_refreeze` | `dast_sandbox_runner.py`, `win32_2pc_engine.py` | `CLOSED` |

---

## 5. `Wave 7.1`: Audit e Hardening SSOT (`NK-GEN-7.1.0-INDEX-AND-HARDENING`)

1. **Memoria `3-Tier`:** Aggiorna soglie ACS (`250k/375k/480k`, `150/200/250` step), normalizza domini e genera `tier1_active_capsule.json` (`1.200` tok).
2. **Igiene Tracking:** Archivia brief obsoleti, rimuove sessioni chiuse via `.deleted_files.json`, pulisce `conversation://` e riallinea `quality_baseline.json`.
3. **Indice e Moduli:** Aggiorna `PATCH_NOTES.md`, `00_GENOME_INDEX.md`, `structural_tree.md`, `00_MAPPA_LIBRERIA_NK.md`, `DOM-00..04` e `README*`.
