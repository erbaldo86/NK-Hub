# DOM-06: Test Suite `Grid-7`, Runner NVMe Isolato e Governance (`v1.0.0-Generation`)

## 1. Perimetro Integrità e Baseline Schema `v4.2` (`DOM-06`)

Il dominio `DOM-06` presidia integrità EX-06, `Grid-7` Anti-Goodhart, sharding NVMe su `C:\Antigravity\` e governance CI (`1.0.0-Generation`, `ADR-0007..ADR-0025`).
La baseline Schema `v4.2` (`floor >= 874`, live `894` test certificati, `38.44s` non-cov / `47.34s` cov `<= 60.0s`, `92.90%` stmt, `86.54%` true_branch, `91.05%` combined, `monkeypatch_density <= 0.50`) risiede in [quality_baseline.json](../../nk_tracking/quality_baseline.json).

| ID | Asset Reale (`NK_Hub`) | Percorso Canonico | Funzione Operativa |
| :--- | :--- | :--- | :--- |
| `G-01` | Baseline Ratchet SSOT | [quality_baseline.json](../../nk_tracking/quality_baseline.json) | Schema `v4.2` (`hub_lean [120..1050]`, `<= 60.0s`, `external_app [1..100000]`) |
| `G-02` | `3` Sigilli SHA-256 + EX-06 | [oracle_lock.json](../../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../../nk_tracking/governance_lock.json) | Protegge `tests/`, `oracle_holdout/` e `scripts/` + `hooks.json` (`gov-manifest-v2` + `gov-seal-v1`) |
| `G-03` | Suite Chiusa `Grid-7` | [test_grid_manifest.json](../configs/tensor_rsi/test_grid_manifest.json), `tests/test_*.py` | `7` griglie `G0..G6` (`7/7` cap `T2`, `57` file `.py`, `894` test, `95/95` contratti) |
| `G-04` | Eval Set e Holdout Reali | `tests/evals/skill_golden_eval_set.json`, `nk_tracking/oracle_holdout/` | Verifica `6` skill (`retry_caps [0, 0, 0]`), `tasks_tas_v2.json` e `tas_behavioral_v2.json` |
| `G-05` | Sharding NVMe Parallelo | `scripts/_internal/nk_common/isolated_test_runner.py`, `nvme_base_cache.py`, `pytest_parallel.py` | Mirror `%TEMP%` con CoW hardlink NTFS (`worker_budget <= 12`) e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `G-06` | Workflow CI & `.gitignore` | [ci.yml](../../.github/workflows/ci.yml), `pytest.ini`, [`.gitignore`](../../.gitignore) | CI cross-OS (`== 9` tool, `clean-room-install`, zero `prev_dur`), esclude `nk_diagnostics/` |

## 2. Architettura `Grid-7` (`7/7` Cap `T2` su `95` Contratti) e Sharding NVMe

La guardia `[RULE-WIN32-ISOLATED-PYTEST]` impone l'esecuzione di `pytest` su mirror isolato NVMe tramite `platform_runner.py --pytest-isolated`.

1. **Topologia `7` Griglie (`7/7` Cap `T2`):** `test_grid_manifest.json` mappa `57` file `.py` (`52` moduli, `894` test in `[120..1050]`: `G0:137 G1:148 G2:139 G3:112 G4:124 G5:115 G6:119`) e `95/95` contratti (`38.44s` non-cov / `47.34s` cov `<= 60.0s`).
2. **Piramide e `[FAST-GUARD]`:** `pytest.ini` separa `fast`, `integration` e `stress`. `tests/conftest.py` blocca sottoprocessi e `time.sleep > 0.05s` durante `-m fast`.
3. **Hardening `value_matrix` e Firma Report:** `value_matrix.py` avvia `t_mut0` post-pool e blocca `PASS` su `0` mutanti. `command_ledger.py` firma i report `dast`, `sast`, `cov` e `mut`.
4. **Selettore AST `grid_tia.py`:** `scripts/platform_runner.py --grid-select` e `grid_tia.py` usano cache AST single-parse deterministica.
5. **Mirror NVMe, `nvme_base_cache` e DAST Sharded:** Su NTFS `C:\Antigravity\`, `nvme_base_cache.py` sfrutta hardlink CoW nativi eliminando latenze cloud FS.
6. **Processi Detached e Lock:** `WIN32_DETACHED_FLAGS` isola i worker da `conhost.exe`. `PIDFileLock` evita deadlock su file condivisi.

## 3. Quality Baseline Manager, Lock SHA-256 e Governance CI

| ID | Modulo Python (`scripts/`) | Funzione Critica |
| :--- | :--- | :--- |
| `Q-01` | `scripts/quality_baseline_manager.py` | Schema `v4.2` (`check --check-only` RO, `<= 60.0s`), `profile_bounds.py`, `ratchet_core.py` su [quality_baseline.json](../../nk_tracking/quality_baseline.json) |
| `Q-02` | `scripts/nk_transcript_tools.py` | Esegue `lint-ste100 --strict`, grounding e `oracle-lock` (`verify` / `freeze` / `seal-local`) |
| `Q-03` | `scripts/nk_session_bootstrap.py` | Esegue `--preflight check|gc-drain`, parità `nk_common.catalog`, `--template` e `3` lock |
| `Q-04` | `scripts/nk_session_handoff.py` | Emette `--sync-registry`, `--verify-registry` e `--build-release-zip` |

1. **Ratchet Fail-Closed:** `check --check-only` vieta scritture; `--update` blocca sotto `threshold_min`; `ratchet_helpers.py` rifiuta booleani, `None`, `NaN` o `monkeypatch_density > 0.50`.
2. **Triplo Sigillo SHA-256 + EX-06:** `oracle_lock.json` (`oracle_policy.py`), `oracle_lock_holdout.json` (`oracle_holdout`) e `governance_lock.json` (`gov-seal-v1`).
3. **Suite Bilanciata (`Grid-7` Schema `v4.2`):** `Grid-7` copre `894` test (`[120..1050]`, `<= 60.0s`) e `95/95` contratti (`7/7` cap `T2`). I floor ufficiali risiedono in [quality_baseline.json](../../nk_tracking/quality_baseline.json).
4. **Riferimenti:** [DOM-06.json](../shards/DOM-06.json), [PATCH_NOTES.md](../PATCH_NOTES.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
