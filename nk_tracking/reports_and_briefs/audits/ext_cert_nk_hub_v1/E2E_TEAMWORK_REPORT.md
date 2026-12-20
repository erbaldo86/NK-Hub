# E2E_TEAMWORK_REPORT — Phase 6 External Consumer Validation & 2PC Canary (`ext_cert_nk_hub_v1`)

> **Aggiornato:** `2026-12-20T04:17:00+01:00`
> **Target esterno (`100% RO`):** `C:\Antigravity\NK Proget\Locale\NK-Addon-Copilot`
> **Prova integrità sorgenti (`pre` vs `post`):** **`identical=True`** (`86` file, `combined_sha256=6e0ed05784dd83e65fdea6e968fd97701e6b63867bfa245d87cd557039321240`, `added=[]`, `removed=[]`, `modified=[]`)
> **Audit ID E2E:** `ext_cert_e2e_copilot`
> **Integrità `NK_Hub`:** `100% RO` (`30` M, `39` untracked originali, `overlap=0` con `cabina_remed_r1`, `0` `__pycache__`)

## 1. Esecuzione `/validate` E2E Completa (`6/6` Stadi su `NK-Addon-Copilot`, `39s`)

| Stadio | RC | Durata | Esito |
| :--- | :---: | :---: | :--- |
| `01_capsule` (`--prepare-capsule`) | `0` | `22.15s` | Capsule + SARIF + blast radius + dynamic probes + lenti pronte |
| `02_deterministic` (`--run-deterministic --with-pbt`) | `1` | `4.98s` | `appsec_static=PASS`, `ast_guard=PASS`, `gitleaks=PASS`, `ruff=FAIL`, `mypy=FAIL`, `bandit=FAIL`, `pip-audit=FAIL` (`opengrep=TOOL_MISSING`, exit `1` onesto) |
| `03_lenses` (`--prepare-lenses`) | `0` | `0.73s` | Diff slicing e shuffling deterministico completati |
| `04_disprover` (`--prepare-disprover`) | `0` | `0.48s` | Prompt avversario generato in sola lettura |
| `05_prover` (`--run-prover`, `-I -S` reale) | `0` | `2.35s` | **`CONFIRMED_EXEC=1`, `NOT_REPRODUCED=1`, `PROVER_ERROR=0` (`executable_proof_rate=0.5`)** |
| `06_finalize` (`--finalize --audit-id ext_cert_e2e_copilot`) | `1` | `6.04s` | Bundle canonico creato (`audit_sarif.json`, `audit_report.md`, `fix_handoff.json`), **`sha256_valid=True`**, `verdict=FAIL` (`124` rilievi reali in `NK-Addon-Copilot`) |

## 2. Matrice Consumer (`validator_routing.py` — `9/9` Vettori PASS)

* **Bundle reale `ext_cert_e2e_copilot/fix_handoff.json`:** `sha256_valid=True`, `verdict=FAIL`, `fast_track_eligible=[false, null]` (correttamente rifiutato perché contiene rilievi reali `FAIL`).
* **Matrice isolata (`consumer_matrix.json`):**
  * `POS_TIER_A` (`src_app/posta_ai_presets.py`): **`BYPASSED` / `VERIFIED_FIX_HANDOFF_FAST_TRACK`** (`PASS`)
  * `NEG1_TAMPERED_SHA256`: **`AWAIT_CONFIRM`** (`PASS`)
  * `NEG2_PATH_TRAVERSAL` (`../../NK_Hub/scripts/nk_hook_gate.py`): **`AWAIT_CONFIRM`** (`PASS`)
  * `NEG3_TIER_C_DECISIONS` / `DOCKERFILE` / `NK_PROJECT`: **`AWAIT_CONFIRM`** (`PASS`)
  * `NEG4_NK_HUB_SCOPE`: **`AWAIT_CONFIRM`** (`PASS`)
  * `NEG5_ONLINE_SCOPE`: **`AWAIT_CONFIRM`** (`PASS`)
  * `NEG6_MALFORMED_JSON`: **`AWAIT_CONFIRM`** (`PASS`)

## 3. Matrice 2PC Canary & Confini (`redteam_2pc_matrix.json`)

