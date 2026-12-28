# DOM-06: Test Suite, Lock, CodeShape CI e Baseline Schema `5.0` (`1.0.0-Generation`)

## 1. Perimetro Integrita e Baseline Schema `5.0` (`DOM-06`)

Il dominio `DOM-06` presidia sigilli EX-06, baseline Schema `5.0`, gate `NK-CodeShape-v4.0`, suite modulare per dominio e CI cross-OS (`ADR-0064..0068`).
La baseline [quality_baseline.json](../../nk_tracking/quality_baseline.json) richiede `100%` pass, `0` SAST critici e Diff-Coverage `>= 80%` linea / `>= 75%` branch.

| ID | Asset Reale (`NK_Hub`) | Percorso Canonico | Funzione Operativa |
| :--- | :--- | :--- | :--- |
| `G-01` | Baseline Ratchet SSOT | [quality_baseline.json](../../nk_tracking/quality_baseline.json) | Schema `5.0` (`hub_lean`, Diff-Coverage `80%/75%`, pass `100%`) |
| `G-02` | Ratchet Strutturale | [arch_baseline.json](../../nk_tracking/arch_baseline.json) | `nk-code-shape-v4.0` (`control-plane`, blocca crescita oltre baseline o `750` righe) |
| `G-03` | `3` Sigilli SHA-256 + EX-06 | [oracle_lock.json](../../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../../nk_tracking/governance_lock.json) | `oracle_lock.json` `pinned_subset` su test P0/core; `governance_lock.json` (`33` extra file) |
| `G-04` | Manifest Test & Suite | [test_grid_manifest.json](../configs/tensor_rsi/test_grid_manifest.json), `tests/test_*.py` | `89` file `test_*.py` top-level modulari per dominio (`<= 750` righe / `<= 42` KB) |
| `G-05` | Eval Set e Holdout | `tests/evals/skill_golden_eval_set.json`, `nk_tracking/oracle_holdout/` | Verifica invarianti `6` skill, `tasks_tas_v2.json` e `tas_behavioral_v2.json` |
| `G-06` | Workflow CI & `.gitignore` | [ci.yml](../../.github/workflows/ci.yml), `pytest.ini`, [`.gitignore`](../../.gitignore) | `ruff check`, `code_shape.py --check`, `clean-room-install` e test diretti |

## 2. Esecuzione Test Locale e Anti-Golfing

1. **Test Diretti su NTFS Locale:** come da `win32_io_and_testing.md`, esegui `python -B -u -m pytest -q --tb=short --no-header --maxfail=3`. Usa `platform_runner.py --pytest-isolated` solo per mount cloud o CLI esterne.
2. **Test Modulari (`ADR-0064`):** `<= 750` righe / `<= 42` KB su `control-plane`; banda `Test` `400/600` `SLOC_fmt` / `<= 44` KB su `app-repo`. Vieta nomi append-only `test_w[0-9]*`, `test_ws*`, `test_round*`.
3. **Gate CI Pre-Round (`ADR-2`):** `ruff check --config ruff.toml` (zero nuovi `per-file-ignores`), `ruff format --check --line-length 100`, `scripts/_internal/nk_common/code_shape.py --check`, `nk_session_handoff.py --verify-registry` e `adr_engine.py --verify --check-invariants`.
4. **Preset Ruff:** [ruff_nk_v3.toml](../configs/presets/ruff_nk_v3.toml) adotta `target-version = "py312"`, esteso da [ruff.toml](../../ruff.toml).

## 3. Moduli di Verifica, Lock e Installer

| ID | Modulo Python (`scripts/`) | Funzione Critica |
| :--- | :--- | :--- |
| `Q-01` | `scripts/quality_baseline_manager.py` | Gestisce Schema `5.0` (`--check-only` RO, Diff-Coverage `80%/75%`) su [quality_baseline.json](../../nk_tracking/quality_baseline.json) |
| `Q-02` | `scripts/_internal/nk_common/code_shape.py` | Esegue `--check` contro [arch_baseline.json](../../nk_tracking/arch_baseline.json) e [code_shape_policy.json](../configs/code_shape_policy.json) |
| `Q-03` | `scripts/nk_transcript_tools.py` | Esegue `lint-ste100 --strict`, grounding e `oracle-lock` (`verify`, `freeze`, `seal-local`) |
| `Q-04` | `scripts/nk_session_bootstrap.py` | Esegue `--preflight check` e `gc-drain`, parita SSOT e verifica lock |
| `Q-05` | `scripts/nk_session_handoff.py` | Emette `--sync-registry`, `--verify-registry` e `--build-release-zip` |

1. **Installer Cross-OS:** `nk_docs_and_setup/install.ps1` e `install.sh` (LF-only, check `command -v ruff` PEP 668) sincronizzano `../.agents/workflows/validate.md` e `../.agents/rules/code_shape_and_hygiene.md` ed eseguono `code_shape.py --check`.
2. **Riferimenti:** [DOM-06.json](../shards/DOM-06.json), [PATCH_NOTES.md](../PATCH_NOTES.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
