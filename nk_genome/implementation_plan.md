# Implementation Plan: `NK-GEN-4.1.6-POST-V4-HARDENING` (`Grid-7`) e `Parallel Sovereign v4`

> **Brief ID:** `NK-GEN-4.1.6-POST-V4-HARDENING` | **Stato:** `STAGED_W3_SSOT_SYNC` | **Standard:** `[RULE-STE100]` | **Profilo:** `generation`  
> **Origine:** Hardening post-V4 su `14` moduli `_internal/` sopra la suite chiusa `NK-GEN-5.0.0-GRID7` (`G0..G6`).  
> **Perimetro:** Nuovo modulo `ast_alias_guard.py` (`-S`), hardening `2PC`/handoff/`tensor_rsi`, `138` Golden Tests e sync SSOT.

---

## 1. Sintesi Esecutiva e Storico Milestone `M1..M4`, `Grid-7` e `4.1.6`

**NK-GEN-4.1.6-POST-V4-HARDENING** consolida `NK_Hub` sopra `NK-GEN-5.0.0-GRID7` con `14` moduli induriti e il nuovo modulo `ast_alias_guard.py`.
Il sistema esegue `138` Golden Tests su `18` file `Grid-7`, `70` contratti `C-001..C-070` e soglie in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| Milestone | Scope Operativo (`v3` / `v4` / `Grid-7`) | Componenti Chiave | Stato |
| :--- | :--- | :--- | :--- |
| **`NK-GEN-4.0.1..4.0.4`** | Isolamento NVMe, corsie `.staging/lanes/`, Commit Train e `dag_wave_scheduler` | `nvme_storage_guards`, `lane_registry`, `commit_train_*`, `fe_shadow` | `COMPLETED` |
| **`NK-GEN-4.1.0..4.1.5`** | `Journal v3` HMAC, `lock_refreeze` `L1`, `nk-gate v4` (`-S`) e `_internal/ <= 400` LOC | `guard_helpers_v4`, `lock_refreeze`, `parallel_cli_ops`, `lane_isolation` | `COMPLETED` |
| **`NK-GEN-5.0.0-GRID7` (`B1..B3`)** | Ritiro `51` test legacy, `7` griglie `G0..G6`, `18` file `Grid-7` e `4` worker NVMe | `grid_tia.py`, `test_grid_manifest.json`, `tests/test_g*_*.py` | `COMPLETED` |
| **`NK-GEN-4.1.6-POST-V4` (`W1..W2`)** | Hardening su `14` moduli `_internal/`, nuovo `ast_alias_guard.py` e `138` test `Grid-7` | `ast_alias_guard`, `guard_helpers_v4`, `promoter`, `pareto_gate` | `STAGED` |
| **`NK-GEN-4.1.6-POST-V4` (`W3`)** | Sync `quality_baseline.json`, `PATCH_NOTES.md`, `Pentad 4+1`, `modules/` e `nk_docs_and_setup/` | `quality_baseline.json`, `PATCH_NOTES.md`, `DOM-00/01/06`, `README*` | `STAGED` |

---

## 2. Perimetro `14` Moduli Post-V4 e Metriche `Grid-7`

| Area / Modulo | Perimetro Operativo e Fix Applicati | Copertura / Target | Stato |
| :--- | :--- | :--- | :--- |
| **`nk_hook_gate` (`-S`)** | Introduce `ast_alias_guard.py` e rafforza `guard_helpers_v4.py` e `ast_inline_guard.py` | Pure stdlib `-S`, zero `_internal` | `STAGED` |
| **`win32_2pc_engine`** | Rafforza `promoter.py`, `journal_multi.py`, `post_commit_consolidator.py` e `commit_train_queue.py` | Integrita `Journal v3` e `2PC` | `STAGED` |
| **`ast_repo_mapper`** | Aggiorna `facade_resolver.py`, `generator.py` e `subgraph_query.py` | Risoluzione AST deterministica | `STAGED` |
| **`Control Plane & Audit`** | Aggiorna `parallel_cli_ops.py`, `lane_audit_helpers.py`, `lane_isolation.py` e `pareto_gate.py` | `138/138 PASS`, `441` / `354` lock | `STAGED` |

---

## 3. Invarianti Non Negoziabili e Budget

1. **Zero Nuovi Script Top-Level (`+0 B`):** Tutte le nuove librerie risiedono nei sottopacchetti `scripts/_internal/`.
2. **Storage Anti-Lock e Chiavi Esterne:** `journal_v3_hmac.key` risiede in `%LOCALAPPDATA%/nk_hub/` fuori dal repository senza reparse point.
3. **Purezza `-S` sugli Hook:** `ast_alias_guard.py`, `guard_helpers_v4.py` e `parallel_cli_ops.py` restano `pure stdlib` senza `pydantic` top-level.
4. **Two-Phase Lock Protocol (`R3[P0]`):** `lock_refreeze.py` verifica pre-swap e rifirma `oracle_lock.json` (`441`), `governance_lock.json` (`354`) e `tensor_rsi_lock.json`.
5. **Qualita, Cap Worker e Moduli:** I moduli `_internal/` restano `<= 400` LOC con `0` cicli Tarjan e `NK_PYTEST_WORKERS=4` su NVMe.

---

## 4. Matrice di Verifica `NK-GEN-4.1.6-POST-V4-HARDENING`

I contatori live (`138` test, `14.88s`, `statement 65.83%`, `true_branch 48.46%`, `combined 60.84%`) risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| Controllo | Comando Canonico (`NVMe` / `.staging`) | Soglia |
| :--- | :--- | :--- |
| **1. AST + Quality-Diff** | `python -B -u NK_Hub/scripts/ast_guard_validator.py --stage-dir ".staging" --overlay-staging --quality-diff --json` | `0` violazioni, `_internal/ <= 400` LOC, `0` cicli |
| **2. Purezza Stdlib `-S`** | `python -B -S -c "import sys; sys.path.insert(0,'NK_Hub/scripts'); import _internal.nk_hook_gate.ast_alias_guard, _internal.nk_hook_gate.guard_helpers_v4, _internal.nk_common.parallel_cli_ops; assert 'pydantic' not in sys.modules"` | `STDLIB_S_PASS`, zero `pydantic` |
| **3. Preflight Conflicts/Waves** | `python -B -u NK_Hub/scripts/preflight_health_check.py conflicts --json` | `0` conflitti bloccanti, `exit_code: 0` |
| **4. Linter STE100** | `python -B -u NK_Hub/scripts/nk_transcript_tools.py lint-ste100 --file <doc> --strict --json` | `0` violazioni STE100 |
| **5. Baseline Live + Coverage** | `python -B -u NK_Hub/scripts/quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging` | `138/138 PASS`, `<= 28.0s`, `65.83% / 48.46% / 60.84%` |
| **6. Mutation Gate v4** | `python -B -u NK_Hub/scripts/builder_mutation_gate.py --stage-dir ".staging" --audit-full-module --min-kill-rate 0.85 --max-audit-mutants 12` | `kill_rate >= 0.85`, `0` `UNMEASURED` |
| **7. Holdout & DAST Lane** | `python -B -u NK_Hub/scripts/dast_sandbox_runner.py --overlay-staging NK_Hub --profile evaluator --verify-holdout --json` | `passed: True`, `f_holdout == 0` |
| **8. GT-14 Bundle + Quorum** | `python -B -u NK_Hub/scripts/rsi_convergence_engine.py --emit-gt14-bundle --strict-verify --with-dast --json` | `G_hard == 1`, `Q_v2 == 100.0`, doppio `APPROVE` `DOM-04` |
