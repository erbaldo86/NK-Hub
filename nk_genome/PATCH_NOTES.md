---
title: "NK Hub: Registro Ufficiale Patch Notes"
version: "1.0.0-Generation"
milestone_anchor_id: "NK-HUB-1.0.0-UNIFIED-RELEASE"
rsi_profile: "ste100_rsi"
---

# Registro Ufficiale Patch Notes (`NK_Hub`)

> **Politica SSOT:** Registro append-in-testa (`prepend-only`) certificato post-commit `Win32 2PC` a $\Delta_k = 0$.  
> **Standard:** Italiano Tecnico ASD-STE100 (`[RULE-STE100]`, frasi attive `<= 20` parole).

---

## [10.1.0-Unified] (2026-12-12)

* **Remediation Audit Clean-Room (`NK-HUB-1.0.0-P1-P2A`, `ADR-0004`):** Rimuove codice morto in `_internal/`, corregge `mcp_startup` e riallinea `ci.yml` su `NK Hub`. Rafforza il perimetro anti-spoof, rimuove `.staging` duplicati e blocca regressioni di runtime.
* **Certificazione Ibrida `Layer-1` + `Layer-2` (`NK-HUB-1.0.0-P2B-LEAN-KERNEL`, `ADR-0005`):** Compatta `Grid-7` a `335/335 PASS` su `95/95` contratti (`21.923s`, `93.37%` statement, `86.73%` branch, `91.46%` combined). Attiva `Schema v4`, cap `[80..350]`, `monkeypatch_density 0.2181 <= 0.50` e `blind_verifier_panel` (`k=2`).
* **Release Unificata `NK Hub` (`NK-HUB-1.0.0-UNIFIED-RELEASE`, `ADR-0006`):** Consolida il nome `NK Hub` su manuali, mappa, `PATCH_NOTES`, indice genoma e `NK_Hub_OneClick_Package.zip`. Preserva `NK_Hub/`, trigger legacy, `1.0.0-Generation` e profili `generation`/`standard`.

## [10.0.2-Generation] (2026-12-11)

* **Igiene `TEMP` e `WAL` (`NK-GEN-10.0.1-TEMP-HYGIENE`, `ADR-0003`):** Isola `TEMP` in `builder_mutation_gate` e `canary_preswap`. Limita `wal_hygiene` a `256` bucket (`<= 250ms`) e aggiunge `6` test rapidi.
* **Budget `GC` e Riparazione (`NK-GEN-10.0.2-TEMP-GC-BUDGET`):** Aggiunge `gc_orphaned_temp_dirs` (`<= 2.0s`) e fallback `stale`. Aggiunge `6` test in `test_temp_gc_budget_fast.py`.
* **Verifica Live e `Scribe` (`DOM-05`):** Certifica `921/921 PASS` (`92.18%` statement, `85.52%` branch, `90.27%` combined). Riduce cold bootstrap a `630.39 ms` e preflight a `2052.96 ms`.

## [10.0.0-Generation] (2026-12-11)

* **Fondazione `W0..W1` (`D15`, `C4`, Hook e Speed):** Sblocca `600` LOC e corregge `D15`. Attiva `C4` su `governance_lock.json`, split `--ro-only` in `hooks.json` e `CoW` `os.link`.
* **Compattazione `W2` (`172` moduli, `17` CLI, `3` Lock):** Ritira `9` package ridondanti e unifica `_boot.py`. Mantiene `17` facciate CLI e `3` lock (`oracle`, `holdout`, `governance`).
* **Dual-Track `ADR`, `AppSec` e `Boundary` (`W3`):** Introduce `adr_engine.py`, `DECISIONS.md` (`ADR-0001`), scudo `5` strati e `host_adapter.py`. Aggiunge `appsec_engine.py`, `project_profile.py`, cache `nk_fe_cache/` e `RepoRole` `4-Tier`.
* **Dieta `.agents/` (`W4`):** Riduce a `6` skill, `4` sub-agenti `Single-SSOT` e `2` profili (`generation`, `standard`). Taglia `.agents/*.md` a `4.464` token (`1.077,8` always-loaded).
* **Red-Team `T01..T48`, `fakes/` e `Grid-7` (`W5..W6`):** Introduce `tests/fakes/`, cap `monkeypatch <= 10` e `48/48` Red-Team (`C-095`). Verifica `909/909 PASS` (`92.16%` statement, `85.43%` branch, `90.22%` combined).

