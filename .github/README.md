<a id="italian-version"></a>
# NK Hub Generation (v9.2.0)
### L'Ambiente di Sviluppo Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v9.2.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--9.2.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-684%2F684_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigazione:** [Presentazione 90s](#quick-start-it) · [Salto Qualitativo](#upgrade-it) · [Setup 3 Passi](#setup-it) · [Deep-Dive Tecnico](#deep-dive-it) · [English Version](#english-version) · [Guida ZIP](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Mappa Libreria](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **SCARICA CON 1 CLICK (`v9.2.0`, `NK-GEN-9.2.0-CLEAN-CHECKPOINT`, Core ABI `1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Scegli il tuo percorso:** Parti da **[Percorso Rapido 90s](#quick-start-it)** per iniziare subito. Vai all'**[Approfondimento Tecnico](#deep-dive-it)** per `4-Tier`, `R0..R4`, contratti e sicurezza.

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

Da `v3.0.2-Generation` a `v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`), il sistema preserva `Core ABI 1.0.0-Generation` su **5 pilastri**:

1. **Autonomia `4-Tier` (`S-OMEGA v2.0`):** `TIER_C` autonomo (`TIER_ALL`, `9` prove, canary strict, rollback) e `TIER_REDLINE` immutabile. Preserva `TIER_A` e `TIER_B` con CAS T0.
2. **`9` Tool MCP & `nk_git_push`:** `nk-sovereign-mcp` espone `9` tool con lock, circuit breaker e push ledger HMAC. Il comando `git push` shell attiva `TURBO_GIT_DENIED`.
3. **`5` Regimi `R0..R4` & Ripresa Compact:** `regime_selector.py` separa `/swarm` (`R3`) da `/teamwork` (`R4` `[skip-interview]`). `/compact -> procedi` usa `PAUSED_COMPACT`, `--compact-checkpoint` e lease `7200s`.
4. **Single-SSOT `.agents/` & Regole Modulari:** Unifica `6` agenti in `.agents/plugins/nk-gate/agents/*.md`, allinea `11/11` skill e aggiunge `.agents/rules/`.
5. **`Grid-7` (`684/684 PASS`) & `40` Moduli:** `Grid-7` copre `91` contratti (`C-001..C-091`) su `29` pacchetti `_internal/` (`<= 350` LOC). Registra `91.25%` stmt e `82.75%` branch.

> Per la cronologia completa consultare [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-it"></a>
## 3. Setup Rapido in 3 Passi

Scarica **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** e consulta la [Guida Completa](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

1. **Estrai lo ZIP:** estrai nella cartella principale ottenendo `.agents/`, `NK_Hub/` e `NK Proget/Locale/`.
2. **Esegui l'Installer:** apri il terminale dentro `NK_Hub/` e lancia lo script per il tuo sistema operativo.
   ```powershell
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Imposta `NK_MODEL_PROFILE=generation`, installa [`requirements.txt`](../nk_docs_and_setup/requirements.txt), sincronizza `.agents/` ed esegue `--strict-verify`.)*
3. **Apri il Workspace e Avvia:** apri [`Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) e digita **`"avvia generation"`** oppure **`"avvia nk hub"`**.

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

### 4.1 Pilastri Ingegneristici `S-OMEGA v2.0` & `v9.2.0`

1. **Matrice `4-Tier` & Chiusura AST:** `TIER_A` usa fast-path e `TIER_B` usa `6` prove. `TIER_C` usa `TIER_ALL` (`9` prove, canary, rollback); `TIER_REDLINE` blocca.
2. **`9` Tool MCP & `nk_git_push`:** Solo `DOM-01` invoca `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`); `git push` da shell attiva `TURBO_GIT_DENIED`.
3. **`5` Regimi Operativi (`R0..R4`):** `regime_selector.py` instrada `R0..R4` con mutua esclusione `R3 <-> R4` (`/swarm` `R3` vs `/teamwork` `R4` `[skip-interview]`).
4. **Ripresa Compact & Lease:** `/compact -> procedi` riprende via `PAUSED_COMPACT`, `--compact-checkpoint` e lease `7200s`.
5. **Single-SSOT & Regole Modulari:** [`.agents/AGENTS.md`](../.agents/AGENTS.md) integra [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) e [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md). `.agents/plugins.json` monta [hooks.json](../.agents/plugins/nk-gate/hooks.json).
6. **Onestà Epistemica & `4` Lock `SHA-256`:** `ast_guard_validator.py` applica `QD-INTERNAL-MAX-LOC` (`<= 350` LOC) e chiusura `_probe_*`. I `4` lock proteggono oracle, holdout, governance e `Tensor-RSI v4`.
7. **`8` Profili Contesto & Telemetria:** Default `generation` (`1.200` token) con fallback `carbon`; valori live in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

