# Mappa Ufficiale della Libreria `NK Hub Generation` (`v5.0.1-Generation` / `NK-GEN-5.0.1-OPT-MERGED`)

> **Ambito:** Mappa architetturale per `NK Hub Generation` (`NK-GEN-5.0.1-OPT-MERGED`, `Grid-7`).  
> **Milestone Anchor ID:** `NK-GEN-5.0.1-OPT-MERGED`  
> **Core Engine ABI:** `1.0.0-Generation`  
> **Profilo Modello Attivo:** `NK_MODEL_PROFILE=generation` (fallback `carbon`; supporta `neon`, `pro`, `flash`, `argon`, `standard`)  
> **Documenti Collegati:** **[🇮🇹 Manuale Italiano](README.it.md)** | **[🇬🇧 English Manual](README.md)** | **[📖 Guida Installazione ZIP](GUIDA_INSTALLAZIONE.md)** | **[📋 Patch Notes](../nk_genome/PATCH_NOTES.md)**

---

## 1. Isolamento Fisico Multi-Radice (`[RULE-PROJECT-ISOLATION]`)

L'archivio [`NK_Hub_OneClick_Package.zip`](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip) e il workspace separano bridge, libreria motore e applicazioni utente:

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
    │   ├── .agents/                  <-- Costituzione, 6 Sub-Agenti GT-14, plugin nk-gate v4 e 11 Skill
    │   ├── .github/                  <-- Presentazione GitHub, CI cross-OS e template issue
    │   ├── .staging/                 <-- Sandbox transazionale e corsie isolate (.staging/lanes/<lane_id>/)
    │   ├── nk_docs_and_setup/        <-- Manuali, installer 1-Click, workspace e pacchetto ZIP
    │   ├── nk_genome/                <-- Pentad Sovrana 4+1, SKILL_INDEX.md, repo_map.md e PATCH_NOTES.md
    │   ├── nk_tracking/              <-- Tensor-RSI v3, NKHandoffEngine v2, memoria 3-Tier e 4 sigilli SHA-256
    │   ├── scripts/                  <-- 37 moduli su 5 domini, 6 schemi L0 e _internal/ aciclico (<= 400 LOC)
    │   └── tests/                    <-- Suite Grid-7 (7 griglie G0..G6, 18 file test, 161 Golden Tests NVMe)
    └── NK_External_Projects/         <-- [COMPAT] Percorso legacy compatibile per app isolate
