<div align="right">
<sub><a href="README.md">English</a> · <strong>Italiano</strong> · <a href="../README.it.md">Vetrina Principale</a></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="../docs/assets/hero-light.svg">
    <img alt="NK Hub by Kronos &amp; Kairos — Mirror Setup (v2.0.3)" src="../docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

# NK Hub `v2.0.3` — Documentazione di Setup

> Questo file raccoglie i passaggi di installazione di **`NK Hub v2.0.3`** (`Core ABI 1.0.0-Generation`). Per la panoramica visiva e l'architettura completa apri **[../README.it.md](../README.it.md)** ([English](../README.md)).

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Core/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-185862?style=flat-square"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-13161B?style=flat-square">
  <a href="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml"><img alt="Grid-7 1,208 Tests" src="https://img.shields.io/badge/Grid--7-1%2C208_Tests-22583F?style=flat-square"></a>
  <a href="../nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-22583F?style=flat-square"></a>
  <a href="../DECISIONS.md"><img alt="ADRs 58" src="https://img.shields.io/badge/ADRs-58-2F357F?style=flat-square"></a>
  <a href="../LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-4A545E?style=flat-square"></a>
</p>

## 1. Setup rapido (circa 60 secondi)

1. **Clona il repository** dentro `<workspace>/NK_Hub`:
   ```bash
   git clone https://github.com/erbaldo86/NK-Core.git NK_Hub
   cd NK_Hub
   ```
   Archivio opzionale già pronto: [GitHub Releases (latest)](https://github.com/erbaldo86/NK-Core/releases/latest).
2. **Esegui l'installer** del tuo sistema operativo:
   * **Windows (PowerShell):** `.\nk_docs_and_setup\install.ps1`
   * **Linux / macOS (Bash):** `bash ./nk_docs_and_setup/install.sh`
3. **Apri [`Antigravity.code-workspace`](Antigravity.code-workspace)** in Google Antigravity 2.0 e digita **`"avvia nk hub"`** (oppure **`"avvia generation"`**).
4. **Verifica l'installazione:**
   ```bash
   python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
   python -B -u scripts/platform_runner.py --pytest-isolated
   ```

## 2. Indice documentazione

| Documento | Contenuto |
| :--- | :--- |
| [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md) | Guida completa con trigger, diagnostica e note Drive FS |
| [00_MAPPA_LIBRERIA_NK.md](00_MAPPA_LIBRERIA_NK.md) | Struttura multi-radice e mappa delle cartelle |
| [NIGHT_SHIFT_RUNBOOK.md](NIGHT_SHIFT_RUNBOOK.md) | Esecuzione notturna `Mode A/B` (`STOP_QUEUE`, report) |
| [../nk_genome/validator/CHARTER.md](../nk_genome/validator/CHARTER.md) | Statuto audit `/validate` in sola lettura (`TAS v7`, `M1..M7`, `SARIF 2.1.0`) |
| [../nk_genome/00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) | Indice `O(1)` Tier-0 per `Pentad 4+1`, config e shard |
| [../nk_genome/PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md) | Cronologia rilasci (`prepend-only`) |
| [../DECISIONS.md](../DECISIONS.md) | Registro ADR con catena SHA-256 (`ADR-0001..ADR-0058`) |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) · [../SECURITY.md](../SECURITY.md) · [../LICENSE](../LICENSE) | Guida contributi, sicurezza e Licenza MIT |

## 3. Stato verificato `v2.0.3`

| Area | Valore verificato |
| :--- | :--- |
| **Suite Grid-7 (`Schema v4.3`)** | **`1,208/1,208` verdi** in **`41.06s`** NVMe locale (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) |
| **Contratti e file di test** | **`98/98`** (`C-001..C-098`) · `57` file target (`62` `.py` in `tests/`) |
| **Copertura live** | **`92.63%`** statement · **`86.72%`** true-branch · **`90.91%`** combinata (soglie QBM `>= 92.46% / 86.22% / 90.64%`) |
| **Budget CI (`ci.yml`)** | Singola passata: `ubuntu-latest <= 110.0s` (Azure / `~48s` AWS), `windows-latest <= 120.0s`, NVMe locale `<= 60.0s` |
| **Inventario script** | **`24` indicizzati** (`20` facade top-level, `_boot.py`, `_hook_inline_helpers.py`, `2` schemi `L0`), **`229` `.py`** in `scripts/`, `0` cicli Tarjan |
| **Catalogo e lock** | `6` skill, `4` agenti `Single-SSOT`, `5` nodi Dashboard (`Hub` + `[0]..[4]`), `9` tool MCP, `3` lock SHA-256 (`oracle_lock.json` su `tests/**`) + `EX-06` `gov-seal-v1` |
| **Igiene e ADR** | `monkeypatch_density 0.4332 <= 0.45`, **`58` ADR** (`ADR-0001..ADR-0058`) |

---
<sub>NK Hub `v2.0.3` · by Kronos &amp; Kairos · Core ABI `1.0.0-Generation` · Apri [../README.it.md](../README.it.md) per la panoramica completa.</sub>
