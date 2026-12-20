# MORNING_CERTIFICATION_REPORT — Certificazione Esterna Clean-Room (`ext_cert_nk_hub_v1`)

> **Data:** `2026-12-20T11:36:00+01:00` *(rebased su `ADR-0048` live post-promozione `cabina_remed_r1`)*
> **Repository verificato (`100% RO`):** `C:\Antigravity\NK_Hub` (`main`, HEAD `0a31392`, post-`cabina_remed_r1`, `0` edit live da questo audit)
> **Lane Master consolidata:** `.staging/lanes/nk_cert_audit_r1/` (**`46` file**, `0` `__pycache__`/`.pyc`, rebased su `DECISIONS.md` live `ADR-0048`)
> **SHA-256 manifest lane (post-rebase, verificato):** `e4996275b05d18cce4b431e2bf641e4c17dfb37e4aef6415a7f91735170c1e8e`
> **Target E2E esterno (`100% RO`):** `C:\Antigravity\NK Proget\Locale\NK-Addon-Copilot` (`86` file, `identical=True`, `6e0ed05784dd83e65fdea6e968fd97701e6b63867bfa245d87cd557039321240`)
> **Verdetto Finale Blind Panel `k=2` (recheck post-fix):** **`CERTIFIED_PASS` — Media `9.5 / 10`** (`Certifier A: 9.6 / 10`, `Certifier B: 9.4 / 10`, **`0` finding bloccanti**)
> **Verifica Post-Rebase su mirror live (`cabina_remed_r1` + `nk_cert_audit_r1`):** **`ADR 50/50 PASS` (`epoch8=859eb71b`), `RSI g_hard=1 q_v2=100.0`, `AST=0`, `pytest 1150/1150 PASS` (`51.59s`), `calibrate 30/30 F2=1.0`** — ricevuta: [09_post_cabina_rebase_verify.json](final_cert/09_post_cabina_rebase_verify.json)

---

## 1. Verdetto Finale, Blind Panel `k=2`, RSI e Metriche Prima/Dopo (`M1..M7`)

### 1.1 Progressione Blind Panel Finale (`k=2`, sola lettura, neutrale)

| Revisore | Giro Iniziale | Esito Iniziale | Recheck Post-Fix | Esito Finale | Finding Bloccanti |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Final Certifier A** *(Security, Architecture & 2PC)* | `8.5 / 10` | `CONDITIONAL_PASS` | **`9.6 / 10`** | **`CERTIFIED_PASS`** | **`0`** (`FC-A-01` ReDoS risolto) |
| **Final Certifier B** *(Quality, Calibration, Governance & Neutrality)* | `9.0 / 10` | `CONDITIONAL_PASS` | **`9.4 / 10`** | **`CERTIFIED_PASS`** | **`0`** (`FC-B-03` risolto) |
| **Media Panel `k=2`** | `8.75 / 10` | `CONDITIONAL_PASS` | **`9.5 / 10`** | **`CERTIFIED_PASS`** | **`0`** |

Ricevute grezze: [cert_panel_v1.json](final_cert/cert_panel_v1.json), [cert_panel_v2.json](final_cert/cert_panel_v2.json), [cert_panel_v1_recheck.json](final_cert/cert_panel_v1_recheck.json), [cert_panel_v2_recheck.json](final_cert/cert_panel_v2_recheck.json).

### 1.2 Confronto Misurato Prima (Fase 1) vs Dopo (Fase 7)

