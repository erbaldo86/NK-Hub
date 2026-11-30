<a id="italian-version"></a>
# NK Hub Generation (v7.1.0)
### L'Ambiente di Sviluppo Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v7.1.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--7.1.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-583%2F583_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigazione:** [Presentazione 90s](#quick-start-it) · [Salto Qualitativo](#upgrade-it) · [Setup 3 Passi](#setup-it) · [Deep-Dive Tecnico](#deep-dive-it) · [English Version](#english-version) · [Guida ZIP](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Mappa Libreria](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **SCARICA CON 1 CLICK (`v7.1.0`, `NK-GEN-7.1.0-INDEX-AND-HARDENING`, Core ABI `1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Scegli il tuo percorso:** non hai esperienza di architetture multi-agente? Parti da **[Percorso Rapido 90s (Non Esperto)](#quick-start-it)**. Vuoi subito diagrammi, contratti, moduli e dettagli di sicurezza? Vai all'**[Approfondimento Tecnico (Esperto)](#deep-dive-it)**.

---

<a id="quick-start-it"></a>
## 1. Presentazione Veloce in 90 Secondi (Percorso Non Esperto)

### Perché nasce `NK Hub Generation`?
Creare software con l'intelligenza artificiale parte molto veloce, ma quando un progetto cresce emergono tre problemi reali:
1. **Cartelle nel caos:** file del motore, app locali, script e test finiscono mescolati nello stesso posto.
2. **Modifiche rischiose dal vivo:** l'assistente sovrascrive i file funzionanti senza provare prima le novità in una zona protetta.
3. **Dimenticanze e test addolciti:** nelle chat lunghe l'IA perde il filo delle regole o aggira i controlli pur di mostrare che "funziona".

**`NK Hub Generation` (`v7.1.0`) risolve questi tre problemi alla radice.**  
Organizza Google Antigravity 2.0 come un laboratorio ordinato con ruoli separati: chi progetta non è chi scrive il codice, e chi controlla la qualità lavora in sola lettura prima che qualsiasi modifica tocchi il progetto vero.

```text
NK_Hub/            -> Motore centrale, regole, controlli automatici e memoria
NK Proget/Locale/  -> Le tue applicazioni e i tuoi progetti attivi
NK Proget/Online/  -> Copie di riferimento protette in sola lettura (Online RO)
```

### Esempio Reale in 30 Secondi: Come Dialoghi con il Sistema
> 1. **Tu scrivi in chat (o detti a voce):**  
>    *"Crea un'applicazione web per gestire i preventivi dei clienti ed esportarli in PDF."*
> 2. **`NK Hub Generation` ti mostra subito un riepilogo chiaro prima di agire:**  
>    *"Ho capito la richiesta: preparo la nuova app dentro `NK Proget/Locale/PreventiviApp`. Costruisco database, logica e interfaccia in una corsia isolata di prova e verifico tutto prima della consegna. Confermi con 1 click?"*
> 3. **Tu clicchi su `Conferma`:**  
>    Il sistema lavora nella sua area di prova separata, esegue i controlli automatici e i test di sicurezza, e consegna il risultato finale solo quando tutto è verificato e pulito.

### I Benefici Immediati

| Problema dell'IA Tradizionale | Soluzione `NK Hub Generation` (`v7.1.0`) |
| :--- | :--- |
| File di sistema mescolati alle app | **Spazi Separati:** motore in `NK_Hub/`, app in `NK Proget/Locale/`, archivio `NK Proget/Online/` in sola lettura |
| Partenza frettolosa su richieste vaghe | **Conferma Chiara a 1 Click:** riassume obiettivo e piano prima di creare o modificare file |
| Scritture dirette sul codice sano | **Area di Prova Isolata:** ogni modifica nasce in una corsia separata e arriva in produzione solo a controlli superati |
| Auto-giudizio dello stesso assistente | **Controllo Indipendente:** chi verifica sicurezza e test lavora in sola lettura rispetto a chi scrive |
| Rischio di test alterati o aggirati | **Sigilli Automatici:** `4` verifiche crittografiche proteggono test, soglie e script di controllo |
| Perdita di memoria o crash Windows | **Memoria Persistente & Isolamento:** ricorda le decisioni tra sessioni ed esegue i test su disco veloce locale |

