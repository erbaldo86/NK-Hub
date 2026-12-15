# Morning Report — `NK Hub` Vibe Coding (`feat/nk-vibe-1.1.0`)

**Data chiusura notturna:** `2026-12-13 05:41` (ora locale)  
**Branch di lavoro:** `feat/nk-vibe-1.1.0` (base & `main` intoccati su `a1487aa`)  
**Regole rispettate:** zero `git merge`, zero `git push`, zero scritture su `G:\`, zero `pip install`/`winget`/`--install`, zero `--sync-staging`, zero accessi non autorizzati EX-06.

---

## 1. Riepilogo Esecutivo

Il piano notturno **W-V0 → W-V5**, il **Loop RSI Cieco (`RSI-1` → `RSI-3`)** e la **Chiusura Notturna** sono stati completati sul branch isolato `feat/nk-vibe-1.1.0`:

- Tutte le **6 Wave (`W-V0..W-V5`)** e i **3 cicli RSI ciechi (`RSI-1..RSI-3`)** sono stati applicati tramite staging lane, validati da `ast_guard_validator.py --quality-diff` e testati su suite isolata.
- Tutti i **P0 (`0`)** e i **P1 emersi nei 3 cicli (`3 → 5 → 2 → 0`)** risultano risolti e coperti da test di regressione su commit `3149abf`.
- La suite full-grid completa è verde: **`830/830 PASS` (`0 failed`, `0 skipped`, `38.116s`)**, coverage **`stmt 92.82%` / `branch 86.28%` / `combined 90.92%`**, **`monkeypatch_density 0.322` (`<= 0.50`)**, **`quality_baseline.json` aggiornato a Schema v4.2**.

---

## 2. Avanzamento Wave `W-V0..W-V5` e Cicli RSI (`main..feat/nk-vibe-1.1.0`)

| Fase / Ciclo | Commit SHA | Esito | Sintesi Contenuto |
| :--- | :--- | :--- | :--- |
| **W-V0** | `bd007df` | `PASS` | Pre-fix R1/R3/R4, `ADR-0018`, catalogo TCB `vibe_intake_catalog.json`, split `vibe_presenter.py`, schemi `MetaPromptGateContract` / `IntakeSignalV1`. |
| **W-V1** | `473742e` | `PASS` | Presentazione umana `vibe`/`pro`, fix R2 Q&A (`prompt_routing_rules.py`), 3-Layer Stop Shield (`PASS_WITH_UNVERIFIED` vs badge `🟡`). |
| **W-V2** | `fd7aab3` | `PASS` | Intake adattivo `L0-REFINE` (`mission_intake.py`), fix STT italiano (`"cioè no"` / modificatori vincolo), catena Dual-Hash C7 (`REFINE -> AWAIT_CONFIRM`) e `extra_scopes` server-side su `EXTERNAL_APP`. |
| **W-V3** | `976202c` | `PASS` | Compilatore monotonico `intake_compiler.py` (`ADR-0019`, `TIER_C` su M1 / `TIER_A` su M2, sigillo HMAC `intake_seal_*`), template IDOR reali zero-mock (`python`, `fullstack`, `node-ts`). |
| **W-V4** | `e04da07` | `PASS` | Tracciabilità `intake_trace.py` (`@pytest.mark.nk_trace` / `// @nk-trace`), cablaggio `<intake_promises>` nel blind verifier, fallback WSL `semgrep -> UNSUPPORTED_OS_WINDOWS`, `nk_appsec_doctor.py`, `ADR-0020`. |
| **W-V5** | `1dff1ad` | `PASS` | Dieta STE-100 su `.agents/**/*.md`, fixture `tests/fixtures/vibe_mission_eval_set.json` (30 eval), test coverage Vibe e sync registry. |
| **RSI-1** | `9e95f18` | `PASS` | Risolti **3 P1** (blocco probe core `UNVERIFIED`/non eseguiti in `guards_ratchet.py` e `report_sanitizers.py`; supporto `--workspace-root`/`--root` CLI su `vibe_sprint_router.py`). |
| **RSI-2** | `fc1c7bc` | `PASS` | Risolti **5 P1** (2 Security & Diff su `88%`, 3 E2E & Vibe UX su `82%`): isolazione workspace `nk_project.json`/`DECISIONS.md` in `mission_intake.py`, `resolve_intake_template()` in `intake_compiler.py`/`router_core.py`, guida+domande `REFINE` in `vibe_presenter.py`, strictness `handlers_exec.py` e `holdout_verification` in `guards_ratchet.py`. |
| **RSI-3** | `3149abf` | `PASS` | Audit Security & Diff `1309abf9`: **`97% PASS` (`P0=0, P1=0`)**. Audit E2E `56e944b7` aveva rilevato **2 P1** reali (`APPSEC-UNPROTECTED-ROUTE` su `@app.put` IDOR e `"nk_genome"` in `_HUB_MARKERS`), subito risolti e verificati in `3149abf` con `Depends(_extract_actor)` (`security_templates.py`), rimozione `"nk_genome"` da `_HUB_MARKERS` (`vibe_presenter.py`) e test di regressione (`830/830 PASS`). |