## [9.2.0-Generation] (2026-12-07)

* **Sicurezza `TIER_C` e Gate (`Wave 0..1`):** Protegge `.git/` su `tier_classifier.py`, `git_push_ops.py` e `nk-gate`. Corregge `install.ps1` senza BOM, `canary_holdout.py` e `nk_wave_dispatch.py`.
* **Motori, `F-COVE` e `MCP` (`Wave 2..3`):** Evita cache stantie in `facade_boot.py` e resetta stall su replan. Estende `sast_scanner.py` su `291` flag con `0` errori e rimuove sonde obsolete.
* **Prestazioni NVMe (`Wave 4`):** Introduce `os.scandir` in `nvme_base_cache.py` e single-`lstat` su `staging_manifest.py`. Aggiunge split `AST` pesante in `pytest_shard_timings.py` (`143` target, `0` duplicati) e `proc.wait`.
* **Allineamento SSOT e Manuali (`Wave 5`):** Allinea `11/11` skill (`F-MODE`), `29` pacchetti `_internal/` e `AGENTS.md`. Aggiorna `.github/README.md`, `nk_docs_and_setup/*` e memoria `3-Tier`.
* **Verifica Live (`Grid-7`):** Registra `684/684 PASS` (`91.28%` statement, `82.80%` true-branch, `88.87%` combined). Supera `ast_guard` (`505` file, `0` violazioni) e mutazione diff-aware `93.87%`.

## [9.1.0-Generation] (2026-12-03)

* **Sicurezza `P0/P1` e Latenze Hook (`Wave 0`):** Chiude `Select-String`, evasioni Hard-Deny e `orchestration_gate`. Attiva fast-path zero-import e smoke installer a `9` tool.
* **Integrità `TokenBroker`, `2PC` e `nk_git_push` (`Wave 0`):** Attiva CAS su `expected_head_seq` e canary strict. Applica mutex continuo co-swap, HMAC fail-closed e `nk_git_push` su `4` lock.
* **FSM `/compact`, Mission Hub e `QBM` (`Wave 1`):** Corregge doppio epoch, `Z3`, `--compact-checkpoint` e routing `M05`/`M13`. Attiva Gate 2, blocco `QBM` e chiusura `_probe_*`.
* **Split `<= 350` LOC e `QD-INTERNAL-MAX-LOC` (`Wave 2`):** Suddivide `24` moduli `_internal/*.py` entro `350` righe. Mantiene `483` moduli, `0` cicli Tarjan e regola non opt-in.
* **Bilanciamento `Grid-7` (`Wave 3`):** Riporta `Grid-7` a `7/7 GREEN` su `91/91` contratti (`684/684` test, `<= 28.0s` NVMe, `91.05%` statement, `82.41%` branch, `88.60%` combined).
* **Snellimento `.agents/` e Bonifica SSOT (`Wave 4..5`):** Riduce `.agents/` a `62.1 KB`, rimuove `15` import AST e corregge `shards.py`. Azzera staging su `DOM-00..06.json`, compatta `Tier-1` (`<= 350` token) e allinea i manuali.
* **Certificazione Finale e Release (`Wave 6`):** Rigenera `NK_Hub_OneClick_Package.zip` (`612` file) e verifica `684/684` test NVMe (`21.823s`). Conferma `Q_v2=100.0`, `f_holdout=0`, `9` tool MCP e doppio `GT-14 PASS`.

## [9.0.0-Generation] (2026-12-01)

* **Autonomia `S-OMEGA v2.0` (`4-Tier`):** Promozione autonoma `TIER_C` via `TIER_ALL` con `9` prove RAM, canary pre-swap e rollback. Isola `TIER_REDLINE` su holdout e mirror `Online RO`.
* **Server `nk-sovereign-mcp` (`9` Tool) & `nk_git_push`:** Introduce `nk_git_push` con lock verify, circuit breaker e push ledger HMAC. Shell `git push` diretto attiva `TURBO_GIT_DENIED`.
* **Regimi `R0..R4` & Compact Resume:** `regime_selector.py` governa `R0..R4` separando `/swarm` (`R3`) e `/teamwork` (`R4` `[skip-interview]`). Supporta `/compact -> procedi` con `PAUSED_COMPACT`, `compaction_epoch` e lease `7200s`.
* **Single-SSOT `.agents/` & Regole:** Consolida `6` agenti in `.agents/plugins/nk-gate/agents/*.md` e snellisce `AGENTS.md`. Introduce `.agents/rules/win32_io_and_testing.md` e `rsi_and_sovereign_cli.md`.
* **Certificazione `Grid-7` (`v9.0.0`):** Consolida `Grid-7` su `77` contratti e `636` test `PASS` con `0` SAST critiche. Allinea `00_GENOME_INDEX`, `structural_tree`, manuali e `.github/README.md`.

