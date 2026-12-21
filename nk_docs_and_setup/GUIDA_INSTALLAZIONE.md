# Guida all'installazione: NK Hub `v2.0.3`

> **Release:** `NK Hub v2.0.3` · **Core Engine ABI:** `1.0.0-Generation` (compatibile con `generation` e `standard`)  
> **Suite verificata:** `Grid-7` Schema `v4.3` (**`1,208/1,208` test verdi**, **`98/98` contratti**, `9` tool MCP, `EX-06` `gov-seal-v1`, **`58` ADR**)  
> **Repository:** **[github.com/erbaldo86/NK-Hub](https://github.com/erbaldo86/NK-Hub)** · **ZIP opzionale:** **[Releases (latest)](https://github.com/erbaldo86/NK-Hub/releases/latest)**  
> **Guide collegate:** **[Vetrina IT](../README.it.md)** | **[README EN](../README.md)** | **[Mappa Libreria](00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Requisiti

* **Sistema operativo:** Windows 10/11, Linux oppure macOS.
* **Python:** `3.11+` (`3.12+` consigliato) presente nel `PATH`.
* **IDE:** Google Antigravity 2.0 (con [`Antigravity.code-workspace`](Antigravity.code-workspace)).
* **Disco:** cartella locale NTFS o POSIX. Non lanciare `pytest` direttamente su Drive FS sincronizzati.

---

## 2. Installazione in 3 passaggi

### Passaggio 1: clona il repository
Clona `https://github.com/erbaldo86/NK-Hub.git` dentro `<workspace>/NK_Hub` (ad esempio `C:\Antigravity\NK_Hub`):

```bash
git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
cd NK_Hub
```

In alternativa puoi scaricare lo ZIP One-Click dalla pagina [GitHub Releases (latest)](https://github.com/erbaldo86/NK-Hub/releases/latest) ed estrarlo nella cartella `<workspace>/`.

Gli installer creano questa struttura:
* `.agents/`: bridge IDE (`AGENTS.md`, `plugins.json`, `skills.json`).
* `NK_Hub/`: Core Engine ABI `1.0.0-Generation`, `6` skill, `4` agenti `Single-SSOT` e `5` workflow su richiesta.
* `NK Proget/Locale/`: applicazioni attive. `NK Proget/Online/` resta in sola lettura.

### Passaggio 2: esegui l'installer
Apri il terminale dentro `NK_Hub/` e lancia lo script per il tuo sistema.

**Windows (PowerShell):**
```powershell
.\nk_docs_and_setup\install.ps1
```

**Linux o macOS (Bash):**
```bash
bash ./nk_docs_and_setup/install.sh
```
*(In alternativa: `chmod +x ./nk_docs_and_setup/install.sh && ./nk_docs_and_setup/install.sh`.)*

Lo script imposta `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUTF8=1` e `NK_MODEL_PROFILE=generation` (mantenendo compatibilità con `standard` e i trigger legacy). Installa [`requirements.txt`](requirements.txt), inizializza `session_anchor.jsonl`, allinea `../.agents/AGENTS.md`, genera le chiavi locali `EX-06`, controlla i `9` tool MCP e lancia gli smoke test.

### Passaggio 3: apri il workspace e avvia NK Hub
Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) in Google Antigravity 2.0 e digita **`"avvia nk hub"`** (oppure **`"avvia generation"`**).

<details>
<summary>Tutti i 16 trigger di avvio e i 3 alias rapidi</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
* **Alias rapidi (`3`):** `nk hub`, `nk_hub`, `nkab`.

</details>

Dopo qualche decina di millisecondi compare la **Dashboard a `5` Nodi (`Hub` + `[0]..[4]`)**.

---

## 3. Diagnostica post-installazione (`3` lock e `Grid-7`)

I valori di riferimento per `v2.0.3` registrano **`1,208/1,208` test verdi** Schema `v4.3` (`57` file target, `62` `.py` in `tests/`, **`98/98` contratti `C-001..C-098`**, `41.06s` su NVMe locale con copertura). La copertura è **`92.63%`** statement, **`86.72%`** true-branch e **`90.91%`** combinata (soglie QBM in [`quality_baseline.json`](../nk_tracking/quality_baseline.json): `>= 92.46%` / `>= 86.22%` / `>= 90.64%`, `monkeypatch_density 0.4332 <= 0.45`). L'inventario conta **`24` script indicizzati** (`229` file `.py` in `scripts/`, `0` cicli Tarjan) e **`ADR-0001..ADR-0058`**.

Verifica rapida consigliata dopo il setup:

```powershell
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```

<details>
<summary>Comandi diagnostici completi (da eseguire dentro NK_Hub/)</summary>

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
$env:PYTHONUTF8="1"
$env:NK_MODEL_PROFILE="generation"
python -B -u scripts/nk_session_bootstrap.py `
  --preflight check --root . --json
python -B -u scripts/nk_session_bootstrap.py --preflight conflicts --json
python -B -u scripts/nk_session_bootstrap.py
python -B -u scripts/nk_session_handoff.py --verify-registry
python -B -u scripts/adr_engine.py `
  --verify --check-invariants --root . --json
python -B -u scripts/ast_guard_validator.py --target all
python -B -u scripts/platform_runner.py --check-grid-caps --json
python -B -u scripts/nk_transcript_tools.py oracle-lock verify
python -B -u scripts/nk_transcript_tools.py oracle-lock verify `
  --lock-file nk_tracking/oracle_lock_holdout.json `
  --target nk_tracking/oracle_holdout
python -B -u scripts/nk_transcript_tools.py oracle-lock verify `
  --lock-file nk_tracking/governance_lock.json --target scripts
python -B -u scripts/rsi_convergence_engine.py `
  --root . --strict-verify --run-pytest --json
python -B -u scripts/platform_runner.py --pytest-isolated
```

* Su Linux/macOS usa `export CHIAVE="VALORE"` al posto di `$env:CHIAVE="VALORE"`.
* `oracle_lock.json` protegge solo `tests/**` (`ADR-0043`). `oracle_lock_holdout.json` e `governance_lock.json` (`gov-manifest-v2` + `EX-06` `gov-seal-v1`) completano i tre lock SHA-256.

</details>

---

## 4. Comandi rapidi `S-OMEGA v2.0` e hook `python -I -S -B -u`

<details>
<summary>Riferimento rapido: corsie isolate, smoke MCP (9 tool), hook gate e Commit Train 2PC</summary>

1. **Corsie isolate (`.staging/lanes/<lane_id>/`) e `lane_registry`:**
   ```powershell
   python -B -u scripts/tensor_rsi.py --step lane-register `
     --lane-id lane_a --input '{"owner_cid":"conv-main"}' --json
   python -B -u scripts/tensor_rsi.py `
     --step lane-claim --lane-id lane_a --json
   python -B -u scripts/tensor_rsi.py --step lane-list --json
   python -B -u scripts/tensor_rsi.py `
     --step lane-release --lane-id lane_a --json
   ```
2. **Smoke `nk-sovereign-mcp` (`9` tool) e hook `nk-gate` (`python -I -S -B -u`):**
   ```powershell
   $hg = '{"tool_name":"read_file",' +
     '"tool_input":{"path":"scripts/platform_runner.py"}}'
   $hg | python -I -S -B -u scripts/nk_hook_gate.py `
     write-gate --event PreToolUse
   $mcp = '{"jsonrpc":"2.0","id":1,"method":"initialize",' +
     '"params":{"protocolVersion":"2024-11-05"}}'
   $mcp | python -I -S -B -u scripts/nk_sovereign_mcp.py --repo-root .
   ```
3. **Commit Train, `TokenBroker` CAS e `.gitignore`:**
   `scripts/win32_2pc_engine.py --commit-train` e `--consolidate-sublanes` orchestrano promozioni `Journal v3`, `Seqlock` e `lock_refreeze` `L1`. [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

</details>

---

## 5. Problemi comuni

* **PowerShell `ExecutionPolicy`:** se `install.ps1` viene bloccato, esegui nella stessa finestra:
  ```powershell
  Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
  .\nk_docs_and_setup\install.ps1
  ```
* **Python assente nel `PATH`:** verifica con `python --version` (`>= 3.11`). Su Windows attiva **"Add python.exe to PATH"** durante l'installazione e riapri il terminale.
* **Crash `0xC000013A` o timeout su Drive FS (`G:\`):** non eseguire mai `pytest` diretto su cartelle sincronizzate in cloud. Usa sempre `python -B -u scripts/platform_runner.py --pytest-isolated`, che clona in `%TEMP%`/NVMe locale con `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.
* **Costruzione ZIP Release locale:** rimuovi prima un eventuale vecchio ZIP in `scratch/`, poi lancia:
  ```bash
  python -B -u scripts/nk_session_handoff.py --root . \
    --build-release-zip ./NK_Hub_OneClick_Package_v2.0.3.zip --json
  ```
