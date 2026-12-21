---
title: "Structural Tree: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Structural Tree`: Topologia `3-Tier`, `229` Moduli Python e `Grid-7`

## 1. Perimetro Strutturale `NK_Hub` (`2.0.4`, Core ABI `1.0.0-Generation`)

Il sistema (`ADR-0001..ADR-0057`) gira su NTFS `C:\Antigravity\` senza junction né symlink (`G:\` backup DR freddo).
Supporta `2` profili (`generation`, `standard`), `229` file `.py` in `scripts/` (`24` indicizzati, `0` cicli Tarjan, top-level `<= 600` LOC, `_internal 800/1200` per `ADR-0041`).
HEAD `fe9bf9d` Schema `v4.3`: `1.208/1.208 PASS` (`41.06s` NVMe), `98/98` contratti, `92.63%` stmt, `86.72%` branch, `90.91%` comb; floor in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| ID | Cartella | Conteggio Reale & Ruolo | Riferimento |
| :--- | :--- | :--- | :--- |
| DIR-01 | `../.agents/` | Bridge zero-discovery verso `NK_Hub` | `AGENTS.md`, `plugins.json`, `skills.json` |
| DIR-02 | `.agents/` | `6` skill, `2` regole, `5` workflow, `4` agenti `Single-SSOT` | `AGENTS.md`, `hooks.json` |
| DIR-03 | `nk_genome/` | Indice `O(1)`, `Pentad 4+1`, `PATCH_NOTES`, `configs/*`, `shards/` | `00_GENOME_INDEX.md` |
| DIR-04 | `nk_genome/modules/` | `8` moduli `DOM-00..06` e grafi `DAG/DSM/RTM` | `DOM-06*`, `SYSTEM_GRAPHS*` |
| DIR-05 | `scripts/` | `24` indicizzati, `229` `.py` (`<= 600` top-level, `800/1200` `_internal`) | `nk_sovereign_mcp.py`, `nk_verify_engine.py` |
| DIR-06 | `tests/` | `62` `.py` (`57` target `Grid-7` Schema `v4.3`, `1.208` test, `98` contratti) | `conftest.py`, `fakes/` |
| DIR-07 | `nk_tracking/` | Telemetria, baseline, `3` lock `SHA-256`, `archive/`, `memory_3tier/` | `internal_integrity_index.json` |
| DIR-08 | `.staging/` | Area `2PC` e corsie `.staging/lanes/<lane_id>/` | `win32_2pc_engine.py` |
| DIR-09 | `nk_docs_and_setup/` & root | Guide, installer, `README.md`, `README.it.md`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/assets/*.svg` | `README.md` |

## 2. Albero Canonico (`C:\Antigravity\`)

```text
C:\Antigravity\
+-- NK Proget\ [Locale\<Nome>\ (2PC) | Online\<Nome>\ (RO)]
+-- %LOCALAPPDATA%\nk_hub\ [HMAC, nonces, ledgers\, push_ledger\]
+-- .agents\ [AGENTS.md, plugins.json, skills.json]
+-- NK_Hub\ [ABI 1.0.0-Generation, DECISIONS.md (ADR-0001..0057)]
    +-- README.md, README.it.md, LICENSE, CONTRIBUTING.md, SECURITY.md
    +-- docs\assets\ [6 SVG Dark/Light]
    +-- .agents\ [rules\ (2), workflows\ (5), 6 skills\, nk-gate\ (4 agents, 9 MCP)]
    +-- .staging\lanes\<lane_id>\
    +-- nk_genome\ [00_GENOME_INDEX, Pentad, PATCH_NOTES, configs\, shards\, modules\]
    +-- scripts\ [24 indicizzati, 229 .py, 0 cicli, <= 600 / 800-1200 LOC]
    +-- tests\ [62 .py, 57 target Grid-7 (1.208 test, 98 contr.), fakes\, stress\]
    +-- nk_tracking\ [quality_baseline.json, 3 lock, archive\, memory_3tier\]
    +-- nk_docs_and_setup\ [guide it/en, install.ps1/.sh, .code-workspace]
```

## 3. Regole di Igiene Workspace (`S-OMEGA v2.0`)

1. **Separazione App & DR:** App in `NK Proget\Locale\`; `G:\` backup DR freddo. `NK_Cabina v3.0` isola il control plane (`ADR-0040/0045/0048/0051`).
2. **Corsie & Coda:** Ogni builder usa `.staging/lanes/<lane_id>/`. `nk_night_queue.py` gestisce la coda notturna; `nk_janitor.py` bonifica residui e capsule.
3. **Topologia `Grid-7` Schema `v4.3`:** `G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144` (`p0=13`), `98/98` contratti, `41.06s` NVMe.
4. **CI Cross-OS:** `ubuntu-latest <= 110.0s`, `windows-latest <= 120.0s`, NVMe locale `<= 60.0s`.
5. **Community Root:** Vetrina bilingue senza link ZIP obsoleti (`README.md`, `README.it.md`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/assets/*.svg`).
