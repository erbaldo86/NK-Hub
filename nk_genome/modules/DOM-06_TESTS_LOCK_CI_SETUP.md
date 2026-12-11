# DOM-06: Test Suite `Grid-7`, Runner NVMe Isolato e Governance (`v1.0.0-Generation`)

## 1. Perimetro Integrità e Baseline Schema `v3` (`DOM-06`)

Il dominio `DOM-06` presidia integrità anti-manomissione, `Grid-7` Zero-Mock, sharding NVMe su `C:\Antigravity\` e governance CI (`v10.0-Sovereign-Lean`, `ADR-0002`).
I conteggi live di test (`909`), copertura (`92.16%` stmt, `85.43%` true branch) e timing restano nei file SSOT. Vedi [quality_baseline.json](../../nk_tracking/quality_baseline.json) ed [oracle_lock.json](../../nk_tracking/oracle_lock.json).

| ID | Asset Reale (`NK_Hub`) | Percorso Canonico | Funzione Operativa |
| :--- | :--- | :--- | :--- |
| `G-01` | Baseline Ratchet SSOT | [quality_baseline.json](../../nk_tracking/quality_baseline.json) | Schema `v3` con ratchet bounded (`GRID_GOLDEN_FLOOR=35`, `MIN_GOLDEN_TESTS_FLOOR=93`) |
| `G-02` | `3` Sigilli SHA-256 | [oracle_lock.json](../../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../../nk_tracking/governance_lock.json) | Protegge `tests/`, `oracle_holdout/`, `scripts/`, `.agents/` e `nk_genome/` |
| `G-03` | Suite Chiusa `Grid-7` | [test_grid_manifest.json](../configs/tensor_rsi/test_grid_manifest.json), `tests/test_*.py` | `7` griglie `G0..G6` (`7/7 GREEN`, `31` file `.py`, `909` test, `95/95` contratti) |
| `G-04` | Eval Set e Holdout Reali | `tests/evals/skill_golden_eval_set.json`, `nk_tracking/oracle_holdout/` | Verifica `6` skill (`retry_caps [0, 0, 0]`), `tasks_tas_v2.json` e `tas_behavioral_v2.json` |
| `G-05` | Sharding NVMe Parallelo | `scripts/_internal/nk_common/isolated_test_runner.py`, `nvme_base_cache.py`, `pytest_parallel.py` | Mirror `%TEMP%` con CoW hardlink NTFS (`worker_budget <= 12`) e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `G-06` | Workflow CI & `.gitignore` | [ci.yml](../../.github/workflows/ci.yml), `pytest.ini`, [`.gitignore`](../../.gitignore) | CI cross-OS (`== 9` tool, floor `>= 86.0% / >= 82.0%`), esclude `nk_diagnostics/` |

## 2. Architettura `Grid-7` (`7/7 GREEN` su `95` Contratti) e Sharding NVMe

La guardia `[RULE-WIN32-ISOLATED-PYTEST]` impone l'esecuzione di `pytest` su mirror isolato NVMe tramite `platform_runner.py --pytest-isolated`.

1. **Topologia `7` Griglie (`7/7 GREEN`):** `test_grid_manifest.json` mappa `31` file `.py` (`909` test) e `95/95` contratti (`<= 28.0s` NVMe) con stato `7/7 GREEN`.
2. **Piramide e `[FAST-GUARD]`:** `pytest.ini` separa `fast`, `integration` e `stress`. `tests/conftest.py` blocca sottoprocessi e `time.sleep > 0.05s` durante `-m fast`.
3. **Hardening `value_matrix` e Firma Report:** `value_matrix.py` avvia `t_mut0` post-pool e blocca `PASS` su `0` mutanti. `report_signing.py` firma i report `dast`, `sast`, `cov` e `mut`.
4. **Selettore AST `grid_tia.py`:** `scripts/platform_runner.py --grid-select` e `grid_tia.py` usano cache AST single-parse deterministica.
5. **Mirror NVMe, `nvme_base_cache` e DAST Sharded:** Su NTFS `C:\Antigravity\`, `nvme_base_cache.py` sfrutta hardlink CoW nativi eliminando latenze cloud FS.
6. **Processi Detached e Lock:** `WIN32_DETACHED_FLAGS` isola i worker da `conhost.exe`. `PIDFileLock` evita deadlock su file condivisi.

## 3. Quality Baseline Manager, Lock SHA-256 e Governance CI

| ID | Modulo Python (`scripts/`) | Funzione Critica |
| :--- | :--- | :--- |
| `Q-01` | `scripts/quality_baseline_manager.py` | Schema `v3` (`check --check-only` RO, `<= 28.0s`), `ratchet_core.py`, `ratchet_helpers.py` su [quality_baseline.json](../../nk_tracking/quality_baseline.json) |
| `Q-02` | `scripts/nk_transcript_tools.py` | Esegue `lint-ste100 --strict`, grounding e verifica `oracle-lock` EOL-tollerante |
| `Q-03` | `scripts/nk_session_bootstrap.py` | Esegue `--preflight`, controlla allineamento dinamico `nk_common.catalog`, SemVer, baseline e `3` lock |
| `Q-04` | `scripts/nk_session_handoff.py` | Emette `--sync-registry`, `--sync-staging` e `--verify-registry` sui `7` shard JSON |

1. **Ratchet Fail-Closed:** `check --check-only` vieta scritture; `--update` blocca sotto `threshold_min`; `guards_ratchet.py` rifiuta booleani, `None` o `NaN`.
2. **Triplo Sigillo SHA-256:** `oracle_lock.json`, `oracle_lock_holdout.json` e `governance_lock.json` vengono riallineati via `lock_refreeze.py`.
3. **Suite Bilanciata (`Grid-7`):** `Grid-7` copre `909` test e `95/95` contratti (`7/7 GREEN`). I dati live risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).
4. **Riferimenti:** [DOM-06.json](../shards/DOM-06.json), [PATCH_NOTES.md](../PATCH_NOTES.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