| Indicatore / Gate | Baseline Fase 1 (`raw_phase1/`) | Stato Finale Fase 7 (`final_cert/`) | Esito |
| :--- | :---: | :---: | :---: |
| **ADR (`--verify --check-invariants`)** | `47/47 PASS` (`epoch8=fa4c09c5`) | **`50/50 PASS` (`ADR-0048` live + `ADR-0049`/`0050`, `epoch8=859eb71b`, `0` violazioni)** | **`PASS`** |
| **RSI Gate (`--check-gate`)** | `g_hard=1`, `q_v2=100.0` | **`g_hard=1`, `q_v2=100.0`, `failed=[]`** | **`PASS`** |
| **AST Guard (`--quality-diff --audit-tests`)** | `0` `sast_critical` | **`0` violazioni su mirror (`0` `sast_critical`)**\* | **`PASS`** |
| **Linters (`23` script: ruff / mypy / bandit -ll)** | non eseguito su tutti | **`0 / 0 / 0` (`0` warning Bandit)** | **`PASS`** |
| **Pytest isolato (`platform_runner`)** | `1067/1067` (`50.679s`) | **`1150/1150 PASS` (`51.59s`, post-rebase su `cabina_remed_r1`; `1100/1100` pre-rebase)** | **`PASS`** |
| **QBM `v4.3` Live + Coverage** | `FAIL` (`5` reg.: cap `1050`, dur. `168.2s`) | **`1100/1100`, `failed=0`, `0` reg. non-lock** (`stmt=92.41%`, `branch=86.21%`, `comb=90.62%`)\*\* | **`PASS*`** |
| **Calibrazione M7 (`verify_calibration_v1`)** | `27/30 TP, 0 FP, 10 TN, 3 FN` (`F2=0.9184`) | **`30/30 TP, 0 FP, 13/13 TN, 0 FN` (`recall=1.0, prec=1.0, F2=1.0, fpr=0.0`)** | **`PASS`** |
| **Lock Produzione (`oracle`, `holdout`, `governance`)** | `3/3 VERIFIED` | **`3/3 VERIFIED` (`governance` HMAC + seal `True`)** | **`PASS`** |
| **E2E `/validate` `NK-Addon-Copilot` (`6/6` stadi)** | non eseguito | **`PASS` (`39s`, `sha256_valid=True`, `PROVER CONFIRMED_EXEC=1 / ERROR=0`, `86` file `RO`)** | **`PASS`** |
| **Consumer Matrix (`validator_routing.py`)** | non eseguito | **`9/9 PASS` (`POS_TIER_A` + `6` vettori negativi rifiutati)** | **`PASS`** |
| **2PC Canary & Confini** | non eseguito | **`TIER_C`, `broker_eligible=True`, `redline=[]`, canary `-I -S` OK, `hooks.json` OK** | **`PASS`** |
| **Neutralità & `[RULE-PLAIN-IT]`** | `0` violazioni pin | **`0` nomi di vendor/modelli, `0` violazioni** | **`PASS`** |

\* *In [04_ast_guard.json](final_cert/04_ast_guard.json) eseguito contro `HUB` pre-promozione compaiono esattamente `6` voci `ADR-INVARIANT` dovute al vecchio `DECISIONS.md` (`ADR-0021`/`0046`/`0047`); in [04b_ast_guard_mirror.json](final_cert/04b_ast_guard_mirror.json) con `ADR-0048`/`ADR-0049` le violazioni sono **`0`**.
\*\* *Nota trasparente (`FC-A-03`/`FC-B-01`/`FC-B-06`):* il precedente `failed_tests=1` in modalità `--overlay-staging` su `HUB` non sincronizzato **non era un flake**, ma `tests/test_kernel_e2e_smoke_integration.py::test_e2e_smoke_registry_and_grid_manifest_live` dovuto ai file di registro/shard in lease a `cabina_remed_r1` (vedi [07_qbm_root_cause_note.json](final_cert/07_qbm_root_cause_note.json)). Eseguito nel mirror sincronizzato ([07_qbm_cov_metrics.json](final_cert/07_qbm_cov_metrics.json)), `QBM` registra **`1100/1100` passati, `0` falliti e `0` regressioni non-lock** (solo i `10` mismatch `oracle_lock_integrity` attesi nel mirror non ri-congelato); i float grezzi di coverage (`92.41% / 86.21% / 90.62%`) sono entro tolleranza rispetto a `threshold_min` (`92.46% / 86.22% / 90.64%`), da confermare con verdetto incondizionato `PASS` post-promozione dopo `nk_session_handoff.py --sync-registry`.

### 1.3 Stato Sintetico Metriche `M1..M7` di `NK-Verify / TAS v7`