### 4.2 Le `4` Modalità (`scripts/vibe_sprint_router.py`) e Regimi (`R0..R4`)

| Modalità / Regime | Condizione | Corsia Esecutiva | Controlli Applicati |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `R0`** | Domande, analisi, benchmark | `Single-Gate` read-only (`NK-Arch-Specifier` o Auditor) | Lookup `O(1)` e payload `DOM-01` |
| **`Mode C` / `R1`** | Piccole modifiche (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | Guardia AST (`D01..D04`) e `--vibe-check` |
| **`Mode B` / `R2`** | Correzione bug o refactor | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` e `SBFL Ochiai` |
| **`Mode A` / `R3..R4`** | Multi-wave `/swarm` o `/teamwork` | Sciame `6` Agenti (`R3`) o Pod (`R4`) | `Pentad 4+1`, FSM 5 turni, `Commit Train` |

### 4.3 I `6` Sub-Agenti Single-SSOT (`GT-14`, `.agents/plugins/nk-gate/agents/`)

Tutti i `6` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`. Solo `DOM-01` esegue `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente (Single-SSOT) | Dominio | Permessi (`GT-14`) | Ruolo e Perimetro |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/plugins/nk-gate/agents/NK-Arch-Specifier.md)** | `DOM-02` | **`write: false`** | Ideazione `L0`, `SCAMPER`, discovery `Mode D` |
| **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px`/HSL), DAG Kahn, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** | `DOM-03` | `write: true` | Python async, UI, refactor chirurgici in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/plugins/nk-gate/agents/NK-Security-DAST-Auditor.md)** | `DOM-04` | **`write: false`** | Audit `SAST L1..L3`, DAST, E2E e `SBFL` |
| **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** | `DOM-04` | **`write: false`** | Critic per `6` Gate `CRV`, `1:1` e `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** | `DOM-05` | `write: true` | SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 La Dashboard a `10` Nodi (`[0]`..`[9]`) e le `11` Skill

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Specifico |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, `R0..R4`, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `idea_canvas.md`, `SCAMPER` e `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | `SKILL.md` e regole agente ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Backend Python async, Pydantic v2 e WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Interfacce React, Next.js, Tailwind e refactor |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3`, `D01..D04` e flag `CoVe` |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` Gate CRV, `1:1` e `4` lock |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Stress DAST Windows e telemetria E2E |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Causa radice `SBFL Ochiai` (`< 80` tok) |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Genoma, shard, `Handoff V2`, memoria `RRF` |

### 4.5 Inventario `scripts/` (`40` Moduli Indicizzati) & `Grid-7` (`684/684 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indicizza **`40` moduli** (`33` CLI + `7` schemi `L0`), affiancati da **`29` pacchetti `_internal/*`** (`<= 350` LOC, `0` cicli Tarjan):

| Dominio | Conteggio | Moduli Indicizzati (`33` CLI + `7` Schemi `L0`) |
| :--- | :---: | :--- |
| **`DOM-01`** | `16` (`10` CLI + `6` `L0`) | `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`, `nk_mission_hub`; schemi `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts` |
| **`DOM-02`** | `3` (`3` CLI) | `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder` |
| **`DOM-03`** | `7` (`7` CLI) | `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler` |
| **`DOM-04`** | `8` (`8` CLI) | `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener` |
| **`DOM-05`** | `6` (`5` CLI + `1` `L0`) | `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py` |

* **`Grid-7` (`7/7 GREEN`, `91` Contratti `C-001..C-091`):** `22` file test totali (`18` suite `G0..G6` + `4` supporto).
* **Baseline Live ([`quality_baseline.json`](../nk_tracking/quality_baseline.json)):** `684/684` test `PASS` (`100.0%`, `0` falliti, `0` skipped, `91.25%` stmt, `82.75%` branch). CI cross-OS in [ci.yml](workflows/ci.yml).

### 4.6 Sintesi Milestone Recenti