## [8.1.0-Generation] (2026-12-01)

* **Router `L0` e `basetemp` NVMe (`Fix 5.1..5.2`):** Preferisce `transcript_full.jsonl` in `_prefer_full_transcript` eliminando derive `SHA-256`. Isola `single_basetemp` dentro `single_tmp` in `isolated_test_runner.py`.
* **Guardie `RSI v4` e `QBM` (`Fix 5.3`):** Rende monotonico `stall_count` in `evaluate_intra_wave_gate_2` via `_resolve_monotonic_stall`. Blocca `bool` e non numerici nelle metriche `ratchet_helpers.py`.
* **Bilanciamento `Grid-7` e Certificazione (`Wave 5`):** Consolida `Grid-7` a `7/7 GREEN` su `77/77` contratti (`588/588` test, `27.77s`, `90.71%`/`82.31%`/`88.32%`, `0` SAST).

## [8.0.0-Generation] (2026-11-30)

* **Sicurezza `S-OMEGA` e Hook (`Wave 0`):** Attiva filtri `NK-Dyn-*`, blocco `share`/`branch` su `NK_Hub`, `TTL 120s` e `mission_eval_set.json` (`20` casi).
* **Motore `L0 v2` e Intent (`Wave 1`):** Estende `vibe_sprint_router` con `matched_skills` multi-skill, normalizzazione STT e latenza `< 350ms`.
* **Mission Hub `Zero-Taint TIER_B` (`Wave 2`):** Introduce `scripts/nk_mission_hub.py` e `_internal/nk_mission_hub/` (`<= 350` LOC) con dual-ledger `HMAC` in `%TEMP%`.
* **Simmetria `11` Skill e Workflow (`Wave 3`):** Aggiorna `11/11` `SKILL.md`, `.agents/workflows/nk_wave_dispatch.py` e `tri_engine_templates.md` (`R1..R3`).
* **`AgentCard`, `WaveScheduler` e `MCP` (`Wave 4`):** Aggiunge `agent_cards.json`, `max_ro_per_wave`, `batch_verify` e `sublane_consolidator --merge-only` su `77` contratti.
* **`Tensor-RSI v4` (`Wave 5`):** Attiva `Gate RSI-1/2/3`, score `HGM CMP` e scrittura lazy `Reflexion` su `01_Bug_Diagnostics`.
* **Certificazione `Wave 6` e Piloti (`1..3`):** Verifica `594/594` test `Grid-7` (`27.64s`, `90.75%`/`82.33%`/`88.35%`, `f_holdout: 0`) e `3` missioni pilota.

## [7.1.0-Generation] (2026-11-30)

* **Baseline `NK-GEN-7.1.0` Integrata:** Certifica `583/583` test `Grid-7` (`0` falliti, `0` skipped, `23.09s`). Registra `90.74%` statement, `82.30%` true-branch e `88.33%` combined (`0` SAST).
* **Memoria Episodica `3-Tier`:** Normalizza i domini `3-Tier` e aggiorna `EP-GEN-IDEA-001` (`250k/375k/480k`, `150/200/250` step). Rimuove l'episodio estraneo e rigenera `tier1_active_capsule.json` (`1.200` token).
* **Igiene Tracking e Archivio:** Archivia `2` brief obsoleti in `nk_tracking/archive/` e rimuove `3` sessioni obsolete via `.deleted_files.json`. Pulisce `conversation://` e riallinea `quality_baseline.json`.
* **Genoma SSOT e Manuali:** Indicizza `PATCH_NOTES.md`, `configs/*`, `4` lock e `internal_integrity_index.json` in `00_GENOME_INDEX.md`. Allinea `structural_tree.md`, `00_MAPPA_LIBRERIA_NK.md`, `DOM-00..06`, `implementation_plan.md` e `README*` (`0 Tarjan import-time cycles`).
* **Sigillo Soglie e Vetrina `v7.1.0`:** Rifinisce `lock_refreeze.py` su `saturation_thresholds.json` in `oracle_lock.json`. Aggiorna la vetrina GitHub Dual-Track bilingue e i manuali.

