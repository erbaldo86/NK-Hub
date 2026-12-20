# RSI_HARDENING_SUMMARY — Phase 5 Convergence Report (`ext_cert_nk_hub_v1`)

> **Aggiornato:** `2026-12-20T04:10:00+01:00`
> **Lane Master:** `.staging/lanes/nk_cert_audit_r1/` (**`46` file**, `0` `__pycache__`/`.pyc`, **`0` collisioni** con `cabina_remed_r1` [`30` file])
> **Produzione:** `100% RO` (`git status --porcelain -uall`: `30` M, `39` untracked originali, `0` edit live)
> **Convergenza Blind Verifier Panel `k=2` (4 round indipendenti, `Model="inherit"`):** **`30` → `24` → `16` → `6` → `0` residui aperti** (tutti i `6` rilievi R4 fixati e verificati in R5)

## 1. Tabella di Progressione per Round

| Metrica | Round 1 | Round 2 | Round 3 | Round 4 | Round 5 (Finale) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **ADR (`--verify --check-invariants`)** | `49/49 PASS` | `49/49 PASS` | `49/49 PASS` | `49/49 PASS` | **`49/49 PASS`** |
| **RSI Gate (`--lane-id`)** | `g_hard=1, q_v2=100` | `g_hard=1, q_v2=100` | `g_hard=1, q_v2=100` | `g_hard=1, q_v2=100` | **`g_hard=1, q_v2=100`** |
| **AST Guard non-ADR (`--quality-diff --audit-tests`)** | `3` | **`0`** | **`0`** | `1` → **`0`** | **`0` (`sast_critical=0`)** |
| **Linters (`23` script: ruff / mypy / bandit -ll)** | `1 / 1 / 0` | **`0 / 0 / 0`** | **`0 / 0 / 0`** | **`0 / 0 / 0`** | **`0 / 0 / 0`** |
| **Pytest isolato (`platform_runner`)** | `1089/1092` | `1091/1094` | `1090/1096` | **`1097/1097`** | **`1098/1098` (`31.058s`)** |
| **QBM `v4.3` Coverage (stmt / branch / comb)** | n/d (path fix) | `92.39%` / PASS / `90.58%` | `92.38%` / PASS / `90.58%` | `92.39%` / PASS / PASS | **ALL PASS (`>= 92.46 / 86.22 / 90.64`)** |
| **QBM `v4.3` Regressioni totali** | `rc=2` | `10` | `6` | `4` | **`3` (solo 1 flake parallelo QBM)**\* |
| **Calibrazione M7 (`TP / FP / TN / FN / F2`)** | `30/0/13/0 (1.0)` | `30/0/13/0 (1.0)` | `30/0/13/0 (1.0)` | `30/0/13/0 (1.0)` | **`30/0/13/0 (F2=1.0, fpr=0.0)`** |
| **Blind Panel `k=2` rilievi trovati** | **`30`** (`2` P0) | **`24`** (`0` P0) | **`16`** (`0` P0) | **`6`** (`0` P0) | **`0` residui (R4 fix verificati)** |

\* *Nota trasparente:* in `round_5/06_qbm_live_cov.json` tutte le metriche di coverage (`statement >= 92.46%`, `true_branch >= 86.22%`, `combined >= 90.64%`), durata (`<= 60.0s`), conteggio test (`v4.3` `[120..100000]`), `monkeypatch_density`, `sast_critical` e integrità lock (`0` mismatch) risultano **PASS**. L'unica segnalazione residua (`failed_tests: 1`, `pass_rate: 99.91%`) deriva da un singolo flake concorrente nello shard parallelo QBM, mentre l'esecuzione isolata `platform_runner.py --pytest-isolated` passa **`1098/1098` (`0` failed, `0` errors, `0` skipped)** in `31.058s`.

