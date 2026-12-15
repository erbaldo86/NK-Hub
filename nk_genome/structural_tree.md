---
title: "Structural Tree: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Structural Tree`: Topologia `3-Tier`, `203` Moduli Python e `Grid-7`

## 1. Perimetro Strutturale `NK_Hub` (`1.0.0-Generation`, NTFS `C:\Antigravity\`)

Il sistema (`Core ABI 1.0.0-Generation`, `ADR-0001..ADR-0025`) opera su NTFS locale `C:\Antigravity\` senza junction né symlink (`G:\` backup DR freddo).
Supporta `2` profili (`generation` e `standard`) con `203` file `.py` in `scripts/` (`<= 600` LOC, `scc_cycle_count = 0`).
Metriche live Schema `v4.2` (`894` test su floor `>= 874`, `38.44s` non-cov / `47.34s` cov `<= 60.0s`, `92.90%` stmt, `86.54%` true_branch, `91.05%` combined) e floor in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| ID | Cartella | Conteggio Reale & Ruolo | Riferimento |
| :--- | :--- | :--- | :--- |
| DIR-01 | `../.agents/` | Bridge zero-discovery verso `NK_Hub` | `AGENTS.md`, `plugins.json`, `skills.json` |
| DIR-02 | `.agents/` | `6` skill, `2` regole LF-only, `4` agenti `Single-SSOT` in `nk-gate` (`15` `.md <= 17.85 KB`) | `AGENTS.md`, `hooks.json` |
| DIR-03 | `nk_genome/` | Indice `O(1)`, `Pentad 4+1`, `PATCH_NOTES`, `configs/*`, `shards/` (`0` staging) | `00_GENOME_INDEX.md` |
| DIR-04 | `nk_genome/modules/` | `8` moduli `DOM-00..06` e grafi `DAG/DSM/RTM` | `DOM-06*`, `SYSTEM_GRAPHS*` |
| DIR-05 | `scripts/` | `18` top-level (`16` CLI + `_boot.py` + `__init__.py`), `3` `schemas/`, `203` `.py` (`<= 600` LOC) | `nk_sovereign_mcp.py`, `adr_engine.py` |
| DIR-06 | `tests/` | `57` file `.py` (`894` test `Grid-7` Schema `v4.2` `7/7` cap `T2`, `95` contratti) | `conftest.py`, `fakes/sovereign_fakes.py` |
| DIR-07 | `nk_tracking/` | Telemetria, baseline, `3` lock `SHA-256`, `archive/`, `memory_3tier/` | `internal_integrity_index.json` |
| DIR-08 | `.staging/` | Area `2PC` e corsie `.staging/lanes/<lane_id>/` | `win32_2pc_engine.py` |
| DIR-09 | `nk_docs_and_setup/` | Documenti setup, mappa, guida, installer, workspace, `LICENSE` e ZIP | `README.it.md` |

## 2. Albero Canonico (`C:\Antigravity\`)

```text
C:\Antigravity\
+-- NK Proget\ [Locale\<Nome>\ (.staging\ + 2PC + DECISIONS.md) | Online\<Nome>\ (RO)]
+-- %LOCALAPPDATA%\nk_hub\ [chiavi HMAC, governance_nonces.json, ledgers\, push_ledger\]
+-- .agents\ [AGENTS.md, plugins.json, skills.json -> bridge zero-discovery]
+-- NK_Hub\ [Core ABI 1.0.0-Generation, DECISIONS.md (ADR-0001..ADR-0025)]
    +-- .agents\ [AGENTS.md, rules\ (2), 6 skills\, plugins\nk-gate\ (4 agents\*.md, 9 MCP)]
    +-- .staging\lanes\<lane_id>\
    +-- nk_genome\ [00_GENOME_INDEX, Pentad 4+1, PATCH_NOTES, configs\, shards\ (DOM-00..06.json), modules\]
    +-- scripts\ [16 CLI + _boot.py + __init__.py (18 top-level), 3 schemas\ L0, 203 .py <= 600 LOC, 0 cicli Tarjan]
    +-- tests\ [57 file .py: Grid-7 7/7 cap T2 (894 test, 95 contratti) + fakes\, evals\, stress\]
    +-- nk_tracking\ [quality_baseline.json, 3 lock SHA-256, internal_integrity_index.json, archive\, memory_3tier\]
    +-- nk_docs_and_setup\ [manuali it/en, guida, install.ps1/.sh, Antigravity.code-workspace, LICENSE, ZIP]
```

## 3. Regole di Igiene Workspace (`S-OMEGA v2.0`)

1. **Separazione App & DR:** Nuove app in `C:\Antigravity\NK Proget\Locale\`; `G:\` resta backup DR freddo. `.gitignore` esclude `nk_diagnostics/` e `tensor_sessions/`.
2. **Corsie Isolate:** Ogni builder opera in `.staging/lanes/<lane_id>/` con lease `7200s` e `PAUSED_COMPACT`.
3. **Autonomia `4-Tier` & `3-Lane`:** `TIER_C` usa `TIER_ALL` e `9` prove con canary un-overlaid; `3-Lane` applica `ADR_NONE`/`ADR_LITE`/`ADR_COUNCIL`.
4. **Topologia `Grid-7` Schema `v4.2`:** `57` file `.py` coprono `95` contratti e `894` test (`38.44s` non-cov / `47.34s` cov `<= 60.0s`, `92.90%` stmt, `86.54%` true_branch, `91.05%` combined). Valori baseline in [quality_baseline.json](../nk_tracking/quality_baseline.json).
5. **Archivio & Capsula `3-Tier`:** `nk_tracking/archive/` custodisce lo storico; `tier1_active_capsule.json` resta `<= 350` token.
