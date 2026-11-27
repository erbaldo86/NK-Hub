# DOM-06: Test Suite `Grid-7`, Runner NVMe Isolato e Governance (`v1.0.0-Generation`)

## 1. Perimetro Integrita e Baseline Schema `v2` (`DOM-06`)

Il dominio `DOM-06` presidia integrita anti-manomissione, suite `Grid-7` Zero-Mock, sharding NVMe e governance CI (`NK-GEN-5.0.1-OPT-MERGED`).
I conteggi correnti di test, copertura e timing risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json) ed [oracle_lock.json](../../nk_tracking/oracle_lock.json).

| ID | Asset Reale (`NK_Hub`) | Percorso Canonico | Funzione Operativa |
| :--- | :--- | :--- | :--- |
| `G-01` | Baseline Ratchet SSOT | [quality_baseline.json](../../nk_tracking/quality_baseline.json) | Schema `v2` con `14` metriche (`161` test, `14.54s`) |
| `G-02` | Quadruplo Sigillo SHA-256 | [oracle_lock.json](../../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../../nk_tracking/governance_lock.json), [tensor_rsi_lock.json](../../nk_tracking/tensor_rsi_lock.json) | Protegge `tests/` (`441`), `oracle_holdout/` (`2`), `scripts/` (`354`) e `tensor_rsi/` (`2`) |
| `G-03` | Suite Chiusa `Grid-7` | [test_grid_manifest.json](../configs/tensor_rsi/test_grid_manifest.json), `tests/test_g*.py` | `7` griglie (`18` file, `161` test, `70/70` contratti) |
| `G-04` | Eval Set e Holdout Reali | `tests/evals/skill_golden_eval_set.json`, `nk_tracking/oracle_holdout/` | Verifica `11` skill (`retry_caps [0, 0, 0]`), `tasks_tas_v2.json` e `tas_behavioral_v2.json` |
| `G-05` | Sharding NVMe Parallelo | `scripts/_internal/nk_common/isolated_test_runner.py`, `pytest_parallel.py` | Mirror `%TEMP%` con `4` worker NVMe default e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `G-06` | Workflow CI e Config | `.github/workflows/ci.yml`, `pytest.ini`, `scripts/platform_runner.py` | Budget CI `<= 45.0s / <= 120.0s` (floor `>= 55.0% / 45.0%`); ratchet locale `<= 8.0s / <= 28.0s` (`66.72% / 49.82% / 61.86%`) |

## 2. Architettura `Grid-7`, Mutazione e Sharding NVMe (`4` Worker)

La guardia `[RULE-WIN32-ISOLATED-PYTEST]` vieta ogni esecuzione diretta di `pytest` su Google Drive FS (`G:\`).

1. **Topologia `7` Griglie (`G0..G6`):** `test_grid_manifest.json` mappa `18` file e `70/70` contratti. La distribuzione resta `<= 29/30` (`G0:29 G1:25 G2:21 G3:27 G4:18 G5:21 G6:20`).
2. **Piramide e `[FAST-GUARD]`:** `pytest.ini` separa `fast`, `integration` e `stress` su `161` test (`133` `-m fast` in `5.75s`). `tests/conftest.py` blocca sottoprocessi e `time.sleep > 0.05s` durante `-m fast`.
3. **Indurimento Mutazione (`5/5` Target):** `NK-GEN-5.0.1-OPT-MERGED` uccide `16/16` mutanti su `quality_diff_checker.py`, `profiles.py` e `value_matrix.py`. Uccide `grid_tia.py` L181/L224 e verifica `pytest_parallel.py` (`7/7` async + spy L46), escludendo `pareto_gate.py:203`.
4. **Selettore AST `grid_tia.py`:** `scripts/test_grid_selector.py` e `grid_tia.py` usano cache AST single-parse deterministica.
5. **Mirror NVMe e `4` Worker Default:** `isolated_test_runner.py`, `pytest_parallel.py` e `benchmark_runner.py` usano `NK_PYTEST_WORKERS=4` su `%TEMP%`.
6. **Processi Detached e Lock:** `WIN32_DETACHED_FLAGS` isola i worker da `conhost.exe`. `PIDFileLock` evita deadlock su file condivisi.

## 3. Quality Baseline Manager, Quadruplo Lock e Governance CI

| ID | Modulo Python (`scripts/`) | Funzione Critica |
| :--- | :--- | :--- |
| `Q-01` | `scripts/quality_baseline_manager.py` | Schema `v2` (`161` test, `14.54s <= 28.0s`), `strip_staging_rel_parts` lane-aware e `--check-only` RO |
| `Q-02` | `scripts/nk_transcript_tools.py` | Esegue `lint-ste100 --strict`, grounding e verifica quadruplo `oracle-lock` EOL-tollerante |
| `Q-03` | `scripts/preflight_health_check.py` | Controlla allineamento dinamico `nk_common.catalog`, SemVer, baseline e `4` lock |
| `Q-04` | `scripts/nk_registry_indexer.py` | Emette `--verify` sulle `5` aree `DOM-01..05` e `7` shard JSON |

1. **Ratchet Fail-Closed:** `--check-only` vieta scritture; `guards_ratchet.py` rifiuta valori booleani, `None` o `NaN`. `--allow-ratchet-down` esige `--reason` esplicito.
2. **Quadruplo Sigillo SHA-256:** `oracle_lock.json` blocca `tests/` (`441` file) e `governance_lock.json` blocca `scripts/` (`354` file). `oracle_lock_holdout.json` (`2` file) e `tensor_rsi_lock.json` (`2` file) completano i sigilli.
3. **Metriche Live (`NK-GEN-5.0.1-OPT-MERGED`):** La suite registra `161/161 PASS` (`100.0%`), `14.54s` (`19.57s` coverage) e `5.75s` fast. La copertura raggiunge `67.72%` statement, `50.82%` true_branch (`+2.36%` vs `48.46%`) e `62.86%` combined.
4. **Riferimenti:** [DOM-06.json](../shards/DOM-06.json), [PATCH_NOTES.md](../PATCH_NOTES.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
