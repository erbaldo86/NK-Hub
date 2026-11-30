# NK Hub Generation (`v7.0.0-Generation` / `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)
## L'Ambiente Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

> **Lingua:** **[Italiano (Attivo)](README.it.md)** | **[English Version](README.md)** | **[Guida Installazione ZIP](GUIDA_INSTALLAZIONE.md)** | **[Mappa Libreria](00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> **Download 1-Click (`v7.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `Core ABI 1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Contiene `.agents/`, `NK_Hub/`, layout `NK Proget/Locale/`, `S-OMEGA v1.1` e default `NK_MODEL_PROFILE=generation` con fallback `carbon`.)*

---

## 1. Presentazione Veloce in 90 Secondi

### Perché nasce `NK Hub Generation`?
Creare software con l'IA parte veloce. Quando il progetto cresce emergono tre problemi:
1. **Cartelle disordinate:** script, test e app finiscono mescolati nella stessa radice.
2. **Modifiche dirette rischiose:** l'agente altera i file attivi senza isolamento.
3. **Perdita di contesto e test-gaming:** le sessioni lunghe dimenticano vincoli o indeboliscono asserzioni.

**`NK Hub Generation` (`v7.0.0-Generation`, `Core ABI 1.0.0-Generation`) elimina questi problemi.**
Organizza Google Antigravity 2.0 su `6` Sub-Agenti Nativi `GT-14` e `11` Playbook `SKILL.md` JIT.
L'unico plugin `nk-gate` monta `6/6` profili gemelli sotto `python -S -B -u`.
Le corsie parallele costruiscono in `.staging/lanes/<lane_id>/` e promuovono via Commit Train `Win32 2PC`.

### Benefici Immediati

| Comportamento AI Standard | Soluzione `NK Hub Generation` (`v7.0.0-Generation`) |
| :--- | :--- |
| File di sistema mescolati alle app | **Isolamento Multi-Radice:** bridge `.agents/`, `NK_Hub/`, `NK Proget/Locale/` e `NK Proget/Online/` RO |
| Avvio diretto su richieste ambigue | **Gate L0 a 1 Click:** riassume requisiti, piano e regole prima di iniziare |
| Scritture dirette o collisioni corsie | **`.staging/lanes/<lane_id>/` + Commit Train:** `lane_registry` TTL, `Journal v3`, `Seqlock`, `S-OMEGA v1.1` |
| Auto-valutazione dello stesso agente | **`Dual-Execution` (`GT-14`):** Auditor read-only su telemetria JSON (`q_v2 >= 100.0`) |
| Manomissione dei test | **`4` Sigilli `SHA-256` + `lock_refreeze`:** bloccano `tests/`, holdout, `scripts/` e `configs/tensor_rsi/` |
| Crash `conhost.exe` su Drive FS | **Pytest Isolato NVMe:** `--pytest-isolated` clona in `%TEMP%` (`worker_budget <= 12`) |

---

## 2. Salto Qualitativo (`v1.0.0-Generation` -> `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)

`NK Hub Generation` mantiene intatta la `Core ABI 1.0.0-Generation` (`6` Sub-Agenti, `11` Skill, `10` nodi, `16` trigger).
La milestone `NK-GEN-7.0.0` completa `Sub-Wave 1..4` sopra `S-OMEGA v1.1` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`).

| Dimensione | `v1.0.0-Generation` (`NK-GEN-1.0.0`) | `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` |
| :--- | :--- | :--- |
| **Autonomia & MCP** | Base `Win32 2PC` manuale | **`S-OMEGA v1.1`:** `3-Tier` (`TIER_A` fast-path), `nk-sovereign-mcp` (`8` tool `DOM-01`), `TokenBroker` |
| **Sicurezza & Hook `-S`** | Preflight base | **Sub-Wave 1:** hardening `nk_hook_gate`, `ast_alias_guard`, `z2_and_l0`, `anchor_reader`, `l0_gate` HMAC |
| **Modularità & Dead Code** | Script `<= 500` LOC | **Sub-Wave 2:** purge `8` simboli, lazy CLI, tutti `_internal/ <= 350` LOC (`39` moduli) |
| **Peso `.agents/`** | Prompt verbosi | **Sub-Wave 3:** snellimento `-22.37%` su `11` skill, `6` agenti, `AGENTS.md`, parità `6/6` |
| **`Grid-7` & CI** | Suite iniziale (`522` test) | **Sub-Wave 4:** `7/7 GREEN` su `76` contratti (`C-001..C-076`), CI snellita (`>= 86% / >= 82%`) |
| **Igiene & Archivio** | Unico `PATCH_NOTES.md` | **Igiene SSOT:** `.gitignore` esclude `nk_diagnostics/` e `tensor_sessions/`; archivio pre-`5.0.0` |

I conteggi live di test, copertura e durata risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 3. Installazione Rapida in 3 Passi

1. **Estrai lo ZIP:** estrai `NK_Hub_OneClick_Package.zip` ottenendo `.agents/`, `NK_Hub/` e `NK Proget/Locale/`.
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
3. **Avvia il Motore:** apri [`Antigravity.code-workspace`](Antigravity.code-workspace). Digita uno dei `16` trigger per aprire la **Dashboard a `10` nodi (`[0]`..`[9]`)**:
   * **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`. Anche `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`. Anche `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

---

## 4. Pilastri `S-OMEGA v1.1` e `NK-GEN-7.0.0`

1. **Corsie Isolate & `S-OMEGA v1.1` `3-Tier`:** `scripts/tensor_rsi.py` gestisce `.staging/lanes/<lane_id>/`. `tier_classifier.py` separa fast-path `TIER_A`, Broker `TIER_B` e blocco umano `TIER_C`.
2. **Server `nk-sovereign-mcp` (`[CRIT-01]`):** Solo `DOM-01` invoca `scripts/nk_sovereign_mcp.py` (`-I -S -B -u`, `8` tool). Le `6` foglie impongono `enable_mcp_tools: false`.
3. **Commit Train & `TokenBroker`:** `scripts/win32_2pc_engine.py` usa `Journal v3`, `Seqlock`, `TokenBroker` a `6` prove e `lock_refreeze` `L1`.
4. **Hook `-S`, `ACS` & Cache:** [`.agents/plugins.json`](../.agents/plugins.json) monta [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json). `saturation_thresholds.json` fissa `250k/375k/480k` token e `150/200/250` step.
5. **Pytest Isolato NVMe (`--pytest-isolated`):** `scripts/platform_runner.py --pytest-isolated` usa `nvme_base_cache` su `%TEMP%` (`worker_budget <= 12`).
6. **CI Snellita & `.gitignore`:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) verifica smoke `-I -S`, `4` lock e floor `>= 86.0% / >= 82.0%`. `.gitignore` esclude `nk_diagnostics/` e `nk_tracking/tensor_sessions/`.

---

## 5. Riferimento Tecnico: Modalità, Sub-Agenti, Skill e Moduli

```mermaid
flowchart LR
    U["Richiesta Utente"] --> HG["Plugin nk-gate (python -S -B -u)"]
    HG --> R["NK-Orchestrator + Router O(1)"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| S["6 Agenti GT-14 + 11 Skill (-22.37%)"]
    S --> A["Dual-Execution + S-OMEGA v1.1 MCP + 4 Lock"]
    FB --> C["Commit Train 2PC + Journal v3 + lock_refreeze"]
    A --> C
    C --> SCR["NK-Scribe-Agent (Handoff V2 + Memoria 3-Tier)"]
```

### 5.1 Le `4` Modalità Automatiche (`scripts/vibe_sprint_router.py`)

| Modalità | Condizione | Corsia Esecutiva | Gate di Verifica |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Domande, audit, ricerche | Sola lettura (`NK-Arch-Specifier` o Auditor) | Lookup `O(1)` e payload `DOM-01` |
| **`Mode C`** | Piccole modifiche (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | Guardia AST (`D01..D04`) e `--vibe-check` |
| **`Mode B`** | Bugfix o refactor | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` lock e `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | Nuova app o evoluzione | Sciame `6` Agenti (`conflicts\|waves`) | `Pentad 4+1`, `Commit Train`, `Journal v3` |

### 5.2 I `6` Sub-Agenti Nativi (Parità Twin `6/6`)

Tutti i `6` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false` (`RULE-01`). Solo `DOM-01` usa `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Sub-Agente | Dominio | Permessi (`GT-14`) | Ruolo |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | Ideazione `L0`, `SCAMPER`, discovery `Mode D` |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), DAG Kahn, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Backend async, UI, test in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `6` Gate CRV, allineamento `1:1`, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | Manuali SSOT, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 5.3 La Dashboard a `10` Nodi (`[0]`..`[9]`) e le `11` Skill (`-22.37%`)

| Nodo | Playbook Skill | Dominio | Sub-Agente | Compito Principale |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Routing `2-Tier`, MCP, `Dual-Execution`, `2PC` |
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

### 5.4 Moduli `scripts/` (`39` Moduli) e `Grid-7` (`76` Contratti, `7/7 GREEN`)

Ogni facciata CLI (`32`) e schema `L0` (`7`) delega a `scripts/_internal/` aciclico (`<= 350` LOC, `0` cicli Tarjan):
1. **`DOM-01` (`9` CLI + `6` `L0`):** `nk_session_bootstrap`, `vibe_sprint_router`, `win32_2pc_engine`, `nk_hook_gate`, `nk_acs_fastguard`, `nk_registry_indexer`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `external_project_scaffolder`, `env_capability_probe`.
3. **`DOM-03` (`9` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`, `test_grid_selector`, `test_grid_gardener`.
4. **`DOM-04` (`6` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`.
5. **`DOM-05` (`5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `76` Contratti `C-001..C-076`):** copre `18` file test (`G0..G6`). Le metriche live risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 6. Sintesi Milestone Recenti

* **`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` (`2026-11-30`):** completa `Sub-Wave 1..4` (`Security Core`, purge `8` simboli, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` su `76` contratti).
* **`NK-GEN-6.1.0-SOVEREIGN-HARDENING` (`2026-11-30`):** completa `S-OMEGA v1.1` (`D1..D5` grant HMAC, fast-path `TIER_A`, `605/605 PASS` in `23.09s`, `90.74% / 82.22% / 88.31%`).
* **`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY` (`2026-11-29`):** introduce `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tool, blocco `TIER_C`).
* **Storico Completo:** note attive in **[PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)** e archivio pre-`5.0.0` in **[PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md)**.

---
*NK Hub Generation (`v7.0.0-Generation`) | Milestone `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` | Core ABI `1.0.0-Generation`*