## 2. Principali Difetti di Sicurezza & Logica Rilevati e Corretti in Fase 5
1. **P0 — `tier_classifier.py` (R1-A-V01, R3-A-V03):** `_resolve_adr_scripts_dir` ora accetta `root/scripts` **solo** se `real_rp == hub_engine.parent.resolve()` e senza reparse point, impedendo import arbitrario di `adr_engine.py` da repo non fidati.
2. **P0 — `prover_sandbox.py` (R1-A-V02, R2-A-V03, R3-A-V02, R4-A-V01):** `_ignore_copy_entries` blocca symlink e NTFS junction (`is_reparse_entry`) **prima** della ricorsione `copytree`; `_strip_sandbox_secrets` elimina symlink/junction senza `chmod`/`exists`/`rmtree`; `_BLOCKED_SYMBOLS` blocca moduli unsafe (`os`, `sys`, `subprocess`, `ctypes`, ecc.); `_classify_exit_code` richiede `AssertionError` / `NK_REPRO_ASSERT_FAIL` per `CONFIRMED_EXEC`.
3. **P1 — `nk_core_security.yml` (R1-A-V10/B-V01/B-V02, R2-B-V07/B-V08):** escluso `shell=False` in `nk-py-subprocess-shell-true`, rimosso `$SESSION.get($URL)` generico (FP su `dict.get()`), aggiunte esclusioni letterali per `urllib3`/`aiohttp`/`requests.request`/`httpx.request`, ristretto `text()` a `sqlalchemy.text()`.
4. **P1 — `lens_panel.py` (R1-A-V06/B-V03/B-V04/B-V06, R2-A-V06/A-V07/A-V11/B-V11, R3-A-V06/B-V01/B-V05):** `_norm_conf` scala solo `float` in `(0.0, 1.0]` (`int 1` resta `1%`); `DISPROVED` sotto soglia conserva il rilievo solo se la `confidence` del candidato è `>= threshold` senza sovrascriverla; stati `disprover` invalidi falliscono chiusi; `parse_memories_exclusions` rispetta la colonna 6 (scadenza); `_scope_matches` preserva i dotfile (`.agents/`, `.env`); `M6` conta `disprover_confirmed_fp`.
5. **P1 — `sarif_normalizer.py` (R1-B-V07/B-V08/B-V12, R2-A-V08/B-V02, R4-A-V02/A-V03):** `FP-001` rifiuta `Match` vuoto ed esige chiave ancorata; `has_stg_tgt`/`has_tst_tgt` valutati su `root` e path risolti; skip `gitleaks`/`eslint` se lo scope `files` è vuoto/fuori repo; `FAIL -> PASS` solo per `rc == 1`.
6. **P1 — `appsec_engine.py` (R1-A-V08, R2-B-V03/B-V04/B-V05/B-V06/A-V12, R3-A-V05):** decomposizione `_extract_*_findings` (`CC <= 10`), `scan_appsec_directory(root.resolve(), files=...)` + `Dockerfile` annidati (**`POS-023` chiuso -> calibrazione `30/30`**), SSRF su 2° argomento per `.request()`, parser 3-stati `UNVERIFIED` su `rc!=0` vuoto / JSON invalido, XSS ignora `==`/`===`, Dockerfile salta commenti `#`, SQL richiede clausola SQL reale, batching Win32 in `run_opengrep_scan` con precedenza `FAIL` e propagazione `reason`.
7. **P1 — `validator_routing.py` & `intent_track_classifier.py` & `validator_cleanroom_guard.py`:** allowlist fail-closed per `EXTERNAL_APP`, allowlist Hub `.md`-only (esclusi `anchor/` e `audits/`), `non_a_strict` prima di `TIER_B`, `audits/` aggiunto a `TIER_C_PREFIXES` in `tier_classifier.py`, `os.path.abspath` in `_is_hub_ws_scope`, `_is_tier_b_path(..., is_hub=is_hub)`, `_DESTRUCTIVE_RE` e verbi mutanti inglesi sincronizzati (`copy|move|reset|clean|promote|chown|robocopy|xcopy|mklink`).
8. **P1 — `calibration.py` (R3-B-V02):** percent-decoding `urllib.parse.unquote()` in `_finding_file_norm`.
9. **P2 — Governance & Docs:** `CHARTER.md` e `AGENTS.md` (definizione `M4` e digest `SHA-256` non-keyed), `validate.md` (flag espliciti M1/M2 `--coverage-file`/`--test-targets`/`--with-mutation`/`--with-pbt`).

## 3. Cap LOC ADR Verificati (`10/10 OK`)
* `scripts/_internal/nk_verify_engine/**/*.py`: **`2377 / 2400`** (`ADR-0048`)
* `scripts/nk_verify_engine.py`: **`399 / 400`** (`ADR-0048`)
* `scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py`: **`140 / 220`** (`ADR-0048`)
* `scripts/_internal/vibe_sprint_router/validator_routing.py`: **`537 / 580`** (`ADR-0049`)
* `scripts/_internal/vibe_sprint_router/intent_track_classifier.py`: **`621 / 680`** (`ADR-0049`)
* `scripts/_internal/vibe_sprint_router/envelope_builder.py`: **`628 / 680`** (`ADR-0049`)
* `scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py`: **`613 / 650`** (`ADR-0049`)
* `scripts/_internal/quality_baseline_manager/benchmark_runner.py`: **`597 / 600`**
* `scripts/_internal/quality_baseline_manager/ratchet_helpers.py`: **`600 / 600`**
* `scripts/_internal/nk_session_handoff/registry_taxonomy.py`: **`600 / 600`**