---

<a id="upgrade-it"></a>
## 2. Salto Qualitativo: Da `v3.0.2-Generation` a `v7.1.0`

Dalla precedente pubblicazione su GitHub (`v3.0.2-Generation`) attraverso `v7.0.0` fino a `v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`), il sistema preserva `Core ABI 1.0.0-Generation` compiendo un salto strutturale su **5 macro-categorie**:

1. **Indicizzazione `O(1)` e Mappa AST (`v7.1.0`):** lookup istantaneo esteso in profondità su `_internal/`, `configs/`, `tests/` e shard `DOM-00..06`; mappa AST `repo_map.md` allineata (`27/27` pacchetti interni) e disambiguazione delle `11` skill operative.
2. **Autonomia `3-Tier` e Sicurezza `S-OMEGA v1.1`:** introdotto il modello a tre livelli (`TIER_A` fast-path autonomo, `TIER_B` con Broker e `6` prove RAM, `TIER_C` blocco umano), server MCP sovrano `nk-sovereign-mcp` (`8` tool) con guardia runtime `CRIT-01` e `4` lock `SHA-256` incluso `saturation_thresholds.json`.
3. **Modularità, Router e Contesto Snello:** `434` file `.py` organizzati con tutti i moduli `_internal/ <= 350` LOC e zero cicli Tarjan a import-time; snellimento `.agents/` del `-22.37%` con parità gemella `6/6` e router italiano rafforzato su enclitici, infiniti e trascrizioni vocali STT.
4. **Qualità `Grid-7` e Isolamento NVMe:** suite `Grid-7` `7/7 GREEN` su `76` contratti (`C-001..C-076`), `583/583` test `PASS` (`100.0%` in `23.09s`), copertura `90.74% / 82.30% / 88.33%`, `0` violazioni SAST critiche, isolamento `--pytest-isolated` su Windows e CI cross-OS snellita.
5. **Memoria `3-Tier` e Igiene SSOT:** capsula attiva `generation` a `1.200` token, `8` profili contesto configurabili, pulizia di tracking/archivio e pacchetto 1-Click aggiornato.

