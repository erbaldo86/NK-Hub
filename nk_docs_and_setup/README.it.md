# NK Hub Generation (v9.2.0)
### L'Ambiente Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v9.2.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--9.2.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-684%2F684_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigazione:** **[Italiano](README.it.md)** · **[English](README.md)** · [90s](#quick-start-it) · [Salto](#upgrade-it) · [Setup](#setup-it) · [Deep-Dive](#deep-dive-it) · [Guida ZIP](GUIDA_INSTALLAZIONE.md) · [Mappa](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **Download 1-Click (`v9.2.0`, `NK-GEN-9.2.0-CLEAN-CHECKPOINT`, Core ABI `1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Scegli il tuo percorso:** Parti da **[Percorso Rapido 90s](#quick-start-it)** per iniziare senza gergo tecnico. Vai all'**[Approfondimento Tecnico](#deep-dive-it)** per `4-Tier`, `R0..R4`, contratti e sicurezza.

---

<a id="quick-start-it"></a>
## 1. Presentazione Veloce in 90 Secondi (Percorso Non Esperto)

### Perché nasce `NK Hub Generation`?
Creare software con l'IA parte veloce, ma sui progetti reali emergono tre problemi:
1. **Cartelle nel caos:** motore, app locali e test finiscono mescolati nella stessa radice.
2. **Modifiche rischiose dal vivo:** l'assistente sovrascrive file sani senza testarli in isolamento.
3. **Dimenticanze e test addolciti:** nelle chat lunghe l'IA perde il filo delle regole o aggira i controlli.

**`NK Hub Generation` (`v9.2.0`) risolve questi tre problemi alla radice.**  
Separa progettazione, sviluppo in corsie isolate e verifiche read-only prima che il codice tocchi il progetto vero.

```text
NK_Hub/            -> Motore centrale, regole, controlli automatici e memoria
NK Proget/Locale/  -> Le tue applicazioni e i tuoi progetti attivi
NK Proget/Online/  -> Copie di riferimento protette in sola lettura (Online RO)
```

### Esempio Reale in 30 Secondi
> 1. **Tu scrivi in chat (o detti a voce):**  
>    *"Crea un'applicazione web per gestire i preventivi dei clienti ed esportarli in PDF."*
> 2. **`NK Hub Generation` riassume obiettivo e piano prima di agire:**  
>    *"Preparo `NK Proget/Locale/PreventiviApp` in una corsia isolata e verifico tutto prima della consegna. Confermi con 1 click?"*
> 3. **Tu clicchi su `Conferma`:**  
>    Il sistema costruisce in staging, esegue i controlli automatici e consegna codice verificato.

### I Benefici Immediati

| Problema dell'IA Tradizionale | Soluzione `NK Hub Generation` (`v9.2.0`) |
| :--- | :--- |
| File di sistema mescolati alle app | **Spazi Separati:** motore in `NK_Hub/`, app in `NK Proget/Locale/`, `NK Proget/Online/` RO |
| Partenza frettolosa su richieste vaghe | **Conferma Chiara a 1 Click:** riassume obiettivo e piano prima di creare o modificare file |
| Scritture dirette sul codice sano | **Area di Prova Isolata:** ogni modifica nasce in `.staging/lanes/` e passa solo a verifiche superate |
| Auto-giudizio dello stesso assistente | **Controllo Indipendente:** gli auditor di sicurezza e RSI lavorano in sola lettura |
| Rischio di test alterati | **Sigilli Automatici:** `4` lock `SHA-256` proteggono test, soglie e script di controllo |
| Saturazione chat nelle sessioni lunghe | **Ripresa Compact:** `/compact -> procedi` riprende via `PAUSED_COMPACT` e `compaction_epoch` |

---

<a id="upgrade-it"></a>
## 2. Salto Qualitativo: Da `v3.0.2-Generation` a `v9.2.0`

Da `v3.0.2-Generation` a `v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`), il sistema mantiene `Core ABI 1.0.0-Generation` consolidando **5 pilastri**:

