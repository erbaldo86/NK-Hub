# Mappa Ufficiale della Libreria `NK Hub Generation` (`v7.0.0-Generation` / `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)

> **Ambito:** Mappa architetturale per `NK Hub Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `S-OMEGA v1.1`, `Grid-7`).  
> **Milestone Anchor ID:** `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profilo Modello Attivo:** `NK_MODEL_PROFILE=generation` (fallback `carbon`; supporta `neon`, `pro`, `flash`, `argon`, `standard`)  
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
    │   ├── .agents/                  <-- Costituzione, 6 Sub-Agenti GT-14 (6/6 twin), nk-gate, 11 Skill (-22.37%)
    │   ├── .github/                  <-- Presentazione GitHub e CI snellita cross-OS
    │   ├── .staging/                 <-- Sandbox transazionale e corsie isolate (.staging/lanes/<lane_id>/)
    │   ├── nk_docs_and_setup/        <-- Manuali, installer 1-Click, workspace e pacchetto ZIP
    │   ├── nk_genome/                <-- Pentad Sovrana 4+1, SKILL_INDEX.md, repo_map.md e PATCH_NOTES.md
    │   ├── nk_tracking/              <-- Tensor-RSI v3, Handoff V2, 3-Tier, 4 lock SHA-256 e archive/
    │   ├── scripts/                  <-- 39 moduli (32 CLI + 7 schemi L0), _internal/ <= 350 LOC aciclico
    │   └── tests/                    <-- Suite Grid-7 (18 file test G0..G6, 76 contratti, 7/7 GREEN)
    └── NK_External_Projects/         <-- [COMPAT] Percorso legacy compatibile per app isolate
```

`NK Proget/Locale/` ospita tutte le app attive (`compat NK_External_Projects/`) con corsie `.staging/lanes/<lane_id>/`.
`NK Proget/Online/` funge da mirror read-only bloccato da `nk_hook_gate.py`, `win32_2pc_engine.py` e `external_project_scaffolder.py`.
Il file [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

---

## 2. Dettaglio delle Cartelle di `NK_Hub/`

### 2.1 `.agents/`: Costituzione, Plugin `nk-gate`, `6` Sub-Agenti e `11` Skill (`-22.37%`)
* **[AGENTS.md](../.agents/AGENTS.md):** Costituzione operativa snellita (`-22.37%`) con regole `S-OMEGA v1.1`, `RULE-00..RULE-STE100` e `generation`.
* **[plugins.json](../.agents/plugins.json), [hooks.json](../.agents/plugins/nk-gate/hooks.json) e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json):** Plugin unico `nk-gate` in `-S -B -u` e server `nk-sovereign-mcp` in `-I -S -B -u`.
* **I `6` Sub-Agenti Nativi (`GT-14`, parità twin `6/6`):** Tutti disabilitano `enable_subagent_tools` ed `enable_mcp_tools`. Solo `DOM-01` esegue `research`, `browser`, `image-generator` e `nk-sovereign-mcp`:
  * **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** (`DOM-02`, **`write: false`**): Ideazione `L0`, `SCAMPER` e discovery `Mode D`.
  * **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** (`DOM-02`, `write: true`): UX/UI `8px/HSL`, `Generative UI`, DAG Kahn e `Pentad 4+1`.
  * **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** (`DOM-03`, `write: true`): Backend Python async, UI e skill in `.staging/lanes/<lane_id>/`.
  * **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** (`DOM-04`, **`write: false`**): Audit `SAST L1..L3`, DAST sharded, E2E e `SBFL Ochiai`.
  * **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** (`DOM-04`, **`write: false`**): Critic per `6` Gate `CRV`, `1:1` e `q_v2 >= 100.0`.
  * **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** (`DOM-05`, `write: true`): SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md` e `3-Tier`.
* **`skills/NK-*/SKILL.md` (`11` Playbook JIT):** [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) e i `10` nodi `[0]`..`[9]` attivabili dai `16` trigger.

