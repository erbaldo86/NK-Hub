# NK Hub Generation (`v7.0.0-Generation`)
## L'Ambiente di Sviluppo Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

> **Lingua / Language:** **[Italiano (Qui sotto)](#1-presentazione-veloce-in-90-secondi)** | **[English Version (Below)](#english-version--nk-hub-generation-v700-generation)** | **[Salto Qualitativo](#2-salto-qualitativo-da-v100-generation-a-v700-generation)** | **[Guida Installazione ZIP](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md)** | **[Mappa Libreria](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> **SCARICA CON 1 CLICK L'AMBIENTE COMPLETO (`v7.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, Core ABI `1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Contiene `.agents/`, `NK_Hub/` e `NK Proget/Locale/`. Include `NK Proget/Online/` RO, `S-OMEGA v1.1`, `Grid-7` `76` contratti e profilo `NK_MODEL_PROFILE=generation`.)*

---

## 1. Presentazione Veloce in 90 Secondi

### Perché nasce `NK Hub Generation`?
Creare software con l'IA parte veloce. Quando un progetto cresce emergono tre problemi:
1. **Cartelle nel caos:** file di sistema, script, test e app finiscono mescolati insieme.
2. **Modifiche che rompono il codice sano:** l'agente altera i file attivi senza isolamento.
3. **Perdita di memoria e test addolciti:** nelle sessioni lunghe l'IA dimentica regole o indebolisce asserzioni.

**`NK Hub Generation` (`v7.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`) elimina questi tre problemi.**
Trasforma Google Antigravity 2.0 in una regia deterministica governata da `S-OMEGA v1.1`, `Tensor-RSI v3` e `NKHandoffEngine v2`.
Coordina `6` Sub-Agenti Nativi `GT-14` (`6/6` twin `nk-gate`) e `11` Skill JIT (`-22.37%`).
Supporta `7` profili (`generation`, `carbon`, `neon`, `pro`, `flash`, `argon`, `standard`).
Le corsie `.staging/lanes/<lane_id>/` promuovono via `Commit Train` (`Journal v3`, `Seqlock`) con moduli `_internal/` entro `350` LOC.

### Esempio Reale in 30 Secondi: Come Dialoghi con `NK Hub Generation`
> 1. **Tu scrivi in chat (o detti col microfono):**  
>    *"Crea un'applicazione web per gestire i preventivi dei clienti ed esportarli in PDF."*
> 2. **`NK Hub Generation` mostra subito lo Specchio Concettuale `Gate L0`:**  
>    *"Obiettivo chiaro (`R1..Rn`): creo l'app in `NK Proget/Locale/PreventiviApp`. Preparo `Pentad 4+1`, database e UI in `.staging/lanes/`. Confermi con 1 click?"*
> 3. **Tu clicchi su `Conferma`:**  
>    La squadra esegue `preflight conflicts|waves`, costruisce in `.staging/lanes/<lane_id>/` e supera `Dual-Execution`. Verifica i `4` lock `SHA-256`, esegue `Grid-7` (`7/7 GREEN`, `76` contratti) e consegna via `Commit Train`.

### I Benefici Immediati

| Comportamento AI Standard | Soluzione `NK Hub Generation` (`v7.0.0-Generation`) |
| :--- | :--- |
| File di sistema mescolati alle app | **Libreria Ordinata:** motore `NK_Hub/`, app in `NK Proget/Locale/`, blocco RO su `NK Proget/Online/` |
| Partenza immediata su richieste ambigue | **Gate L0 a 1 Click:** riassume intenzioni, piano e regole prima di scrivere |
| Scritture dirette o collisioni corsie | **`.staging/lanes/<lane_id>/` + `Commit Train`:** `Journal v3`, `Seqlock` e `nonce_store.py` |
| Auto-valutazione dello stesso agente | **`S-OMEGA v1.1` + `6` Agenti `GT-14`:** separazione tra builder e auditor (`q_v2 >= 100.0`) |
| Rischio di manomissione dei test | **`4` Lock `SHA-256` + `lock_refreeze`:** proteggono test, holdout, script e `configs/tensor_rsi/` |
| Degrado sessioni o crash Drive FS | **`7` Profili + `Handoff V2` + NVMe:** continuità `2-CID` e `--pytest-isolated` in `%TEMP%` |

---

## 2. Salto Qualitativo: Da `v1.0.0-Generation` a `v7.0.0-Generation`

Dalla release `v1.0.0-Generation` (`2026-11-17`) a `v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`), il sistema preserva `Core ABI 1.0.0-Generation`.