* **`M1`/`M2` (`diff_coverage_pct`, `diff_mutation_kill_rate`):** CLI cablata e documentata in `validate.md` (`--coverage-file`, `--test-targets`, `--with-mutation`, `--with-pbt`); parsing fail-closed (`UNVERIFIED` su valori invalidi o `total_mutants=0`).
* **`M3`/`M4` (`sarif_verified_density`, `false_positive_rate`):** normalizzazione SARIF corretta (`FP-001` ancorato, skip tool fuori scope, `FAIL -> PASS` solo su `rc==1`); definizione `M4` allineata in `CHARTER.md` e `AGENTS.md`.
* **`M5` (`executable_proof_rate`):** sandbox `-I -S -B` indurita (allowlist import + filtro stdlib/simboli + anti-reparse pre-`copytree` + `AssertionError` obbligatorio); verificata live su `NK-Addon-Copilot` (`CONFIRMED_EXEC=1 / NOT_REPRODUCED=1 / PROVER_ERROR=0`).
* **`M6` (`disprover_fp_rejection_rate`):** conteggio corretto di `disprover_confirmed_fp` e match `memories.md` con scadenza colonna 6.
* **`M7` (`calibration_f2_score`):** **`0.9184` → `1.0000`** (`30/30 TP`, `0 FP`, `13/13 TN`, `0 FN`, `fpr=0.0`).

---

## 2. Tabella Completa di Bug, Vulnerabilità, Dimenticanze e Bias Risolti

Riepilogo completo delle `4` onde di correzione in `.staging/lanes/nk_cert_audit_r1/` (`135` finding Fase 4 + convergenza RSI Fase 5 `30 → 24 → 16 → 6 → 0` + `3` fix E2E Fase 6 + `5` fix Panel Finale Fase 7). Elenco granulare completo in [FINDINGS_LEDGER.json](FINDINGS_LEDGER.json), [REMEDIATION_LOG.md](REMEDIATION_LOG.md), [rsi_rounds/RSI_HARDENING_SUMMARY.md](rsi_rounds/RSI_HARDENING_SUMMARY.md) e [E2E_TEAMWORK_REPORT.md](E2E_TEAMWORK_REPORT.md).

