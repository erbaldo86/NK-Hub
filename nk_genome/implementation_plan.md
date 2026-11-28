# Implementation Plan: `NK-GEN-5.1.0-STRESS-HARDENING` (`Grid-7`) e `Parallel Sovereign v4`

> **Brief ID:** `NK-GEN-5.1.0-STRESS-HARDENING` | **Stato:** `STAGED_W5_SSOT_SYNC` | **Standard:** `[RULE-STE100]` | **Profilo:** `generation`  
> **Origine:** Hardening integrale `W0..W5` su sicurezza `P0`, TTL/leak, Dual-Track RSI, prestazioni `Grid-7` e split `<= 350` LOC.  
> **Perimetro:** `nk_hook_gate`, `win32_2pc_engine`, `dast_sandbox_runner`, `nk_common`, `tensor_rsi`, `rsi_convergence_engine`, `Grid-7` e sync SSOT.

---

## 1. Sintesi Esecutiva e Onde `W0..W5` (`NK-GEN-5.1.0-STRESS-HARDENING`)

**NK-GEN-5.1.0-STRESS-HARDENING** consolida `NK_Hub` sopra `v5.0.1` attraverso `6` onde atomiche `W0..W5` su `Core ABI 1.0.0-Generation`.
Le metriche live di test, copertura, durata e sigilli risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| Wave | Scope Operativo (`W0..W5`) | Componenti Chiave | Stato |
| :--- | :--- | :--- | :--- |
| **`W0` (`Security P0`)** | Hardening `nk_hook_gate`, `win32_2pc_engine` (`Seqlock`, `lock_refreeze`), `dast_sandbox_runner` e `grid_tia` | `target_classifier`, `ast_inline_guard`, `fe_shadow`, `sublane_consolidator` | `COMPLETED` |
| **`W1` (`Leak & TTL`)** | Enforcement `_is_lane_expired`, `verify_hmac=True`, `worker_budget <= 12`, `TEMP` isolation, `value_matrix` | `lane_registry`, `parallel_cli_ops`, `journal_multi`, `value_matrix` | `COMPLETED` |
| **`W2` (`Dual-Track RSI`)** | `diff_coverage.py` non vacuo, `q_v2 >= 100.0`, `pareto_gate` Dual-Track, `oracle_bridge`, bootstrap Fast-Stat | `ecosystem_verify`, `ecosystem_gates_ext`, `saturation_thresholds.json` | `COMPLETED` |
| **`W3` (`Grid-7 Perf`)** | Riuso `nvme_base_cache`, sharding `dast_sandbox_runner`, tuning LPT e ripristino copertura `87` moduli | `nvme_base_cache`, `dast_sandbox_runner`, `tests/test_g*_*.py` | `COMPLETED` |
| **`W4` (`Igiene & LOC`)** | Potatura `13` funzioni morte, rimozione `parallel_contracts.py`, helper `nk_common` e split `<= 350` LOC | `facade_boot`, `win32_mutex`, `api_cache_helpers`, `paths` | `COMPLETED` |
| **`W5` (`Sync SSOT`)** | Aggiornamento `Pentad 4+1`, `repo_map.md`, baseline `v2`, workflow CI, manuali e pacchetto ZIP | `quality_baseline.json`, `PATCH_NOTES.md`, `DOM-00..06`, `.github/` | `STAGED` |

---

## 2. Perimetro Architetturale `W0..W5` e Moduli Consolidati

| Area / Modulo | Perimetro Operativo e Fix Applicati | Garanzia / Target | Stato |
| :--- | :--- | :--- | :--- |
| **`nk_hook_gate` (`-S`)** | Indurisce `target_classifier`, `ast_inline_guard`, `shell_ast_paths`, `mcp_classifier` e `integrity_anchor_sync` | Pure stdlib `-S`, `<= 350` LOC | `COMPLETED` |
| **`win32_2pc_engine`** | `constants` denylist, `promoter` + `lock_refreeze` atomico, `Seqlock` (`commit_train_store`, `delta_regate`), `sublane_consolidator` | Integrita `Journal v3` e `2PC` | `COMPLETED` |
| **`nk_common` Unificato** | Consolida `facade_boot`, `win32_mutex`, `api_cache_helpers`, `paths`, `nvme_base_cache`, `nvme_mirror_helpers`, `diff_coverage` | Zero duplicati, `parallel_contracts` rimosso | `COMPLETED` |
| **`RSI & DAST Sharded`** | `pareto_gate` Dual-Track, `oracle_bridge` (`gt14`/`twin`), `ecosystem_verify` (`q_v2 >= 100.0`), `dast_sandbox_runner` sharded | Copertura e sigilli in `quality_baseline.json` | `COMPLETED` |

