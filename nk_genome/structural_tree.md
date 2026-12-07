---
title: "Structural Tree: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Structural Tree`: Topologia `3-Tier`, `483` Moduli Python e `Grid-7`

## 1. Perimetro Strutturale `NK_Hub` (`Core ABI 1.0.0-Generation`)

Il sistema `NK-GEN-9.2.0-CLEAN-CHECKPOINT` (`S-OMEGA v2.0`) separa `.agents/`, `nk_genome/`, `scripts/` (`<= 350` LOC) e `.staging/lanes/<lane_id>/`.
Supporta `8` profili (`neon`, `generation`, `carbon`, `carbon_gen`, `pro`, `flash`, `argon`, `standard`).
Metriche live di test, timing e copertura risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).

| ID | Cartella | Conteggio Reale & Ruolo | Riferimento |
| :--- | :--- | :--- | :--- |
| DIR-01 | `../.agents/` | Bridge zero-discovery verso `NK_Hub` | `AGENTS.md`, `plugins.json`, `skills.json` |
| DIR-02 | `.agents/` | `11` skill compatte (`62.1 KB` tot), `2` regole, `6` agenti `Single-SSOT` in `nk-gate` | `AGENTS.md`, `hooks.json` |
| DIR-03 | `nk_genome/` | Indice `O(1)`, `Pentad 4+1`, `PATCH_NOTES`, `configs/*`, `shards/` (`0` staging) | `00_GENOME_INDEX.md` |
| DIR-04 | `nk_genome/modules/` | `8` moduli `DOM-00..06` e grafi `DAG/DSM/RTM` | `DOM-06*`, `SYSTEM_GRAPHS*` |
| DIR-05 | `scripts/` | `40` facciate top-level (`scripts/` + `schemas/`), `483` file `.py` (`<= 350` LOC) | `nk_sovereign_mcp.py`, `nk_mission_hub.py` |
| DIR-06 | `tests/` | `22` file (`18` suite `G0..G6` + `4` supporto), `684` test, `91` contratti | `conftest.py`, `evals/skill_golden_eval_set.json` |
| DIR-07 | `nk_tracking/` | Telemetria, baseline, `4` lock `SHA-256`, `archive/`, `memory_3tier/` | `internal_integrity_index.json` |
| DIR-08 | `.staging/` | Area `2PC` e corsie `.staging/lanes/<lane_id>/` | `win32_2pc_engine.py` |
| DIR-09 | `nk_docs_and_setup/` | `11` file (`00_MAPPA_LIBRERIA_NK`, `README*`, installer, `LICENSE`, ZIP) | `00_MAPPA_LIBRERIA_NK.md` |

## 2. Albero Canonico (`NK_Hub`)

```text
Root Padre/
+-- NK Proget/ [Locale/<Nome>/ (.staging/ + 2PC) | Online/<Nome>/ (RO)]
+-- %LOCALAPPDATA%/nk_hub/ [chiavi HMAC, governance_nonces.json, ledgers/, push_ledger/]
+-- Antigravity/ [.agents/ bridge -> NK_Hub/ (Core ABI 1.0.0-Generation)]
    +-- .agents/ [AGENTS.md, rules/ (2), 11 skills/, workflows/nk_wave_dispatch.py, plugins/nk-gate/ (6 agents/*.md, 9 MCP)]
    +-- .staging/lanes/<lane_id>/
    +-- nk_genome/ [00_GENOME_INDEX, Pentad 4+1, PATCH_NOTES, configs/, shards/ (DOM-00..06.json), modules/]
    +-- scripts/ [40 facciate scripts/ + schemas/, 483 .py totali con _internal/ <= 350 LOC, 0 cicli Tarjan]
    +-- tests/ [22 file: 18 suite G0..G6 (684 test, 91 contratti) + __init__.py, conftest.py, stress/__init__.py, evals/]
    +-- nk_tracking/ [quality_baseline.json, 4 lock SHA-256, internal_integrity_index.json, archive/, memory_3tier/]
    +-- nk_docs_and_setup/ [11 file: manuali, mappa, guida, installer, workspace, LICENSE, root_bridge_AGENTS, ZIP]
```

## 3. Regole di Igiene Workspace (`S-OMEGA v2.0`)

1. **Separazione App:** Nuove app in `NK Proget/Locale/`. `.gitignore` esclude `nk_diagnostics/` e `tensor_sessions/`.
2. **Corsie Isolate:** Ogni builder opera in `.staging/lanes/<lane_id>/` con lease `7200s` e `PAUSED_COMPACT`.
3. **Autonomia `4-Tier` & Regimi:** `TIER_C` usa `TIER_ALL` e `9` prove con canary un-overlaid; `regime_selector.py` governa `R0..R4`.
4. **Topologia `Grid-7`:** `18` file suite (`22` totali) coprono `91` contratti e `684` test. Valori live in [quality_baseline.json](../nk_tracking/quality_baseline.json).
5. **Archivio & Capsula `3-Tier`:** `nk_tracking/archive/` custodisce storico e brief archiviati; `tier1_active_capsule.json` resta `<= 350` token.