1. **Autonomia `4-Tier` (`S-OMEGA v2.0`):** `TIER_C` autonomo via `TIER_ALL` (`9` prove, canary strict un-overlaid, rollback) e `TIER_REDLINE` immutabile. Preserva `TIER_A` e `TIER_B` con CAS T0.
2. **`9` Tool MCP & `nk_git_push`:** `nk-sovereign-mcp` espone `9` tool (`nk_git_push` verifica `4` lock, circuit breaker e ledger HMAC). Il comando `git push` shell attiva `TURBO_GIT_DENIED`.
3. **`5` Regimi `R0..R4` & Ripresa Compact:** `regime_selector.py` separa `/swarm` (`R3`) da `/teamwork` (`R4` `[skip-interview]`). `/compact -> procedi` usa `PAUSED_COMPACT`, `--compact-checkpoint` e lease `7200s`.
4. **Single-SSOT `.agents/` & Fast-Path:** Unifica `6` agenti in `.agents/plugins/nk-gate/agents/*.md`, allinea `11/11` skill e applica fast-path zero-import.
5. **`Grid-7` (`684/684 PASS`) & `483` Moduli (`<= 350` LOC):** Copre `91/91` contratti (`91.28%` statement, `82.80%` branch, `88.87%` combined) su `29` pacchetti `_internal/`.