| Dimensione Reale | `v1.0.0-Generation` (`NK-GEN-1.0.0`) | `v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`) |
| :--- | :--- | :--- |
| **Autonomia & MCP** | `RSI v1` con `Win32 2PC` base | **`S-OMEGA v1.1`:** `3-Tier` (`TIER_A` fast-path), `nk-sovereign-mcp` (`8` tool `DOM-01`), `TokenBroker` `6` prove |
| **Hardening Security Core** | Preflight base | **Sub-Wave 1:** `handlers_schema.py`, `win32_job.py`, `broker_proofs.py`, `ipc_fallback.py`, `tier_ast_closure.py`, `anchor_reader.py` |
| **Purge & Split `<= 350` LOC** | `39` script top-level (`<= 500` LOC) | **Sub-Wave 2:** purge `8` simboli, lazy CLI, tutti `_internal/ <= 350` LOC (`39` moduli) |
| **Snellimento `.agents/`** | Prompt verbosi | **Sub-Wave 3:** `-22.37%` su `11` skill, `6` agenti, `AGENTS.md`, `root_bridge_AGENTS.md` e `6/6` twin |
| **`Grid-7` & CI Cross-OS** | `522` test iniziali | **Sub-Wave 4:** `7/7 GREEN` su `76` contratti (`C-001..C-076`), CI snellita (floor `>= 86.0% / >= 82.0%`) |
| **Igiene & Archivio SSOT** | Unico `PATCH_NOTES.md` | **SSOT:** `.gitignore` esclude `nk_diagnostics/` e `tensor_sessions/`; archivio pre-`5.0.0` |

### Quattro Salti Chiave di `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`
1. **Sub-Wave 1 (Hardening `Security Core`, Hook `-S` e `FastGuard`):** Protegge `nk_sovereign_mcp`, `tier_classifier` e `nk_hook_gate`. Rafforza `cli_dispatch.py`, `ast_alias_guard.py`, `turbo_policy_guard.py`, `stop_evidence_cli.py` e `z2_and_l0.py`.
2. **Sub-Wave 2 (Purge Dead-Code, Fix & Split `<= 350` LOC):** Rimuove `8` simboli pubblici obsoleti e corregge router, cache, bootstrap e `grid_tia`. Attiva lazy CLI ed estrae `chain_anchor.py`, `session_grant_validation.py`, `commit_train_io.py`, `domain_matcher*`, `shards*`, `lookup*`, `root_hygiene*` e `cli.py`.
3. **Sub-Wave 3 (Cura `.agents/` `-22.37%` & Parità `6/6`):** Snellite `11` skill, `6` agenti, `AGENTS.md` e `root_bridge_AGENTS.md` con `6/6` twin `nk-gate`.
4. **Sub-Wave 4 (`Grid-7` `7/7 GREEN` su `76` Contratti & Sync SSOT):** Ribilancia `C-001..C-076` su `18` file `G0..G6`. Snellisce [ci.yml](workflows/ci.yml), aggiorna [`.gitignore`](../.gitignore) e archivia note pre-`5.0.0`.

> *Nota Storica:* rispetto alla generazione `v5.x`, `NK Hub Generation` preserva la topologia `2-Tier` (`11` skill, `6` sub-agenti, `10` nodi, `Pentad 4+1`) su `Core ABI 1.0.0-Generation`.

---

## 3. Guida Rapida all'Installazione (3 Passi + Workspace + 16 Trigger)