* **Classificazione staging lane (`46` file):** `effective_tier="TIER_C"`, **`broker_eligible=True`**, `tier_redline_paths=[]` (`34` `TIER_C`, `12` `TIER_B`, `0` `TIER_A`).
* **Canary `python -I -S` (`canary_preswap._CANARY_PROBE`):** **`rc=0`**, `{"ok": true}`, zero leak `pydantic`.
* **Validazione `hooks.json` (`hooks_canary_validator`):** **`PASS`** (con `hooks_d["nk-gate"]["PreInvocation"]` passato come lista).
* **Sintassi `VERIFIER_ENTRYPOINTS`:** `0` errori.
* **Cicli import:** `nk_verify_engine`: `[]` (`0` cicli); `vibe_sprint_router`: solo ciclo lazy/function-local benigno (`envelope_builder -> intent_track_classifier -> stt_normalize -> envelope_builder`).
* **Confini repository:** `NK_Hub=HUB_SOVEREIGN`, `NK-Addon-Copilot=EXTERNAL_APP`, `Online_ProdApp=ONLINE_READONLY`, `Junction_to_Online=ONLINE_READONLY`, `untrusted_adr_engine_blocked=True`.

## 4. Rilievi del Team di Verifica Incrociata (`2` agenti paralleli, `Model="inherit"`) e Fix Applicati

### Corretti in `.staging/lanes/nk_cert_audit_r1/` e verificati sul mirror (`task-800` + `SMOKE 3/3`):
1. **`tier_classifier.py:564` (Red-Teamer V-01 P1):** cambiato `sys.path.append` in `sys.path.insert(0, str(s_dir))` + verifica esplicita che `adr_engine.__file__` risolva dentro `s_dir` (fail-closed a `TIER_C` se shadowed).
2. **`validator_routing.py:39` (Consumer V-01 P1):** esteso `_HANDOFF_PATH_RE` per supportare path Windows assoluti con spazi (`NK Proget/Locale/<app>/...`); verificato match esatto su `C:\Antigravity\NK Proget\Locale\NK-Addon-Copilot\nk_tracking\reports_and_briefs\audits\ext_cert_e2e_copilot\fix_handoff.json`.
3. **`handoff_contract.py:69,98` (Consumer V-03/V-05 P2):** rimosse fence ```` ``` ```` in `_sanitize_inline_text` e limitato `write_prompt_snippet` a max `25` rilievi (`+N altri rilievi in verified_findings`) evitando saturazione del limite `_MAX_HANDOFF_BYTES = 262_144`.

### Stato finale mirror dopo i fix Fase 6:
* `PKG_LOC nk_verify_engine/**/*.py`: **`2380 / 2400`** (`ADR-0048`)
* `ADR`: **`49/49 PASS`** (`0` violazioni)
* `RSI Gate`: **`PASS` (`g_hard=1`, `q_v2=100.0`)**
* `Linters` (`23` script): **`ruff=0`, `mypy=0`, `bandit=0`**
* `Pytest`: **`1097/1097`** + **`test_kernel_e2e_smoke_integration.py` `3/3`** dopo `sync-registry` sul mirror (`1098/1098` totali)

### Note non bloccanti (fuori perimetro staging lane `nk_cert_audit_r1`):
* `hooks_canary_validator.py:37,63` e `canary_preswap.py:165`: file non presenti nella lane `nk_cert_audit_r1`; raccomandato in futuro hardenare i metacaratteri shell residui (`` ` ``, `$(`, `<`, `>`, `\n`, `\r`), il path canonico di `nk_hook_gate.py` e il check `drive`/`:` in `_safe_rel_under_mir`.
* `nk_verify_engine.py:317` (Consumer V-02) e `sarif_normalizer.py:251` (Consumer V-04, attribuzione terza parte dentro descrizione CVE grezza `PYSEC-2026-3553` di `pip-audit`): lasciati documentati senza forzare il cap `ADR-0048` (`399/400` / `2380/2400`).

## 5. Artefatti Salvati (`e2e_copilot/`)
* `copilot_sources_sha256_pre.json`, `copilot_sources_sha256_post.json`, `copilot_ro_proof.json`
* `stages/01_capsule.json` .. `06_finalize.json`, `e2e_summary.json`
* `bundle/audit_sarif.json`, `bundle/audit_report.md`, `bundle/fix_handoff.json`
* `consumer_matrix.json`, `redteam_2pc_matrix.json`
* `verifier_consumer.json`, `verifier_2pc_redteam.json`
