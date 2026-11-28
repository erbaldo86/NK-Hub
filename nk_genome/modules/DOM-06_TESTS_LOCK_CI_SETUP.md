# DOM-06: Test Suite `Grid-7`, Runner NVMe Isolato e Governance (`v1.0.0-Generation`)

## 1. Perimetro Integrita e Baseline Schema `v2` (`DOM-06`)

Il dominio `DOM-06` presidia integrita anti-manomissione, suite `Grid-7` Zero-Mock, sharding NVMe e governance CI (`NK-GEN-5.1.0-STRESS-HARDENING`).
I conteggi correnti di test, copertura e timing risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json) ed [oracle_lock.json](../../nk_tracking/oracle_lock.json).

| ID | Asset Reale (`NK_Hub`) | Percorso Canonico | Funzione Operativa |
| :--- | :--- | :--- | :--- |
| `G-01` | Baseline Ratchet SSOT | [quality_baseline.json](../../nk_tracking/quality_baseline.json) | Schema `v2` con `14` metriche (`586` test, `20.7s` cov, `17.74s` DAST full) |
| `G-02` | Quadruplo Sigillo SHA-256 | [oracle_lock.json](../../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../../nk_tracking/governance_lock.json), [tensor_rsi_lock.json](../../nk_tracking/tensor_rsi_lock.json) | Protegge `tests/` (`469`), `oracle_holdout/` (`2`), `scripts/` (`382`) e `tensor_rsi/` (`2`) |
| `G-03` | Suite Chiusa `Grid-7` | [test_grid_manifest.json](../configs/tensor_rsi/test_grid_manifest.json), `tests/test_g*.py` | `7` griglie (`18` file, `586` test, `70/70` contratti, `0` violazioni caps) |
| `G-04` | Eval Set e Holdout Reali | `tests/evals/skill_golden_eval_set.json`, `nk_tracking/oracle_holdout/` | Verifica `11` skill (`retry_caps [0, 0, 0]`), `tasks_tas_v2.json` e `tas_behavioral_v2.json` |
| `G-05` | Sharding NVMe Parallelo | `scripts/_internal/nk_common/isolated_test_runner.py`, `nvme_base_cache.py`, `pytest_parallel.py` | Mirror `%TEMP%` (`worker_budget <= 12`), riuso cache NVMe e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `G-06` | Workflow CI e Config | `.github/workflows/ci.yml`, `pytest.ini`, `scripts/platform_runner.py` | Budget CI `<= 45.0s / <= 120.0s` (floor `>= 72.0% / >= 62.0%`); ratchet locale `<= 28.0s` (`81.63% / 69.22% / 78.08%`) |

## 2. Architettura `Grid-7`, Hardening `W0..W4` e Sharding NVMe

La guardia `[RULE-WIN32-ISOLATED-PYTEST]` vieta ogni esecuzione diretta di `pytest` su Google Drive FS (`G:\`).

1. **Topologia `7` Griglie (`G0..G6`):** `test_grid_manifest.json` mappa `18` file e `70/70` contratti con `p0_count: 12` (`0` violazioni caps). La distribuzione copre `G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`.
2. **Piramide e `[FAST-GUARD]`:** `pytest.ini` separa `fast`, `integration` e `stress` (`586` test, `430` fast in `8.06s`). Registra DAST `17.74s` e coverage `20.7s <= 28.0s`; `tests/conftest.py` blocca sottoprocessi e `time.sleep > 0.05s` durante `-m fast`.
3. **Hardening `value_matrix` e Copertura `87` Moduli:** `value_matrix.py` avvia `t_mut0` post-pool e blocca `PASS` su `0` mutanti. `diff_coverage.py` resta non vacuo su `0` branch (`true_branch` da `50.82%` a `70.22%`).
4. **Selettore AST `grid_tia.py`:** `scripts/test_grid_selector.py` e `grid_tia.py` usano cache AST single-parse deterministica.
5. **Mirror NVMe, `nvme_base_cache` e DAST Sharded:** `nvme_base_cache.py`, `dast_sandbox_runner` sharded, `worker_budget <= 12` e isolamento `TEMP`/`TMP` eliminano leak su `%TEMP%`.
6. **Processi Detached e Lock:** `WIN32_DETACHED_FLAGS` isola i worker da `conhost.exe`. `PIDFileLock` evita deadlock su file condivisi.

## 3. Quality Baseline Manager, Quadruplo Lock e Governance CI

| ID | Modulo Python (`scripts/`) | Funzione Critica |
| :--- | :--- | :--- |
| `Q-01` | `scripts/quality_baseline_manager.py` | Schema `v2` (`586` test, `20.7s <= 28.0s`), `cas_guard.py`, `ratchet_helpers.py` e `--check-only` RO |
| `Q-02` | `scripts/nk_transcript_tools.py` | Esegue `lint-ste100 --strict`, grounding e verifica quadruplo `oracle-lock` EOL-tollerante |
| `Q-03` | `scripts/preflight_health_check.py` | Controlla allineamento dinamico `nk_common.catalog`, SemVer, baseline e `4` lock |
| `Q-04` | `scripts/nk_registry_indexer.py` | Emette `--verify` sulle `5` aree `DOM-01..05` e `7` shard JSON |

1. **Ratchet Fail-Closed:** `--check-only` vieta scritture; `guards_ratchet.py` rifiuta valori booleani, `None` o `NaN`. `--allow-ratchet-down` esige `--reason` esplicito.
2. **Quadruplo Sigillo SHA-256 (`855` File):** `oracle_lock.json` blocca `tests/` (`469` file) e `governance_lock.json` blocca `scripts/` (`382` file). `oracle_lock_holdout.json` (`2` file) e `tensor_rsi_lock.json` (`2` file) completano i sigilli.
3. **Metriche Live (`NK-GEN-5.1.0-STRESS-HARDENING`):** La suite registra `586/586 PASS` (`100.0%`), `17.74s` DAST full (`20.7s` coverage) e `8.06s` fast (`430` test). La copertura raggiunge `82.63%` statement, `70.22%` true_branch e `79.08%` combined con `0` violazioni `AST`/SAST (`403` file).
4. **Riferimenti:** [DOM-06.json](../shards/DOM-06.json), [PATCH_NOTES.md](../PATCH_NOTES.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