> Per la cronologia completa consultare [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-it"></a>
## 3. Installazione Rapida in 3 Passi

1. **Estrai lo ZIP:** estrai `NK_Hub_OneClick_Package.zip` nella cartella principale (vedi [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Esegui l'Installer:** apri il terminale dentro `NK_Hub/` e lancia lo script per il tuo OS.
   ```powershell
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Imposta `NK_MODEL_PROFILE=generation` con fallback `carbon`, installa [`requirements.txt`](requirements.txt), verifica `== 9` tool e lancia `--strict-verify`.)*
3. **Avvia il Motore:** apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e digita **`"avvia generation"`** oppure **`"avvia nk hub"`**.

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
    HG --> R["NK-Orchestrator + regime_selector (R0..R4)"]
    R -->|"R0 / Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"R1 / Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"R2..R4 / Mode A,B"| SW["6 Agenti Single-SSOT + 11 Skill"]
    SW --> AU["Dual-Execution + S-OMEGA v2.0 MCP (9 tool) + 4 Lock"]
    FB --> TPC["Commit Train 2PC + TokenBroker (6/9 prove)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + PAUSED_COMPACT)"]
```

### 4.1 Pilastri `S-OMEGA v2.0` e `v9.2.0`

1. **Matrice `4-Tier` & Chiusura AST:** `TIER_A` usa fast-path e `TIER_B` usa `6` prove. `TIER_C` usa `TIER_ALL` (`9` prove, canary strict, rollback); `TIER_REDLINE` blocca.
2. **`9` Tool MCP & `nk_git_push`:** Solo `DOM-01` invoca `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`); `git push` da shell attiva `TURBO_GIT_DENIED`.
3. **`5` Regimi Operativi (`R0..R4`):** `regime_selector.py` instrada `R0..R4` con mutua esclusione `R3 <-> R4` (`/swarm` `R3` vs `/teamwork` `R4` `[skip-interview]`).
4. **Ripresa Compact & Lease:** `/compact -> procedi` riprende via `PAUSED_COMPACT`, `--compact-checkpoint` e lease `7200s`.
5. **Single-SSOT & `.agents/`:** [`.agents/AGENTS.md`](../.agents/AGENTS.md) integra [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) e [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md). `.agents/plugins.json` monta [hooks.json](../.agents/plugins/nk-gate/hooks.json).
6. **Onestà Epistemica & `4` Lock `SHA-256`:** `ast_guard_validator.py` applica `QD-INTERNAL-MAX-LOC` (`<= 350` LOC) e chiusura `_probe_*`. I `4` lock proteggono oracle, holdout, governance e `Tensor-RSI v4`.
7. **`8` Profili Contesto & Memoria `3-Tier`:** Default `generation` (`1.200` token) con fallback `carbon`; capsula standard `<= 350` token; valori live in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

### 4.2 Modalità (`scripts/vibe_sprint_router.py`) e Regimi (`R0..R4`)

| Modalità / Regime | Condizione | Corsia Esecutiva | Gate di Verifica |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `R0`** | Domande, audit, ricerche | Sola lettura (`NK-Arch-Specifier` o Auditor) | Lookup `O(1)` e payload `DOM-01` |
| **`Mode C` / `R1`** | Piccole modifiche (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | Guardia AST (`D01..D04`) e `--vibe-check` |
| **`Mode B` / `R2`** | Bugfix o refactor chirurgici | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` e `SBFL Ochiai` |
| **`Mode A` / `R3..R4`** | Multi-wave `/swarm` o `/teamwork` | Sciame `6` Agenti (`R3`) o Pod (`R4`) | `Pentad 4+1`, FSM 5 turni, `Commit Train` |

### 4.3 I `6` Sub-Agenti Single-SSOT (`GT-14`, `.agents/plugins/nk-gate/agents/`)

Tutti i `6` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`. Solo `DOM-01` usa `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente (Single-SSOT) | Dominio | Permessi (`GT-14`) | Ruolo |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/plugins/nk-gate/agents/NK-Arch-Specifier.md)** | `DOM-02` | **`write: false`** | Ideazione `L0`, `SCAMPER`, discovery `Mode D` |
| **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), DAG Kahn, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** | `DOM-03` | `write: true` | Python async, UI, refactor chirurgici in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/plugins/nk-gate/agents/NK-Security-DAST-Auditor.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** | `DOM-04` | **`write: false`** | `6` Gate CRV, allineamento `1:1`, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** | `DOM-05` | `write: true` | Manuali SSOT, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 La Dashboard a `10` Nodi (`[0]`..`[9]`) e le `11` Skill

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Principale |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, `R0..R4`, MCP, `Commit Train` |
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

### 4.5 Inventario `scripts/` (`40` Facciate, `483` Moduli) & `Grid-7` (`684/684 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indicizza **`40` facciate** (`33` CLI e `7` schemi `L0`) su `29` pacchetti `_internal/*`. Contiene `483` file `.py` totali (`<= 350` LOC, `0` cicli):

1. **`DOM-01` (`16` moduli: `10` CLI + `6` `L0`):** `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`, `nk_mission_hub`. Schemi: `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder`.
3. **`DOM-03` (`7` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`.
4. **`DOM-04` (`8` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener`.
5. **`DOM-05` (`6` moduli: `5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `91/91` Contratti):** Comprende `22` file test (`18` `G0..G6` e `4` supporto) con `684/684 PASS`. Raggiunge `91.28%` stmt (`82.80%` branch, `88.87%` combined, `0` SAST critiche). CI in [ci.yml](../.github/workflows/ci.yml).

### 4.6 Sintesi Milestone Recenti

* **`v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`, `2026-12-07`):** Esegue audit completo, hardening `.git/` e holdout, fix `install.ps1`/`F-COVE` e sharding `AST`. Garantisce parità `11/11` e `684/684 PASS` (`91.28%` stmt, `82.80%` branch).
* **`v9.1.0` (`NK-GEN-9.1.0-CLEAN-CHECKPOINT`, `2026-12-03`):** Applica hardening `P0/P1`, fast-path zero-import e `QD-INTERNAL-MAX-LOC` (`483` moduli `<= 350` LOC). Mantiene `0` staging su shard e `Grid-7` `684/684 PASS` (`91` contratti).
* **`v9.0.0` (`NK-GEN-9.0.0-SOVEREIGN-AUTONOMY`, `2026-12-01`):** `S-OMEGA v2.0` (`4-Tier`, `TIER_C` autonomo via `TIER_ALL`, `9` tool MCP, `nk_git_push`, `/compact -> procedi`, `R0..R4`).
* **`v8.1.0` (`NK-GEN-8.1.0-SELF-HEALING-RSI`, `2026-12-01`):** Self-healing RSI, isolamento `basetemp` NVMe, `stall_count` monotonico e `77` contratti `Grid-7`.
* **Storico Completo:** note attive in **[PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)** e archivio pre-`5.0.0` in **[PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md)**.

---
*NK Hub Generation (`v9.2.0`) | Milestone `NK-GEN-9.2.0-CLEAN-CHECKPOINT` | Core ABI `1.0.0-Generation`*