Scarica il pacchetto **`v7.0.0-Generation`**: **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** e consulta [GUIDA_INSTALLAZIONE.md](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

1. **Estrai lo ZIP:** estrai nella cartella principale ottenendo `.agents/`, `NK_Hub/` e `NK Proget/Locale/`.
2. **Avvia l'Installer:** apri il terminale dentro `NK_Hub/` ed esegui lo script per il tuo OS.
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
3. **Apri il Workspace e Accendi il Motore:** apri [`Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) e digita uno dei `16` trigger:
   * **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`. Anche `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`. Anche `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

---

## 4. I Pilastri Ingegneristici e `S-OMEGA v1.1`

1. **Isolamento Fisico & Corsie Parallele:** `NK Proget/Locale/` ospita app attive; `NK Proget/Online/` resta in sola lettura. `scripts/tensor_rsi.py` governa `lane_registry` con TTL e HMAC.
2. **Autonomia `3-Tier` (`S-OMEGA v1.1`) & `[CRIT-01]`:** Solo `DOM-01` invoca `scripts/nk_sovereign_mcp.py` (`-I -S -B -u`, `8` tool). `TokenBroker` verifica `6` prove RAM mentre `TIER_A` usa fast-path autonomo.
3. **Plugin `nk-gate` (`6/6` Twin) & Firewall Epistemico:** [`.agents/plugins.json`](../.agents/plugins.json) monta [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) e [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json). `epistemic_firewall_rules.py` applica `AP-12..16`.
4. **Onestà Epistemica $100\times$ & `SAST-GAMING-D01..D04`:** `scripts/ast_guard_validator.py` blocca `PYTEST_CURRENT_TEST` (`D01`), stack inspection (`D02`), fixture cablate (`D03`) e size branching (`D04`).
5. **Control Plane `Tensor-RSI v3` & `Commit Train`:** `scripts/rsi_convergence_engine.py` calcola `G_hard`, `Q_v2(S_k)` e `diff_coverage.py`. `win32_2pc_engine.py` promuove con `Journal v3`, `Seqlock` e `lock_refreeze` `L1`.
6. **Telemetria Live `SSOT` & `.gitignore`:** I valori live risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json). [`.gitignore`](../.gitignore) esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

---

## 5. Riferimento Tecnico Completo

```mermaid
flowchart LR
    U["Richiesta Utente"] --> HG["Plugin nk-gate (python -S -B -u)"]
    HG --> R["NK-Orchestrator + Router O(1)"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| SW["6 Agenti GT-14 + 11 Skill (-22.37%)"]
    SW --> AU["Dual-Execution + S-OMEGA v1.1 MCP + 4 Lock"]
    FB --> TPC["Commit Train 2PC + Journal v3 + lock_refreeze"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + Memoria 3-Tier)"]
```

### 5.1 Le `4` Modalità Automatiche (`scripts/vibe_sprint_router.py`)

| Modalità | Condizione | Corsia Esecutiva | Controlli Applicati |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Domande, analisi, benchmark | `Single-Gate` read-only (`NK-Arch-Specifier` o Auditor) | Lookup `O(1)` e payload `DOM-01` |
| **`Mode C`** | Piccole modifiche (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | Guardia AST (`D01..D04`) e `--vibe-check` |
| **`Mode B`** | Correzione bug o refactor | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` e `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | Nuova app o evoluzione | Sciame `6` Agenti (`conflicts\|waves`) | `Pentad 4+1`, FSM 5 turni, `Commit Train` |

### 5.2 I `6` Sub-Agenti Nativi (`GT-14`, Parità Twin `6/6`)

Tutti i `6` sub-agenti foglia impongono `enable_subagent_tools: false` e `enable_mcp_tools: false`. Solo `DOM-01` esegue `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente | Dominio | Permessi (`GT-14`) | Ruolo e Perimetro |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | Ideazione `L0`, `SCAMPER`, discovery `Mode D` |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px`/HSL), DAG Kahn, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Python async, UI, test in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | Audit `SAST L1..L3`, DAST, E2E e `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | Critic per `6` Gate `CRV`, `1:1` e `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | SSOT `Pentad 4+1`, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 5.3 La Dashboard a `10` Nodi (`[0]`..`[9]`) e le `11` Skill (`-22.37%`)

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Specifico |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, FSM, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `idea_canvas.md`, `SCAMPER` e `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | `SKILL.md` e `agent.md` in ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Backend Python async, Pydantic v2 e WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Interfacce React, Next.js, Tailwind |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3`, `D01..D04` e flag `CoVe` |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` Gate CRV, `1:1` e `4` lock |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Stress DAST Windows e telemetria E2E |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Causa radice `SBFL Ochiai` (`< 80` tok) |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Genoma, shard, `Handoff V2`, memoria `RRF` |

### 5.4 Architettura `scripts/` (`39` Moduli) e `Grid-7` (`76` Contratti, `7/7 GREEN`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indicizza **`39` moduli** (`32` CLI + `7` schemi `L0`) su `5` domini, con `_internal/ <= 350` LOC e `0` cicli Tarjan:
1. **`DOM-01` (`9` CLI + `6` `L0`):** `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`. Schemi `L0`: `dual_ledgers*`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder`.
3. **`DOM-03` (`9` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`, `test_grid_selector`, `test_grid_gardener`.
4. **`DOM-04` (`6` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`.
5. **`DOM-05` (`5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `76` Contratti `C-001..C-076`):** esegue `18` file test (`G0..G6`). CI in [ci.yml](workflows/ci.yml) verifica floor `>= 86.0% / >= 82.0%`; baseline live in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 6. Patch Notes: Evoluzione Recente

* **`v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `2026-11-30`):** completa `Sub-Wave 1..4` (`Security Core`, purge `8` simboli, lazy CLI, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` su `76` contratti, CI snellita, `.gitignore` e archivio pre-`5.0.0`).
* **`v6.1.0` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, `2026-11-30`):** completa `S-OMEGA v1.1` (`D1..D5` HMAC, fast-path `TIER_A`, coda scrivibile, `deferred_z2`, `605/605 PASS` in `23.09s`, `90.74% / 82.22% / 88.31%`).
* **`v6.0.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`, `2026-11-29`):** introduce `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tool, blocco `TIER_C`).
* **Storico Completo:** note attive in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md) e pre-`5.0.0` in [`PATCH_NOTES_PRE_5_0_0.md`](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).

---
*NK Hub Generation (`v7.0.0-Generation`) | Milestone `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` | Core ABI `1.0.0-Generation`*

---

# English Version : NK Hub Generation (`v7.0.0-Generation`)
## Organized, Safe, Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

> **Language / Lingua:** **[Italiano](#1-presentazione-veloce-in-90-secondi)** | **[Qualitative Upgrade](#2-qualitative-upgrade-from-v100-generation-to-v700-generation)** | **[1-Click Install Guide](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md)** | **[Library Map](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> **1-CLICK DOWNLOAD (`v7.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, Core ABI `1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Includes `.agents/`, `NK_Hub/`, `NK Proget/Locale/`, `S-OMEGA v1.1`, `Grid-7` `76` contracts, and `NK_MODEL_PROFILE=generation`.)*

---

## 1. 90-Second Quick Look

### Why was `NK Hub Generation` created?
Building software with AI starts fast. As real projects grow, three issues appear:
1. **Cluttered roots:** engine files, scripts, tests, and user apps mix together.
2. **Unsafe live edits:** agents overwrite production files without isolated checks.
3. **Context rot and test gaming:** long sessions drop rules or weaken assertions.

**`NK Hub Generation` (`v7.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`) eliminates all three issues.**
It turns Google Antigravity 2.0 into a deterministic control room governed by `S-OMEGA v1.1`, `Tensor-RSI v3`, and `NKHandoffEngine v2`.
It coordinates `6` `GT-14` Sub-Agents (`6/6` `nk-gate` twins) and `11` JIT Skills (`-22.37%`).
It supports `7` context profiles (`generation`, `carbon`, `neon`, `pro`, `flash`, `argon`, `standard`).
Parallel lanes build inside `.staging/lanes/<lane_id>/` and promote via `Commit Train` with `_internal/ <= 350` LOC.

### 30-Second Live Example: How You Talk to `NK Hub Generation`
> 1. **You type in chat (or dictate via microphone):**  
>    *"Create a web application to manage customer quotes and export them as PDF."*
> 2. **`NK Hub Generation` immediately shows the L0 Conceptual Mirror:**  
>    *"Goal clear (`R1..Rn`): I scaffold `NK Proget/Locale/QuoteApp`. Next, I build `Pentad 4+1`, DB, and UI in `.staging/lanes/`. Confirm?"*
> 3. **You click `Confirm`:**  
>    The team runs `preflight conflicts|waves`, builds inside `.staging/lanes/<lane_id>/`, and passes `Dual-Execution`. It checks `4` `SHA-256` locks, runs `Grid-7` (`7/7 GREEN`, `76` contracts), and promotes via `Commit Train`.

### Immediate Benefits

| Standard AI Agent | `NK Hub Generation` (`v7.0.0-Generation`) |
| :--- | :--- |
| Engine files mixed with apps | **Clean Layout:** `NK_Hub/` engine, `NK Proget/Locale/` apps, read-only `NK Proget/Online/` |
| Immediate writes on vague prompts | **1-Click L0 Gate:** summarizes intent, plan, and rules before acting |
| Direct edits or lane collisions | **`.staging/lanes/<lane_id>/` + `Commit Train`:** `Journal v3`, `Seqlock`, `nonce_store.py` |
| Self-grading code changes | **`S-OMEGA v1.1` + `6` `GT-14` Agents:** builders stay isolated from auditors (`q_v2 >= 100.0`) |
| Risk of weakened tests | **`4` `SHA-256` Locks + `lock_refreeze`:** protect tests, holdouts, scripts, `configs/tensor_rsi/` |
| Session rot or Drive FS crashes | **`7` Profiles + `Handoff V2` + NVMe:** `2-CID` continuity and `--pytest-isolated` in `%TEMP%` |

---

## 2. Qualitative Upgrade: From `v1.0.0-Generation` to `v7.0.0-Generation`

From `v1.0.0-Generation` (`2026-11-17`) to `v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`), the platform preserves `Core ABI 1.0.0-Generation`.

| Measured Dimension | `v1.0.0-Generation` (`NK-GEN-1.0.0`) | `v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`) |
| :--- | :--- | :--- |
| **Autonomy & MCP** | Baseline `Win32 2PC` | **`S-OMEGA v1.1`:** `3-Tier` (`TIER_A` fast-path), `nk-sovereign-mcp` (`8` tools `DOM-01`), `TokenBroker` |
| **Security Core Hardening** | Base preflight checks | **Sub-Wave 1:** `handlers_schema.py`, `win32_job.py`, `broker_proofs.py`, `ipc_fallback.py`, `tier_ast_closure.py`, `anchor_reader.py` |
| **Purge & `<= 350` LOC Split** | `39` scripts (`<= 500` LOC) | **Sub-Wave 2:** `8` dead symbols pruned, lazy CLI, all `_internal/ <= 350` LOC (`39` modules) |
| **`.agents/` Footprint** | Verbose prompts | **Sub-Wave 3:** `-22.37%` across `11` skills, `6` agents, `AGENTS.md`, `root_bridge_AGENTS.md`, `6/6` twins |
| **`Grid-7` & Cross-OS CI** | `522` initial tests | **Sub-Wave 4:** `7/7 GREEN` across `76` contracts (`C-001..C-076`), streamlined CI (`>= 86.0% / >= 82.0%`) |
| **Hygiene & SSOT Archive** | Single `PATCH_NOTES.md` | **SSOT:** `.gitignore` ignores `nk_diagnostics/` and `tensor_sessions/`; pre-`5.0.0` archived |

### Four Breakthroughs of `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`
1. **Sub-Wave 1 (`Security Core`, `-S` Hooks & `FastGuard`):** Hardens `nk_sovereign_mcp`, `tier_classifier`, and `nk_hook_gate`. Updates `cli_dispatch.py`, `ast_alias_guard.py`, `turbo_policy_guard.py`, `stop_evidence_cli.py`, and `z2_and_l0.py`.
2. **Sub-Wave 2 (Dead-Code Purge, Fixes & `<= 350` LOC Split):** Prunes `8` dead public symbols and fixes router, cache, bootstrap, and `grid_tia`. Enables lazy CLI and extracts `chain_anchor.py`, `session_grant_validation.py`, `commit_train_io.py`, `domain_matcher*`, `shards*`, `lookup*`, `root_hygiene*`, and `cli.py`.
3. **Sub-Wave 3 (`.agents/` `-22.37%` Trim & `6/6` Twin Parity):** Trims `11` skills, `6` agents, `AGENTS.md`, and `root_bridge_AGENTS.md` with `6/6` `nk-gate` twins.
4. **Sub-Wave 4 (`Grid-7` `7/7 GREEN` on `76` Contracts & SSOT Sync):** Rebalances `C-001..C-076` across `18` `G0..G6` files. Streamlines [ci.yml](workflows/ci.yml), updates [`.gitignore`](../.gitignore), and archives pre-`5.0.0` notes.

> *Historical Note:* compared to legacy `v5.x`, `NK Hub Generation` preserves the flat `2-Tier` topology (`11` skills, `6` sub-agents, `10` nodes, `Pentad 4+1`) on `Core ABI 1.0.0-Generation`.

---

## 3. Quick Setup (3 Steps + Workspace + 16 Triggers)

Download **`v7.0.0-Generation`**: **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** and check [GUIDA_INSTALLAZIONE.md](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

1. **Extract the ZIP:** unpack into your workspace root to obtain `.agents/`, `NK_Hub/`, and `NK Proget/Locale/`.
2. **Run the Installer:** open a terminal in `NK_Hub/` and run your OS installer.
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
3. **Open Workspace & Launch:** open [`Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) and type one of the `16` triggers:
   * **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`. Anche `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`. Anche `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