* **`v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`, `2026-12-07`):** Audit completo, hardening `.git/` e holdout, fix `install.ps1`/`F-COVE`, sharding `AST`, parità `11/11` e `684/684 PASS`.
* **`v9.1.0` (`NK-GEN-9.1.0-CLEAN-CHECKPOINT`, `2026-12-03`):** Hardening sicurezza `P0/P1`, fast-path zero-import, `QD-INTERNAL-MAX-LOC` (`483` moduli `<= 350` LOC) e `Grid-7` `684/684 PASS`.
* **`v9.0.0` (`NK-GEN-9.0.0-SOVEREIGN-AUTONOMY`, `2026-12-01`):** `S-OMEGA v2.0` (`4-Tier`, `TIER_C` autonomo via `TIER_ALL`, `9` tool MCP, `nk_git_push`, `/compact -> procedi`, `R0..R4`). Consolida Single-SSOT `.agents/` e `636/636 PASS` su `77` contratti.
* **`v8.1.0` (`NK-GEN-8.1.0-SELF-HEALING-RSI`, `2026-12-01`):** Self-healing RSI, isolamento `basetemp` NVMe, `stall_count` monotonico e `77` contratti `Grid-7`.
* **Storico Completo:** note attive in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md) e archivio pre-`5.0.0` in [`PATCH_NOTES_PRE_5_0_0.md`](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).

---
*NK Hub Generation (`v9.2.0`) | Milestone `NK-GEN-9.2.0-CLEAN-CHECKPOINT` | Core ABI `1.0.0-Generation`*

---

<a id="english-version"></a>
# NK Hub Generation (v9.2.0, English Version)
### Organized, Safe, Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v9.2.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--9.2.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-684%2F684_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigation:** [90s Quick Start](#quick-start-en) · [Qualitative Leap](#upgrade-en) · [3-Step Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [Italiano](#italian-version) · [Install Guide](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Library Map](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **1-CLICK DOWNLOAD (`v9.2.0`, `NK-GEN-9.2.0-CLEAN-CHECKPOINT`, Core ABI `1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Choose your track:** Start with **[90s Quick Start](#quick-start-en)** for a clear overview. Jump to **[Technical Deep-Dive](#deep-dive-en)** for `4-Tier`, `R0..R4`, contracts, and security internals.

---

<a id="quick-start-en"></a>
## 1. 90-Second Quick Start (Non-Expert Track)

### Why `NK Hub Generation` Exists
Building software with AI starts fast, yet growing projects hit three common issues:
1. **Cluttered folders:** engine scripts, local apps, and tests get mixed in the same root.
2. **Risky live edits:** the assistant overwrites working files without testing changes in isolation.
3. **Forgotten rules and softened tests:** long chats lose track of rules or weaken checks.

**`NK Hub Generation` (`v9.2.0`) solves these three issues at the root.**  
It separates design, isolated coding, and read-only verification before any change reaches production.

```text
NK_Hub/            -> Core engine, rules, automated checks, and memory
NK Proget/Locale/  -> Your active applications and local projects
NK Proget/Online/  -> Protected read-only reference mirrors (Online RO)
```

### 30-Second Real Dialogue Example
> 1. **You type in chat (or dictate by voice):**  
>    *"Create a web application to manage customer quotes and export them as PDF."*
> 2. **`NK Hub Generation` summarizes the goal and plan before acting:**  
>    *"I will create `NK Proget/Locale/QuoteApp` inside an isolated trial lane and verify everything first. Confirm with 1 click?"*
> 3. **You click `Confirm`:**  
>    The system builds in staging, runs automated checks, and delivers verified clean code.

### Immediate Benefits

| Traditional AI Behavior | `NK Hub Generation` (`v9.2.0`) Solution |
| :--- | :--- |
| Engine files mixed with apps | **Separated Spaces:** engine in `NK_Hub/`, apps in `NK Proget/Locale/`, `NK Proget/Online/` RO |
| Hasty start on vague prompts | **1-Click Confirmation:** summarizes goal and plan before creating or editing files |
| Direct edits on healthy code | **Isolated Trial Lanes:** edits build in `.staging/lanes/` and promote only after checks pass |
| Same assistant grading itself | **Independent Verification:** security and RSI auditors stay read-only relative to writers |
| Risk of altered tests | **Automated Seals:** `4` `SHA-256` locks protect tests, thresholds, and verifier scripts |
| Long-chat context saturation | **Compact Resume:** `/compact -> procedi` resumes safely via `PAUSED_COMPACT` and `compaction_epoch` |

---

<a id="upgrade-en"></a>
## 2. Qualitative Leap: From `v3.0.2-Generation` to `v9.2.0`

From `v3.0.2-Generation` to `v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`), the platform preserves `Core ABI 1.0.0-Generation` across **5 pillars**:

1. **`4-Tier` Autonomy & `S-OMEGA v2.0`:** Adds autonomous `TIER_C` via `TIER_ALL` (`9` RAM proofs, canary, rollback) and immutable `TIER_REDLINE` (`TIER_A`, `TIER_B` remain intact).
2. **`9` MCP Tools & `nk_git_push`:** `nk-sovereign-mcp` exposes `9` tools with lock checks, circuit breaker, and HMAC ledger (`git push` shell triggers `TURBO_GIT_DENIED`).
3. **`5` Regimes `R0..R4` & Compact Resume:** `regime_selector.py` routes `R0..R4` (`/swarm` `R3`, `/teamwork` `R4`, `R3 <-> R4` exclusive). `/compact -> procedi` uses `PAUSED_COMPACT`, `compaction_epoch`, and `7200s` lease.
4. **Single-SSOT `.agents/` & Modular Rules:** Consolidates `6` agents in `.agents/plugins/nk-gate/agents/*.md`, aligns `11/11` skills, and adds `.agents/rules/`.
5. **`Grid-7` (`684/684 PASS`) & `40` Indexed Modules:** `Grid-7` covers `91` contracts (`C-001..C-091`) across `29` `_internal/` packages (`<= 350` LOC). Measures `91.25%` stmt and `82.75%` branch.

> Full chronological history resides in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-en"></a>
## 3. Quick Setup in 3 Steps

Download **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** and check the [Full Installation Guide](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

1. **Extract the ZIP:** unpack into your workspace root to obtain `.agents/`, `NK_Hub/`, and `NK Proget/Locale/`.
2. **Run the Installer:** open a terminal inside `NK_Hub/` and launch your OS script.
   ```powershell
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Sets `NK_MODEL_PROFILE=generation`, installs [`requirements.txt`](../nk_docs_and_setup/requirements.txt), syncs `.agents/`, and runs `--strict-verify`.)*
3. **Open Workspace & Launch:** open [`Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) and type **`"avvia generation"`** or **`"avvia nk hub"`**.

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
    HG --> R["NK-Orchestrator + regime_selector (R0..R4)"]
    R -->|"R0 / Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"R1 / Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"R2..R4 / Mode A,B"| SW["6 Single-SSOT Agents + 11 Skills"]
    SW --> AU["Dual-Execution + S-OMEGA v2.0 MCP (9 tools) + 4 Locks"]
    FB --> TPC["Commit Train 2PC + TokenBroker (6/9 proofs)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + PAUSED_COMPACT)"]
```

### 4.1 `S-OMEGA v2.0` & `v9.2.0` Core Engineering Pillars

1. **`4-Tier` Matrix & AST Closure:** `TIER_A` uses fast-path and `TIER_B` uses `6` proofs. `TIER_C` uses `TIER_ALL` (`9` proofs, canary, rollback); `TIER_REDLINE` blocks.
2. **`9` MCP Tools & `nk_git_push`:** Only `DOM-01` invokes `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`); shell `git push` triggers `TURBO_GIT_DENIED`.
3. **`5` Execution Regimes (`R0..R4`):** `regime_selector.py` dispatches `R0..R4` with mutual exclusion `R3 <-> R4` (`/swarm` `R3` vs `/teamwork` `R4` `[skip-interview]`).
4. **Compact Resume & Leases:** `/compact -> procedi` resumes cleanly via `PAUSED_COMPACT`, `--compact-checkpoint`, and `7200s` lane leases.
5. **Single-SSOT & Modular Rules:** [`.agents/AGENTS.md`](../.agents/AGENTS.md) pairs with [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) and [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md). `.agents/plugins.json` mounts [hooks.json](../.agents/plugins/nk-gate/hooks.json).
6. **Epistemic Honesty & `4` `SHA-256` Locks:** `ast_guard_validator.py` enforces `QD-INTERNAL-MAX-LOC` (`<= 350` LOC) and `_probe_*` transitive closure. `4` locks protect oracle, holdout, governance, and `Tensor-RSI v4`.
7. **`8` Context Profiles & Telemetry:** Defaults to `generation` (`1.200`-token capsule) with `carbon` fallback; live telemetry resides in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

### 4.2 The `4` Automatic Modes (`scripts/vibe_sprint_router.py`) & Regimes (`R0..R4`)

| Mode / Regime | Trigger | Execution Lane | Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `R0`** | Questions, audits, research | Read-only (`NK-Arch-Specifier` or Auditors) | `O(1)` lookup and `DOM-01` payloads |
| **`Mode C` / `R1`** | Small edits (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | AST Guard (`D01..D04`) and `--vibe-check` |
| **`Mode B` / `R2`** | Bugfix or surgical refactors | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` and `SBFL Ochiai` |
| **`Mode A` / `R3..R4`** | Multi-wave `/swarm` or `/teamwork` | `6`-Agent Swarm (`R3`) or Pod (`R4`) | `Pentad 4+1`, 5-turn FSM, `Commit Train` |