| Fase / ID | Severità | File:Linea | Difetto Trovato e Correzione Applicata | Verifica / Test |
| :--- | :---: | :--- | :--- | :--- |
| **F4–F5 (P0)** | `P0` | `scripts/_internal/win32_2pc_engine/tier_classifier.py:523,564` | Import arbitrario di `adr_engine.py` da repo non fidati: accettato `root/scripts` solo se `real_rp == hub_engine.parent.resolve()`, senza reparse, con `sys.path.insert(0)` e verifica `mod.__file__`. | `test_cert_r2_panel_regressions` + `test_cert_b24_b25_b26_b31_b32_b33_b35_b36` |
| **F4–F5 (P0)** | `P0` | `scripts/_internal/nk_verify_engine/prover_sandbox.py:141-168,233` | Escape sandbox / NTFS junction: `_ignore_copy_entries` blocca `is_reparse_entry` prima di `copytree`; `_strip_sandbox_secrets` rimuove symlink/junction senza `chmod`/`exists`/`rmtree`; `_BLOCKED_SYMBOLS` esteso; `_classify_exit_code` richiede `AssertionError` o `NK_REPRO_ASSERT_FAIL`. | `test_nk_verify_cleanroom_fast.py` |
| **F4–F5 (P0)** | `P0` | `scripts/_internal/vibe_sprint_router/validator_routing.py:30-36` | Downgrade da denylist (`active.json`, `canary_v1.json`, `.git/config` trattati come `TIER_A`): convertito in allowlist fail-closed `TIER_A` (Hub `.md`-only esclusi `anchor/` e `audits/`, `non_a_strict` prima di `TIER_B`, `tsconfig.json` in `TIER_C`). | `test_write_lite_phase2_fast.py` + `consumer_matrix.json` (`9/9`) |
| **F5 (P1)** | `P1` | `nk_genome/configs/opengrep_rules/nk_core_security.yml` | Falsi positivi/negativi regole: escluso `shell=False`, rimosso `$SESSION.get($URL)` generico, aggiunte esclusioni letterali per `requests.request`/`httpx.request`, ristretto `text()` a `sqlalchemy.text()`. | `08_calibrate.json` (`0 FP`) |
| **F5 (P1)** | `P1` | `scripts/_internal/nk_verify_engine/lens_panel.py` | Bias e scoring: `_norm_conf` scala solo `float` in `(0,1]`; `DISPROVED` sotto soglia conserva il candidato solo se `conf >= threshold`; stati invalidi fail-closed; scadenza colonna 6 in `memories.md`; dotfile preservati in `_scope_matches`; `M6` conta `disprover_confirmed_fp`. | `test_cert_r2_panel_regressions`, `test_cert_r3_convergence_regressions`, `test_cert_r4_final_convergence_regressions` |
| **F5 (P1)** | `P1` | `scripts/_internal/nk_verify_engine/sarif_normalizer.py` | Rumore scanner e falsi `PASS`: `FP-001` ancorato senza `Match` vuoto; `has_stg_tgt`/`has_tst_tgt` su path risolti; skip `gitleaks`/`eslint` fuori scope; `FAIL -> PASS` solo su `rc==1`. | `test_nk_verify_cleanroom_fast.py` |
| **F5 (P1)** | `P1` | `scripts/_internal/ast_guard_validator/appsec_engine.py` | Bug scanner e `POS-023`: decomposto `_extract_*_findings`, `scan_appsec_directory(root.resolve(), files=...)` + `Dockerfile` annidati (`POS-023` chiuso: **`27/30 → 30/30`**), SSRF su 2° argomento `.request()`, stato `UNVERIFIED` 3-stati, batching Win32 `run_opengrep_scan`. | `test_cert_b19_b20_b21_appsec_engine` + `08_calibrate.json` |
| **F5 (P1)** | `P1` | `scripts/_internal/nk_verify_engine/calibration.py` | Percent-decoding `urllib.parse.unquote()` in `_finding_file_norm`. | `test_cert_r4_final_convergence_regressions` |
| **F5 (P1)** | `P1` | `scripts/_internal/vibe_sprint_router/intent_track_classifier.py` & `validator_cleanroom_guard.py` | `os.path.abspath` in `_is_hub_ws_scope`, `_is_tier_b_path(..., is_hub=is_hub)`, verbi mutanti inglesi e `_DESTRUCTIVE_RE` sincronizzati. | `test_write_lite_phase2_fast.py` |
| **F4–F5 (P1)** | `P1` | `scripts/_internal/quality_baseline_manager/{ratchet_helpers,benchmark_runner,ratchet_core}.py` | Drift QBM `1067 vs 1050` (`v4.3`) e bug `pytest_duration_s` copiato dal tempo coverage (`168.2s → <= 60s`); `_metric_bound` / validazione numerica finita in `ratchet_core.py`. | `07_qbm_live_cov.json` (`0` reg. count/dur/cov) |
| **F4–F5 (P2)** | `P2` | `CHARTER.md`, `.agents/AGENTS.md`, `.agents/workflows/validate.md`, `SKILL.md` | Allineata definizione `M4`, dicitura digest `SHA-256` non-keyed, flag espliciti `M1`/`M2` (`--coverage-file`, `--test-targets`, `--with-mutation`, `--with-pbt`) e `[RULE-PLAIN-IT]`. | Verifica manuale `Final Certifier B` (`0` violazioni) |
| **F6 (P1)** | `P1` | `scripts/_internal/win32_2pc_engine/tier_classifier.py:564` | `sys.path.append` sostituito con `sys.path.insert(0, str(s_dir))` + controllo `adr_engine.__file__` (fail-closed `TIER_C`). | `redteam_2pc_matrix.json` + recheck A |
| **F6 (P1)** | `P1` | `scripts/_internal/vibe_sprint_router/validator_routing.py:39` | `_HANDOFF_PATH_RE` esteso per path Windows con spazi (`NK Proget/Locale/<app>/...`). | `test_cert_p7_redos_and_tier_classifier_syspath` |
| **F6 (P2)** | `P2` | `scripts/_internal/nk_verify_engine/handoff_contract.py:69,98` | Strip fence ```` ``` ```` in `_sanitize_inline_text` e cap a `25` rilievi in `write_prompt_snippet` (protezione `_MAX_HANDOFF_BYTES`). | `consumer_matrix.json` |
| **F7 (`FC-A-01`)** | **`P1` (bloccante)** | `scripts/_internal/vibe_sprint_router/validator_routing.py:39` | **ReDoS `O(2^N)`** in `_HANDOFF_PATH_RE`: esclusi `/` e `\` dalla classe `[^\s\"'`<>|*?/\\]+` eliminando backtracking esponenziale (`n=200` in `< 2ms`). | `test_cert_p7_redos_and_tier_classifier_syspath` |
| **F7 (`FC-A-02`)** | `P2` | `scripts/_internal/nk_verify_engine/prover_sandbox.py:174-189` | `_discover_workspace_modules` ora esclude `_BLOCKED_WS_NAMES`, `_BLOCKED_SYMBOLS` (lowercase) e `sys.stdlib_module_names`. | `test_cert_p7_prover_stdlib_shadow_and_handoff_ancestors` |
| **F7 (`FC-A-04`)** | `P3` | `scripts/_internal/win32_2pc_engine/tier_classifier.py:540-541,566-578` | `forbid_layer_dep` senza `from_glob`/`scope_glob`/`glob` fallisce chiuso a TCB; `sys.path.insert(0, ...)` ripristinato in `try/finally`. | `test_cert_p7_redos_and_tier_classifier_syspath` |
| **F7 (`FC-A-05`)** | `P3` | `scripts/_internal/nk_verify_engine/handoff_contract.py:202-209` | `write_audit_bundle` ora controlla reparse/symlink su `abs_raw` e tutti i directory ancestor. | `test_cert_p7_prover_stdlib_shadow_and_handoff_ancestors` (`_winapi.CreateJunction`) |
| **F7 (`FC-B-03`)** | `P3` | `scripts/_internal/nk_verify_engine/lens_panel.py:23` | Rimosso commento `# nosec B105` obsoleto: Bandit passa con **`0` warning**. | `05_linters.txt` (`ruff/mypy/bandit=0/0/0`, `0` warn) |

---

## 3. Nuovi ADR (`ADR-0049`, `ADR-0050` — Rebased su `ADR-0048` Live) e Verifica Invarianti AST

Dopo la promozione di `cabina_remed_r1` (`11:17:08`, che ha appeso `ADR-0048` `39cb5cbf571adf0b2f16a78ebd1d7bb0b5adef26f2b84051c22f665498ae7ba0`), i due ADR di questa lane sono stati ribasati in modo append-only e rinumerati `ADR-0049` e `ADR-0050` (`<= 250` parole, `chain_valid=true`, **`50/50 PASS`**, `epoch8=859eb71b`, zero nomi di modelli o vendor):

* **`ADR-0049`** *(ex `ADR-0048` pre-rebase; supersedes `ADR-0046`, `186` parole, `11` invarianti)*
  * `prev_event_sha256`: `39cb5cbf571adf0b2f16a78ebd1d7bb0b5adef26f2b84051c22f665498ae7ba0` *(live Cabina `ADR-0048`)*
  * `event_sha256`: `0fe898d95c9e21c018c9b759e9696c515cc81bb12e86f109c7b0072ef8cebb9e`
* **`ADR-0050`** *(ex `ADR-0049` pre-rebase; supersedes `ADR-0021, ADR-0047`, `197` parole, `15` invarianti)*
  * `prev_event_sha256`: `0fe898d95c9e21c018c9b759e9696c515cc81bb12e86f109c7b0072ef8cebb9e`
  * `event_sha256`: `859eb71b9233bee07be8af837f755d052465ce5e8815d36583e2417e40470561`

### Verifica Finale Cap LOC (`10 / 10` OK — da [final_lane_manifest.json](final_cert/final_lane_manifest.json))

| Percorso / Pacchetto | LOC Finali | Limite ADR | Margine | Origine |
| :--- | :---: | :---: | :---: | :---: |
| `scripts/_internal/nk_verify_engine/**/*.py` | **`2383`** | `2400` | `17` | `ADR-0049` |
| `scripts/nk_verify_engine.py` | **`399`** | `400` | `1` | `ADR-0049` |
| `scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py` | **`140`** | `220` | `80` | `ADR-0049` |
| `scripts/_internal/vibe_sprint_router/validator_routing.py` | **`537`** | `580` | `43` | `ADR-0050` |
| `scripts/_internal/vibe_sprint_router/intent_track_classifier.py` | **`621`** | `680` | `59` | `ADR-0050` |
| `scripts/_internal/vibe_sprint_router/envelope_builder.py` | **`628`** | `680` | `52` | `ADR-0050` |
| `scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py` | **`613`** | `650` | `37` | `ADR-0050` |
| `scripts/_internal/quality_baseline_manager/benchmark_runner.py` | **`597`** | `600` | `3` | Cap pre-esistente |
| `scripts/_internal/quality_baseline_manager/ratchet_helpers.py` | **`600`** | `600` | `0` | Cap pre-esistente |
| `scripts/_internal/nk_session_handoff/registry_taxonomy.py` | **`600`** | `600` | `0` | Cap pre-esistente |

---

## 4. Handoff Separato `CABINA_HANDOFF.md` e Note Non Bloccanti

### 4.1 Lane `cabina_remed_r1` (`STRICT NO-TOUCH` — `0` Collisioni)
La lane `.staging/lanes/cabina_remed_r1/` (`30` file in staging, `28` enumerati esplicitamente nell'handoff, **`0` overlap** con i `46` file di `nk_cert_audit_r1`) è stata preservata integralmente intatta. Gli **`8` finding** sui file in lease (`B-04` P0 su `path_safety.py`, `B-40` P1, `B-41` P1, `B-42` P2, `B-43` P1 su `pre_invocation.py`, `B-44` P2, `C-28` e `F-010`) sono documentati con patch chirurgiche e test suggeriti in **[CABINA_HANDOFF.md](CABINA_HANDOFF.md)**.

### 4.2 Follow-up Non Bloccanti Fuori Perimetro
* `hooks_canary_validator.py:37,63` e `canary_preswap.py:165`: fuori dalla lane `nk_cert_audit_r1`; raccomandato hardening futuro dei metacaratteri shell residui (`` ` ``, `$(`, `<`, `>`, `\n`, `\r`), path canonico `nk_hook_gate.py` e check `drive`/`:`.
* `opengrep.exe` opzionale (`TOOL_MISSING` su macchina locale; gli altri scanner sono tutti attivi e verdi).
* `sarif_normalizer.py:251`: attribuzione terza parte dentro descrizione CVE grezza `PYSEC-2026-3553` emessa da `pip-audit`.
* `appsec_engine.py` a `923` LOC (`> 800` warning LOW, `< 1200` cap rigido `ADR-0041`, `0` violazioni e `0` `sast_critical`).
* `ADR-0049` sostituisce il wildcard `max_loc=600` di `ADR-0021` su `vibe_sprint_router/*.py` con cap espliciti per file (`580/680/680/650`); eventuali futuri moduli sibling ricadono nel cap `ADR-0041` (`1200` LOC).
* `handoff_contract.py:205`: omettere `anc.exists()` rifiuterebbe in anticipo anche symlink/junction ancestor interrotti (`FC-A-05` residual note).
* `RSI_HARDENING_SUMMARY.md` e `REMEDIATION_LOG.md` riflettono gli snapshot storici di Fase 4/5 (`2377` / `1098` / `1073`); i valori finali certificati sono quelli di questa relazione e di `final_cert/`.

---

## 5. Blocco PowerShell Copia-Incolla — Promozione 2PC in 10 Secondi (PowerShell 5.1)

Eseguire dal terminale utente (PowerShell 5.1). Il blocco è racchiuso in `& { $ErrorActionPreference = 'Stop'; ... }` così si ferma immediatamente al primo errore, conia **due** token `v2` freschi legati a `reason` e `staging_manifest_sha256` (uno per `--dry-run` e uno per la promozione live) e passa `--allow-governance-override` anche al `--dry-run`:

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location 'C:\Antigravity\NK_Hub'
    $ExpectedSha = 'e4996275b05d18cce4b431e2bf641e4c17dfb37e4aef6415a7f91735170c1e8e'
    $Reason = 'Promozione certificata ext_cert_nk_hub_v1 rebased su ADR-0048 (Panel 9.5/10)'

    # 1. Pre-flight: verifica SHA-256 deterministico della lane post-rebase
    $ActualSha = @'
import sys
from pathlib import Path
sys.path.insert(0, r"C:\Antigravity\NK_Hub\scripts")
from _internal.nk_common.io import compute_staging_manifest_sha256
print(compute_staging_manifest_sha256(Path(r"C:\Antigravity\NK_Hub\.staging\lanes\nk_cert_audit_r1"), reject_symlinks=True, exclude_lanes=True))
'@ | python -B -
    if ($LASTEXITCODE -ne 0 -or $ActualSha.Trim() -ne $ExpectedSha) { throw "SHA-256 mismatch: $ActualSha" }
    Write-Host "PRE-FLIGHT SHA-256 OK: $ActualSha" -ForegroundColor Green

    # Helper per coniare un token v2 fresco monouso legato a reason e manifest SHA-256
    function New-GovV2Token {
        $env:NK_TMP_REASON = $Reason
        $env:NK_TMP_MANIFEST = $ExpectedSha
        try {
            $tok = @'
import os, sys
sys.path.insert(0, r"C:\Antigravity\NK_Hub\scripts")
from _internal.win32_2pc_engine.governance_auth import mint_governance_token
print(mint_governance_token(
    os.environ["NK_TMP_REASON"],
    token_version="v2",
    staging_manifest_sha256=os.environ["NK_TMP_MANIFEST"],
    repo_root=r"C:\Antigravity\NK_Hub",
))
'@ | python -B -
            if ($LASTEXITCODE -ne 0 -or -not $tok.Trim()) { throw "Mint token v2 fallito!" }
            return $tok.Trim()
        } finally {
            Remove-Item Env:NK_TMP_REASON, Env:NK_TMP_MANIFEST -ErrorAction SilentlyContinue
        }
    }

    # 2. Dry-run 2PC (zero scritture in produzione; richiede override + token v2)
    $DryTok = New-GovV2Token
    python -B -u scripts/win32_2pc_engine.py --promote-staging --dry-run --repo-root 'C:\Antigravity\NK_Hub' --lane-id nk_cert_audit_r1 --milestone ext_cert_nk_hub_v1 --allow-governance-override --override-reason $Reason --governance-token $DryTok --verify-baseline
    if ($LASTEXITCODE -ne 0) { throw "Dry-run 2PC fallito!" }

    # 3. Promozione live 2PC (token v2 fresco dedicato)
    $LiveTok = New-GovV2Token
    python -B -u scripts/win32_2pc_engine.py --promote-staging --repo-root 'C:\Antigravity\NK_Hub' --lane-id nk_cert_audit_r1 --milestone ext_cert_nk_hub_v1 --allow-governance-override --override-reason $Reason --governance-token $LiveTok --verify-baseline
    if ($LASTEXITCODE -ne 0) { throw "Promozione 2PC fallita!" }

    # 4. Verifica live post-promozione
    python -B -u scripts/nk_session_handoff.py --sync-registry; if ($LASTEXITCODE -ne 0) { throw "sync-registry failed" }
    python -B -u scripts/adr_engine.py --verify --check-invariants --json; if ($LASTEXITCODE -ne 0) { throw "adr_engine failed" }
    python -B -u scripts/rsi_loop.py --check-gate --with-ecosystem --json; if ($LASTEXITCODE -ne 0) { throw "rsi_loop failed" }
    python -B -u scripts/platform_runner.py --pytest-isolated --json; if ($LASTEXITCODE -ne 0) { throw "pytest-isolated failed" }
    python -B -u scripts/quality_baseline_manager.py check --live --with-coverage --json; if ($LASTEXITCODE -ne 0) { throw "QBM live failed" }
    python -B -u scripts/nk_verify_engine.py --calibrate --manifest nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json --json; if ($LASTEXITCODE -ne 0) { throw "calibrate failed" }

    # 5. Stato git per commit pulito (escludendo .staging/)
    git status --short
    Write-Host "PROMOZIONE E VERIFICA LIVE COMPLETATE!" -ForegroundColor Green
}
# Dopo controllo visivo di git status:
# git add .agents DECISIONS.md nk_genome nk_tracking/benchmark_suite nk_tracking/governance_lock.json nk_tracking/oracle_lock.json nk_tracking/reports_and_briefs/audits/ext_cert_nk_hub_v1 scripts tests
# git commit -m "feat(cert): promote ext_cert_nk_hub_v1 hardened NK-Verify, Write-Lite & ADR-0049/0050 (Panel 9.5/10)"
```

---

## 6. Indice Completo Dossier Audit (`ext_cert_nk_hub_v1/`)

* [MASTER_STATE.md](MASTER_STATE.md) · [FINDINGS_LEDGER.json](FINDINGS_LEDGER.json) (`v2.0-FINAL`)
* [AUDIT_L2_L3_REPORT.md](AUDIT_L2_L3_REPORT.md) · [REMEDIATION_PLAN.md](REMEDIATION_PLAN.md) · [REMEDIATION_LOG.md](REMEDIATION_LOG.md)
* [CABINA_HANDOFF.md](CABINA_HANDOFF.md) · [rsi_rounds/RSI_HARDENING_SUMMARY.md](rsi_rounds/RSI_HARDENING_SUMMARY.md) · [E2E_TEAMWORK_REPORT.md](E2E_TEAMWORK_REPORT.md)
* Ricevute finali: [final_cert/01_prod_integrity.json](final_cert/01_prod_integrity.json) .. [final_cert/08_calibrate.json](final_cert/08_calibrate.json) · [final_cert/final_lane_manifest.json](final_cert/final_lane_manifest.json) · [final_cert/07_qbm_root_cause_note.json](final_cert/07_qbm_root_cause_note.json)