---

## 3. Invarianti Non Negoziabili e Budget

1. **Zero Nuovi Script Top-Level (`+0 B`):** Tutte le nuove librerie risiedono nei sottopacchetti `scripts/_internal/`.
2. **Storage Anti-Lock e Chiavi Esterne:** `journal_v3_hmac.key` risiede in `%LOCALAPPDATA%/nk_hub/` fuori dal repository senza reparse point.
3. **Purezza `-S` sugli Hook:** `ast_alias_guard.py`, `guard_helpers_v4.py` e `parallel_cli_ops.py` restano `pure stdlib` senza `pydantic` top-level.
4. **Two-Phase Lock Protocol (`R3[P0]`):** `lock_refreeze.py` verifica pre-swap e rifirma `oracle_lock.json`, `governance_lock.json` e `tensor_rsi_lock.json`.
5. **Qualita, Cap Worker e Moduli:** Tutti i sottomoduli `_internal/` restano `<= 350` LOC con `0` cicli Tarjan e `worker_budget <= 12` su NVMe.

---

## 4. Matrice di Verifica `NK-GEN-5.1.0-STRESS-HARDENING`

I contatori live di test, durata, copertura e sigilli risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json) ed [oracle_lock.json](../nk_tracking/oracle_lock.json).

| Controllo | Comando Canonico (`NVMe` / `.staging`) | Soglia |
| :--- | :--- | :--- |
| **1. AST + Quality-Diff** | `python -B -u NK_Hub/scripts/ast_guard_validator.py --stage-dir ".staging" --overlay-staging --quality-diff --json` | `0` violazioni, `_internal/ <= 350` LOC, `0` cicli |
| **2. Purezza Stdlib `-S`** | `python -B -S -c "import sys; sys.path.insert(0,'NK_Hub/scripts'); import _internal.nk_hook_gate.ast_alias_guard, _internal.nk_hook_gate.guard_helpers_v4, _internal.nk_common.parallel_cli_ops; assert 'pydantic' not in sys.modules"` | `STDLIB_S_PASS`, zero `pydantic` |
| **3. Preflight Conflicts/Waves** | `python -B -u NK_Hub/scripts/preflight_health_check.py conflicts --json` | `0` conflitti bloccanti, `exit_code: 0` |
| **4. Linter STE100** | `python -B -u NK_Hub/scripts/nk_transcript_tools.py lint-ste100 --file <doc> --strict --json` | `0` violazioni STE100 |
| **5. Baseline Live + Coverage** | `python -B -u NK_Hub/scripts/quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging` | Ratchet `quality_baseline.json` `PASS`, `<= 28.0s` |
| **6. Mutation Gate v4** | `python -B -u NK_Hub/scripts/builder_mutation_gate.py --stage-dir ".staging" --audit-full-module --min-kill-rate 0.85 --max-audit-mutants 12` | `kill_rate >= 0.85`, `0` `UNMEASURED`, blocco `0` mutanti |
| **7. Holdout & DAST Lane** | `python -B -u NK_Hub/scripts/dast_sandbox_runner.py --overlay-staging NK_Hub --profile evaluator --verify-holdout --json` | `passed: True`, `f_holdout == 0` |
| **8. GT-14 Bundle + Quorum** | `python -B -u NK_Hub/scripts/rsi_convergence_engine.py --emit-gt14-bundle --strict-verify --with-dast --json` | `G_hard == 1`, `Q_v2 == 100.0`, doppio `APPROVE` `DOM-04` |