### 2.2 `nk_genome/`: Genoma Sovrano `3-Tier` e Indice `O(1)`
* **[00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) (`Tier-0`):** Router `O(1)` (`<= 950` token) per caricamento progressivo.
* **`Pentad Sovrana 4+1` (`Tier-1` + `Tier-2`):** [idea_canvas.md](../nk_genome/idea_canvas.md), [concept_map.md](../nk_genome/concept_map.md), [structural_tree.md](../nk_genome/structural_tree.md), [implementation_plan.md](../nk_genome/implementation_plan.md) e [repo_map.md](../nk_genome/repo_map.md) con `8` moduli in `nk_genome/modules/`.
* **Registro e Cronologia:** [nk_registry_manifest.json](../nk_genome/nk_registry_manifest.json), [SKILL_INDEX.md](../nk_genome/SKILL_INDEX.md), `shards/DOM-00..06.json`, [saturation_thresholds.json](../nk_genome/configs/saturation_thresholds.json) e [PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md).

### 2.3 `nk_tracking/`: `S-OMEGA v1.1`, `Journal v3`, `4` Lock `SHA-256` e Archivio
* **Controllo e Baseline `Schema v2`:** `active_context.md`, `rsi_telemetry.jsonl` e [quality_baseline.json](../nk_tracking/quality_baseline.json) (fonte unica metriche live).
* **`4` Sigilli `SHA-256` & `lock_refreeze` (`L1`):** [oracle_lock.json](../nk_tracking/oracle_lock.json), [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json), [governance_lock.json](../nk_tracking/governance_lock.json) e [tensor_rsi_lock.json](../nk_tracking/tensor_rsi_lock.json).
* **Archivio & `S-OMEGA v1.1`:** [PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md) custodisce lo storico pre-`5.0.0`. `S-OMEGA v1.1` usa `grant_usage` e `l0_gate` firmati HMAC e `deferred_z2` post-mutex.
* **Memoria `3-Tier`:** `memory_3tier/tier1_active_capsule.json` (`1.200` token su `generation` o `carbon`) con ricerca `BM25 + Cosine RRF`.

### 2.4 `scripts/`, `tests/` e `nk_docs_and_setup/`: Motori, `Grid-7` e Setup
* **`scripts/` (`39` Moduli):** `32` facciate CLI (lazy CLI su `2PC` e Hook) e `7` schemi `L0` su `5` domini. Tutti i sottomoduli `_internal/` rispettano `<= 350` LOC con `8` simboli morti rimossi.
* **`tests/` e `Grid-7` (`7/7 GREEN`, `76` Contratti):** `18` file test `G0..G6` coprono `C-001..C-076`. La CI in [ci.yml](../.github/workflows/ci.yml) verifica smoke `-I -S`, `4` lock e floor `>= 86.0% / >= 82.0%`.
* **Isolamento NVMe (`--pytest-isolated`):** `scripts/platform_runner.py --pytest-isolated` riusa `nvme_base_cache` su `%TEMP%` (`worker_budget <= 12`).
* **`nk_docs_and_setup/`:** [README.it.md](README.it.md), [README.md](README.md), [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md), [install.ps1](install.ps1), [install.sh](install.sh), [requirements.txt](requirements.txt), [Antigravity.code-workspace](Antigravity.code-workspace) e [root_bridge_AGENTS.md](root_bridge_AGENTS.md).

---

## 3. Regola d'Oro per l'Utente

1. Non modificare manualmente i file interni di `NK_Hub/.agents/` o `NK_Hub/scripts/` durante una sessione attiva.
2. Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e avvia la sessione scrivendo `"avvia generation"` o `"avvia ambiente nk"` in chat.
3. Verifica l'ecosistema eseguendo `python -B -u scripts/preflight_health_check.py conflicts --json`, `python -B -u scripts/rsi_convergence_engine.py --verify --strict-verify --diff-aware` e `python -B -u scripts/platform_runner.py --pytest-isolated`.