> Per la cronologia completa delle wave e dei singoli file consultare [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-it"></a>
## 3. Setup Rapido in 3 Passi

Scarica **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** e consulta la [Guida Completa all'Installazione](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

1. **Estrai lo ZIP:** estrai nella cartella principale ottenendo `.agents/`, `NK_Hub/` e `NK Proget/Locale/`.
2. **Esegui l'Installer:** apri il terminale dentro `NK_Hub/` e lancia lo script per il tuo sistema operativo.
   ```powershell
   # Windows (PowerShell)
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   # Linux o macOS (Bash)
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Imposta `NK_MODEL_PROFILE=generation`, installa [`requirements.txt`](../nk_docs_and_setup/requirements.txt), sincronizza `.agents/` ed esegue `--strict-verify`.)*
3. **Apri il Workspace e Avvia:** apri [`Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 e digita uno dei `2` trigger consigliati: **`"avvia generation"`** oppure **`"avvia nk hub"`**.

<details>
<summary>Mostra tutti i 16 trigger di avvio riconosciuti (8 Generation + 8 Legacy)</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.

</details>

---

<a id="deep-dive-it"></a>
## 4. Approfondimento Tecnico (Percorso Esperto)

```mermaid
flowchart LR
    U["Richiesta Utente"] --> HG["Plugin nk-gate (python -I -S -B -u)"]
    HG --> R["NK-Orchestrator + Router & Lookup O(1)"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| SW["6 Agenti GT-14 + 11 Skill"]
    SW --> AU["Dual-Execution + S-OMEGA v1.1 MCP + 4 Lock"]
    FB --> TPC["Commit Train 2PC (Journal v3 + Seqlock + lock_refreeze)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + Memoria 3-Tier)"]
```

### 4.1 Pilastri Ingegneristici `S-OMEGA v1.1` & `v7.1.0`

1. **Indicizzazione Profonda `O(1)` & Mappa AST (`v7.1.0`):** `scripts/nk_registry_indexer.py` e `scripts/ast_repo_mapper.py` indicizzano `39` moduli (`32` CLI + `7` schemi `L0`), `27` pacchetti `_internal/*` (`repo_map.md` `27/27`), `configs/` e `tests/` dentro `DOM-00..06` e `00_GENOME_INDEX.md`.
2. **Isolamento Fisico & Corsie Parallele:** `NK Proget/Locale/` ospita app attive; `NK Proget/Online/` resta in sola lettura (`Online RO`). `scripts/tensor_rsi.py` governa `.staging/lanes/<lane_id>/` con `lane_registry`, TTL e HMAC.
3. **Autonomia `3-Tier` (`S-OMEGA v1.1`) & Guardia Runtime `[CRIT-01]`:** Solo `DOM-01` invoca `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`, `8` tool) con enforce runtime `[CRIT-01]`. `TIER_A` usa fast-path autonomo, `TIER_B` richiede `TokenBroker` con `6` prove RAM, `TIER_C` impone blocco umano su closure AST del `Security Core`.
4. **Plugin `nk-gate` (`6/6` Twin) & Firewall Epistemico:** [`.agents/plugins.json`](../.agents/plugins.json) monta [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) con invocazione **`python -I -S -B -u`** e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json).
5. **Onestà Epistemica `100x` & `SAST-GAMING-D01..D04`:** `scripts/ast_guard_validator.py` blocca `PYTEST_CURRENT_TEST` (`D01`), stack inspection (`D02`), fixture cablate (`D03`) e size branching (`D04`) su tutti i `434` `.py` (`_internal/ <= 350` LOC, `0` Tarjan import-time cycles).
6. **Control Plane `Tensor-RSI v3`, `Commit Train` & `4` Lock `SHA-256`:** `scripts/win32_2pc_engine.py` promuove con `Journal v3`, `Seqlock` e `lock_refreeze` `L1` includendo `nk_genome/configs/saturation_thresholds.json`. I `4` sigilli proteggono `oracle_lock.json` (`523` file), `governance_lock.json` (`434` file), `tensor_rsi_lock.json` (`2` file) e `oracle_lock_holdout.json` (holdout cieco).
7. **`8` Profili Contesto & Telemetria Live `SSOT`:** Supporta `generation` (default, capsula `1.200` token), `carbon` (fallback), `carbon_gen`, `neon`, `pro`, `flash`, `argon`, `standard`. I valori live risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json); [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

### 4.2 Le `4` Modalità Automatiche (`scripts/vibe_sprint_router.py`)

| Modalità | Condizione | Corsia Esecutiva | Controlli Applicati |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Domande, analisi, benchmark | `Single-Gate` read-only (`NK-Arch-Specifier` o Auditor) | Lookup `O(1)` e payload `DOM-01` |
| **`Mode C`** | Piccole modifiche (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | Guardia AST (`D01..D04`) e `--vibe-check` |
| **`Mode B`** | Correzione bug o refactor chirurgici | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` e `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | Nuova app o evoluzione | Sciame `6` Agenti (`conflicts\|waves`) | `Pentad 4+1`, FSM 5 turni, `Commit Train` (`Journal v3`/`Seqlock`) |

### 4.3 I `6` Sub-Agenti Nativi (`GT-14`, Parità Twin `6/6`)

Tutti i `6` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`. Solo `DOM-01` esegue `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente | Dominio | Permessi (`GT-14`) | Ruolo e Perimetro |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | Ideazione `L0`, `SCAMPER`, discovery `Mode D` |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px`/HSL), DAG Kahn, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Python async, UI, refactor chirurgici e test in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | Audit `SAST L1..L3`, DAST, E2E e `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | Critic per `6` Gate `CRV`, allineamento `1:1` e `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 La Dashboard a `10` Nodi (`[0]`..`[9]`) e le `11` Skill (`-22.37%`)

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Specifico |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, FSM 5 turni, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `idea_canvas.md`, `SCAMPER` e `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | `SKILL.md` e `agent.md` in ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Backend Python async, Pydantic v2 e WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Interfacce React, Next.js, Tailwind e refactor chirurgici |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3`, `D01..D04` e flag `CoVe` |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` Gate CRV, `1:1` e `4` lock |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Stress DAST Windows e telemetria E2E |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Causa radice `SBFL Ochiai` (`< 80` tok) |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Genoma, shard, `Handoff V2`, memoria `RRF` |

### 4.5 Inventario `scripts/` (`434` `.py`, `39` Moduli Indicizzati) & `Grid-7` (`583/583 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indicizza **`39` moduli** (`32` CLI + `7` schemi `L0`), affiancati da **`27` pacchetti `_internal/*`**, `platform_runner_cache.py` e `__init__.py` (`434` `.py` totali, `_internal/ <= 350` LOC, `0` Tarjan import-time cycles):

| Dominio | Conteggio | Moduli Indicizzati (`32` CLI + `7` Schemi `L0`) |
| :--- | :---: | :--- |
| **`DOM-01`** | `15` (`9` CLI + `6` `L0`) | `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`; schemi `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts` |
| **`DOM-02`** | `3` (`3` CLI) | `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder` |
| **`DOM-03`** | `7` (`7` CLI) | `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler` |
| **`DOM-04`** | `8` (`8` CLI) | `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener` |
| **`DOM-05`** | `6` (`5` CLI + `1` `L0`) | `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py` |

* **`Grid-7` (`7/7 GREEN`, `76` Contratti `C-001..C-076`):** `22` file test totali (`18` suite `Grid-7` `G0..G6` + `4` file di supporto).
* **Baseline Live ([`quality_baseline.json`](../nk_tracking/quality_baseline.json)):** `583/583` test `PASS` (`100.0%`, `0` falliti, `0` skipped, `23.09s`), Statement `90.74%`, True Branch `82.30%`, Combined `88.33%`, `0` SAST critiche. CI cross-OS in [ci.yml](workflows/ci.yml).

<details>
<summary>Elenco dei 27 pacchetti scripts/_internal/* censiti in repo_map.md (27/27)</summary>

`ast_guard_validator`, `ast_repo_mapper`, `auto_heal_pipeline`, `builder_mutation_gate`, `dast_sandbox_runner`, `external_project_scaffolder`, `healing_snapshot_rollback`, `memory_3tier_engine`, `nk_acs_fastguard`, `nk_common`, `nk_compliance_checker`, `nk_context_sentry`, `nk_hook_gate`, `nk_registry_indexer`, `nk_session_bootstrap`, `nk_session_handoff`, `nk_sovereign_mcp`, `nk_transcript_tools`, `oracle_evaluator_l3`, `preflight_health_check`, `quality_baseline_manager`, `rsi_convergence_engine`, `safe_cleanup_dev_servers`, `sbfl_pytest_bridge`, `tensor_rsi`, `vibe_sprint_router`, `win32_2pc_engine`.

</details>

### 4.6 Sintesi Milestone Recenti

* **`v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`, `2026-11-30`):** indicizzazione profonda `_internal/`/`configs/`/`tests/`, `repo_map.md` `27/27`, fix `DOM-03=7` / `DOM-04=8`, rifinitura `lock_refreeze` su `saturation_thresholds.json`, memoria `3-Tier` normalizzata e baseline live `583/583 PASS` (`90.74% / 82.30% / 88.33%`).
* **`v7.0.0` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `2026-11-30`):** completa `Sub-Wave 1..4` (`Security Core`, purge `8` simboli, lazy CLI, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` su `76` contratti, CI snellita, `.gitignore` e archivio pre-`5.0.0`).
* **`v6.1.0` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, `2026-11-30`):** completa `S-OMEGA v1.1` (grant HMAC, fast-path `TIER_A`, coda scrivibile, `deferred_z2`).
* **`v6.0.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`, `2026-11-29`):** introduce `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tool, blocco `TIER_C`).
* **Storico Completo:** note attive in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md) e archivio pre-`5.0.0` in [`PATCH_NOTES_PRE_5_0_0.md`](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).

---
*NK Hub Generation (`v7.1.0`) | Milestone `NK-GEN-7.1.0-INDEX-AND-HARDENING` | Core ABI `1.0.0-Generation`*

---

<a id="english-version"></a>
# NK Hub Generation (v7.1.0, English Version)
### Organized, Safe, Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v7.1.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--7.1.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-583%2F583_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigation:** [90s Quick Start](#quick-start-en) · [Qualitative Leap](#upgrade-en) · [3-Step Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [Italiano](#italian-version) · [1-Click Install Guide](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Library Map](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **1-CLICK DOWNLOAD (`v7.1.0`, `NK-GEN-7.1.0-INDEX-AND-HARDENING`, Core ABI `1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Choose your track:** new to multi-agent architectures? Start with **[90s Quick Start (Non-Expert)](#quick-start-en)**. Want diagrams, contracts, modules, and security internals right away? Jump to **[Technical Deep-Dive (Expert)](#deep-dive-en)**.

---

<a id="quick-start-en"></a>
## 1. 90-Second Quick Start (Non-Expert Track)

### Why `NK Hub Generation` Exists
Building software with AI starts fast, but as a real project grows three issues appear:
1. **Cluttered folders:** engine scripts, local apps, and tests get mixed together in the same root.
2. **Risky live edits:** the assistant overwrites working files without testing changes in a protected area first.
3. **Forgotten rules and softened tests:** during long chats AI loses track of rules or weakens checks just to look green.

**`NK Hub Generation` (`v7.1.0`) solves these three issues at the root.**  
It organizes Google Antigravity 2.0 like a clean workshop with separate roles: whoever designs is not whoever writes code, and whoever checks quality inspects in read-only mode before any edit touches your real project.

```text
NK_Hub/            -> Core engine, rules, automated checks, and memory
NK Proget/Locale/  -> Your active applications and local projects
NK Proget/Online/  -> Protected read-only reference mirrors (Online RO)
```

### 30-Second Real Dialogue Example: How You Talk to the System
> 1. **You type in chat (or dictate by voice):**  
>    *"Create a web application to manage customer quotes and export them as PDF."*
> 2. **`NK Hub Generation` immediately shows a clear summary before acting:**  
>    *"Got it: I will create the new app inside `NK Proget/Locale/QuoteApp`. I will build database, logic, and UI in an isolated trial lane and verify everything before delivery. Confirm with 1 click?"*
> 3. **You click `Confirm`:**  
>    The system works inside its separate trial area, runs automated checks and security tests, and delivers the final result only once everything is verified and clean.

### Immediate Benefits

| Traditional AI Behavior | `NK Hub Generation` (`v7.1.0`) Solution |
| :--- | :--- |
| Engine files mixed with user apps | **Separated Spaces:** engine in `NK_Hub/`, apps in `NK Proget/Locale/`, read-only `NK Proget/Online/` |
| Hasty start on vague requests | **1-Click Clear Confirmation:** summarizes goal and plan before creating or editing files |
| Direct edits on healthy code | **Isolated Trial Area:** every edit is built in a separate lane and promoted only after passing checks |
| Same assistant grading itself | **Independent Verification:** quality and security reviewers stay read-only relative to code writers |
| Risk of altered or bypassed tests | **Automated Seals:** `4` cryptographic checks protect tests, thresholds, and verification scripts |
| Memory loss or Windows crashes | **Persistent Memory & Isolation:** remembers decisions across sessions and runs tests on fast local disk |

---

<a id="upgrade-en"></a>
## 2. Qualitative Leap: From `v3.0.2-Generation` to `v7.1.0`

From the previous GitHub release (`v3.0.2-Generation`) through `v7.0.0` up to `v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`), the platform preserves `Core ABI 1.0.0-Generation` while achieving a structural leap across **5 high-value macro-categories**:

1. **`O(1)` Indexing & AST Mapping (`v7.1.0`):** deep instant lookup across `_internal/`, `configs/`, `tests/`, and `DOM-00..06` shards; `repo_map.md` aligned (`27/27` internal packages) and `11` skills disambiguated.
2. **`3-Tier` Autonomy & `S-OMEGA v1.1` Security:** introduces the three-tier model (`TIER_A` autonomous fast-path, `TIER_B` Broker with `6` RAM proofs, `TIER_C` human lock), sovereign MCP server `nk-sovereign-mcp` (`8` tools) with runtime `CRIT-01` guard, and `4` `SHA-256` locks including `saturation_thresholds.json`.
3. **Modularity, Router & Lean Context:** `434` `.py` files with all `_internal/ <= 350` LOC and zero Tarjan import-time cycles; `.agents/` trimmed by `-22.37%` with `6/6` twin parity and Italian router hardened for enclitics, infinitives, and STT voice transcripts.
4. **`Grid-7` Quality & NVMe Isolation:** `Grid-7` suite `7/7 GREEN` across `76` contracts (`C-001..C-076`), `583/583` tests `PASS` (`100.0%` in `23.09s`), `90.74% / 82.30% / 88.33%` coverage, `0` critical SAST violations, Windows `--pytest-isolated` execution, and streamlined cross-OS CI.
5. **`3-Tier` Memory & SSOT Hygiene:** `generation` active capsule capped at `1.200` tokens, `8` configurable context profiles, clean tracking/archive, and updated 1-Click package.

> For full chronological wave and file history, see [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-en"></a>
## 3. Quick Setup in 3 Steps

Download **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** and check the [Full Installation Guide](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

1. **Extract the ZIP:** unpack into your workspace root to obtain `.agents/`, `NK_Hub/`, and `NK Proget/Locale/`.
2. **Run the Installer:** open a terminal inside `NK_Hub/` and launch your OS script.
   ```powershell
   # Windows (PowerShell)
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   # Linux or macOS (Bash)
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Sets `NK_MODEL_PROFILE=generation`, installs [`requirements.txt`](../nk_docs_and_setup/requirements.txt), syncs `.agents/`, and runs `--strict-verify`.)*
3. **Open Workspace & Launch:** open [`Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 and type one of the `2` recommended triggers: **`"avvia generation"`** or **`"avvia nk hub"`**.

<details>
<summary>Show all 16 recognized launch triggers (8 Generation + 8 Legacy)</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.

</details>

---

<a id="deep-dive-en"></a>
## 4. Technical Deep-Dive (Expert Track)

```mermaid
flowchart LR
    U["User Prompt"] --> HG["nk-gate Plugin (python -I -S -B -u)"]
    HG --> R["NK-Orchestrator + O(1) Router & Lookup"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| SW["6 GT-14 Agents + 11 Skills"]
    SW --> AU["Dual-Execution + S-OMEGA v1.1 MCP + 4 Locks"]
    FB --> TPC["Commit Train 2PC (Journal v3 + Seqlock + lock_refreeze)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + 3-Tier Memory)"]
```

### 4.1 `S-OMEGA v1.1` & `v7.1.0` Core Engineering Pillars

1. **Deep `O(1)` Indexing & AST Map (`v7.1.0`):** `scripts/nk_registry_indexer.py` and `scripts/ast_repo_mapper.py` index `39` modules (`32` CLI + `7` `L0` schemas), `27` `_internal/*` packages (`repo_map.md` `27/27`), `configs/`, and `tests/` into `DOM-00..06` and `00_GENOME_INDEX.md`.
2. **Physical Isolation & Parallel Lanes:** `NK Proget/Locale/` holds active apps; `NK Proget/Online/` stays read-only (`Online RO`). `scripts/tensor_rsi.py` manages `.staging/lanes/<lane_id>/` via `lane_registry` with TTL and HMAC.
3. **`S-OMEGA v1.1` `3-Tier` & Runtime `[CRIT-01]` Guard:** Only `DOM-01` invokes `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`, `8` tools) with runtime `[CRIT-01]` enforcement. `TIER_A` uses autonomous fast-path, `TIER_B` requires `TokenBroker` with `6` RAM proofs, and `TIER_C` enforces a human lock on `Security Core` AST closure.
4. **`nk-gate` Plugin (`6/6` Twins) & Epistemic Firewall:** [`.agents/plugins.json`](../.agents/plugins.json) mounts [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) using **`python -I -S -B -u`** and [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json).
5. **`100x` Epistemic Honesty & `SAST-GAMING-D01..D04`:** `scripts/ast_guard_validator.py` blocks `PYTEST_CURRENT_TEST` (`D01`), stack inspection (`D02`), hardcoded fixtures (`D03`), and size branching (`D04`) across all `434` `.py` files (`_internal/ <= 350` LOC, `0` Tarjan import-time cycles).
6. **`Tensor-RSI v3`, `Commit Train` & `4` `SHA-256` Locks:** `scripts/win32_2pc_engine.py` promotes via `Journal v3`, `Seqlock`, and `L1` `lock_refreeze` covering `nk_genome/configs/saturation_thresholds.json`. The `4` locks protect `oracle_lock.json` (`523` files), `governance_lock.json` (`434` files), `tensor_rsi_lock.json` (`2` files), and `oracle_lock_holdout.json` (blind holdout).
7. **`8` Context Profiles & Live `SSOT` Telemetry:** Supports `generation` (default, `1.200`-token capsule), `carbon` (fallback), `carbon_gen`, `neon`, `pro`, `flash`, `argon`, `standard`. Live metrics reside in [`quality_baseline.json`](../nk_tracking/quality_baseline.json); [`.gitignore`](../.gitignore) excludes `nk_diagnostics/` and `nk_tracking/tensor_sessions/`.

### 4.2 The `4` Automatic Modes (`scripts/vibe_sprint_router.py`)

| Mode | Trigger | Execution Lane | Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Questions, audits, research | Read-only (`NK-Arch-Specifier` or Auditors) | `O(1)` lookup and `DOM-01` payloads |
| **`Mode C`** | Small edits (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | AST Guard (`D01..D04`) and `--vibe-check` |
| **`Mode B`** | Bugfix or surgical refactors | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` and `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | New app or evolution | `6`-Agent Swarm (`conflicts\|waves`) | `Pentad 4+1`, 5-turn FSM, `Commit Train` (`Journal v3`/`Seqlock`) |

### 4.3 The `6` Native Sub-Agents (`GT-14`, `6/6` Twin Parity)

All `6` leaf sub-agents enforce `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only `DOM-01` invokes `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Native Sub-Agent | Domain | Flags (`GT-14`) | Role & Perimeter |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | `L0` ideation, `SCAMPER`, `Mode D` discovery |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), Kahn DAG, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Async Python, UI, surgical refactors, and tests in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST, E2E, and `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `6` CRV Gates, `1:1` alignment, and `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skills (`-22.37%`)

| Node | Skill Playbook | Domain | Sub-Agent | Procedural Role |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, 5-turn FSM, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `idea_canvas.md`, `SCAMPER`, and `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | `SKILL.md` and `agent.md` in ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Async Python, Pydantic v2, and WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | React, Next.js, Tailwind, and surgical refactors |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3`, `D01..D04`, and `CoVe` flags |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` CRV Gates, `1:1`, and `4` locks |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Windows DAST stress and E2E telemetry |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Root cause via `SBFL Ochiai` (`< 80` tok) |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Genome, shards, `Handoff V2`, `RRF` memory |

### 4.5 `scripts/` Inventory (`434` `.py`, `39` Indexed Modules) & `Grid-7` (`583/583 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indexes **`39` modules** (`32` CLI + `7` `L0` schemas), backed by **`27` `_internal/*` packages**, `platform_runner_cache.py`, and `__init__.py` (`434` `.py` total, `_internal/ <= 350` LOC, `0` Tarjan import-time cycles):

| Domain | Count | Indexed Modules (`32` CLI + `7` `L0` Schemas) |
| :--- | :---: | :--- |
| **`DOM-01`** | `15` (`9` CLI + `6` `L0`) | `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`; schemas `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts` |
| **`DOM-02`** | `3` (`3` CLI) | `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder` |
| **`DOM-03`** | `7` (`7` CLI) | `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler` |
| **`DOM-04`** | `8` (`8` CLI) | `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener` |
| **`DOM-05`** | `6` (`5` CLI + `1` `L0`) | `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py` |

* **`Grid-7` (`7/7 GREEN`, `76` Contracts `C-001..C-076`):** `22` total test files (`18` `Grid-7` `G0..G6` suites + `4` support files).
* **Live Baseline ([`quality_baseline.json`](../nk_tracking/quality_baseline.json)):** `583/583` tests `PASS` (`100.0%`, `0` failed, `0` skipped, `23.09s`), Statement `90.74%`, True Branch `82.30%`, Combined `88.33%`, `0` critical SAST violations. Cross-OS CI in [ci.yml](workflows/ci.yml).

<details>
<summary>List of all 27 scripts/_internal/* packages indexed in repo_map.md (27/27)</summary>

`ast_guard_validator`, `ast_repo_mapper`, `auto_heal_pipeline`, `builder_mutation_gate`, `dast_sandbox_runner`, `external_project_scaffolder`, `healing_snapshot_rollback`, `memory_3tier_engine`, `nk_acs_fastguard`, `nk_common`, `nk_compliance_checker`, `nk_context_sentry`, `nk_hook_gate`, `nk_registry_indexer`, `nk_session_bootstrap`, `nk_session_handoff`, `nk_sovereign_mcp`, `nk_transcript_tools`, `oracle_evaluator_l3`, `preflight_health_check`, `quality_baseline_manager`, `rsi_convergence_engine`, `safe_cleanup_dev_servers`, `sbfl_pytest_bridge`, `tensor_rsi`, `vibe_sprint_router`, `win32_2pc_engine`.

</details>

### 4.6 Recent Milestones Summary

* **`v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`, `2026-11-30`):** deep indexing across `_internal/`/`configs/`/`tests/`, `repo_map.md` `27/27`, `DOM-03=7` / `DOM-04=8` fix, `lock_refreeze` refinement on `saturation_thresholds.json`, normalized `3-Tier` memory, and live baseline `583/583 PASS` (`90.74% / 82.30% / 88.33%`).
* **`v7.0.0` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `2026-11-30`):** completes `Sub-Wave 1..4` (`Security Core`, `8` dead-code purge, lazy CLI, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` on `76` contracts, streamlined CI, `.gitignore`, pre-`5.0.0` archive).
* **`v6.1.0` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, `2026-11-30`):** completes `S-OMEGA v1.1` (HMAC grants, `TIER_A` fast-path, writable queue, `deferred_z2`).
* **`v6.0.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`, `2026-11-29`):** introduces `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tools, `TIER_C` human lock).
* **Full History:** active notes in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md) and pre-`5.0.0` archive in [`PATCH_NOTES_PRE_5_0_0.md`](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).

---
*NK Hub Generation (`v7.1.0`) | Milestone `NK-GEN-7.1.0-INDEX-AND-HARDENING` | Core ABI `1.0.0-Generation`*
