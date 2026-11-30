# Guida Rapida all'Installazione 1-Click (`NK Hub Generation v7.0.0-Generation`)

> **Versione Pacchetto:** `v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)  
> **Milestone Anchor ID:** `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` (`S-OMEGA v1.1` e `Grid-7` `76` contratti)  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profilo Modello Predefinito:** `NK_MODEL_PROFILE=generation` (fallback `carbon`; supporta `neon`, `pro`, `flash`, `argon`, `standard`)  
> **Download Diretto ZIP:** **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> **Manuali Collegati:** **[README Italiano](README.it.md)** | **[English README](README.md)** | **[Mappa Libreria](00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Requisiti di Sistema

* **Sistema Operativo:** Windows 10 o 11, Linux oppure macOS.
* **Runtime Python:** Python `3.11+` (`3.12` consigliato) disponibile nel `PATH`.
* **Ambiente IDE:** Google Antigravity 2.0 (compatibile con workspace tramite [`Antigravity.code-workspace`](Antigravity.code-workspace)).

---

## 2. Installazione in 3 Passi

### Passo 1: Scarica ed Estrai il Pacchetto ZIP
Scarica **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** ed estrailo nella cartella di lavoro (es. `Antigravity/`).
* `.agents/` contiene il bridge zero-discovery (`AGENTS.md`, `plugins.json`, `skills.json`).
* `NK_Hub/` ospita `Core Engine ABI 1.0.0-Generation` con `Pentad 4+1`, `S-OMEGA v1.1`, `11` skill (`-22.37%`) e `6` agenti (`6/6` twin).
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
Supporta inoltre `neon`, `pro`, `flash`, `argon` e `standard`.
Installa [`requirements.txt`](requirements.txt), inizializza `session_anchor.jsonl`, sincronizza `../.agents/AGENTS.md` da [`root_bridge_AGENTS.md`](root_bridge_AGENTS.md) ed esegue `--verify` e `--strict-verify`.

### Passo 3: Apri il Workspace e Avvia `NK Hub Generation`
Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) in Google Antigravity 2.0. Scrivi in chat uno dei `16` trigger (`8` legacy, `8` `Generation`):
* **Trigger legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`. Anche `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
* **Trigger Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`. Anche `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

In poche decine di millisecondi si apre la **Dashboard a `10` Nodi (`[0]`..`[9]`)** pronta all'uso.

---

## 3. Diagnostica Rapida Post-Installazione (`--strict-verify`, `S-OMEGA v1.1` & `Grid-7`)

Per verificare l'integrità completa esegui questi comandi dalla cartella `NK_Hub/`:

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
$env:PYTHONUTF8="1"
$env:NK_MODEL_PROFILE="generation"
python -B -u scripts/preflight_health_check.py --check-only
python -B -u scripts/preflight_health_check.py conflicts --json
python -B -u scripts/nk_session_bootstrap.py
python -B -u scripts/nk_registry_indexer.py --verify
python -B -u scripts/ast_guard_validator.py --target all
python -B -u scripts/test_grid_selector.py --check-caps --json
python -B -u scripts/nk_transcript_tools.py oracle-lock verify
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/oracle_lock_holdout.json --target nk_tracking/oracle_holdout
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/governance_lock.json --target scripts
python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/tensor_rsi_lock.json --target nk_genome/configs/tensor_rsi
python -B -u scripts/rsi_convergence_engine.py --verify --strict-verify --diff-aware
python -B -u scripts/platform_runner.py --pytest-isolated
```

Su Linux o macOS usa `export CHIAVE="VALORE"` al posto di `$env:CHIAVE="VALORE"`.
Su Windows `scripts/platform_runner.py --pytest-isolated` clona in `%TEMP%` con `nvme_base_cache` e `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
Questo previene crash `0xC000013A` su Drive FS (`[RULE-WIN32-ISOLATED-PYTEST]`).
Le `7` griglie `Grid-7` (`G0..G6`, `18` file) coprono `76/76` contratti (`C-001..C-076`) con stato `7/7 GREEN`.
I valori live certificati di test, copertura e tempi risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 4. Comandi Rapidi `S-OMEGA v1.1` e `NK-GEN-7.0.0`

1. **Corsie Parallele Isolate (`.staging/lanes/<lane_id>/`) & `lane_registry`:**
   ```powershell
   python -B -u scripts/tensor_rsi.py --step lane-register --lane-id lane_a --input '{"owner_cid":"conv-main"}' --json
   python -B -u scripts/tensor_rsi.py --step lane-claim --lane-id lane_a --json
   python -B -u scripts/tensor_rsi.py --step lane-list --json
   python -B -u scripts/tensor_rsi.py --step lane-release --lane-id lane_a --json
   ```
2. **Smoke Server `nk-sovereign-mcp` (`-I -S -B -u`) e Hook Gate (`-S`):**
   ```powershell
   '{"tool_name":"read_file","tool_input":{"path":"scripts/platform_runner.py"}}' | python -S -B -u scripts/nk_hook_gate.py write-gate --event PreToolUse
   '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}' | python -I -S -B -u scripts/nk_sovereign_mcp.py --repo-root .
   ```
3. **Commit Train, `TokenBroker` & `.gitignore`:**
   `scripts/win32_2pc_engine.py --commit-train` e `--consolidate-sublanes` orchestrano promozioni `Journal v3`, `Seqlock` e `lock_refreeze` `L1`.
   [`.gitignore`](../.gitignore) esclude automaticamente `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.