## [NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT] (2026-11-30)

* **Sub-Wave 1 (`Security Core`, `Hook Gate` e `FastGuard`):** Indurisce `nk_sovereign_mcp`, `tier_classifier`, `nk_hook_gate` e `nk_acs_fastguard`. Estrae `handlers_schema.py`, `win32_job.py`, `broker_proofs.py`, `ipc_fallback.py`, `tier_ast_closure.py`, `promoter_broker_helpers.py` e `anchor_reader.py`.
* **Sub-Wave 2 (Purge e Split `<= 350` LOC):** Rimuove `8` simboli obsoleti. Corregge router, cache, bootstrap e `grid_tia`. Attiva lazy CLI su `win32_2pc_engine.py` e `nk_hook_gate.py`. Porta ogni modulo `_internal/` entro `350` LOC (`chain_anchor.py`, `domain_matcher.py`, `shards.py`, `lookup.py`, `root_hygiene.py`, `cli.py`).
* **Sub-Wave 3 (Snellimento `.agents/`):** Riduce `.agents/` del `22.37%` su `11` skill, `6` agenti, `AGENTS.md` e `root_bridge_AGENTS.md`. Preserva la parità `6/6` in `nk-gate`.

## [NK-GEN-6.1.0-SOVEREIGN-HARDENING] (2026-11-30)

* **Hardening `S-OMEGA v1.1` (`D1..D5`):** Firma `HMAC-SHA256` su `grant_usage_<gid>.json` e `l0_gate_<cid>.json` (`session_grant_store.py`, `autonomous_queue.py`, `z2_and_l0.py`). Abilita fast-path `TIER_A` con supporto `NK Proget/Locale/`.
* **Coda Autonoma, `Stop` Disaccoppiato e `deferred_z2`:** Rende scrivibile `nk_queue_and_handoff` sotto mutex e disaccoppia il retry cap `Stop` (`stop_evidence_cli.py`). Isola `deferred_z2_<conv_id>.json` con flush post-mutex `2PC` (`promoter.py`).
* **Wiring `DOM-01` e Suite `Grid-7`:** Aggiunge `call_mcp_tool` in `NK-Orchestrator` e unifica le soglie `ACS` (`250k/375k/480k`). Certifica `605/605 PASS` in `23.09s` (`90.74%` statement, `82.22%` true-branch, `88.31%` combined) con `0` violazioni AST/SAST.

## [NK-GEN-6.0.0-SOVEREIGN-AUTONOMY] (2026-11-29)

* **Milestone e Brief (`S-OMEGA v1.0`):** `NK-GEN-6.0.0-SOVEREIGN-AUTONOMY` (`Brief IB-20261129-F83868`) introduce autonomia controllata `3-Tier` preservando `Turbo`, `Gate L0` e blocco umano `TIER_C`.
* **Classificatore `3-Tier` e Chiusura Inversa AST:** `scripts/_internal/win32_2pc_engine/tier_classifier.py` implementa `classify_staging_tier` e `compute_verifier_ast_closure` su `VERIFIER_ENTRYPOINTS`. Ogni dipendenza transitiva verso il `Security Core` attiva `REQUIRES_HUMAN_TIER_C`.
* **Server `nk-sovereign-mcp` (`8` Tool) e `TokenBroker`:** `scripts/nk_sovereign_mcp.py` e `scripts/_internal/nk_sovereign_mcp/` (`__init__.py`, `token_broker.py`, `handlers_core.py`, `handlers_exec.py`) gestiscono i tool tipizzati in `mcp_config.json`. I tool attivi sono `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff` e `nk_staging_and_scribe`.
* **Contratti, Grant Host-Side, Ledger e Cache:** `scripts/schemas/nk_sovereign_contracts.py` definisce `SessionAuthGrantV1`, `TierClassificationResultV1`, `BrokerPromotionRequestV1`, `SovereignMCPReceiptV1` e `AutonomousQueueStateV1`. `scripts/_internal/nk_common/` aggiunge `session_grant_store.py`, `command_ledger.py`, `evidence_cache.py`, `autonomous_queue.py` e `report_signing.py`.
* **Sicurezza Hook, Tally MCP e Coda Autonoma:** `scripts/_internal/nk_hook_gate/` integra `mcp_classifier.py`, `turbo_policy_guard.py`, `stop_evidence_cli.py`, `stop_evidence.py`, `write_gate.py` e `cli_dispatch.py`. `scripts/_internal/nk_compliance_checker/mcp_receipt_tally.py`, `scripts/_internal/platform_runner_cache.py` e `scripts/_internal/rsi_convergence_engine/probe_cache_helpers.py` completano verifica e cache senza holdout.
* **Promoter `2PC` e Regola `[CRIT-01]`:** `scripts/_internal/win32_2pc_engine/promoter_journal_helpers.py` verifica token effimeri `v2-bound:` con `verify_broker_tier_b_attestation`. `.agents/AGENTS.md`, `sovereign_autonomy.md` e `repo_map.md` vincolano `nk-sovereign-mcp` al solo `DOM-01` (`enable_mcp_tools: false` sui `6` sub-agenti foglia).

