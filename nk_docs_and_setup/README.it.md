<div align="right">
<sub>🌐 <a href="README.md">English</a> · <strong>Italiano</strong> · <a href="../README.it.md">Vetrina Principale</a></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="../docs/assets/hero-light.svg">
    <img alt="NK Hub — Mirror Setup (v2.0.3)" src="../docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

# NK Hub `v2.0.3` — Mirror Documentazione Setup

> **Vetrina Principale:** questo file è il mirror dedicato al setup, allineato a **`v2.0.3`** (`NK-HUB-2.0.3-Hardening-And-Opt-Tail` + `NK-HUB-CI-FIX-R8`, Core ABI `1.0.0-Generation`, HEAD `fe9bf9d`). Leggi la presentazione completa in **[../README.it.md](../README.it.md)** ([English](../README.md)).

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Hub/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-2563eb"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-0d9488">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="Grid-7 1,208/1,208 PASS" src="https://img.shields.io/badge/Grid--7-1%2C208%2F1%2C208_PASS-16a34a"></a>
  <a href="../nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-059669"></a>
  <a href="../DECISIONS.md"><img alt="ADRs 57" src="https://img.shields.io/badge/ADRs-57-4f46e5"></a>
  <a href="../LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate"></a>
</p>

## 1. Setup Rapido (60 Secondi)

1. **Clona il repository** dentro `<workspace>/NK_Hub`:
   ```bash
   git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
   cd NK_Hub
   ```
   *(Archivio opzionale già pronto: scaricalo da [GitHub Releases (latest)](https://github.com/erbaldo86/NK-Hub/releases/latest).)*
2. **Esegui l'installer** del tuo sistema operativo:
   * **Windows (PowerShell):** `.\nk_docs_and_setup\install.ps1`
   * **Linux / macOS (Bash):** `bash ./nk_docs_and_setup/install.sh`
3. **Apri [`Antigravity.code-workspace`](Antigravity.code-workspace)** in Google Antigravity 2.0 e digita **`"avvia nk hub"`** (oppure **`"avvia generation"`**).
4. **Verifica l'installazione:**
   ```bash
   python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
   python -B -u scripts/platform_runner.py --pytest-isolated
   ```

## 2. Indice Documentazione e Governance

| Documento | Scopo |
| :--- | :--- |
| [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md) | Guida completa con trigger, diagnostica e note Drive FS |
| [00_MAPPA_LIBRERIA_NK.md](00_MAPPA_LIBRERIA_NK.md) | Struttura di isolamento multi-radice e mappa delle cartelle |
| [NIGHT_SHIFT_RUNBOOK.md](NIGHT_SHIFT_RUNBOOK.md) | Ciclo operativo autonomo notturno `Mode A/B` (`STOP_QUEUE`, report) |
| [../nk_genome/validator/CHARTER.md](../nk_genome/validator/CHARTER.md) | Stanza pulita `/validate` (`NK-Verify / TAS v7`, `M1..M7`, `SARIF 2.1.0`) |
| [../nk_genome/00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) | Router `O(1)` Tier-0 per `Pentad 4+1`, config e shard |
| [../nk_genome/PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md) | Cronologia rilasci (`prepend-only`) |
| [../DECISIONS.md](../DECISIONS.md) | Catena SHA-256 degli ADR (`ADR-0001..ADR-0057`) |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) · [../SECURITY.md](../SECURITY.md) · [../LICENSE](../LICENSE) | Guida contributi, policy sicurezza e Licenza MIT |

## 3. Snapshot Verificato `v2.0.3` (HEAD `fe9bf9d`)

| Area | Valore Verificato |
| :--- | :--- |
| **Suite Grid-7 (`Schema v4.3`)** | **`1,208/1,208 PASS`** in **`41.06s`** NVMe locale (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) |
| **Contratti e File di Test** | **`98/98`** (`C-001..C-098`) · `57` file target (`62` `.py` in `tests/`) |
| **Copertura Live** | **`92.63%`** statement · **`86.72%`** true-branch · **`90.91%`** combinata (soglie QBM `>= 92.46% / 86.22% / 90.64%`) |
| **Budget CI (`ci.yml`)** | Singola passata: `ubuntu-latest <= 110.0s` (Azure / `~48s` AWS), `windows-latest <= 120.0s`, NVMe locale `<= 60.0s` |
| **Inventario Script** | **`24` script indicizzati** (`20` facciate top-level + `_boot.py` + `_hook_inline_helpers.py` + `2` schemi `L0`), **`229` `.py`** in `scripts/`, `0` cicli Tarjan |
| **Catalogo e Lock** | `6` skill, `4` agenti `Single-SSOT`, `5` nodi Dashboard (`Hub` + `[0]..[4]`), `9` tool MCP sovrani, `3` lock `SHA-256` (`oracle_lock.json` su `tests/**`) + `EX-06` `gov-seal-v1` |
| **Igiene e ADR** | `monkeypatch_density 0.4332 <= 0.45`, **`57` ADR** (`ADR-0001..ADR-0057`, `ADR-0057` incluso in questa promozione) |

---
<sub>NK Hub `v2.0.3` · Core ABI `1.0.0-Generation` · Leggi [../README.it.md](../README.it.md) per la guida visiva e l'approfondimento architetturale.</sub>