---

## 4. Core Engineering Pillars & `S-OMEGA v1.1`

1. **Physical Isolation & Parallel Lanes:** `NK Proget/Locale/` holds active apps; `NK Proget/Online/` stays read-only. `scripts/tensor_rsi.py` manages `lane_registry` with TTL and HMAC.
2. **`S-OMEGA v1.1` `3-Tier` & `[CRIT-01]`:** Only `DOM-01` invokes `scripts/nk_sovereign_mcp.py` (`-I -S -B -u`, `8` tools). `TokenBroker` checks `6` RAM proofs while `TIER_A` uses fast-path.
3. **`nk-gate` Plugin (`6/6` Twins) & Epistemic Firewall:** [`.agents/plugins.json`](../.agents/plugins.json) mounts [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) and [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json). `epistemic_firewall_rules.py` enforces `AP-12..16`.
4. **$100\times$ Epistemic Honesty & `SAST-GAMING-D01..D04`:** `scripts/ast_guard_validator.py` blocks `PYTEST_CURRENT_TEST` (`D01`), stack inspection (`D02`), hardcoded fixtures (`D03`), and size branching (`D04`).
5. **`Tensor-RSI v3` & `Commit Train`:** `scripts/rsi_convergence_engine.py` computes `G_hard`, `Q_v2(S_k)`, and `diff_coverage.py`. `win32_2pc_engine.py` promotes via `Journal v3`, `Seqlock`, and `L1` `lock_refreeze`.
6. **Live `SSOT` Telemetry & `.gitignore`:** Live metrics reside in [`quality_baseline.json`](../nk_tracking/quality_baseline.json). [`.gitignore`](../.gitignore) excludes `nk_diagnostics/` and `nk_tracking/tensor_sessions/`.