## [NK-GEN-5.2.0] (2026-11-29)

* **Wave `W_D4a` (Moduli Core & Bilanciamento `Grid-7`):** Introduce `report_signing.py` (HMAC `dast`/`sast`/`cov`/`mut`), `command_context.py` (`pure stdlib -S`) e `canary_preswap.py` in `_internal/`. Bilancia la suite `Grid-7` a `525` Golden Tests (`75/griglia` su `G0..G6`, `18` file, `70/70` contratti).
* **Wave `W_D4b` (Debloat `.agents/` & Sync SSOT):** Registra la rimozione del duplicato `.agents/rules/anti_crash_rules.md` in `.deleted_files.json`, consolidando `.agents/plugins/nk-gate/rules/AGENTS.md`. Corregge `AGENTS.md`, `NK-Arch-Specifier/agent.md`, `NK-Oracle-Evaluator/SKILL.md` (`<= 40` righe) e la parità `6/6` dei sub-agenti.
* **Pentad `4+1` e `repo_map.md`:** Rigenera `repo_map.md` (`4084` tok, `411` file AST) su `31` facciate, `6` schemi e `351` moduli. Aggiorna `Pentad 4+1`, moduli `DOM-00..06`, `PATCH_NOTES.md` e `7` shard (`<= 4.700` B).

## [NK-GEN-5.1.0-STRESS-HARDENING] (2026-11-28)

* **Wave `W0` (Sicurezza e Governance `P0`):** Indurisce `nk_hook_gate`, `win32_2pc_engine` (`Seqlock`, `lock_refreeze`, `sublane_consolidator`), `dast_sandbox_runner` (`e2e_and_audit`, `fe_shadow`) e `grid_tia`.
* **Wave `W1` (Leak Risorse e TTL):** Attiva `_is_lane_expired`, `verify_hmac=True`, cleanup `journal_multi`, isolamento `TEMP` e `worker_budget <= 12`. Fissa `t_mut0` post-pool e blocca `PASS` su `0` mutanti in `value_matrix`.
* **Wave `W2` (Coerenza RSI e Dual-Track):** Rende `diff_coverage.py` non vacuo su `0` branch. Cabla `ecosystem_verify` (`q_v2 >= 100.0`), `ecosystem_gates_ext`, `pareto_gate` Dual-Track, `oracle_bridge`, `saturation_thresholds.json` e bootstrap `112.72ms`.
* **Wave `W3` (Prestazioni e Copertura `Grid-7`):** Riusa `nvme_base_cache`, sharda `dast_sandbox_runner` e regola LPT (`430` fast in `8.06s`, DAST `17.74s`). Ripristina copertura su `87` moduli (`586` test, `70/70` contratti, `true_branch 70.22%`).
* **Wave `W4` (Igiene Modulare e Split `<= 350` LOC):** Pota `13` funzioni morte, rimuove `parallel_contracts.py` e `2` branch `hasattr`. Consolida `nk_common` (`facade_boot`, `win32_mutex`, `api_cache_helpers`, `paths`), splitta i moduli sotto `<= 350` LOC (`0` violazioni su `403` file `ast_guard`).
* **Wave `W5` (Sync SSOT, Baseline, CI e Manuali):** Aggiorna `Pentad 4+1`, `repo_map.md` e `quality_baseline.json` (`82.63% / 70.22% / 79.08%`, `20.7s`). Certifica sigilli `SHA-256` (`469+2+382+2 = 855`), floor CI (`>= 72.0% / >= 62.0%`), manuali bilingui e `NK_Hub_OneClick_Package.zip`.