### 4.3 The `6` Single-SSOT Sub-Agents (`GT-14`, `.agents/plugins/nk-gate/agents/`)

All `6` leaf sub-agents enforce `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only `DOM-01` invokes `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Native Sub-Agent (Single-SSOT) | Domain | Flags (`GT-14`) | Role & Perimeter |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/plugins/nk-gate/agents/NK-Arch-Specifier.md)** | `DOM-02` | **`write: false`** | `L0` ideation, `SCAMPER`, `Mode D` discovery |
| **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), Kahn DAG, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** | `DOM-03` | `write: true` | Async Python, UI, surgical refactors in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/plugins/nk-gate/agents/NK-Security-DAST-Auditor.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, and `SBFL` |
| **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** | `DOM-04` | **`write: false`** | `6` CRV Gates, `1:1` alignment, and `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** | `DOM-05` | `write: true` | SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skills

| Node | Skill Playbook | Domain | Sub-Agent | Procedural Role |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, `R0..R4`, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `idea_canvas.md`, `SCAMPER`, and `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | `SKILL.md` and rules in ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Async Python, Pydantic v2, and WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | React, Next.js, Tailwind, and surgical refactors |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3`, `D01..D04`, and `CoVe` flags |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` CRV Gates, `1:1`, and `4` locks |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Windows DAST stress and E2E telemetry |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Root cause via `SBFL Ochiai` (`< 80` tok) |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Genome, shards, `Handoff V2`, `RRF` memory |

### 4.5 `scripts/` Inventory (`40` Indexed Modules) & `Grid-7` (`684/684 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indexes **`40` modules** (`33` CLI + `7` `L0` schemas) backed by **`29` `_internal/*` packages** (`<= 350` LOC, `0` Tarjan cycles):

| Domain | Count | Indexed Modules (`33` CLI + `7` `L0` Schemas) |
| :--- | :---: | :--- |
| **`DOM-01`** | `16` (`10` CLI + `6` `L0`) | `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`, `nk_mission_hub`; schemas `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts` |
| **`DOM-02`** | `3` (`3` CLI) | `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder` |
| **`DOM-03`** | `7` (`7` CLI) | `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler` |
| **`DOM-04`** | `8` (`8` CLI) | `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener` |
| **`DOM-05`** | `6` (`5` CLI + `1` `L0`) | `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py` |

* **`Grid-7` (`7/7 GREEN`, `91` Contracts `C-001..C-091`):** `22` total test files (`18` `Grid-7` `G0..G6` suites + `4` support files).
* **Live Baseline ([`quality_baseline.json`](../nk_tracking/quality_baseline.json)):** `684/684` tests `PASS` (`100.0%`, `0` failed, `0` skipped, `91.25%` stmt, `82.75%` branch). Cross-OS CI in [ci.yml](workflows/ci.yml).

### 4.6 Recent Milestones Summary

* **`v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`, `2026-12-07`):** Full ecosystem audit, `.git/` & holdout hardening, `install.ps1`/`F-COVE` fixes, AST node sharding, `11/11` skill parity, and `684/684 PASS`.
* **`v9.1.0` (`NK-GEN-9.1.0-CLEAN-CHECKPOINT`, `2026-12-03`):** Hardens `P0/P1` security and hook fast-path. Enforces `QD-INTERNAL-MAX-LOC` (`483` modules `<= 350` LOC) and passes `Grid-7` (`684/684 PASS`).
* **`v9.0.0` (`NK-GEN-9.0.0-SOVEREIGN-AUTONOMY`, `2026-12-01`):** `S-OMEGA v2.0` (`4-Tier`, autonomous `TIER_C` via `TIER_ALL`, `9` MCP tools, `nk_git_push`, `/compact -> procedi`, `R0..R4`). Consolidates Single-SSOT `.agents/` and `636/636 PASS` across `77` contracts.
* **`v8.1.0` (`NK-GEN-8.1.0-SELF-HEALING-RSI`, `2026-12-01`):** Self-healing RSI, `basetemp` NVMe isolation, monotonic `stall_count`, and `77` `Grid-7` contracts.
* **Full History:** active notes in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md) and pre-`5.0.0` archive in [`PATCH_NOTES_PRE_5_0_0.md`](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).

---
*NK Hub Generation (`v9.2.0`) | Milestone `NK-GEN-9.2.0-CLEAN-CHECKPOINT` | Core ABI `1.0.0-Generation`*
