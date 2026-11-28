# NK Hub Generation (`v5.1.0-Generation` / `NK-GEN-5.1.0-STRESS-HARDENING`)
## L'Ambiente Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

> 🌍 **Lingua / Language:** **[🇮🇹 Italiano (Attivo)](README.it.md)** | **[🇬🇧 English Version](README.md)** | **[📖 Guida Installazione ZIP](GUIDA_INSTALLAZIONE.md)** | **[🗺️ Mappa Libreria](00_MAPPA_LIBRERIA_NK.md)** | **[📋 Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> 📦 **SCARICA CON 1 CLICK L'AMBIENTE COMPLETO (`.ZIP`, `v5.1.0-Generation`, Milestone `NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`, `Core ABI 1.0.0-Generation`):**  
> 👉 **[Scarica NK_Hub_OneClick_Package.zip (Download Diretto dal Repository)](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Contiene `.agents/`, `NK_Hub/` e la configurazione multi-radice verso `NK Proget/Locale/` con default `NK_MODEL_PROFILE=generation` e `carbon`.)*

---

## ⚡ 1. Presentazione Veloce in 90 Secondi

### Perché nasce `NK Hub Generation`?
Creare software con l'IA parte veloce. Quando il progetto cresce emergono però tre problemi ricorrenti:
1. **Cartelle disordinate:** File di sistema, script, test e app finiscono mescolati nella stessa radice.
2. **Modifiche dirette rischiose:** L'agente altera i file attivi senza prima collaudarli in isolamento.
3. **Perdita di contesto e test-gaming:** Nelle sessioni lunghe l'IA dimentica vincoli o indebolisce i test.

**`NK Hub Generation` (`v5.1.0-Generation`, Milestone `NK-GEN-5.1.0-STRESS-HARDENING`, `Core ABI 1.0.0-Generation`) elimina questi problemi.**
Trasforma Google Antigravity 2.0 in una regia deterministica con `6` Sub-Agenti Nativi `GT-14` e `11` Playbook `SKILL.md` JIT.
Il profilo predefinito usa `NK_MODEL_PROFILE=generation` con fallback `carbon` (`neon`, `pro`, `flash`, `argon`, `standard`).
Le corsie parallele lavorano in `.staging/lanes/<lane_id>/` e promuovono via Commit Train `Win32 2PC` (`Journal v3`, `Seqlock`) solo al `100%` delle verifiche.

### Benefici Immediati a Colpo d'Occhio

| Comportamento Agente AI Standard | Soluzione `NK Hub Generation` (`v5.1.0-Generation`) |
| :--- | :--- |
| File di sistema mescolati alle app | **Isolamento Ordinato:** Bridge `.agents/`, `NK_Hub/`, `NK Proget/Locale/` (`compat NK_External_Projects/`) e mirror `NK Proget/Online/` RO |
| Avvio immediato con rischio di fraintendimento | **Gate L0 a 1 Click:** Riassume requisiti, piano e regole prima di iniziare |
| Scritture dirette o collisioni multi-agente | **Corsie `.staging/lanes/<lane_id>/` + Commit Train `2PC`:** `lane_registry` (TTL + HMAC) e `Journal v3` (`Seqlock`) serializzano i commit con blocco su `NK Proget/Online/` |
| Auto-valutazione dello stesso agente | **Protocollo `Dual-Execution` (`GT-14`):** Auditor in sola lettura su telemetria JSON sotto Dual-Track `Tensor-RSI v3` (`q_v2 >= 100.0`) |
| Rischio di manomissione dei test | **`4` Sigilli `SHA-256` (`469+2+382+2 = 855` file) + `lock_refreeze` (`L1`):** Bloccano `tests/` (`469`), `oracle_holdout/` (`2`), `scripts/` (`382`) e `configs/tensor_rsi/` (`2`) |
| Crash `conhost.exe` su Drive FS Windows | **Pytest Isolato NVMe (`[RULE-WIN32-ISOLATED-PYTEST]`):** Riusa `nvme_base_cache` su `%TEMP%` (`worker_budget <= 12`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`) e WAL isolato |

---

## ✨ 2. Upgrade e Salto Qualitativo (`v1.0.0-Generation` -> `NK-GEN-5.1.0-STRESS-HARDENING`)

`NK Hub Generation` mantiene intatta la `Core ABI 1.0.0-Generation` (`6` Sub-Agenti, `11` Skill, `10` nodi, `16` trigger, `5` domini).
La release completa le onde `W0..W5` su `Grid-7` (`586` test), Dual-Track RSI, hardening leak/TTL e modularità `<= 350` LOC:

| Dimensione Misurata / Architetturale | `v1.0.0-Generation` (`NK-GEN-1.0.0`, `2026-11-17`) | `NK-GEN-5.1.0-STRESS-HARDENING` (`v5.1.0-Generation`, `Grid-7`) |
| :--- | :--- | :--- |
| **Control Plane & Corsie Parallele** | `Win32 2PC` base e fondazione `RSI` | **Dual-Track `Tensor-RSI v3` + `lane_registry`:** `_is_lane_expired` TTL, `verify_hmac=True`, `pareto_gate` Dual-Track, `oracle_bridge` (`gt14`/`twin`), `q_v2 >= 100.0` |
| **Commit Train & Sigilli Promozione** | `1` sigillo iniziale (`oracle_lock.json`) | **Commit Train + `Journal v3` + `Seqlock`:** **`4` sigilli `SHA-256` (`469+2+382+2 = 855` file)** con `L1` `lock_refreeze`, `constants` denylist, `nonce_store.py` |
| **Sicurezza `P0`, TTL & Mutazione** | Preflight base e mutazione singola | **Onde `W0..W1`:** hardening `nk_hook_gate`, `dast_sandbox_runner` sharded (`e2e_and_audit`, `fe_shadow`), isolamento `TEMP`, `value_matrix` `t_mut0` + blocco `0` mutanti |
| **Suite Chiusa `Grid-7` (`tests/`)** | Baseline iniziale (`522/522` in `70.43s`) | **`586` Golden Tests (`430` `-m fast` in `8.06s`):** DAST full **`17.74s`**, cov **`20.7s <= 28.0s`** (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contratti) |
| **Copertura & Ratchet `Schema v2`** | `stmt 89.29%`, `true_branch 80.09%`, `combined 86.56%` | **`statement 82.63%`**, **`true_branch 70.22%`**, **`combined 79.08%`** (`threshold_min 81.63% / 69.22% / 78.08%`), `0` violazioni `AST`/SAST (`403` file) |
| **App Esterne & `NK Proget/`** | Isolamento legacy `NK_External_Projects/` | **`NK Proget/Locale/`** con corsie isolate (`compat NK_External_Projects/`) e **`NK Proget/Online/`** in sola lettura (`nk-gate v4` / `CRIT-01`) |
| **Moduli `scripts/` & Genoma** | `39` script pre-debloat, `Pentad 4+1` | **`37` moduli** su **`5` domini**, `_internal/` aciclico (`<= 350` LOC, helper `nk_common`, `13` funzioni morte e `parallel_contracts` rimossi), `7` shard (`DOM-00..06`) |

---

## 📦 3. Installazione Rapida in 3 Passi

1. **Estrai lo ZIP:** Estrai `NK_Hub_OneClick_Package.zip` ottenendo `.agents/`, `NK_Hub/` e la configurazione per `NK Proget/Locale/`.
2. **Esegui l'Installer:** Apri il terminale dentro `NK_Hub/` e lancia lo script per il tuo sistema operativo.
   ```powershell
   # Su Windows (PowerShell)
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   # Su Linux o macOS (Bash)
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Imposta `NK_MODEL_PROFILE=generation` con fallback `carbon`. Installa [`requirements.txt`](requirements.txt), sincronizza `.agents/` e avvia `--strict-verify`.)*
3. **Avvia il Motore:** Apri [`nk_docs_and_setup/Antigravity.code-workspace`](Antigravity.code-workspace) in Google Antigravity 2.0. Scrivi uno dei `16` trigger per aprire la **Dashboard a `10` nodi (`[0]`..`[9]`)**:
   * **Trigger legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Trigger Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

---

## 🎯 4. Capacità `NK-Parallel Sovereign v4` e `Stress Hardening 5.1.0`

1. **Corsie Parallele Isolate (`.staging/lanes/<lane_id>/`) & `lane_registry`:** `python -B -u scripts/tensor_rsi.py --step lane-register|lane-claim|lane-authorize-child|lane-release|lane-list` applica `_is_lane_expired` TTL e `verify_hmac=True` bloccando sovrapposizioni sui file.
2. **Commit Train, `Journal v3`, `Seqlock` & `lock_refreeze` (`L1`):** `scripts/win32_2pc_engine.py --commit-train` e `--consolidate-sublanes` orchestrano promozioni OCC tramite `Journal v3` (HMAC-SHA256), `commit_train_store.py` (`Seqlock`), WAL isolato e refreeze atomico in `L1`.
3. **Preflight, Hook `-S` & Isolamento I/O/Cache:**
   * `scripts/preflight_health_check.py conflicts|waves` prevede conflitti sui write-set e calcola le wave parallele del DAG.
   * `scripts/safe_cleanup_dev_servers.py --lease-op` gestisce i lease dei server per corsia, mentre `scripts/deterministic_api_cache.py --scope` usa `api_cache_helpers.py` per isolare la cache SQLite WAL.
   * `scripts/auto_heal_pipeline.py --lane-id/--stage-dir` ripara le corsie isolate. `nk-gate v4` (`ast_alias_guard.py`, `guard_helpers_v4.py`, `shell_ast_paths.py`) protegge `NK Proget/Online/` in sola lettura.
4. **Profilo Nativo `generation` e `Dual-Execution` (`GT-14`):** `saturation_thresholds.json` unifica le soglie tra Context Sentry e `Tensor-RSI`. [`.agents/plugins.json`](../.agents/plugins.json) monta [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) in `python -S -B -u` isolando gli Auditor.
5. **Esecuzione Isolata NVMe (`--pytest-isolated`):** Su Windows `scripts/platform_runner.py --pytest-isolated` riusa `nvme_base_cache` su `%TEMP%` (`worker_budget <= 12`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`) evitando crash `0xC000013A`.
6. **SLA Verificati e Riferimenti `SSOT`:**
   * **Bootstrap & Indice `O(1)`:** `scripts/nk_session_bootstrap.py` (`112.72ms`, `TTL 900s`) e `scripts/nk_registry_indexer.py --verify` validano `37` moduli, `11` skill, `5` domini e `7` shard (`DOM-00..06`).
   * **Quadruplo Sigillo e Baseline `Schema v2`:** `4` sigilli `SHA-256` ([`oracle_lock.json`](../nk_tracking/oracle_lock.json) `469`, `oracle_lock_holdout.json` `2`, `governance_lock.json` `382`, `tensor_rsi_lock.json` `2` = `855` file) proteggono codice e test. I valori live (`586/586 PASS`, `430` `-m fast` in `8.06s`, DAST full `17.74s`, coverage `20.7s`, `82.63% / 70.22% / 79.08%`) risiedono in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 🔬 5. Riferimento Tecnico: 4 Modalità, 6 Sub-Agenti, 11 Skill e Mappa `scripts/` + `tests/`

```mermaid
flowchart LR
    U["Richiesta Utente"] --> HG["Plugin nk-gate v4 (python -S -B -u)"]
    HG --> R["NK-Orchestrator + Router O(1)"]
    R -->|"Mode D (Read-Only)"| RO["NK-Arch-Specifier + Discovery"]
    R -->|"Mode C <= 150 LOC"| FB["Fast-Bypass .staging/lanes/ + Vibe-Check"]
    R -->|"Mode A / B"| S["6 Sub-Agenti GT-14 + 11 Skill JIT + preflight conflicts/waves"]
    S --> A["Dual-Execution 6 Gate + Dual-Track Tensor-RSI v3 + 4 Lock SHA-256"]
    FB --> C["Commit Train 2PC + Journal v3 + Seqlock + lock_refreeze (Delta_k = 0, fitness_q = 100.0, Q_v2 = 100.0)"]
    A --> C
    C --> SCR["NK-Scribe-Agent (NKHandoffEngine v2 + Memoria 3-Tier)"]
```

### 5.1 Le `4` Modalità Automatiche (`scripts/vibe_sprint_router.py`)

| Modalità | Condizione di Attivazione | Corsia Esecutiva | Gate di Verifica |
| :--- | :--- | :--- | :--- |
| **`Mode D` (Discovery & Audit)** | Domande, audit, benchmark e ricerche | `Single-Gate` read-only (`NK-Arch-Specifier` / Auditor) | Lookup `O(1)` + payload `DOM-01` |
| **`Mode C` (Vibe-Sprint Rapido)** | Modifiche chirurgiche (`<= 150` LOC, `max_depth <= 1`) | Fast-Bypass o `NK-Builder-Agent` in `.staging/lanes/` | Guardia AST (`D01..D04`) + `--vibe-check` |
| **`Mode B` (Bugfix & Refactor)** | Bugfix mirato o refactor multi-file | `NK-Builder-Agent` (`--lane-id`) + Audit `Dual-Execution` | `4` lock + `SBFL Ochiai` (`< 80` tok) |
| **`Mode A` (Progetto Completo)** | Nuova app in `NK Proget/Locale/` o evoluzione | Sciame parallelo `6` Sub-Agenti `GT-14` (`conflicts\|waves`) | `Pentad 4+1`, FSM 5 turni, `Commit Train`, `Journal v3` |

### 5.2 I `6` Sub-Agenti Nativi (`.agents/agents/*/agent.md` + Plugin `nk-gate`)

Tutti i `6` sub-agenti foglia impongono `enable_subagent_tools: false` ed `enable_mcp_tools: false` (`RULE-01` / `CRIT-01`).
Solo `DOM-01 Orchestrator-Direct` esegue `research`, `browser` (`chrome-devtools-mcp`) e `image-generator` depositando i payload in `nk_diagnostics/`.

| Sub-Agente Nativo | Dominio | Permessi (`GT-14`) | Ruolo Esatto e Perimetro Scrittura |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`**, `mcp: false` | Ideazione `L0`, analisi `SCAMPER`, discovery `Mode D` e analisi ricerche `DOM-01` (NON scrive DAG/OpenAPI). |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true`, `mcp: false` | Compila UX/UI (`8px/HSL`, `Generative UI`), DAG di Kahn, OpenAPI `3.0` e `Pentad Sovrana 4+1` in `.staging/nk_genome/`. |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true`, `mcp: false` | Sviluppa backend Python async / SQLite WAL, UI React/Next.js/Tailwind e skill in `.staging/` o `.staging/lanes/<lane_id>/`. |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Analizza `SAST L1/L2/L3`, stress test DAST sharded, telemetria Browser E2E e RCA `SBFL Ochiai`. |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Critic read-only per `6` Gate CRV, allineamento `1:1` Turno 4, DAG di Kahn, Dual-Track `diff/global` e `q_v2 >= 100.0`. |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true`, `mcp: false` | Aggiorna manuali SSOT in `.staging/`, `Pentad 4+1`, AST `repo_map.md`, `PATCH_NOTES.md`, ratchet e memoria `3-Tier`. |

### 5.3 La Dashboard a `10` Nodi (`[0]`..`[9]`) e gli `11` Playbook Skill

| Nodo | Playbook Skill | Dominio | Sub-Agente Assegnato | Responsabilità Procedurale |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Governa routing `2-Tier`, FSM `5` turni, `lane_registry`, `Dual-Execution` e `Commit Train` `2PC`. |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | Guida ideazione `L0`, `SCAMPER`, `STORM` e discovery `Mode D` read-only. |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | Progetta `Pentad Sovrana 4+1`, `8px/HSL`, `Generative UI`, DAG di Kahn e OpenAPI `3.0`. |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Forgia skill e istruzioni agente in ASD-STE100. |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Costruisce backend Python async e SQLite WAL in `.staging/`. |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Realizza UI Full-Stack e refactor chirurgici in `.staging/`. |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Analizza `SAST L1/L2/L3` e flag `CoVe` in sola lettura. |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | Valuta `6` Gate Cold Review, allineamento `1:1` e `4` lock `SHA-256`. |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Ispeziona report sandbox DAST e telemetria browser E2E (`DOM-01`). |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Isola la causa radice dai payload `SBFL Ochiai` (`< 80` tok). |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Aggiorna changelog SSOT, shard, `repo_map.md`, baseline e memoria `3-Tier` RRF. |

### 5.4 Architettura `scripts/` (`37` Moduli / `5` Domini / `6` Schemi `L0`) e Suite `Grid-7`

Ogni facciata usa `facade_boot.init_nk_facade` e delega a sottopacchetti aciclici `scripts/_internal/` (`<= 350` LOC, `0` cicli Tarjan SCC) e `scripts/schemas/` (`6` schemi `L0`). Il registro indicizza `37` moduli su `5` domini:

1. **`DOM-01` (Governance, Routing, `Tensor-RSI v3` & `Commit Train 2PC`):** Include `nk_session_bootstrap.py`, `nk_registry_indexer.py`, `vibe_sprint_router.py`, `nk_hook_gate.py` (`target_classifier`, `ast_inline_guard`, `shell_ast_paths`, `mcp_classifier`, `integrity_anchor_sync`), `nk_acs_fastguard.py` e `win32_2pc_engine.py` (`Seqlock`, `lock_refreeze`, `sublane_consolidator`). Comprende `preflight_health_check.py`, `tensor_rsi.py` (Dual-Track) e `scripts/schemas/` (`dual_ledgers*`, `nk_catalog_contracts.py`, `nk_ipc_contracts.py`, `test_grid_contracts.py`).
2. **`DOM-02` (Ideazione, Mappa AST & Scaffolding):** `ast_repo_mapper.py`, `external_project_scaffolder.py` (target `NK Proget/Locale/`, compat `NK_External_Projects/`, blocco `NK Proget/Online/`) ed `env_capability_probe.py`.
3. **`DOM-03` (Build, Healing, Lease & Runner NVMe):** `auto_heal_pipeline.py`, `builder_mutation_gate.py` (`value_matrix` `t_mut0` post-pool), `healing_snapshot_rollback.py`, `platform_runner.py` (`nvme_base_cache`, `worker_budget <= 12`), `safe_cleanup_dev_servers.py`, `deterministic_api_cache.py` (`api_cache_helpers`), `async_heartbeat_signaler.py`, `test_grid_selector.py` e `test_grid_gardener.py`.
4. **`DOM-04` (Sicurezza, DAST & Convergenza RSI):** `ast_guard_validator.py` (`0` violazioni su `403` file), `dast_sandbox_runner.py` (sharded), `oracle_evaluator_l3.py`, `sbfl_pytest_bridge.py`, `rsi_convergence_engine.py` (`diff_coverage.py`, `q_v2 >= 100.0`) e `nk_transcript_tools.py`.
5. **`DOM-05` (Memoria, Handoff, Telemetria & Ratchet):** `memory_3tier_engine.py`, `quality_baseline_manager.py`, `nk_context_sentry.py`, `nk_compliance_checker.py`, `nk_session_handoff.py` e `scripts/schemas/handoff_contracts.py`.
6. **Piramide `Grid-7` (`7` Griglie, `18` File Test):** Esegue `586` test (`430` fast in `8.06s`, DAST full `17.74s`, coverage `20.7s <= 28.0s`) su NVMe. Le griglie (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`) coprono `70/70` contratti con `0` violazioni caps. La CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) verifica floor `>= 72.0% / >= 62.0%` e i `4` sigilli (`469` / `2` / `382` / `2` = `855` file). La baseline [`quality_baseline.json`](../nk_tracking/quality_baseline.json) registra `82.63% / 70.22% / 79.08%`.

---

## 📋 6. Sintesi Patch Notes (`v1.0.0` -> `NK-GEN-5.1.0-STRESS-HARDENING`)

* **`NK-GEN-1.0.0..1.0.3` (`2026-11-17..18`):** Avvia `NK Hub Generation` (`Core ABI 1.0.0-Generation`), la topologia `GT-14`, il runner NVMe isolato e `HookGateV2`.
* **`NK-GEN-1.1.0..1.1.1` (`HANDOFF-V2`, `2026-11-19`):** Introduce `NKHandoffEngine v2` (whitelist `35` chiavi) e `Epistemic Firewall` pure-stdlib (`AP-14..16`).
* **`NK-GEN-1.2.0..1.3.1` (`BUILDER-RSI` & `HARDENING`, `2026-11-22`):** Riduce gli script top-level (`39 -> 33`), dimezza i tempi live (`131.38s -> 57.46s`) e attiva DAST fail-closed.
* **`NK-GEN-2.0.0-W0..W3` & `NK-GEN-2.1.0-W6` (`2026-11-22..23`):** Introduce la piramide NVMe (`<= 8.0s` / `<= 28.0s`), il ratchet `Schema v2`, `3` lock `SHA-256` e `Mutation Audit 97.22%` (`21/21` moduli).
* **`NK-GEN-3.0.0` (`TENSOR-CORE`, `2026-11-24`):** Attiva `Tensor-RSI v3`, ticket `trsi1` HMAC, `nonce_store.py` anti-replay, `4°` sigillo `tensor_rsi_lock.json` e pavimento branch `82.0%`.
* **`NK-GEN-3.0.1` (`PROGET-MIGRATION`, `2026-11-24`):** Blocca `NK Proget/Online/` in sola lettura (`CRIT-01`) e abilita `.staging/` in `Locale/`. Supera `526/526` test su `4/4` app.
* **`NK-GEN-3.0.2-FORENSIC-HARDENING-CLEAN` (`2026-11-24..25`):** Applica clamp `NaN/Inf`, `Jeffreys LCB90`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, potatura orfani (`18` file), precedenza post-compattazione e `384/384 PASS` (`20.0s`).
* **`NK-GEN-4.1.0` (`Parallel Sovereign v4`, `2026-11-25..26`):** Attiva corsie `.staging/lanes/`, `Journal v3`, `lock_refreeze` `L1`, `nk-gate v4` (`guard_helpers_v4`) e moduli `<= 400` LOC.
* **`NK-GEN-5.0.0-GRID7` (`2026-11-26`):** Rifonda `tests/` su `7` griglie `G0..G6` (`18` file `Grid-7`, `70` contratti, `4` worker NVMe) ritirando `51` file legacy.
* **`NK-GEN-4.1.6-POST-V4-HARDENING` (`2026-11-26`):** Introduce `ast_alias_guard.py`, indurisce `14` script post-V4, certifica `138/138 PASS` (`14.88s`, `65.83% / 48.46% / 60.84%`) e aggiorna i lock.
* **`NK-GEN-5.0.1-OPT-MERGED` (`2026-11-27`):** Indurisce `5/5` target mutazione ed espande i test `L1` (`138 -> 161`, `67.72% / 50.82% / 62.86%`).
* **`NK-GEN-5.1.0-STRESS-HARDENING` (`2026-11-28`):** Completa `W0..W5` su sicurezza `P0`, leak/TTL, Dual-Track RSI (`q_v2 >= 100.0`, `diff_coverage.py`), `nvme_base_cache`, DAST sharded (`17.74s`), split `<= 350` LOC (`13` funzioni morte e `parallel_contracts` rimossi, `0` violazioni AST su `403` file), `586` Golden Tests (`430` fast in `8.06s`, cov `20.7s`, `82.63% / 70.22% / 79.08%`) e `855` file sigillati. Storico in **[📋 PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)**.

---
*NK Hub Generation (`v5.1.0-Generation`) | Milestone `NK-GEN-5.1.0-STRESS-HARDENING` | Core ABI `1.0.0-Generation` | SSOT: `nk_tracking/quality_baseline.json` | $\Delta_k = 0, \text{fitness}_q = 100.0, Q_{v2} = 100.0$*