### Residui Minori (P2 non bloccanti fuori scope)
Restano 10 osservazioni P2 minori segnalate dagli auditor RSI-3 (non bloccanti, lasciate intatte per disciplina di scope):
- `guards_ratchet.py` / `handlers_exec.py`: gestione esplicita di dict malformati con `status` di errore ma chiave `passed` omessa o `unverified_probes` non vuoto su `status="PASS"` con `strict_ci=False` senza sub-report.
- `vibe_presenter.py`: normalizzazione newline multi-riga in `render_vibe_l0_markdown` e derivazione badge da campo diverso da `envelope.get("status")`.
- `mission_intake.py` / `router_core.py`: `DECISIONS.md` letto nei primi 8192 byte al primo match, validazione rigorosa valore `data_isolation` in `_add_project_cfg_slots`, warning su stderr anziché exit != 0 se auto-verifica `intake_seal` fallisce.
- `templates.py` / `constants_core.py` / `prompt_routing_rules.py` / `nk_appsec_doctor.py`: persistenza opzionale `data_isolation`/`ux_mode` in `build_nk_project_json()` schema v1, pattern `"solo per"` / `"questo sistema"`, e stampa `notes` WSL in modalità testuale `--install` quando non ci sono azioni locali.

---

## 3. Metriche Finali Verificate (`HEAD` pre-closeout `3149abf`)

- **Test Suite Isolata (`--full-grid --coverage`):** **`830/830 PASS`**, `0 failed`, `0 errors`, `0 skipped`, durata **`38.116s`** (`<= 60.0s`).
- **Copertura & Qualità (`QBM Schema v4.2`):**
  - `statement_coverage_pct`: **`92.82%`** (floor `>= 92.77%`)
  - `true_branch_coverage_pct`: **`86.28%`** (floor `>= 86.22%`)
  - `combined_coverage_pct`: **`90.92%`** (floor `>= 90.86%`)
  - `monkeypatch_density`: **`0.322`** su `823` test analizzati (soglia `<= 0.50`)
  - `quality_baseline_manager.py --update` & `--check-only`: **`UPDATED` / `PASS`** (`17` metriche verificate, `"Baseline e oracle_lock coerenti."`, `base_duration_source="coverage_pass"`).
- **Grid Caps (`--check-grid-caps --tier T2`):** **`passed: true`**, `830` test (`G0:137, G1:148, G2:148, G3:64, G4:108, G5:113, G6:112`), **`95/95` contratti**, `0` violazioni.
- **AST Guard (`--target all --json`):** **`passed: true`**, **`255` file scansionati**, **`0` violazioni**, **`0` critiche SAST**.
- **Dimensione & Budget `.agents/` + Script Python:**
  - Script massimo: `scripts/adr_engine.py` = **`599/600` LOC**.
  - `.agents/**/*.md`: **`15` file**, **`17.743 B`** totali (`<= 18.000 B`), **`4.003 B`** always-loaded (`<= 4.720 B`).
- **ADR & Registry & Lock:**
  - `adr_engine.py --verify --check-invariants`: **`passed: true`**, **`20` ADR** (`ADR-0020`, `epoch8: 012eefba`).
  - `nk_session_handoff.py --sync-registry --verify-registry` (senza `--sync-staging`): **`VALID`** (`19` script, `issues: []`).
  - **3 Lock + Diagnose:** `governance_lock.json` (`201` file `LOCKED`/`VERIFIED`), `oracle_lock.json` (`297` file `LOCKED`), `oracle_lock_holdout.json` (`VERIFIED`, `2` file, `0` mismatch), `nk_sovereign_mcp.py --diagnose-lock`: **`OK` (`hmac_ok: true`)**.
  - `.staging/lanes/`: **`0` residui** (`wave0a_adr0018` rimossa preservando `.staging/.gitkeep`).

