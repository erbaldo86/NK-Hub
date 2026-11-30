# NK Hub Generation (v7.1.0)
### L'Ambiente Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v7.1.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--7.1.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-583%2F583_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Lingua / Navigazione:** **[Italiano (Attivo)](README.it.md)** · **[English Version](README.md)** · [Presentazione 90s](#quick-start-it) · [Salto Qualitativo](#upgrade-it) · [Setup 3 Passi](#setup-it) · [Deep-Dive Tecnico](#deep-dive-it) · [Guida Installazione ZIP](GUIDA_INSTALLAZIONE.md) · [Mappa Libreria](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **Download 1-Click (`v7.1.0`, `NK-GEN-7.1.0-INDEX-AND-HARDENING`, Core ABI `1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Scegli il tuo percorso:** preferisci una guida chiara senza gergo tecnico? Parti da **[Percorso Rapido 90s (Non Esperto)](#quick-start-it)**. Cerchi diagrammi, contratti, moduli e dettagli di sicurezza? Vai all'**[Approfondimento Tecnico (Esperto)](#deep-dive-it)**.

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
## 3. Installazione Rapida in 3 Passi

1. **Estrai lo ZIP:** estrai `NK_Hub_OneClick_Package.zip` ottenendo `.agents/`, `NK_Hub/` e `NK Proget/Locale/` (vedi [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Esegui l'Installer:** apri il terminale dentro `NK_Hub/` e lancia lo script per il tuo OS.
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
   *(Imposta `NK_MODEL_PROFILE=generation` con fallback `carbon`, installa [`requirements.txt`](requirements.txt) e verifica `--strict-verify`.)*
3. **Avvia il Motore:** apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e digita uno dei `2` trigger consigliati: **`"avvia generation"`** oppure **`"avvia nk hub"`**.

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

### 4.1 Pilastri `S-OMEGA v1.1` e `v7.1.0`

1. **Indicizzazione Profonda `O(1)` & Mappa AST (`v7.1.0`):** `scripts/nk_registry_indexer.py` e `scripts/ast_repo_mapper.py` indicizzano `39` moduli (`32` CLI + `7` schemi `L0`), `27` pacchetti `_internal/*` (`repo_map.md` `27/27`), `configs/` e `tests/` dentro `DOM-00..06` e `00_GENOME_INDEX.md`.
2. **Isolamento Fisico & Corsie Parallele:** `NK Proget/Locale/` ospita app attive; `NK Proget/Online/` resta in sola lettura (`Online RO`). `scripts/tensor_rsi.py` governa `.staging/lanes/<lane_id>/` con `lane_registry`, TTL e HMAC.
3. **Autonomia `3-Tier` (`S-OMEGA v1.1`) & Guardia Runtime `[CRIT-01]`:** Solo `DOM-01` invoca `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`, `8` tool) con enforce runtime `[CRIT-01]`. `TIER_A` usa fast-path autonomo, `TIER_B` richiede `TokenBroker` con `6` prove RAM, `TIER_C` impone blocco umano su closure AST del `Security Core`.
4. **Plugin `nk-gate` (`6/6` Twin) & Firewall Epistemico:** [`.agents/plugins.json`](../.agents/plugins.json) monta [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) con invocazione **`python -I -S -B -u`** e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json).
5. **Onestà Epistemica `100x` & `SAST-GAMING-D01..D04`:** `scripts/ast_guard_validator.py` blocca `PYTEST_CURRENT_TEST` (`D01`), stack inspection (`D02`), fixture cablate (`D03`) e size branching (`D04`) su tutti i `434` `.py` (`_internal/ <= 350` LOC, `0` Tarjan import-time cycles).
6. **Control Plane `Tensor-RSI v3`, `Commit Train` & `4` Lock `SHA-256`:** `scripts/win32_2pc_engine.py` promuove con `Journal v3`, `Seqlock` e `lock_refreeze` `L1` includendo `nk_genome/configs/saturation_thresholds.json`. I `4` sigilli proteggono `oracle_lock.json` (`523` file), `governance_lock.json` (`434` file), `tensor_rsi_lock.json` (`2` file) e `oracle_lock_holdout.json` (holdout cieco).
7. **`8` Profili Contesto & Telemetria Live `SSOT`:** Supporta `generation` (default, capsula `1.200` token), `carbon` (fallback), `carbon_gen`, `neon`, `pro`, `flash`, `argon`, `standard`. I valori live risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json); [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

### 4.2 Le `4` Modalità Automatiche (`scripts/vibe_sprint_router.py`)

| Modalità | Condizione | Corsia Esecutiva | Gate di Verifica |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Domande, audit, ricerche | Sola lettura (`NK-Arch-Specifier` o Auditor) | Lookup `O(1)` e payload `DOM-01` |
| **`Mode C`** | Piccole modifiche (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | Guardia AST (`D01..D04`) e `--vibe-check` |
| **`Mode B`** | Bugfix o refactor chirurgici | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` e `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | Nuova app o evoluzione | Sciame `6` Agenti (`conflicts\|waves`) | `Pentad 4+1`, FSM 5 turni, `Commit Train` (`Journal v3`/`Seqlock`) |

### 4.3 I `6` Sub-Agenti Nativi (`GT-14`, Parità Twin `6/6`)

Tutti i `6` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false` (`RULE-01`). Solo `DOM-01` usa `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente | Dominio | Permessi (`GT-14`) | Ruolo |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | Ideazione `L0`, `SCAMPER`, discovery `Mode D` |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), DAG Kahn, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Backend async, UI, refactor chirurgici, test in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `6` Gate CRV, allineamento `1:1`, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | Manuali SSOT, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 La Dashboard a `10` Nodi (`[0]`..`[9]`) e le `11` Skill (`-22.37%`)

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Principale |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, FSM 5 turni, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | Ideazione `L0`, `SCAMPER`, `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Skill e regole agente ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Backend Python async e SQLite WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | UI Full-Stack e refactor chirurgici |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Audit `SAST L1..L3` e `CoVe` read-only |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` Gate CRV, `1:1`, `4` lock |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Report sandbox DAST e telemetria E2E |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Isolamento cause radice `SBFL Ochiai` |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | `PATCH_NOTES.md`, shard, memoria `3-Tier` `RRF` |

### 4.5 Inventario `scripts/` (`434` `.py`, `39` Moduli Indicizzati) & `Grid-7` (`583/583 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indicizza **`39` moduli** (`32` CLI + `7` schemi `L0`), con `27` pacchetti `_internal/*`, `platform_runner_cache.py` e `__init__.py` (`434` `.py`, `_internal/ <= 350` LOC, `0` Tarjan import-time cycles):

1. **`DOM-01` (`15` moduli: `9` CLI + `6` `L0`):** `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`; schemi `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder`.
3. **`DOM-03` (`7` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`.
4. **`DOM-04` (`8` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener`.
5. **`DOM-05` (`6` moduli: `5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `76` Contratti `C-001..C-076`):** `22` file test (`18` suite `G0..G6` + `4` file supporto). Baseline live [`quality_baseline.json`](../nk_tracking/quality_baseline.json): `583/583 PASS` (`100.0%`, `0` falliti, `0` skipped, `23.09s`), `90.74% / 82.30% / 88.33%`, `0` SAST critiche. CI in [ci.yml](../.github/workflows/ci.yml).

### 4.6 Sintesi Milestone Recenti

* **`v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`, `2026-11-30`):** indicizzazione profonda `_internal/`/`configs/`/`tests/`, `repo_map.md` `27/27`, fix `DOM-03=7` / `DOM-04=8`, rifinitura `lock_refreeze` su `saturation_thresholds.json`, memoria `3-Tier` normalizzata e baseline `583/583 PASS` (`90.74% / 82.30% / 88.33%`).
* **`v7.0.0` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `2026-11-30`):** completa `Sub-Wave 1..4` (`Security Core`, purge `8` simboli, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` su `76` contratti).
* **`v6.1.0` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, `2026-11-30`):** completa `S-OMEGA v1.1` (grant HMAC, fast-path `TIER_A`, coda scrivibile, `deferred_z2`).
* **`v6.0.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`, `2026-11-29`):** introduce `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tool, blocco `TIER_C`).
* **Storico Completo:** note attive in **[PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)** e archivio pre-`5.0.0` in **[PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md)**.

---
*NK Hub Generation (`v7.1.0`) | Milestone `NK-GEN-7.1.0-INDEX-AND-HARDENING` | Core ABI `1.0.0-Generation`*