---

## 5. Complete Technical Reference

```mermaid
flowchart LR
    U["User Prompt"] --> HG["nk-gate Plugin (python -S -B -u)"]
    HG --> R["NK-Orchestrator + O(1) Router"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| SW["6 GT-14 Agents + 11 Skills (-22.37%)"]
    SW --> AU["Dual-Execution + S-OMEGA v1.1 MCP + 4 Locks"]
    FB --> TPC["Commit Train 2PC + Journal v3 + lock_refreeze"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + 3-Tier Memory)"]
```

### 5.1 The `4` Automatic Modes (`scripts/vibe_sprint_router.py`)

| Mode | Trigger | Execution Lane | Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Questions, audits, research | Read-only (`NK-Arch-Specifier` or Auditors) | `O(1)` lookup and `DOM-01` payloads |
| **`Mode C`** | Small edits (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | AST Guard (`D01..D04`) and `--vibe-check` |
| **`Mode B`** | Bugfix or refactor | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` locks and `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | New app or evolution | `6`-Agent Swarm (`conflicts\|waves`) | `Pentad 4+1`, `Commit Train`, `Journal v3` |

### 5.2 The `6` Native Sub-Agents (`GT-14`, `6/6` Twin Parity)

All `6` leaf sub-agents keep `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only `DOM-01` invokes `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Native Sub-Agent | Domain | Flags (`GT-14`) | Role & Perimeter |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | `L0` ideation, `SCAMPER`, `Mode D` discovery |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), Kahn DAG, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Async Python, UI, tests in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `6` CRV Gates, `1:1`, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | SSOT docs, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 5.3 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skills (`-22.37%`)

