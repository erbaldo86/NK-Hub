# Mappa Ufficiale della Libreria `NK Hub Generation` (`1.0.0-Generation` / `NK-GEN-9.1.0-CLEAN-CHECKPOINT`)

> **Ambito:** Mappa architetturale per `NK Hub Generation` (`v9.1.0`, `S-OMEGA v2.0`, `Grid-7`).  
> **Milestone Anchor ID:** `NK-GEN-9.1.0-CLEAN-CHECKPOINT`  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profili Modello (`8`):** `neon`, `generation` (attivo), `carbon` (fallback), `carbon_gen`, `pro`, `flash`, `argon`, `standard`  
> **Documenti Collegati:** **[Manuale Italiano](README.it.md)** | **[English Manual](README.md)** | **[Guida Installazione ZIP](GUIDA_INSTALLAZIONE.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Isolamento Fisico Multi-Radice (`[RULE-PROJECT-ISOLATION]`)

L'archivio [`NK_Hub_OneClick_Package.zip`](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip) e il workspace separano bridge, motore e applicazioni utente:

```text
Root Workspace Padre (es. Workspace/)
├── NK Proget/
│   ├── Locale/<Nome>/                <-- [PROGETTI UTENTE] App locali sviluppate in .staging/ via 2PC
│   └── Online/<Nome>/                <-- [MIRROR SOLA LETTURA] Mirror di rilascio bloccato in scrittura
└── Antigravity/                      <-- Cartella principale di lavoro (Workspace Root)
    ├── .agents/                      <-- [BRIDGE] Scoperta immediata Zero-Discovery
    │   ├── AGENTS.md
    │   ├── plugins.json
    │   └── skills.json
    ├── NK_Hub/                       <-- [LIBRERIA SOVRANA] Core ABI 1.0.0-Generation
    │   ├── .agents/                  <-- Costituzione, rules/ (2), 6 Agenti Single-SSOT in nk-gate, 11 Skill (62.1 KB)
    │   ├── .github/                  <-- Presentazione GitHub v9.1.0 e CI cross-OS
    │   ├── .staging/                 <-- Sandbox transazionale e corsie isolate (.staging/lanes/<lane_id>/)
    │   ├── nk_docs_and_setup/        <-- 11 file: manuali, mappa, installer 1-Click, workspace, LICENSE e ZIP
    │   ├── nk_genome/                <-- 00_GENOME_INDEX, Pentad 4+1, SKILL_INDEX, configs/, shards/, PATCH_NOTES
    │   ├── nk_tracking/              <-- Baseline (684 test), 4 lock SHA-256, internal_integrity_index, 3-Tier, archive/
    │   ├── scripts/                  <-- 40 facciate (scripts/ + schemas/), 483 moduli .py (_internal <= 350 LOC)
    │   └── tests/                    <-- 22 file totali: 18 suite Grid-7 (G0..G6, 91 contratti) + 4 file supporto
    └── NK_External_Projects/         <-- [COMPAT] Percorso legacy compatibile per app isolate
```

`NK Proget/Locale/` ospita le app attive con corsie `.staging/lanes/<lane_id>/`.
`NK Proget/Online/` funge da mirror read-only bloccato da `nk_hook_gate.py`, `win32_2pc_engine.py` e `external_project_scaffolder.py`.
Il file [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

---

## 2. Dettaglio delle Cartelle di `NK_Hub/`

### 2.1 `.agents/`: Costituzione, Regole, `nk-gate`, `6` Agenti Single-SSOT e `11` Skill
* **[AGENTS.md](../.agents/AGENTS.md):** Costituzione compatta (`62.1 KB` totali) per `S-OMEGA v2.0`, `4-Tier`, regimi `R0..R4` e `[RULE-00]..[RULE-CAPSULE-RECEIPT]`.
* **[win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) & [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md):** Regole I/O Windows, SQLite WAL, `pytest` NVMe e comandi CLI verificati.
* **[plugins.json](../.agents/plugins.json), [hooks.json](../.agents/plugins/nk-gate/hooks.json) e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json):** Plugin `nk-gate` in `-I -S -B -u` e `nk-sovereign-mcp` a `9` tool (`nk_git_push` incluso).
* **I `6` Sub-Agenti Single-SSOT (`GT-14`):** Disabilitano `enable_subagent_tools` ed `enable_mcp_tools`. Solo `DOM-01` usa `research`, `browser`, `image-generator` e `nk-sovereign-mcp`:
  * **[NK-Arch-Specifier](../.agents/plugins/nk-gate/agents/NK-Arch-Specifier.md)** (`DOM-02`, **`write: false`**): Ideazione `L0`, `SCAMPER` e discovery `Mode D`.
  * **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** (`DOM-02`, `write: true`): UX/UI `8px/HSL`, `Generative UI`, DAG Kahn e `Pentad 4+1`.
  * **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** (`DOM-03`, `write: true`): Backend Python async, UI e skill in `.staging/lanes/<lane_id>/`.
  * **[NK-Security-DAST-Auditor](../.agents/plugins/nk-gate/agents/NK-Security-DAST-Auditor.md)** (`DOM-04`, **`write: false`**): Audit `SAST L1..L3`, DAST, E2E e `SBFL Ochiai`.
  * **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** (`DOM-04`, **`write: false`**): Critic per `6` Gate `CRV`, `1:1` e `q_v2 >= 100.0`.
  * **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** (`DOM-05`, `write: true`): SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md` e `3-Tier`.
* **`skills/NK-*/SKILL.md` (`11` Playbook JIT):** [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) e i `10` nodi `[0]`..`[9]` attivabili dai `16` trigger.

### 2.2 `nk_genome/`: Genoma Sovrano `3-Tier` e Indice `O(1)`
* **[00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) (`Tier-0`):** Router `O(1)` (`<= 950` token) per `Pentad 4+1`, `PATCH_NOTES.md`, `configs/*` e `4` lock.
* **`Pentad Sovrana 4+1` (`Tier-1` + `Tier-2`):** [idea_canvas.md](../nk_genome/idea_canvas.md), [concept_map.md](../nk_genome/concept_map.md), [structural_tree.md](../nk_genome/structural_tree.md), [implementation_plan.md](../nk_genome/implementation_plan.md) e [repo_map.md](../nk_genome/repo_map.md) con `8` moduli `nk_genome/modules/`.
* **Registro, Config e Cronologia:** [nk_registry_manifest.json](../nk_genome/nk_registry_manifest.json), [SKILL_INDEX.md](../nk_genome/SKILL_INDEX.md), `shards/DOM-00..06.json` (`0` staging), [saturation_thresholds.json](../nk_genome/configs/saturation_thresholds.json), `configs/tensor_rsi/*` e [PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md).

### 2.3 `nk_tracking/`: `S-OMEGA v2.0`, `4-Tier`, `4` Lock `SHA-256` e Archivio
* **Controllo e Baseline `Schema v2`:** `active_context.md`, `rsi_telemetry.jsonl`, [internal_integrity_index.json](../nk_tracking/internal_integrity_index.json) e [quality_baseline.json](../nk_tracking/quality_baseline.json) (`684` test `Grid-7`).
* **`4` Sigilli `SHA-256` & `lock_refreeze`:** [oracle_lock.json](../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../nk_tracking/governance_lock.json) e [tensor_rsi_lock.json](../nk_tracking/tensor_rsi_lock.json).
* **Autonomia `S-OMEGA v2.0` (`4-Tier`):** `TIER_A`, `TIER_B` (`6` prove), `TIER_C` autonomo (`TIER_ALL`, `9` prove, canary strict, rollback) e `TIER_REDLINE` immutabile.
* **Compact & Regimi:** `/compact -> procedi` gestisce `PAUSED_COMPACT`, `compaction_epoch` e lease `7200s`; `regime_selector.py` orchestra `R0..R4` (`/swarm`, `/teamwork`).

### 2.4 `scripts/`, `tests/` e `nk_docs_and_setup/`: Motori, `Grid-7` e Setup
* **`scripts/` (`40` Facciate e `483` Moduli Python Totali):**
  * I `7` contratti `L0` sono `dual_ledgers`, `dual_ledgers_models`, `handoff_contracts`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts` e `test_grid_contracts`.
  * **`28/28` pacchetti `scripts/_internal/` (`<= 350` LOC con `QD-INTERNAL-MAX-LOC`, `0` cicli Tarjan):**
    * `ast_guard_validator`, `ast_repo_mapper`, `auto_heal_pipeline`, `builder_mutation_gate`, `dast_sandbox_runner`, `external_project_scaffolder`, `healing_snapshot_rollback`, `memory_3tier_engine`, `nk_acs_fastguard`.
    * `nk_common`, `nk_compliance_checker`, `nk_context_sentry`, `nk_hook_gate`, `nk_mission_hub`, `nk_registry_indexer`, `nk_session_bootstrap`, `nk_session_handoff`, `nk_sovereign_mcp`.
    * `nk_transcript_tools`, `oracle_evaluator_l3`, `preflight_health_check`, `quality_baseline_manager`, `rsi_convergence_engine`, `safe_cleanup_dev_servers`, `sbfl_pytest_bridge`, `tensor_rsi`, `vibe_sprint_router`, `win32_2pc_engine`.
* **`tests/` (`22` File Totali):** Include `18` suite `Grid-7` (`G0..G6`, `91` contratti, `684/684 PASS`) più `4` file di supporto (`__init__.py`, `conftest.py`, `stress/__init__.py`, `evals/skill_golden_eval_set.json`). La CI in [ci.yml](../.github/workflows/ci.yml) verifica smoke `-I -S` (`9` tool), `4` lock e floor `>= 86.0% / >= 82.0%`.
* **Isolamento NVMe (`--pytest-isolated`):** `scripts/platform_runner.py --pytest-isolated` usa `platform_runner_cache.py` e `nvme_base_cache` su `%TEMP%` (`worker_budget <= 12`).
* **`nk_docs_and_setup/` (`11` File Totali):** Include [00_MAPPA_LIBRERIA_NK.md](00_MAPPA_LIBRERIA_NK.md), [README.it.md](README.it.md), [README.md](README.md), [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md), [install.ps1](install.ps1), [install.sh](install.sh). Include inoltre [requirements.txt](requirements.txt), [Antigravity.code-workspace](Antigravity.code-workspace), [root_bridge_AGENTS.md](root_bridge_AGENTS.md), [LICENSE](LICENSE) e `NK_Hub_OneClick_Package.zip`.

---

## 3. Regola d'Oro per l'Utente

1. Non modificare manualmente i file interni di `NK_Hub/.agents/` o `NK_Hub/scripts/` durante una sessione attiva.
2. Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e avvia la sessione scrivendo `"avvia generation"` o `"avvia ambiente nk"` in chat.
3. Verifica l'ecosistema eseguendo `preflight_health_check.py conflicts --json`, `rsi_convergence_engine.py --verify --strict-verify --diff-aware` e `platform_runner.py --pytest-isolated`.
