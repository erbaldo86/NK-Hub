# NK Hub
### L'Ambiente Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-NK_Hub-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--HUB--1.0.0--UNIFIED--RELEASE-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigazione:** **[Italiano](README.it.md)** · **[English](README.md)** · [90s](#quick-start-it) · [Salto](#upgrade-it) · [Setup](#setup-it) · [Deep-Dive](#deep-dive-it) · [Guida ZIP](GUIDA_INSTALLAZIONE.md) · [Mappa](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)

> [!TIP]
> **Scegli il tuo percorso:** Parti da **[Percorso Rapido 90s](#quick-start-it)** per iniziare senza gergo tecnico. Vai all'**[Approfondimento Tecnico](#deep-dive-it)** per `4-Tier`, `R0..R4`, contratti e certificazione ibrida.

---

<a id="quick-start-it"></a>
## 1. Presentazione Veloce in 90 Secondi (Percorso Non Esperto)

### Perché nasce `NK Hub`?
Creare software con l'IA parte veloce, ma sui progetti reali emergono tre problemi:
1. **Cartelle nel caos:** motore, app locali e test finiscono mescolati nella stessa radice.
2. **Modifiche rischiose dal vivo:** l'assistente sovrascrive file sani senza testarli in isolamento.
3. **Dimenticanze e test gonfiati:** nelle chat lunghe i test crescono a dismisura o vengono aggirati.

**`NK Hub` (`Core ABI 1.0.0-Generation`) risolve questi tre problemi alla radice.**  
Separa progettazione, sviluppo in corsie isolate e verifiche a due livelli (Lean Kernel + panel isolato in sola lettura) prima che il codice tocchi il progetto vero.

```text
NK_Hub/            -> Motore centrale, regole, controlli automatici e memoria
NK Proget/Locale/  -> Le tue applicazioni e i tuoi progetti attivi
NK Proget/Online/  -> Copie di riferimento protette in sola lettura (Online RO)
```

### I Benefici Immediati

| Problema dell'IA Tradizionale | Soluzione `NK Hub` |
| :--- | :--- |
| File di sistema mescolati alle app | **Spazi Separati:** motore in `NK_Hub/`, app in `NK Proget/Locale/`, `NK Proget/Online/` RO |
| Partenza frettolosa su richieste vaghe | **Conferma Chiara a 1 Click:** riassume obiettivo e piano prima di creare o modificare file |
| Scritture dirette sul codice sano | **Area di Prova Isolata:** ogni modifica nasce in `.staging/lanes/` e passa solo a verifiche superate |
| Auto-giudizio dello stesso assistente | **Panel Indipendente:** revisori freschi `NK-RSI-Auditor` in sola lettura (`quorum k >= 2`) |
| Rischio di test alterati o gamed | **Certificazione Ibrida:** `3` lock `SHA-256`, Lean Kernel `Grid-7`, AST `monkeypatch_density <= 0.50` |
| Saturazione chat nelle sessioni lunghe | **Ripresa Compact:** `/compact -> procedi` riprende via `PAUSED_COMPACT` e `compaction_epoch` |

---

<a id="upgrade-it"></a>
## 2. Salto Qualitativo: Certificazione Ibrida `NK Hub`

`NK Hub` preserva la retrocompatibilità tecnica (`NK_Hub/`, `Core ABI 1.0.0-Generation`, trigger legacy e profili `generation`/`standard`) su **5 pilastri**:

1. **Autonomia `4-Tier` (`S-OMEGA v2.0`):** `TIER_C` autonomo via `TIER_ALL` (`9` prove, canary strict un-overlaid, rollback) e `TIER_REDLINE` immutabile.
2. **`9` Tool MCP & `nk_git_push`:** `nk-sovereign-mcp` espone `9` tool (`nk_git_push` verifica `3` lock, circuit breaker e ledger HMAC).
3. **Certificazione Ibrida `Layer-1` + `Layer-2`:** Lean Kernel `Grid-7` (`335` test in `[80..350]`, `95/95` contratti, `<= 25.0s`) affiancato da Blind Verifier Panel e soglia `monkeypatch_density <= 0.50`.
4. **Dieta Compatta `.agents/`:** Consolida `4` agenti nativi in `.agents/plugins/nk-gate/agents/*.md`, `6` skill canoniche e `2` profili modello (`generation`, `standard`).
5. **Core Modulare (`<= 600` LOC) & Catena ADR:** `ADR-0001..ADR-0006` in [`DECISIONS.md`](../DECISIONS.md) su architettura, igiene `TEMP` e modello ibrido.

---

<a id="setup-it"></a>
## 3. Installazione Rapida in 3 Passi

1. **Prepara il workspace:** posiziona `NK_Hub/` nella root del progetto (vedi [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Esegui l'Installer:** apri il terminale dentro `NK_Hub/` e lancia `.\nk_docs_and_setup\install.ps1` o `bash ./nk_docs_and_setup/install.sh`.
3. **Avvia NK Hub:** apri [`Antigravity.code-workspace`](Antigravity.code-workspace) e digita **`"avvia nk hub"`** (oppure il trigger legacy **`"avvia generation"`**).

---

<a id="deep-dive-it"></a>
## 4. Approfondimento Tecnico (Percorso Esperto)

```mermaid
flowchart LR
    U["Richiesta Utente"] --> HG["Plugin nk-gate (python -I -S -B -u)"]
    HG --> R["NK-Orchestrator + regime_selector (R0..R4)"]
    R -->|"R0 / Mode D"| RO["NK-Specifier-Agent / NK-RSI-Auditor RO"]
    R -->|"R1 / Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"R2..R4 / Mode A,B"| SW["4 Agenti Single-SSOT + 6 Skill"]
    SW --> AU["Layer-1 Lean Kernel + Layer-2 Blind Panel + 3 Lock"]
    FB --> TPC["Commit Train 2PC + TokenBroker (6/9 prove)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + PAUSED_COMPACT)"]
```

### 4.1 I `4` Sub-Agenti Single-SSOT (`GT-14`, `.agents/plugins/nk-gate/agents/`)

Tutti i `4` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`. Solo `DOM-01` usa `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente (Single-SSOT) | Dominio | Permessi (`GT-14`) | Ruolo |
| :--- | :---: | :--- | :--- |
| **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** | `DOM-02` | `write: true` | Discovery, SCAMPER, `Pentad 4+1`, UX/UI (`8px/HSL`), DAG Kahn, ADR |
| **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** | `DOM-03` | `write: true` | Python async, UI Next.js, refactor chirurgici, Forge in `.staging/lanes/` |
| **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** | `DOM-04` | **`write: false`** | Verifica unificata RO SAST `L1..L3`, DAST, SBFL, `6` Gate CRV, Blind Panel (`k=2`) |
| **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** | `DOM-05` | `write: true` | Manuali SSOT, `repo_map.md`, `PATCH_NOTES.md`, memoria `RRF` |

### 4.2 La Dashboard a `5` Nodi (`Hub` + `[0]`..`[4]`) e le `6` Skill Canoniche

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Principale |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, `R0..R4`, MCP, `Commit Train` |
| **`[0]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | Discovery, SCAMPER, `Pentad 4+1`, `8px/HSL`, DAG, Dual-Track ADR |
| **`[1]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Python async, SQLite WAL, UI Next.js, Refactor, Forge STE-100 |
| **`[2]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | Audit `SAST L1..L3`, `CoVe`, sandbox DAST, `SBFL Ochiai` |
| **`[3]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` Gate CRV, `1:1`, `3` lock `SHA-256` |
| **`[4]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | `PATCH_NOTES.md`, shard, memoria `3-Tier` `RRF` |

### 4.3 SSOT e Regole

* Le regole risiedono in [`.agents/AGENTS.md`](../.agents/AGENTS.md), [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) e [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md).
* Il plugin monta [hooks.json](../.agents/plugins/nk-gate/hooks.json).
* Il registro canonico è in [`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) e la telemetria live in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---
*NK Hub | Core ABI `1.0.0-Generation`*
