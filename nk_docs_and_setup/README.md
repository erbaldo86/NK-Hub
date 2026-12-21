<div align="right">
<sub>🌐 <strong>English</strong> · <a href="README.it.md">Italiano</a> · <a href="../README.md">Root Showcase</a></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="../docs/assets/hero-light.svg">
    <img alt="NK Hub — Setup Mirror (v2.0.3)" src="../docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

# NK Hub `v2.0.3` — Setup Documentation Mirror

> **Live Showcase:** This file is a setup-scoped mirror synced to **`v2.0.3`** (`NK-HUB-2.0.3-Hardening-And-Opt-Tail` + `NK-HUB-CI-FIX-R8`, Core ABI `1.0.0-Generation`, HEAD `fe9bf9d`). See the primary root showcase at **[../README.md](../README.md)** ([Italian](../README.it.md)).

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Hub/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-2563eb"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-0d9488">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="Grid-7 1,208/1,208 PASS" src="https://img.shields.io/badge/Grid--7-1%2C208%2F1%2C208_PASS-16a34a"></a>
  <a href="../nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-059669"></a>
  <a href="../DECISIONS.md"><img alt="ADRs 57" src="https://img.shields.io/badge/ADRs-57-4f46e5"></a>
  <a href="../LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate"></a>
</p>

## 1. Quick Setup (60 Seconds)

1. **Clone the repository** into `<workspace>/NK_Hub`:
   ```bash
   git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
   cd NK_Hub
   ```
   *(Optional pre-packaged archive: download from [GitHub Releases (latest)](https://github.com/erbaldo86/NK-Hub/releases/latest).)*
2. **Run the installer** for your OS:
   * **Windows (PowerShell):** `.\nk_docs_and_setup\install.ps1`
   * **Linux / macOS (Bash):** `bash ./nk_docs_and_setup/install.sh`
3. **Open [`Antigravity.code-workspace`](Antigravity.code-workspace)** in Google Antigravity 2.0 and type **`"avvia nk hub"`** (or **`"avvia generation"`**).
4. **Verify your install:**
   ```bash
   python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
   python -B -u scripts/platform_runner.py --pytest-isolated
   ```

## 2. Docs & Governance Index

| Document | Purpose |
| :--- | :--- |
| [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md) | Full installation, triggers, diagnostics, and Drive FS troubleshooting |
| [00_MAPPA_LIBRERIA_NK.md](00_MAPPA_LIBRERIA_NK.md) | Workspace isolation layout and directory-by-directory map |
| [NIGHT_SHIFT_RUNBOOK.md](NIGHT_SHIFT_RUNBOOK.md) | Autonomous overnight `Mode A/B` queue operations (`STOP_QUEUE`, report) |
| [../nk_genome/validator/CHARTER.md](../nk_genome/validator/CHARTER.md) | Clean-room `/validate` (`NK-Verify / TAS v7`, `M1..M7`, `SARIF 2.1.0`) |
| [../nk_genome/00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) | `O(1)` Tier-0 router for `Pentad 4+1`, configs, and shards |
| [../nk_genome/PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md) | Chronological release history (`prepend-only`) |
| [../DECISIONS.md](../DECISIONS.md) | SHA-256 chained ADR log (`ADR-0001..ADR-0057`) |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) · [../SECURITY.md](../SECURITY.md) · [../LICENSE](../LICENSE) | Contribution workflow, disclosure policy, and MIT License |

## 3. Verified `v2.0.3` Snapshot (HEAD `fe9bf9d`)

| Area | Verified Fact |
| :--- | :--- |
| **Grid-7 Suite (`Schema v4.3`)** | **`1,208/1,208 PASS`** in **`41.06s`** local NVMe (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) |
| **Contracts & Test Files** | **`98/98`** (`C-001..C-098`) · `57` target files (`62` `.py` under `tests/`) |
| **Live Coverage** | **`92.63%`** statement · **`86.72%`** true-branch · **`90.91%`** combined (QBM floors `>= 92.46% / 86.22% / 90.64%`) |
| **CI Budgets (`ci.yml`)** | Single-run coverage: `ubuntu-latest <= 110.0s` (Azure / `~48s` AWS), `windows-latest <= 120.0s`, local NVMe `<= 60.0s` |
| **Scripts Inventory** | **`24` indexed scripts** (`20` top-level facades + `_boot.py` + `_hook_inline_helpers.py` + `2` `L0` schemas), **`229` `.py`** in `scripts/`, `0` Tarjan cycles |
| **Catalog & Locks** | `6` skills, `4` `Single-SSOT` sub-agents, `5` Dashboard nodes (`Hub` + `[0]..[4]`), `9` Sovereign MCP tools, `3` SHA-256 locks (`oracle_lock.json` scoped to `tests/**`) + `EX-06` `gov-seal-v1` |
| **Hygiene & ADRs** | `monkeypatch_density 0.4332 <= 0.45`, **`57` ADRs** (`ADR-0001..ADR-0057`, `ADR-0057` appended in this promotion) |

---
<sub>NK Hub `v2.0.3` · Core ABI `1.0.0-Generation` · See [../README.md](../README.md) for the full visual walkthrough and architecture deep-dive.</sub>