| Node | Skill Playbook | Domain | Sub-Agent | Procedural Role |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, FSM, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `idea_canvas.md`, `SCAMPER`, `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | `SKILL.md` and `agent.md` in ASD-STE100 |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Async Python, Pydantic v2, SQLite WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | React, Next.js, Tailwind, surgical refactors |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3`, `D01..D04`, CLI `CoVe` |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` CRV Gates, `1:1`, `4` locks |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | DAST sandbox reports and E2E telemetry |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Root cause via `SBFL Ochiai` (`< 80` tok) |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Genome, shards, `Handoff V2`, `RRF` memory |

### 5.4 `scripts/` (`39` Modules) & `Grid-7` (`76` Contracts, `7/7 GREEN`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indexes **`39` modules** (`32` CLI + `7` `L0` schemas) across `5` domains, with acyclic `_internal/ <= 350` LOC:
1. **`DOM-01` (`9` CLI + `6` `L0`):** `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`. Schemi `L0`: `dual_ledgers*`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder`.
3. **`DOM-03` (`9` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`, `test_grid_selector`, `test_grid_gardener`.
4. **`DOM-04` (`6` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`.
5. **`DOM-05` (`5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `76` Contracts `C-001..C-076`):** spans `18` `G0..G6` test files. CI in [ci.yml](workflows/ci.yml) enforces `>= 86.0% / >= 82.0%`; live baseline resides in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 6. Patch Notes: Recent Milestones

* **`v7.0.0-Generation` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `2026-11-30`):** completes `Sub-Wave 1..4` (`Security Core`, `8` dead-code purge, lazy CLI, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` on `76` contracts, streamlined CI, `.gitignore`, pre-`5.0.0` archive).
* **`v6.1.0` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, `2026-11-30`):** completes `S-OMEGA v1.1` (`D1..D5` HMAC, `TIER_A` fast-path, writable queue, `deferred_z2`, `605/605 PASS` in `23.09s`, `90.74% / 82.22% / 88.31%`).
* **`v6.0.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`, `2026-11-29`):** introduces `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tools, `TIER_C` human lock).
* **Full History:** active notes in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md) and pre-`5.0.0` archive in [`PATCH_NOTES_PRE_5_0_0.md`](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md).

---
*NK Hub Generation (`v7.0.0-Generation`) | Milestone `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` | Core ABI `1.0.0-Generation`*