```

`NK Proget/Locale/` ospita tutte le app attive (`compat NK_External_Projects/`) con corsie isolate `.staging/lanes/<lane_id>/`.
`NK Proget/Online/` funge da mirror read-only bloccato da `nk-gate v4`, `win32_2pc_engine.py` e `external_project_scaffolder.py`.

---

## 2. Dettaglio delle Cartelle di `NK_Hub/`

### 2.1 `.agents/`: Costituzione, Plugin `nk-gate v4`, `6` Sub-Agenti e `11` Skill
* **[AGENTS.md](../.agents/AGENTS.md):** Costituzione operativa con `Core Engine ABI 1.0.0-Generation`, regole `RULE-00..RULE-STE100`, `[RULE-WIN32-ISOLATED-PYTEST]` e profilo `generation`.
* **[plugins.json](../.agents/plugins.json) e [hooks.json](../.agents/plugins/nk-gate/hooks.json):** Unico manifesto `nk-gate v4` (`ast_alias_guard.py`, `guard_helpers_v4.py`, `ast_inline_guard.py`) in `python -S -B -u`.
* **I `6` Sub-Agenti Nativi (`GT-14`, `.agents/agents/*/agent.md`):** Tutti operano senza sub-agenti né MCP diretti (`enable_subagent_tools: false`, `enable_mcp_tools: false`). Solo `DOM-01 Orchestrator-Direct` esegue `research`, `browser` (`chrome-devtools-mcp`) e `image-generator`:
  * **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** (`DOM-02`, **`write: false`**): Ideazione `L0`, `SCAMPER` e discovery `Mode D` senza scrivere DAG o OpenAPI.
  * **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** (`DOM-02`, `write: true`): UX/UI `8px/HSL`, `Generative UI`, DAG di Kahn, OpenAPI `3.0` e `Pentad Sovrana 4+1` in `.staging/nk_genome/`.
  * **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** (`DOM-03`, `write: true`): Backend Python async, React/Next.js/Tailwind e skill in `.staging/` o `.staging/lanes/<lane_id>/`.
  * **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** (`DOM-04`, **`write: false`**): Audit `SAST L1/L2/L3`, DAST sandbox, telemetria Browser E2E e RCA `SBFL Ochiai`.
  * **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** (`DOM-04`, **`write: false`**): Critic per `6` Gate `CRV`, allineamento `1:1`, DAG di Kahn e $\Delta_k = 0$.
  * **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** (`DOM-05`, `write: true`): Sincronizzazione SSOT, `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md`, ratchet e memoria `3-Tier`.
* **`skills/NK-*/SKILL.md` (`11` Playbook JIT):** [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) e i `10` nodi `[0]`..`[9]` attivabili dai `16` trigger (`8` legacy più `8` `Generation`).

### 2.2 `nk_genome/`: Genoma Sovrano `3-Tier` e Indice `O(1)`
* **[00_GENOME_INDEX.md](../nk_genome/00_GENOME_INDEX.md) (`Tier-0`):** Router `O(1)` (`<= 950` token) per caricamento progressivo.
* **`Pentad Sovrana 4+1` (`Tier-1` + `Tier-2`):** Include [idea_canvas.md](../nk_genome/idea_canvas.md), [concept_map.md](../nk_genome/concept_map.md), [structural_tree.md](../nk_genome/structural_tree.md), [implementation_plan.md](../nk_genome/implementation_plan.md) e [repo_map.md](../nk_genome/repo_map.md). Contiene gli `8` moduli in `nk_genome/modules/` incluso [SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md](../nk_genome/modules/SYSTEM_GRAPHS_DAG_DSM_RTM_HEATMAP.md).
* **Registro, Soglie e Cronologia:** [nk_registry_manifest.json](../nk_genome/nk_registry_manifest.json), [SKILL_INDEX.md](../nk_genome/SKILL_INDEX.md), `shards/DOM-00..06.json`, [saturation_thresholds.json](../nk_genome/configs/saturation_thresholds.json), `configs/tensor_rsi/` e [PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md).

### 2.3 `nk_tracking/`: `Tensor-RSI v3`, `Journal v3`, `NKHandoffEngine v2` e `4` Sigilli `SHA-256`
* **Controllo e Baseline `Schema v2`:** `active_context.md`, `rsi_telemetry.jsonl` e [quality_baseline.json](../nk_tracking/quality_baseline.json). Certifica `161/161 PASS` (`133` `-m fast` in `5.75s`), `14.54s <= 28.0s`, `statement 67.72%`, `true_branch 50.82%` e `combined 62.86%`.
* **`4` Sigilli `SHA-256` & `lock_refreeze` (`L1`):** [oracle_lock.json](../nk_tracking/oracle_lock.json) (`441` file) e [governance_lock.json](../nk_tracking/governance_lock.json) (`354` file). Include [oracle_lock_holdout.json](../nk_tracking/oracle_lock_holdout.json) (`2` file) e [tensor_rsi_lock.json](../nk_tracking/tensor_rsi_lock.json) (`2` file) con refreeze `L1`.
* **Control Plane Parallel & Continuità:** `Tensor-RSI v3` gestisce `lane_registry` (`.staging/lanes/<lane_id>/` via `--step lane-*`), `ACTIVE.json`, `trsi1` HMAC e `nonce_store.py`. `Commit Train` (`--commit-train`, `--consolidate-sublanes`) usa `Journal v3` con firma HMAC-SHA256 e WAL isolato per repository. `NKHandoffEngine v2` applica whitelist `35` chiavi ed `Epistemic Firewall`.
* **Memoria `3-Tier`:** `memory_3tier/tier1_active_capsule.json` (`1.200` token su `generation` o `carbon`) con ricerca ibrida `BM25 + Cosine RRF`.

### 2.4 `scripts/`, `tests/` e `nk_docs_and_setup/`: Motori, Piramide `Grid-7` e Setup
* **`scripts/` (`37` Moduli):** `31` facciate CLI e `6` schemi `L0` su `5` domini. I moduli `_internal/` restano aciclici entro `400` LOC e ricevono indurimento `5/5` mutazione (`NK-GEN-5.0.1-OPT-MERGED`).
* **Comandi Operativi:** Espone `preflight_health_check.py conflicts|waves`, `safe_cleanup_dev_servers.py --lease-op`, `deterministic_api_cache.py --scope` e `auto_heal_pipeline.py --lane-id/--stage-dir`. I contatori ufficiali risiedono in [nk_registry_manifest.json](../nk_genome/nk_registry_manifest.json).
* **`tests/` e Piramide `Grid-7` (`7` Griglie, `18` File):** Esegue `161` test (`G0:29 G1:25 G2:21 G3:27 G4:18 G5:21 G6:20`, `70/70` contratti) in `14.54s` (`5.75s` fast). La CI in [ci.yml](../.github/workflows/ci.yml) verifica i `4` sigilli e `quality_baseline.json`.
* **Isolamento NVMe Windows (`--pytest-isolated`):** `scripts/platform_runner.py --pytest-isolated` replica i test su `%TEMP%` (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `4` worker) evitando crash `conhost.exe`.
* **`nk_docs_and_setup/`:** Ospita [README.it.md](README.it.md), [README.md](README.md), [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md), [install.ps1](install.ps1), [install.sh](install.sh), [requirements.txt](requirements.txt), [Antigravity.code-workspace](Antigravity.code-workspace), [root_bridge_AGENTS.md](root_bridge_AGENTS.md) e `NK_Hub_OneClick_Package.zip`.

---

## 3. Regola d'Oro per l'Utente

1. Non modificare manualmente i file interni di `NK_Hub/.agents/` o `NK_Hub/scripts/` durante una sessione attiva.
2. Apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e avvia la sessione scrivendo `"avvia generation"` o `"avvia ambiente nk"` in chat.
3. Verifica l'ecosistema eseguendo `python -B -u scripts/preflight_health_check.py conflicts --json`, `python -B -u scripts/rsi_convergence_engine.py --verify --strict-verify` e `python -B -u scripts/platform_runner.py --pytest-isolated`.
