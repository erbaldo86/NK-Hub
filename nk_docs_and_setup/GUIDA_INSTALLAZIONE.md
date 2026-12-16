# Guida Rapida all'Installazione 1-Click: NK Hub

> **Release:** `NK Hub` (`NK-HUB-1.0.0-UNIFIED-RELEASE`)  
> **Core Engine ABI:** `1.0.0-Generation` (retrocompatibile su `NK_Hub/`, trigger legacy e profili `generation`/`standard`)  
> **Certificazione:** Hybrid `Layer-1` Lean Kernel (`Grid-7` Schema `v4.2`, `938` test [`857` fast + `81` integration] su floor `>= 874` in `[120..1050]`, `95/95` contratti) + `Layer-2` Blind Verifier Panel (`9` tool MCP, EX-06 `gov-seal-v1`)  
> **Download Diretto ZIP:** **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> **Manuali Collegati:** **[README Italiano](README.it.md)** | **[English README](README.md)** | **[Mappa Libreria](00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Requisiti di Sistema

* **Sistema Operativo:** Windows 10 o 11, Linux oppure macOS.
* **Runtime Python:** Python `3.11+` (`3.12+` consigliato) disponibile nel `PATH`.
* **Ambiente IDE:** Google Antigravity 2.0 (compatibile con workspace tramite [`Antigravity.code-workspace`](Antigravity.code-workspace)).

---

## 2. Installazione in 3 Passi

### Passo 1: Scarica ed Estrai il Pacchetto ZIP
Scarica **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** ed estrailo nella cartella di lavoro (es. `C:\Antigravity\`).
* `.agents/` contiene il bridge zero-discovery (`AGENTS.md`, `plugins.json`, `skills.json`).
* `NK_Hub/` ospita `Core Engine ABI 1.0.0-Generation` con `Pentad 4+1`, `S-OMEGA v2.0`, `6` skill e `4` agenti Single-SSOT in `nk-gate`.
* `NK Proget/Locale/` ospita le applicazioni locali. `NK Proget/Online/` resta mirror in sola lettura.

### Passo 2: Esegui lo Script di Installazione Automatica
Apri il terminale dentro `NK_Hub/` ed esegui l'installer del tuo sistema operativo.

**Su Windows (PowerShell):**
```powershell
cd NK_Hub
.\nk_docs_and_setup\install.ps1
```

**Su Linux o macOS (Bash):**
```bash
cd NK_Hub
bash ./nk_docs_and_setup/install.sh
```
*(In alternativa esegui `chmod +x ./nk_docs_and_setup/install.sh && ./nk_docs_and_setup/install.sh`.)*

Lo script imposta `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUTF8=1` e `NK_MODEL_PROFILE=generation` (supporta inoltre `standard` e gli alias legacy).
Installa [`requirements.txt`](requirements.txt), inizializza `session_anchor.jsonl`, sincronizza `../.agents/AGENTS.md`, esegue smoke `== 9` tool e lancia la verifica integrità.

### Passo 3: Apri il Workspace e Avvia `NK Hub`
Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) in Google Antigravity 2.0 e scrivi **`"avvia nk hub"`** (oppure il trigger legacy **`"avvia generation"`**).

<details>
<summary>Trigger di avvio riconosciuti (NK Hub + compatibilità Generation / Legacy)</summary>

* **Principali & Legacy (`8`):** `"avvia nk hub"`, `"avvia ambiente nk"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

</details>

In poche decine di millisecondi si apre la **Dashboard a `5` Nodi (`Hub` + `[0]..[4]`)** pronta all'uso.

---

## 3. Diagnostica Post-Installazione (`--strict-verify`, `3` Lock & `Grid-7`)

Il motore esegue i controlli essenziali in automatico tramite l'installer (`== 9` tool MCP, sigillo EX-06 `gov-seal-v1`). Le metriche live certificate registrano **`938/938` test `PASS`** (`857` fast + `81` integration) Schema `v4.2` (floor `>= 874` in [`quality_baseline.json`](../nk_tracking/quality_baseline.json), range `[120..1050]`, `57` `.py` in `tests/`, `100.0%`, `0` falliti, `0` skipped, `26.92s <= 60.0s` NVMe non-cov, `31.04s` cov), `93.44%` stmt, `87.60%` true_branch, `91.75%` combined, `monkeypatch_density 0.4984 <= 0.50`, `0` SAST critiche su `Grid-7` (`95/95` contratti) e catena `ADR-0001..ADR-0039`.

<details>
<summary>Comandi diagnostici completi da eseguire in NK_Hub/</summary>

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
$env:PYTHONUTF8="1"
$env:NK_MODEL_PROFILE="generation"
python -B -u scripts/nk_session_bootstrap.py --preflight check --root . --json
python -B -u scripts/nk_session_bootstrap.py --preflight conflicts --json
python -B -u scripts/nk_session_bootstrap.py
python -B -u scripts/nk_session_handoff.py --verify-registry
python -B -u scripts/adr_engine.py --verify --check-invariants --root . --json
python -B -u scripts/ast_guard_validator.py --target all
python -B -u scripts/platform_runner.py --check-grid-caps --json
python -B -u scripts/nk_transcript_tools.py oracle-lock verify
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/oracle_lock_holdout.json --target nk_tracking/oracle_holdout
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/governance_lock.json --target scripts
python -B -u scripts/rsi_convergence_engine.py --root . --strict-verify --run-pytest --json
python -B -u scripts/platform_runner.py --pytest-isolated
```

* Nota Linux/macOS: usa `export CHIAVE="VALORE"` al posto di `$env:CHIAVE="VALORE"`.
* `oracle_lock.json` (include `nk_genome/configs/tensor_rsi/*.json`), `governance_lock.json` e `oracle_lock_holdout.json` proteggono l'integrità `SHA-256`.

</details>

---

## 4. Comandi Rapidi `S-OMEGA v2.0` e Hook `python -I -S -B -u`

<details>
<summary>Riferimento rapido: corsie isolate, smoke nk-sovereign-mcp (9 tool), hook gate e Commit Train 2PC</summary>

1. **Corsie Parallele Isolate (`.staging/lanes/<lane_id>/`) & `lane_registry`:**
   ```powershell
   python -B -u scripts/tensor_rsi.py --step lane-register --lane-id lane_a --input '{"owner_cid":"conv-main"}' --json
   python -B -u scripts/tensor_rsi.py --step lane-claim --lane-id lane_a --json
   python -B -u scripts/tensor_rsi.py --step lane-list --json
   python -B -u scripts/tensor_rsi.py --step lane-release --lane-id lane_a --json
   ```
2. **Smoke Server `nk-sovereign-mcp` (`9` tool) e Hook Gate `nk-gate` (`python -I -S -B -u`):**
   ```powershell
   '{"tool_name":"read_file","tool_input":{"path":"scripts/platform_runner.py"}}' | python -I -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse
   '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}' | python -I -S -B -u scripts/nk_sovereign_mcp.py --repo-root .
   ```
3. **Commit Train, `TokenBroker` CAS & `.gitignore`:**
   `scripts/win32_2pc_engine.py --commit-train` e `--consolidate-sublanes` orchestrano promozioni `Journal v3`, `Seqlock` e `lock_refreeze` `L1`.
   [`.gitignore`](../.gitignore) esclude automaticamente `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

</details>

---

## 5. Risoluzione Rapida Problemi (Troubleshooting)

* **Windows PowerShell `ExecutionPolicy`:** se `install.ps1` viene bloccato dai criteri locali, esegui nella stessa sessione:
  ```powershell
  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
  .\nk_docs_and_setup\install.ps1
  ```
* **Python non trovato nel `PATH`:** verifica con `python --version` (`>= 3.11`). Su Windows installa Python da python.org spuntando **"Add python.exe to PATH"** e riapri il terminale.
* **Crash `0xC000013A` o timeout su Drive FS (`G:\`):** non eseguire mai `pytest` diretto sulla cartella cloud sincronizzata. Lancia sempre `python -B -u scripts/platform_runner.py --pytest-isolated`, che clona in sicurezza su `%TEMP%` con `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