---

## 4. Collaudo CLI Live dei 4 Hook (`-I -S -B -u`)

Eseguito con `NK_HOOKS_TEMP_DIR` isolata sotto `%TEMP%` (poi rimossa):

| Hook | Scenario Testato | Esito Reale |
| :--- | :--- | :--- |
| **`SessionStart`** | `session-start --event SessionStart --native-contract` | `rc=0` |
| **`PreInvocation`** | Query R2 Q&A RO (`"Analizza e confronta..."`) + flusso C7 `REFINE` su app esterna | `rc=0`; router `fsm_state="REFINE"`, `l0_pending_confirm_sha=null` (nessun grant prematuro) |
| **`PreToolUse`** | `read_file` su `README.md` (`--ro-only`); `edit_file` su `scripts/tensor_rsi.py` (`HUB_SOVEREIGN`); check `_derive_server_extra_scopes` | RO `allow`; write `deny` (blocco fuori `.staging/`); `extra_scopes`: `[]` su `HUB_SOVEREIGN` vs `14` allowlist su app esterna |
| **`Stop`** | `--enforce-stop` con transcript `run_command PASS_WITH_UNVERIFIED`: claim `✅ Fatto e verificato` vs badge `🟡 Fatto, ma non tutto è verificato` | Claim verde **bloccato** (`decision="continue"`, `[RULE-EVIDENCE]`); badge `🟡` **ammesso** (`decision="allow"`) |

---

## 5. Smoke E2E App Esterna (`fullstack` in `%TEMP%\nk_vibe_smoke`, poi rimosso)

1. **Scaffold `fullstack` + IDOR guard (`multi_tenant`):** `23` file creati.
2. **Test reale IDOR (`python -m pytest -q backend/tests/test_idor_isolation.py`):** **`1 passed` (`rc=0`, `0.55s`)**.
3. **AppSec statico (`scan_appsec_directory`):** **`passed: true` (`0` findings)**.
4. **Tracciabilità `intake_trace.py` (`require_spec=True` su `M1_NEW_APP`):** **`COVERED: R-SEC-IDOR`**, segnalato onestamente **`missing_ids: ["R-MISSION-M1_NEW_APP"]`** (comportamento atteso sullo scaffold base prima che venga scritto il test funzionale della feature richiesta).
5. **DAST Sandbox Builder (`dast_sandbox_runner.py --overlay-staging ... --profile builder --no-cache --json`):** **`rc=0`**, **`status: "PASS_WITH_UNVERIFIED"`**, **`passed: true`** (`ast_guard: true`, `pytest: true`, `appsec: "UNVERIFIED"`).
6. **Pulizia temp:** `%TEMP%\nk_vibe_smoke` e dir hook rimossi (`smoke_dir_cleaned: true`).

---

## 6. Stato `nk_appsec_doctor.py --check --json` (Sola Lettura)

- **OS:** Windows (`nt`), `wsl_available: true`, `winget_available: true`.
- **Status:** `UNVERIFIED` (`summary_it: "Scanner core mancanti (4): bandit, pip-audit, gitleaks, semgrep."`).
- **Disponibili su host:** `npm` (`OK`, `C:\Program Files\nodejs\npm.CMD`).
- **Mancanti:** `bandit`, `pip-audit`, `gitleaks` (`TOOL_MISSING` / `binary_missing`), `semgrep` (`UNSUPPORTED_OS_WINDOWS`, suggerito WSL: `wsl -e sh -c "pipx install semgrep || pip3 install --user semgrep"`), oltre ai linter opzionali `ruff`, `mypy`, `eslint`, `tsc`.

---

## 7. Prossimi Step delle 09:00 (Azione Manuale Utente)

1. Esamina il diff finale rispetto a `main`:
   `git diff --stat main..feat/nk-vibe-1.1.0`
2. Se soddisfatto, esegui manualmente merge su `main` e tag di release (`NK-HUB-1.1.0`), poi rimuovi `"exclude": ["nk-gate"]` in `C:\Antigravity\.agents\plugins.json` per riattivare il plugin `nk-gate`.
3. **(Opzionale)** Se vuoi abilitare le scansioni AppSec locali al posto di `UNVERIFIED`/`TOOL_MISSING`:
   - `python -B -u scripts/nk_appsec_doctor.py --check`
   - `python -B -u scripts/nk_appsec_doctor.py --install --confirm-install`