## [NK-GEN-5.0.1-OPT-MERGED] (2026-11-27)

* **Indurimento Mutazione `Grid-7` (`5/5` Target):** Elimina `16/16` mutanti su `quality_diff_checker.py`, `16/16` su `profiles.py` e `16/16` su `value_matrix.py`.
* **Hardening `grid_tia.py` e `pytest_parallel.py`:** Uccide `grid_tia.py` L181 e L224 (`KILLED`) e verifica `pytest_parallel.py` (`7/7` async + spy L46). Esclude il mutante equivalente `pareto_gate.py:203`.
* **Espansione Test `L1` (`138 -> 161`):** Aggiunge `23` test fast portando `-m fast` a `133` test in `5.75s <= 8.0s`. La suite completa termina in `14.54s <= 28.0s`.
* **Bilanciamento `Grid-7` (`70/70` Contratti):** Mantiene ogni griglia entro `<= 29/30` (`G0:29 G1:25 G2:21 G3:27 G4:18 G5:21 G6:20`) con `100.0%` PASS.
* **Copertura, `AST` e Allineamento SSOT:** Registra `statement 67.72%`, `true_branch 50.82%` (`+2.36%`) e `combined 62.86%` con `0` violazioni `AST`. Aggiorna baseline, `DOM-06`, `.github/` e manuali.

## [NK-GEN-4.1.6-POST-V4-HARDENING] (2026-11-26)

* **Hardening Post-V4 su `14` Moduli:** Estende la sicurezza in `ast_repo_mapper`, `win32_2pc_engine`, `nk_hook_gate`, `nk_common`, `rsi_convergence_engine`, `nk_session_handoff` e `tensor_rsi`.
* **Nuovo Modulo `ast_alias_guard.py` (`-S`):** Introduce `scripts/_internal/nk_hook_gate/ast_alias_guard.py` (`pure stdlib`, zero `_internal`) contro alias AST, `symtab` ed env tamper.
* **Suite `Grid-7` (`138` Golden Tests):** Estende i test sulle `7` griglie (`18` file `Grid-7`) con `138/138 PASS` (`100.0%`).
* **Copertura e Sigilli `SHA-256`:** Registra `14.88s <= 28.0s`, `statement 65.83%`, `true_branch 48.46%` e `combined 60.84%`. Aggiorna i lock `oracle_lock.json` (`441` file) e `governance_lock.json` (`354` file).

## [NK-GEN-5.0.0-GRID7] (2026-11-26)

### 1. Migrazione Clean-Slate `Grid-7` in `3` Batch `2PC`

La milestone `NK-GEN-5.0.0-GRID7` rifonda la suite di verifica attraverso `3` batch atomici `Win32 2PC`.

1. **Batch `1` (`p0_infra`):** Attiva il selettore `grid_tia.py`, `test_grid_manifest.json` e il supporto alle `7` griglie chiuse `G0..G6`.
2. **Batch `2` (`grid_rewrite`):** Ritira `51` file test legacy e introduce `18` file test canonici `Grid-7` in `tests/`.
3. **Batch `3` (`p2_docs`):** Ottimizza i tempi NVMe a `4` worker, ricalibra `quality_baseline.json` e sincronizza `nk_genome/`.

### 2. Topologia Chiusa `G0..G6` e Copertura Contratti

La piramide `Grid-7` copre `100%` dei `70` contratti `C-001..C-070` definiti in [test_grid_manifest.json](configs/tensor_rsi/test_grid_manifest.json).

