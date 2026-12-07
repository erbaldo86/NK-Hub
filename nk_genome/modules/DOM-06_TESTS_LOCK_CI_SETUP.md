# DOM-06: Test Suite `Grid-7`, Runner NVMe Isolato e Governance (`v1.0.0-Generation`)

## 1. Perimetro Integrità e Baseline Schema `v2` (`DOM-06`)

Il dominio `DOM-06` presidia integrità anti-manomissione, suite `Grid-7` Zero-Mock, sharding NVMe e governance CI (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`).
I conteggi live di test, copertura e timing risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json) ed [oracle_lock.json](../../nk_tracking/oracle_lock.json).

| ID | Asset Reale (`NK_Hub`) | Percorso Canonico | Funzione Operativa |
| :--- | :--- | :--- | :--- |
| `G-01` | Baseline Ratchet SSOT | [quality_baseline.json](../../nk_tracking/quality_baseline.json) | Schema `v2` con `684` test e `4` checkpoint recenti (`history` archiviato) |
| `G-02` | Quadruplo Sigillo SHA-256 | [oracle_lock.json](../../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../../nk_tracking/governance_lock.json), [tensor_rsi_lock.json](../../nk_tracking/tensor_rsi_lock.json) | Protegge `tests/`, `oracle_holdout/`, `scripts/` e `configs/tensor_rsi/` |
| `G-03` | Suite Chiusa `Grid-7` | [test_grid_manifest.json](../configs/tensor_rsi/test_grid_manifest.json), `tests/test_g*.py` | `7` griglie `G0..G6` (`7/7 GREEN`, `18` file, `684` test, `91/91` contratti) |
| `G-04` | Eval Set e Holdout Reali | `tests/evals/skill_golden_eval_set.json`, `nk_tracking/oracle_holdout/` | Verifica `11` skill (`retry_caps [0, 0, 0]`), `tasks_tas_v2.json` e `tas_behavioral_v2.json` |
| `G-05` | Sharding NVMe Parallelo | `scripts/_internal/nk_common/isolated_test_runner.py`, `nvme_base_cache.py`, `pytest_parallel.py` | Mirror `%TEMP%` (`worker_budget <= 12`) e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `G-06` | Workflow CI & `.gitignore` | [ci.yml](../../.github/workflows/ci.yml), `pytest.ini`, [`.gitignore`](../../.gitignore) | CI cross-OS (`== 9` tool, floor `>= 86.0% / >= 82.0%`), esclude `nk_diagnostics/` |

## 2. Architettura `Grid-7` (`7/7 GREEN` su `91` Contratti) e Sharding NVMe

La guardia `[RULE-WIN32-ISOLATED-PYTEST]` vieta ogni esecuzione diretta di `pytest` su Google Drive FS (`G:\`).

1. **Topologia `7` Griglie (`7/7 GREEN`):** `test_grid_manifest.json` mappa `18` file, `684` test e `91/91` contratti (`<= 28.0s` NVMe) con stato `7/7 GREEN`.
2. **Piramide e `[FAST-GUARD]`:** `pytest.ini` separa `fast`, `integration` e `stress`. `tests/conftest.py` blocca sottoprocessi e `time.sleep > 0.05s` durante `-m fast`.
3. **Hardening `value_matrix` e Firma Report:** `value_matrix.py` avvia `t_mut0` post-pool e blocca `PASS` su `0` mutanti. `report_signing.py` firma i report `dast`, `sast`, `cov` e `mut`.
4. **Selettore AST `grid_tia.py`:** `scripts/test_grid_selector.py` e `grid_tia.py` usano cache AST single-parse deterministica.
5. **Mirror NVMe, `nvme_base_cache` e DAST Sharded:** `nvme_base_cache.py`, `dast_sandbox_runner` sharded e isolamento `TEMP`/`TMP` eliminano leak su `%TEMP%`.
6. **Processi Detached e Lock:** `WIN32_DETACHED_FLAGS` isola i worker da `conhost.exe`. `PIDFileLock` evita deadlock su file condivisi.

## 3. Quality Baseline Manager, Quadruplo Lock e Governance CI

| ID | Modulo Python (`scripts/`) | Funzione Critica |
| :--- | :--- | :--- |
| `Q-01` | `scripts/quality_baseline_manager.py` | Schema `v2` (`check --check-only` RO, `<= 28.0s`), `cas_guard.py`, `ratchet_helpers.py` su [quality_baseline.json](../../nk_tracking/quality_baseline.json) |
| `Q-02` | `scripts/nk_transcript_tools.py` | Esegue `lint-ste100 --strict`, grounding e verifica quadruplo `oracle-lock` EOL-tollerante |
| `Q-03` | `scripts/preflight_health_check.py` | Controlla allineamento dinamico `nk_common.catalog`, SemVer, baseline e `4` lock |
| `Q-04` | `scripts/nk_registry_indexer.py` | Emette `--sync-staging` e `--verify` sulle `5` aree `DOM-01..05` e `7` shard JSON |

1. **Ratchet Fail-Closed:** `check --check-only` vieta scritture; `--update` blocca sotto `threshold_min`; `guards_ratchet.py` rifiuta booleani, `None` o `NaN`.
2. **Quadruplo Sigillo SHA-256:** `oracle_lock.json`, `oracle_lock_holdout.json`, `governance_lock.json` e `tensor_rsi_lock.json` vengono riallineati via `lock_refreeze.py`.
3. **Suite Bilanciata (`NK-GEN-9.2.0`):** `Grid-7` copre `91/91` contratti (`7/7 GREEN`, `684` test). I dati live risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).
4. **Riferimenti:** [DOM-06.json](../shards/DOM-06.json), [PATCH_NOTES.md](../PATCH_NOTES.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
