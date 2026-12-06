# Guida Rapida all'Installazione 1-Click: NK Hub Generation (v9.1.0)

> **Versione Pacchetto:** `v9.1.0` (`v9.1.0-Generation`)  
> **Milestone Anchor ID:** `NK-GEN-9.1.0-CLEAN-CHECKPOINT` (`S-OMEGA v2.0`, `9` tool MCP e `Grid-7` `91` contratti)  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profili Contesto (`8`):** `NK_MODEL_PROFILE=generation` (default), fallback `carbon`; supporta inoltre `carbon_gen`, `neon`, `pro`, `flash`, `argon`, `standard`  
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
Scarica **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** ed estrailo nella cartella di lavoro (es. `Antigravity/`).
* `.agents/` contiene il bridge zero-discovery (`AGENTS.md`, `plugins.json`, `skills.json`).
* `NK_Hub/` ospita `Core Engine ABI 1.0.0-Generation` con `Pentad 4+1`, `S-OMEGA v2.0`, `11` skill e `6` agenti Single-SSOT in `nk-gate` (`.agents/` `62.1 KB`).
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

Lo script imposta `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUTF8=1` e `NK_MODEL_PROFILE=generation` (fallback `carbon`).
L'installer accetta i `7` profili standard (`generation`, `carbon`, `neon`, `pro`, `flash`, `argon`, `standard`), mentre il motore runtime (`saturation_thresholds.json`) supporta `8` profili includendo `carbon_gen`.
Installa [`requirements.txt`](requirements.txt), inizializza `session_anchor.jsonl`, sincronizza `../.agents/AGENTS.md` da [`root_bridge_AGENTS.md`](root_bridge_AGENTS.md), esegue smoke `== 9` tool MCP e lancia `--verify` e `--strict-verify`.

### Passo 3: Apri il Workspace e Avvia `NK Hub Generation`
Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) in Google Antigravity 2.0 e scrivi in chat uno dei trigger consigliati: **`"avvia generation"`** oppure **`"avvia nk hub"`**.

<details>
<summary>Tutti i 16 trigger di avvio riconosciuti (8 Generation + 8 Legacy)</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Trigger Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.

</details>

In poche decine di millisecondi si apre la **Dashboard a `10` Nodi (`[0]`..`[9]`)** pronta all'uso.

---

## 3. Diagnostica Post-Installazione (`--strict-verify`, `4` Lock & `Grid-7`)

Il motore esegue i controlli essenziali in automatico tramite l'installer (`== 9` tool MCP). Le metriche live certificate in [`quality_baseline.json`](../nk_tracking/quality_baseline.json) registrano **`684/684` test `PASS`** (`100.0%`, `0` falliti, `0` skipped, `<= 28.0s`), Statement `91.05%+`, True Branch `82.41%+`, Combined `88.60%+` e `0` SAST critiche su `22` file test (`18` suite `Grid-7` `G0..G6` su `91/91` contratti + `4` file di supporto).

<details>
<summary>Comandi diagnostici completi da eseguire in NK_Hub/ (12+ verifiche avanzate)</summary>

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
$env:PYTHONUTF8="1"
$env:NK_MODEL_PROFILE="generation"
python -B -u scripts/preflight_health_check.py check --root . --json
python -B -u scripts/preflight_health_check.py conflicts --json
python -B -u scripts/nk_session_bootstrap.py
python -B -u scripts/nk_registry_indexer.py --verify
python -B -u scripts/ast_guard_validator.py --target all
python -B -u scripts/test_grid_selector.py --check-caps --json
python -B -u scripts/nk_transcript_tools.py oracle-lock verify
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/oracle_lock_holdout.json --target nk_tracking/oracle_holdout
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/governance_lock.json --target scripts
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/tensor_rsi_lock.json --target nk_genome/configs/tensor_rsi
python -B -u scripts/rsi_convergence_engine.py --root . --strict-verify --run-pytest --profile P6 --strict-profile --json
python -B -u scripts/platform_runner.py --pytest-isolated
```

* Nota Linux/macOS: usa `export CHIAVE="VALORE"` al posto di `$env:CHIAVE="VALORE"`.
* `oracle_lock.json`, `governance_lock.json`, `tensor_rsi_lock.json` e `oracle_lock_holdout.json` proteggono l'integrità `SHA-256`.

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
* **Crash `0xC000013A` o timeout su Drive FS (`G:\`):** non eseguire mai `pytest` diretto sulla cartella cloud sincronizzata. Lancia sempre `python -B -u scripts/platform_runner.py --pytest-isolated`, che clona in sicurezza su `%TEMP%` (NVMe locale) con `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