| Griglia | Perimetro Operativo | File Test (`18` totali) | Contratti |
| :--- | :--- | :--- | :--- |
| `G0` | Kernel, schemi `L0`, `platform_runner.py` e guardia `P0` | `test_g0_p0_fast.py`, `test_g0_fast.py`, `test_g0_integration.py` | `C-001..C-010` |
| `G1` | `win32_2pc_engine.py`, corsie e `tensor_rsi.py` | `test_g1_fast.py`, `test_g1_integration.py`, `stress/test_g1_stress.py` | `C-011..C-020` |
| `G2` | `nk_hook_gate.py`, `nk_acs_fastguard.py` e `vibe_sprint_router.py` | `test_g2_fast.py`, `test_g2_integration.py` | `C-021..C-030` |
| `G3` | Bootstrap, registro, `ast_repo_mapper.py` e preflight | `test_g3_fast.py`, `test_g3_integration.py` | `C-031..C-040` |
| `G4` | `ast_guard_validator.py`, `dast_sandbox_runner.py` e `oracle_evaluator_l3.py` | `test_g4_fast.py`, `test_g4_integration.py`, `stress/test_g4_stress.py` | `C-041..C-050` |
| `G5` | `rsi_convergence_engine.py`, `sbfl_pytest_bridge.py`, mutazione e heal | `test_g5_fast.py`, `test_g5_integration.py`, `stress/test_g5_stress.py` | `C-051..C-060` |
| `G6` | `memory_3tier_engine.py`, `nk_session_handoff.py` e `quality_baseline_manager.py` | `test_g6_fast.py`, `test_g6_integration.py` | `C-061..C-070` |

1. **Suite Totale:** Esegue `107` Golden Tests reali distribuiti su `18` file `Grid-7` in `tests/`.
2. **Tier Fast (`-m fast`):** Esegue `80` test fast isolati con blocco `subprocesses` e `time.sleep > 0.05s`.
3. **Ritiro Legacy:** Rimuove `51` file test obsoleti nel Batch `2` riducendo ridondanza e latenza.

### 3. Baseline Schema `v2` Ricalibrata (`NK_PYTEST_WORKERS=4`)

I valori live certificati in [quality_baseline.json](../nk_tracking/quality_baseline.json) usano `NK_PYTEST_WORKERS=4` su Windows NVMe.

| Metrica (`Schema v2`) | Valore Certificato | Soglia / Vincolo | Stato |
| :--- | :--- | :--- | :--- |
| `total_golden_tests` | `107` (`107/107 PASS`) | `100.0%` `pass_rate_pct` | `PASS` |
| `failed_tests` / `tests_skipped` | `0` / `0` | `0` ammessi | `PASS` |
| `pytest_duration_s` | `12.38` | `<= 28.0` | `PASS` |
| `statement_coverage_pct` | `64.89%` | `threshold_min: 63.89%` | `PASS` |
| `true_branch_coverage_pct` | `47.1%` | `threshold_min: 46.1%` | `PASS` |
| `combined_coverage_pct` | `59.77%` | `threshold_min: 58.77%` | `PASS` |
| `skills_audited` | `11` | `11` skill `NK_Hub` | `PASS` |
| `sast_critical_violations` | `0` | `0` violazioni critiche | `PASS` |

### 4. Fix Tecnici in Batch `3` (`p2_docs`)

1. **Cache AST Single-Parse (`grid_tia.py`):** Introduce cache AST in `scripts/_internal/nk_common/grid_tia.py` evitando parsing multipli.
2. **Pool Parallelo (`value_matrix.py`):** Abilita esecuzione parallela su pool in `scripts/_internal/builder_mutation_gate/value_matrix.py`.
3. **Fix Lane Isolate (`constants.py`):** Corregge `strip_staging_rel_parts` in `scripts/_internal/quality_baseline_manager/constants.py` per gestire `.staging/lanes/<id>/`.
4. **Cap Worker NVMe (`4` worker):** Imposta `4` worker default in `benchmark_runner.py` e `pytest_parallel.py`.
5. **Bilanciamento Stress e Integration:** Regola budget e mutanti in `tests/stress/test_g4_stress.py`, `tests/stress/test_g5_stress.py` e `tests/test_g5_integration.py`.
6. **Check `L1` Fast:** Aggiorna verifiche `L1` in `tests/test_g0_fast.py`, `tests/test_g5_fast.py` e `tests/test_g6_fast.py`.

---

## Archivio Storico (`Pre-5.0.0`)

Le release dalla `NK-GEN-1.0.0` alla `NK-GEN-4.1.0-PARALLEL-SOVEREIGN-V4` risiedono in [PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).
