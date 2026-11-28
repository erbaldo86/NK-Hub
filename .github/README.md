# NK Hub Generation (`v5.1.0-Generation`)
## L'Ambiente di Sviluppo Multi-Agente Ordinato, Sicuro e Autonomo per Google Antigravity 2.0

> 🌍 **Lingua / Language:** **[🇮🇹 Italiano (Qui sotto)](#-1-presentazione-veloce-in-90-secondi)** | **[🇬🇧 English Version (Below)](#-english-version--nk-hub-generation-v510-generation)** | **[🚀 Salto Qualitativo](#-2-salto-qualitativo-da-v100-generation-a-v510-generation)** | **[📖 Guida Installazione ZIP](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md)** | **[🗺️ Mappa Libreria](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md)** | **[📋 Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> 📦 **SCARICA CON 1 CLICK L'AMBIENTE COMPLETO (`.ZIP`, `v5.1.0-Generation`, Milestone `NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`, Core ABI `1.0.0-Generation`):**  
> 👉 **[Scarica NK_Hub_OneClick_Package.zip (Download Diretto dal Repository)](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Contiene `.agents/`, `NK_Hub/` e `NK Proget/Locale/` compatibile `NK_External_Projects/`. Include il mirror RO `NK Proget/Online/`, Dual-Track `Tensor-RSI v3`, `lane_registry`, `Commit Train` con `Journal v3` + `Seqlock`, `Grid-7`, `NKHandoffEngine v2` e i `7` profili con default `NK_MODEL_PROFILE=generation`.)*

---

## ⚡ 1. Presentazione Veloce in 90 Secondi

### Perché nasce `NK Hub Generation`?
Creare software con l'IA parte veloce. Appena un progetto reale cresce emergono però tre problemi ricorrenti:
1. **Cartelle nel caos:** file di sistema, script, test e app utente finiscono mescolati nella stessa radice.
2. **Modifiche che rompono il codice sano:** l'agente altera i file attivi senza collaudarli in isolamento.
3. **Perdita di memoria e test addolciti:** nelle sessioni lunghe l'IA dimentica regole o indebolisce le asserzioni.

**`NK Hub Generation` (`v5.1.0-Generation`, `NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`) elimina questi tre problemi.** Trasforma Google Antigravity 2.0 in una regia deterministica governata da Dual-Track `Tensor-RSI v3`, `lane_registry` e `NKHandoffEngine v2`. Coordina `6` Sub-Agenti Nativi `GT-14` e `11` Playbook `SKILL.md` JIT. Supporta `7` profili (`generation`, `carbon`, `neon`, `pro`, `flash`, `argon`, `standard`). Le corsie isolate usano `.staging/lanes/<lane_id>/` e promuovono via `Commit Train` (`Journal v3`, `Seqlock`). Ogni promozione richiede `ACTIVE.json`, `nonce_store.py` e `Grid-7` NVMe (`430` `-m fast` in `8.06s`, DAST full `17.74s`, cov `20.7s`) al `100%`.

### 💬 Esempio Reale in 30 Secondi: Come Dialoghi con `NK Hub Generation`
> 1. **Tu scrivi in chat (o detti col microfono):**  
>    *"Crea un'applicazione web per gestire i preventivi dei clienti ed esportarli in PDF."*
> 2. **`NK Hub Generation` mostra subito lo Specchio Concettuale `Gate L0`:**  
>    *"Obiettivo chiaro (`R1..Rn`): creo l'app in `NK Proget/Locale/PreventiviApp` (compat `NK_External_Projects/`). Preparo piano `Pentad 4+1`, database e UI in corsia isolata `.staging/lanes/`. Confermi con 1 click?"*
> 3. **Tu clicchi su `Conferma`:**  
>    La squadra verifica `preflight conflicts|waves`, costruisce in `.staging/lanes/<lane_id>/` ed esegue `Dual-Execution`. Controlla i `4` lock `SHA-256` (`855` file) e lancia `Grid-7` (`586` test, `8.06s` fast, `17.74s` DAST full). Superato `ACTIVE.json`, `Commit Train` (`Journal v3`) consegna l'app nella tua cartella.

### I Benefici Immediati a Colpo d'Occhio

| Cosa Succede con un Agente AI Standard | Cosa Succede con `NK Hub Generation` (`v5.1.0-Generation`) |
| :--- | :--- |
| File di sistema sparsi insieme alle app | **Libreria Ordinata:** motore in `NK_Hub/`, app in `NK Proget/Locale/` e blocco RO rigoroso su `NK Proget/Online/` (`nk-gate v4`) |
| L'IA parte subito su richieste ambigue | **Gate L0 a 1 Click:** riassume intenzioni, piano e regole prima di scrivere codice |
| Scritture dirette o collisioni multi-agente | **Corsie `.staging/lanes/<lane_id>/` + `Commit Train` + `Journal v3` (`Seqlock`):** promozione OCC con firma HMAC-SHA256 e `nonce_store.py` |
| Un solo agente scrive e si auto-valuta | **Dual-Track `Tensor-RSI v3` + `6` Sub-Agenti `GT-14`:** chi scrive è separato via hardware da chi audita (`q_v2 >= 100.0`) |
| Rischio che l'IA indebolisca i test | **`4` Lock `SHA-256` (`469+2+382+2 = 855` file) + `lock_refreeze` (`L1`):** `oracle_lock.json`, `oracle_lock_holdout.json`, `governance_lock.json`, `tensor_rsi_lock.json` |
| Degrado in sessioni lunghe o crash su Drive FS | **`7` Profili + `NKHandoffEngine v2` + `nvme_base_cache` + WAL Isolato:** continuità `2-CID` e `586` Golden Tests (`8.06s` fast / `17.74s` full) |

---

## 🚀 2. Salto Qualitativo: Da `v1.0.0-Generation` a `v5.1.0-Generation`

Dalla release `v1.0.0-Generation` (`2026-11-17`, `NK-GEN-1.0.0`) a `v5.1.0-Generation` (`NK-GEN-5.1.0-STRESS-HARDENING`), il sistema consolida sicurezza `P0`, TTL/leak, Dual-Track RSI e modularità `<= 350` LOC su `Core ABI 1.0.0-Generation`.

| Dimensione Reale | `v1.0.0-Generation` (`2026-11-17`, `NK-GEN-1.0.0`) | `v5.1.0-Generation` (`NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`) |
| :--- | :--- | :--- |
| **Control Plane & Corsie Parallele** | `RSI v1` con promozione `Win32 2PC` base | **Dual-Track `Tensor-RSI v3` + `lane_registry`:** `_is_lane_expired` TTL, `verify_hmac=True`, `pareto_gate` Dual-Track, `oracle_bridge` (`gt14`/`twin`), `q_v2 >= 100.0` |
| **Commit Train & Sigilli** | `1` lock `SHA-256` iniziale (`373` file) | **`Commit Train` + `Journal v3` + `Seqlock` + `4` lock (`469+2+382+2 = 855` file):** `constants` denylist, `lock_refreeze` atomico in `L1`, `nonce_store.py` |
| **Sicurezza `P0`, TTL & Mutazione** | Preflight singolo e mutazione base | **Onde `W0..W1`:** `nk_hook_gate` indurito, `dast_sandbox_runner` sharded (`e2e_and_audit`, `fe_shadow`), `TEMP` isolation, `value_matrix` `t_mut0` + blocco `0` mutanti |
| **Velocità & Piramide `Grid-7`** | `513` test monolitici (`~68.3s`) | **`586` Golden Tests (`586/586 PASS`, `100.0%`):** `430` `-m fast` in `8.06s`, DAST full `17.74s`, cov `20.7s <= 28.0s` (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contratti) |
| **Copertura & Ratchet** | Baseline `v1` inaugurale | **Schema `v2` (`quality_baseline.json`):** **`statement 82.63%`**, **`true_branch 70.22%`**, **`combined 79.08%`** (floor CI `>= 72.0%` / `>= 62.0%`), `0` violazioni `AST`/SAST (`403` file) |
| **Continuità & Firewall** | `Template 11` base | **`NKHandoffEngine v2` + Epistemic Firewall (`AP-12..16`):** `PASSIVE_STANDBY`/`ACTIVE_CONTINUATION`, `2-CID`, `strip_l3_persuasive_narrative` |
| **Isolamento & Profili** | `NK_External_Projects/` + `2` profili (`generation`, `carbon`) | **Multi-root `NK Proget/Locale/` + `NK Proget/Online/` RO (`nk-gate v4` / `CRIT-01`)** + **`7` profili** (`ACS Z0..Z3`) + WAL isolato per repo |
| **Modularità & Genoma** | `39` script top-level (`<= 500` LOC) | **`37` moduli (`5` domini):** `31` CLI, `6` `L0`, `_internal/` `<= 350` LOC (`nk_common` unificato, `13` dead funcs e `parallel_contracts` rimossi) |

### Tre Salti Chiave di `NK-GEN-5.1.0-STRESS-HARDENING` (`v5.1.0-Generation`)
1. **Sicurezza `P0`, Leak/TTL & Dual-Track RSI (`W0..W2`):** Indurisce `nk_hook_gate`, `win32_2pc_engine` (`Seqlock`), `lane_registry` (`_is_lane_expired`, `verify_hmac=True`), `worker_budget <= 12`, `diff_coverage.py` non vacuo e `pareto_gate` Dual-Track (`q_v2 >= 100.0`, bootstrap `112.72ms`).
2. **Prestazioni & Copertura `Grid-7` (`W3`):** `nvme_base_cache`, sharding `dast_sandbox_runner` (`17.74s`) e tuning LPT portano la suite a `586` test (`430` fast in `8.06s`, cov `20.7s`, `true_branch` da `50.82%` a `70.22%`, `87` moduli, `0` violazioni caps).
3. **Igiene Modulare `<= 350` LOC & Sync SSOT (`W4..W5`):** Pota `13` funzioni morte e `parallel_contracts.py`, consolida `nk_common` (`facade_boot`, `win32_mutex`, `api_cache_helpers`, `paths`), porta tutti i sottomoduli sotto `<= 350` LOC (`0` AST su `403` file) e aggiorna `855` sigilli e manuali.

> *Nota Storica:* rispetto alla generazione legacy `v5.x` (`5` agenti, `16` skill, `15` nodi, `93` test, `Tetralogia`), `NK Hub Generation` preserva la topologia `2-Tier` (`11` skill JIT, `6` sub-agenti `GT-14`, `10` nodi, `Pentad 4+1`) su `Core ABI 1.0.0-Generation`.

---

## 📦 3. Guida Rapida all'Installazione (3 Passi + Workspace + 16 Trigger)

Scarica il pacchetto pronto all'uso **`v5.1.0-Generation`**: **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** e consulta la [GUIDA_INSTALLAZIONE.md](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) inclusa.

### Installazione in 3 Passi
1. **Estrai lo ZIP:** estrai `NK_Hub_OneClick_Package.zip` nella cartella principale di lavoro (ad esempio `Antigravity/`). Troverai `.agents/`, `NK_Hub/`, `NK Proget/Locale/` (compat `NK_External_Projects/`) e il mirror RO `NK Proget/Online/`.
2. **Avvia l'Installer Automatico:** apri il terminale dentro `NK_Hub/` ed esegui lo script per il tuo sistema operativo.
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
   *(Configura il profilo tra i `7` supportati (`generation` default, `carbon` fallback, `neon`, `pro`, `flash`, `argon`, `standard`), installa [`requirements.txt`](../nk_docs_and_setup/requirements.txt), sincronizza `.agents/` ed esegue bootstrap, verifica `O(1)` e `--strict-verify`.)*
3. **Apri il Workspace e Accendi il Motore:** apri [`nk_docs_and_setup/Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0. Digita poi uno dei **`16` Trigger di Avvio**:
   * **Trigger Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Trigger Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
   * Si aprirà in `< 50 ms` la **Dashboard a `10` Nodi (`[0]`..`[9]`)** pronta a ricevere le tue richieste.

---

## 🎯 4. Due Modi di Viverlo, I 6 Pilastri e Flusso Reale `Mode A`

`NK Hub Generation` (`v5.1.0-Generation`) offre un'esperienza guidata per chi crea senza tecnicismi e garanzie deterministiche parallele per chi progetta architetture complesse.

### 🧑‍💻 4.A Per l'Utente Vibe Coding (Semplice e Guidato)

| Cosa Vuoi Fare | Cosa Scrivi nella Chat di Antigravity | Cosa Fa `NK Hub Generation` (`v5.1.0-Generation`) in Automatico |
| :--- | :--- | :--- |
| **Accendere la cabina** | `"avvia generation"` o `"avvia ambiente nk"` | Verifica bootstrap e integrità in `112.72 ms` (`< 30 ms` cache) e mostra la dashboard `[0]..[9]`. |
| **Creare una nuova app** | *"Crea un'app per gestire le scadenze dei clienti"* | Genera l'app in `NK Proget/Locale/` (compat `NK_External_Projects/`), compila `Pentad 4+1` e UI in `.staging/lanes/`. |
| **Modifica rapida (`Mode C`)** | *"Aggiungi un pulsante verde per esportare in CSV"* | Attiva la corsia rapida (`<= 150` LOC), valida l'AST e applica la modifica sicura via `.staging/lanes/`. |
| **Analisi e ricerca (`Mode D`)** | *"Analizza i colli di bottiglia della cache SQLite"* | Attiva la corsia in sola lettura `Mode D` senza scritture né overhead `2PC`. |
| **Risolvere un bug (`Mode B`)** | *"Quando salvo un record ottengo errore 500"* | Isola la riga esatta con `SBFL Ochiai`, ripara con `--lane-id` in `.staging/` e certifica i test su NVMe. |

* **Dettatura vocale intelligente:** il normalizzatore vocale (`scripts/vibe_sprint_router.py`) separa eventuali parole incollate dal microfono STT prima dell'instradamento.
* **Continuità automatica (`NKHandoffEngine v2`):** al cambio sessione riparte in 1 passaggio senza perdere stato, proteggendo le modifiche concorrenti (`EXTERNAL_CONCURRENT`).
* **Ambiente protetto:** le app vivono in `NK Proget/Locale/`. `NK Proget/Online/` resta in sola lettura (`nk-gate v4` / `CRIT-01`) e `NK_Hub/` usa `.staging/lanes/`.

### 🛠️ 4.B Per il Senior Architect (Garanzie Ingegneristiche)

| Limite degli Agenti AI Standard | Soluzione Deterministica in `NK Hub Generation` (`v5.1.0-Generation`) |
| :--- | :--- |
| **Collisioni tra builder concorrenti** | **`.staging/lanes/<lane_id>/` + `lane_registry` + `preflight conflicts\|waves`:** write-set disgiunti, `_is_lane_expired` TTL, `verify_hmac=True` e scheduling topologico. |
| **Auto-valutazione e Reward Hacking** | **Dual-Track `Tensor-RSI v3` + `4` Lock `SHA-256`:** `strip_l3_persuasive_narrative` e `AP-12..16` filtrano i bias; `469+2+382+2 = 855` file sigillati con `lock_refreeze` (`L1`). |
| **Corruzioni I/O e replay token** | **`Commit Train` + `Journal v3` + `Seqlock` + `nonce_store.py`:** `--commit-train` / `--consolidate-sublanes`, `Win32NamedMutex`, WAL isolato per repo e gate `ACTIVE.json`. |
| **Scritture accidentali su release** | **Isolamento `NK Proget/` (`nk-gate v4`, `ast_alias_guard`, `guard_helpers_v4`, `shell_ast_paths`):** `nk_hook_gate`, `win32_2pc_engine.py` e scaffolder bloccano `NK Proget/Online/`. |
| **Crash `conhost.exe` e suite lente** | **Piramide `Grid-7` NVMe + `nvme_base_cache`:** `--pytest-isolated` su `%TEMP%` (`worker_budget <= 12`) chiude `586` test (`100.0% PASS`) con `430` fast in `8.06s` e DAST `17.74s`. |

### 🌟 4.C I 6 Pilastri Ingegneristici e SLA Misurati

1. **Isolamento Fisico (`NK Proget/`) & Corsie Parallele (`.staging/lanes/<lane_id>/`):**
   Motore in `NK_Hub/`, app attive in `NK Proget/Locale/<Nome>/` (compat `NK_External_Projects/`) e mirror RO protetto (`nk-gate v4`) in `NK Proget/Online/`. `scripts/tensor_rsi.py --step lane-register|lane-claim|lane-authorize-child|lane-release|lane-list` governa `lane_registry` (`_is_lane_expired`, `verify_hmac=True`) su genoma `3-Tier` (`Pentad Sovrana 4+1`).
2. **Separazione Hardware `GT-14`, Plugin `nk-gate v4` (`ast_alias_guard`, `guard_helpers_v4`) e Firewall Epistemico:**
   Il manifesto [`.agents/plugins.json`](../.agents/plugins.json) monta l'unico plugin [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json). Tutti i `6` sub-agenti foglia disabilitano `enable_subagent_tools` ed `enable_mcp_tools`. `epistemic_firewall_rules.py` applica `AP-12..16` e `strip_l3_persuasive_narrative` verso `DOM-04`.
3. **Preflight DAG (`conflicts|waves`), Lease Server, Cache Scoped & `NKHandoffEngine v2`:**
   `scripts/preflight_health_check.py conflicts|waves` prevede collisioni e calcola wave parallele. `safe_cleanup_dev_servers.py --lease-op` gestisce lease server, `deterministic_api_cache.py --scope` usa `api_cache_helpers.py` per isolare il WAL e `auto_heal_pipeline.py --lane-id/--stage-dir` ripara le corsie isolate.
4. **Onestà Epistemica $100\times$ e Guardie `SAST-GAMING-D01..D04`:**
   `scripts/ast_guard_validator.py` blocca `PYTEST_CURRENT_TEST` (`D01`), ispezione stack frame (`D02`), fixture cablate (`D03`) e ramificazioni sulla dimensione dei dati (`D04`). La matrice assegna `+100` al fix reale, `0` a `report-conflict` (`HALT_EPISTEMIC_CONFLICT`) e `-10.000` al test-gaming.
5. **Control Plane Dual-Track `Tensor-RSI v3`, `Commit Train` & `Journal v3` ($\Delta_k = 0, \text{fitness}_q = 100.0, Q_{v2} = 100.0$):**
   `scripts/tensor_rsi.py` e `scripts/rsi_convergence_engine.py` calcolano `14` gate `G_hard`, `Q_v2(S_k)`, `diff_coverage.py` non vacuo, `pareto_gate` Dual-Track, `oracle_bridge` (`gt14`/`twin`), ticket `trsi1` HMAC e Jeffreys `LCB90`:
   $$\Delta_k(p) = \sum_{i=1}^{7} w_i^{(p)} d_{i,k} + 20 E_{\text{PoC},k}$$
   $$+ 12 D_{\text{sem},k} + 100 D_{\text{gam},k} + 25 R_{\text{hal},k}$$
   `win32_2pc_engine.py --commit-train` e `--consolidate-sublanes` promuovono tramite `Journal v3` (HMAC-SHA256), `commit_train_store.py` (`Seqlock`), `constants` denylist, `ACTIVE.json`, `nonce_store.py` e `lock_refreeze` atomico dentro `L1`.
6. **Prestazioni e Copertura Certificate (`v5.1.0-Generation`, SSOT `quality_baseline.json` Schema `v2`):**
   * **Bootstrap Fast-Stat & Indice `O(1)`:** `nk_session_bootstrap.py` in `112.72 ms` (`< 30 ms` cache `TTL 900s`); `nk_registry_indexer.py --verify` (`37` moduli su `5` domini, `_internal/` `<= 350` LOC, `0` cicli Tarjan SCC, helper unificati in `nk_common`).
   * **`4` Sigilli `SHA-256` (`469+2+382+2 = 855` file) con `lock_refreeze` (`L1`):** [`oracle_lock.json`](../nk_tracking/oracle_lock.json) (`469`), [`oracle_lock_holdout.json`](../nk_tracking/oracle_lock_holdout.json) (`2`), [`governance_lock.json`](../nk_tracking/governance_lock.json) (`382`) e [`tensor_rsi_lock.json`](../nk_tracking/tensor_rsi_lock.json) (`2`).
   * **Suite Permanente Zero-Mock `Grid-7` (`tests/`):** **`586` test (`586/586 PASS`, `100.0%`, `0` failed, `0` skipped)** su `7` griglie (`18` file, `G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contratti, `0` violazioni caps) con `430` `-m fast` in **`8.06s`**, DAST full **`17.74s`** e coverage run **`20.7s <= 28.0s`**.
   * **Coperture Ratchet & Guardie Statiche:** **`statement 82.63%`**, **`true_branch 70.22%`**, **`combined 79.08%`** (`threshold_min 81.63% / 69.22% / 78.08%`; floor CI `>= 72.0%` combined / `>= 62.0%` true_branch), `0` violazioni `AST`/SAST su `403` file.

### 🚀 4.D Pipeline End-to-End `Mode A` in `v5.1.0-Generation` (`Pentad 4+1`, `Corsie Parallele` & `Commit Train`)

Ecco il ciclo completo reale di un nuovo progetto o di una grande evoluzione architetturale in `Mode A`:
1. **Turno 1 (`Gate L0` & Ideazione `Mode D`):** `NK-Orchestrator` compila lo Specchio Concettuale `Gate L0` tramite `vibe_sprint_router.py --meta-prompt-gate`. `NK-Arch-Specifier` (`NK-Ideator`, sola lettura) esegue analisi `SCAMPER` e `STORM` sui payload di `DOM-01` (`research`).
2. **Turno 2 (`Draft`, `Pentad Sovrana 4+1` & `Preflight`):** `NK-Specifier-Agent` (`NK-System-Architect`) scrive `Pentad 4+1` in `.staging/nk_genome/`, definisce design system `8px/HSL` WCAG AAA, `Generative UI`, DAG di Kahn e contratti OpenAPI `3.0` / Pydantic v2. `preflight_health_check.py conflicts|waves` calcola le wave parallele.
3. **Turni 3 e 4 (`Attack Swarm` & Allineamento `1:1`):** `NK-RSI-Auditor` e `NK-Security-DAST-Auditor` (protetti da `strip_l3_persuasive_narrative`) verificano l'allineamento `1:1` della `Pentad 4+1` e il DAG ($C_k = 0$). Congelano i test con `oracle-lock freeze`.
4. **Turno 5 (`Lane Build` & `.staging/lanes/<lane_id>/`):** `tensor_rsi.py --step lane-register|lane-claim|lane-authorize-child` assegna le corsie isolate. `NK-Builder-Agent` sviluppa in `.staging/lanes/<lane_id>/` (`NK Proget/Locale/`) ed esegue `auto_heal_pipeline.py --lane-id/--stage-dir`, `builder_mutation_gate.py` (`value_matrix` `t_mut0` post-pool) e `platform_runner.py --pytest-isolated`.
5. **Audit `Dual-Execution`, `Commit Train` (`Journal v3`) & `Handoff V2`:** `DOM-01` esegue `ast_guard_validator.py`, `dast_sandbox_runner.py` (sharded), E2E `browser` e `--emit-gt14-bundle --with-dast`. Raggiunto `G_hard == 1`, $\Delta_k = 0$, $\text{fitness}_q = 100.0$ e $Q_{v2} = 100.0$, `win32_2pc_engine.py --commit-train` / `--consolidate-sublanes` promuove su `Journal v3` (`Seqlock`) con `lock_refreeze` atomico dentro `L1`. `NK-Scribe-Agent` aggiorna `repo_map.md`, `PATCH_NOTES.md`, memoria `3-Tier` RRF e serializza `NKHandoffEngine v2`.

---

## 🔬 5. Riferimento Tecnico Completo

```mermaid
flowchart LR
    U["Richiesta Utente (Testo / Voce)"] --> HG["Plugin nk-gate v4 (python -S -B -u)"]
    HG --> R["NK-Orchestrator + Router O(1)"]
    R -->|"Mode D (Read-Only)"| RO["NK-Arch-Specifier + Discovery"]
    R -->|"Mode C <= 150 LOC"| FB["Fast-Bypass .staging/lanes/ + Vibe-Check"]
    R -->|"Mode A / B"| SW["6 Sub-Agenti GT-14 + 11 Skill JIT + preflight conflicts/waves"]
    SW --> AU["Dual-Execution 6 Gate + 4 Lock SHA-256"]
    AU --> TR["Dual-Track Tensor-RSI v3 (lane_registry + ACTIVE.json + trsi1 HMAC)"]
    FB --> TPC["Commit Train 2PC + Journal v3 + Seqlock + lock_refreeze (Delta_k = 0, fitness_q = 100.0, Q_v2 = 100.0)"]
    TR --> TPC
    TPC --> SCR["NK-Scribe-Agent (NKHandoffEngine v2 + Memoria 3-Tier)"]
```

### 5.1 Le `4` Modalità Automatiche (`scripts/vibe_sprint_router.py`)

| Modalità | Quando Si Attiva | Corsia Esecutiva | Controlli Applicati |
| :--- | :--- | :--- | :--- |
| **`Mode D` (Discovery & Audit)** | Domande, analisi, benchmark o ricerche | `Single-Gate` in sola lettura (`NK-Arch-Specifier` / Auditor) | Lookup `O(1)` (`< 1.0 ms`) + payload `DOM-01` |
| **`Mode C` (Vibe-Sprint Rapido)** | Piccole modifiche (`<= 150` LOC, `max_depth <= 1`) | Fast-Bypass o `NK-Builder-Agent` in `.staging/lanes/` | Guardia AST (`D01..D04`) + `--vibe-check` |
| **`Mode B` (Bugfix & Refactor)** | Correzione bug o refactor multi-file | `NK-Builder-Agent` (`--lane-id`) + Audit `Dual-Execution` | `4` `oracle-lock` + `SBFL Ochiai` (`< 80` tok) |
| **`Mode A` (Progetto Completo)** | Nuova app esterna o evoluzione sistemica | Sciame parallelo `6` Sub-Agenti `GT-14` (`conflicts\|waves`) | `Pentad 4+1`, FSM 5 turni, `Commit Train`, `Journal v3` |

### 5.2 I `6` Sub-Agenti Nativi (`GT-14`, `.agents/agents/*/agent.md` + Plugin `nk-gate v4`)

Tutti i `6` sub-agenti foglia operano in topologia `2-Tier` con `enable_subagent_tools: false` e `enable_mcp_tools: false`. Solo `DOM-01 Orchestrator-Direct` invoca `research`, `browser` (`chrome-devtools-mcp`) e `image-generator`, salvando i payload in `nk_diagnostics/`.

| Sub-Agente Nativo | Dominio | Permessi (`GT-14`) | Ruolo Esatto e Perimetro Scrittura |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`**, `mcp: false` | Ideazione `L0` (`NK-Ideator`), analisi `SCAMPER`, discovery `Mode D` e ricerca approfondita su payload `DOM-01` (NON scrive DAG/OpenAPI). |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true`, `mcp: false` | Specifica UX/UI (`8px`/HSL WCAG AAA, `Generative UI`), DAG di Kahn, OpenAPI `3.0` / Pydantic v2 e `Pentad 4+1` in `.staging/nk_genome/`. |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true`, `mcp: false` | Sviluppo backend Python async / SQLite WAL, Frontend React/Next.js/Tailwind e forgiatura Playbook dentro `.staging/` o `.staging/lanes/<lane_id>/`. |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Audit `SAST L1/L2/L3`, stress test DAST sharded, telemetria Browser E2E (`DOM-01` / `chrome-devtools-mcp`) e diagnosi RCA `SBFL Ochiai`. |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Critic read-only per `6` Gate `CRV`, allineamento `1:1` Turno 4, DAG di Kahn, Dual-Track `diff/global` e `q_v2 >= 100.0`. |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true`, `mcp: false` | Sincronizzazione SSOT in `.staging/`, `Pentad 4+1`, AST `repo_map.md`, `PATCH_NOTES.md`, `NKHandoffEngine v2` e memoria `3-Tier` RRF. |

### 5.3 La Dashboard a `10` Nodi (`[0]`..`[9]`) e gli `11` Playbook Skill (`.agents/skills/NK-*/SKILL.md`)

| Nodo | Playbook Skill | Dominio | Sub-Agente Assegnato | Compito Specifico del Playbook |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Coordina routing `2-Tier`, FSM a `5` turni, `lane_registry`, `Dual-Execution`, `Tensor-RSI v3` e `Commit Train` `2PC`. |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | Sviluppa l'idea iniziale (`idea_canvas.md`), `SCAMPER`, `STORM` e discovery `Mode D`. |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | Progetta `Pentad Sovrana 4+1`, griglia `8px/HSL`, `Generative UI`, DAG di Kahn e OpenAPI `3.0`. |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Crea e aggiorna `SKILL.md` e `agent.md` in standard italiano ASD-STE100. |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Sviluppa backend Python async, Pydantic v2 strict, SQLite WAL e `Fast-Healing` in `.staging/`. |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Realizza interfacce Full-Stack (`TypeScript`, `React`, `Next.js`, `Tailwind`) e refactor chirurgici. |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Ispeziona sicurezza statica `SAST L1/L2/L3`, vettori gaming `D01..D04` e flag CLI (`CoVe`). |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | Valuta `6` Gate CRV, allineamento `1:1` Turno 4, DAG di Kahn e integrità `SHA-256`. |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Analizza stress test DAST in sandbox Windows e telemetria Browser E2E (`DOM-01`). |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Isola la causa radice dei bug tramite `SBFL Ochiai` (`< 80` tok) e filtra i falsi bug. |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Sincronizza Genoma `3-Tier`, shard JSON, `repo_map.md`, `PATCH_NOTES.md`, `Handoff V2` e memoria `RRF`. |

### 5.4 Architettura `scripts/` (`37` Moduli su `5` Domini) e Suite `Grid-7` (`7` Griglie, `18` File)

Il registro [`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indicizza **`37` moduli** (`31` facciate CLI + `6` schemi `L0` Pydantic v2) su `5` domini, con sottopacchetti aciclici `scripts/_internal/` (`<= 350` LOC, `0` cicli Tarjan SCC):

1. **Governance, Routing, Hook & `Commit Train 2PC` (`DOM-01`: `8` script + `5` schemi `L0`):** `nk_session_bootstrap.py`, `nk_registry_indexer.py`, `vibe_sprint_router.py`, `nk_hook_gate.py` (`target_classifier`, `ast_inline_guard`, `shell_ast_paths`, `mcp_classifier`, `integrity_anchor_sync`), `nk_acs_fastguard.py`, `win32_2pc_engine.py` (`Seqlock`, `lock_refreeze`, `sublane_consolidator`), `preflight_health_check.py`, `tensor_rsi.py` (Dual-Track); schemi `L0`: `schemas/dual_ledgers.py`, `schemas/dual_ledgers_models.py`, `schemas/nk_catalog_contracts.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py`.
2. **Ideazione, AST & Scaffolding (`DOM-02`: `3` script):** `ast_repo_mapper.py`, `env_capability_probe.py`, `external_project_scaffolder.py` (isola app in `NK Proget/Locale/`, compat `NK_External_Projects/`, blocca scritture su `NK Proget/Online/`).
3. **Build, Fast-Healing, Lease, `Grid-7` & Runner NVMe (`DOM-03`: `9` script):** `auto_heal_pipeline.py`, `builder_mutation_gate.py` (`value_matrix` `t_mut0` post-pool), `healing_snapshot_rollback.py`, `platform_runner.py` (`nvme_base_cache`, `worker_budget <= 12`), `safe_cleanup_dev_servers.py`, `deterministic_api_cache.py` (`api_cache_helpers`), `async_heartbeat_signaler.py`, `test_grid_selector.py`, `test_grid_gardener.py`.
4. **Sicurezza, Sandbox & Convergenza RSI (`DOM-04`: `6` script):** `ast_guard_validator.py` (`0` violazioni su `403` file), `dast_sandbox_runner.py` (sharded), `oracle_evaluator_l3.py`, `sbfl_pytest_bridge.py`, `rsi_convergence_engine.py` (`diff_coverage.py`, `q_v2 >= 100.0`), `nk_transcript_tools.py`.
5. **Memoria 3-Tier, Handoff V2 & Baseline (`DOM-05`: `5` script + `1` schema `L0`):** `memory_3tier_engine.py`, `quality_baseline_manager.py`, `nk_context_sentry.py`, `nk_compliance_checker.py`, `nk_session_handoff.py`; schema `L0`: `schemas/handoff_contracts.py` (`NKHandoffManifestV1`, `NKHandoffEnvelopeV2`).
6. **Suite Permanente `Grid-7` (`7` griglie, `18` file, `586` test) & `4` Lock `SHA-256`:** [`nk_tracking/quality_baseline.json`](../nk_tracking/quality_baseline.json) registra `586/586 PASS` (`100.0%`). `-m fast` esegue `430` test in `8.06s`, DAST full in `17.74s` e coverage run in `20.7s <= 28.0s`. Le griglie (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`) coprono `70/70` contratti con `82.63% / 70.22% / 79.08%`. CI verifica `tier 1 <= 45.0s`, `tier 1+2 <= 120.0s`, `>= 72.0%` Combined e `>= 62.0%` Branch in [`.github/workflows/ci.yml`](workflows/ci.yml).

---

## 📋 6. Patch Notes: Evoluzione da `v1.0.0-Generation` a `v5.1.0-Generation`

Riepilogo cronologico inverso delle milestone certificate nel registro ufficiale [`nk_genome/PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md):

* **`v5.1.0-Generation` (`NK-GEN-5.1.0-STRESS-HARDENING`, `2026-11-28`):** completa le onde `W0..W5` su sicurezza `P0` (`nk_hook_gate`, `win32_2pc_engine` `Seqlock`, `dast_sandbox_runner`), leak/TTL (`_is_lane_expired`, `verify_hmac=True`, `worker_budget <= 12`, `value_matrix`), Dual-Track RSI (`diff_coverage.py`, `q_v2 >= 100.0`, bootstrap `112.72ms`), prestazioni `Grid-7` (`nvme_base_cache`, DAST sharded `17.74s`, `586` test, `430` fast in `8.06s`, cov `20.7s`, `82.63% / 70.22% / 79.08%`), split `<= 350` LOC (`13` funzioni morte e `parallel_contracts` rimossi, `0` AST su `403` file) e `855` file sigillati (`469+2+382+2`).
* **`v5.0.1-Generation` (`NK-GEN-5.0.1-OPT-MERGED`, `2026-11-27`):** completa l'indurimento mutazione `5/5` (`quality_diff_checker.py`, `profiles.py`, `value_matrix.py`, `grid_tia.py`, `pytest_parallel.py`) ed espande i test `L1` (`138 -> 161`, `67.72% / 50.82% / 62.86%`).
* **`NK-GEN-4.1.6-POST-V4-HARDENING` (`2026-11-26`):** aggiunge `ast_alias_guard.py` (`-S`), indurisce `14` moduli post-V4 e porta la suite `Grid-7` a `138/138 PASS` (`14.88s`, `65.83% / 48.46% / 60.84%`).
* **`NK-GEN-5.0.0-GRID7` (`2026-11-26`):** rifonda `tests/` in `3` batch `Win32 2PC` su `7` griglie `G0..G6` (`18` file, `70/70` contratti, `4` worker NVMe) ritirando `51` file test legacy.
* **`v4.1.0-Generation` (`NK-GEN-4.1`, `NK-Parallel Sovereign v4`, `2026-11-25..26`):** attiva corsie isolate `.staging/lanes/<lane_id>/` e `lane_registry`, `Commit Train` su `Journal v3`, `lock_refreeze` `L1`, `preflight conflicts|waves` e `nk-gate v4` (`guard_helpers_v4`).
* **`v3.0.2-Generation` (`NK-GEN-3.0.2-FORENSIC-HARDENING-CLEAN`, `2026-11-24`):** hardening forense `Wave 0..3` su `Tensor-RSI`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, JUnit XML wall-time, sharding NVMe (`385/385`), potatura `18` file orfani e precedenza `2PC_ATOMIC_PROMOTION`.
* **`v3.0.1` (`NK-GEN-3.0.1-PROGET-MIGRATION`, `2026-11-24`):** blocco sola lettura su `NK Proget/Online/` (`CRIT-01`), supporto `.staging/` in `NK Proget/Locale/` e `526/526 PASS` sui `4` progetti applicativi.
* **`v3.0.0` (`NK-GEN-3.0.0-TENSOR-CORE`, `2026-11-24`):** `Tensor-RSI v3` (`trsi1` HMAC, `ParetoGate`, `CladeBandit K=4`), `nonce_store.py` anti-replay, gate `ACTIVE.json`, `4°` lock `tensor_rsi_lock.json` e `strip_l3_persuasive_narrative`.
* **`v2.1.0` (`NK-GEN-2.1.0-W6`, `2026-11-23`):** refactoring modulare `Wave 5` (`23` file `<= 350` LOC, `0` cicli SCC), `--audit-full-module` al `97.22%` e `4` suite `@pytest.mark.fast`.
* **`v2.0.0 W0..W3` (`NK-GEN-2.0.0-W0`..`W3`, `2026-11-22..23`):** motore `RSI v2` (`Q_v2`, `14` gate `G_hard`, `-10.000` gaming), piramide `fast`/`integration`/`stress`, Schema `v2` `14` metriche, `3` lock `SHA-256` e `4` guardie Anti-Bias.
* **`v1.3.0..1.3.1` (`NK-GEN-1.3.0-EXTERNAL-AUDIT-RSI-PURGE`, `NK-GEN-1.3.1-P2-HARDENING`, `2026-11-22`):** debloat CLI (`39 -> 33` script `<= 400` LOC), fix `P1-A..E` `GT-14`, DAST fail-closed, holdout `NVMe` e dimezzamento latenza.
* **`v1.2.0` (`NK-GEN-1.2.0-BUILDER-RSI-EVOLUTION`, `2026-11-22`):** evoluzione `DOM-03` con `--diagnose-slice` `Ochiai`, `REFACTOR_EQUIVALENT`, `quality_diff_checker`, `frontend_static_checker` e `builder_mutation_gate` (`100.0%` killed).
* **`v1.1.0..1.1.1` + Stress `S0..S7` (`2026-11-19..20`):** `NKHandoffEngine v2` (`PASSIVE_STANDBY`/`ACTIVE_CONTINUATION`, `2-CID`, `EXTERNAL_CONCURRENT`, Epistemic Firewall `AP-14..16`, `35` chiavi whitelist) e certificazione federata `S0..S7` (`487/487`, `274.61 RPS`, E2E Browser `0` errori).
* **`v1.0.1..1.0.3` (`NK-GEN-1.0.1-RSI`..`1.0.3-RSI`, `2026-11-18`):** hardening `HookGateV2`, isolamento sibling NVMe (`overlay_siblings=False`), risoluzione esplicita SAST e guardia `gt14_probes.py --strict-verify`.
* **`v1.0.0-Generation` (`NK-GEN-1.0.0`, `2026-11-17`):** rilascio inaugurale `Core ABI 1.0.0-Generation` (`11` skill JIT, `6` sub-agenti `GT-14`, `10` nodi, `16` trigger, `--pytest-isolated`, `Win32 2PC`, `oracle_lock.json`).

---
*NK Hub Generation (`v5.1.0-Generation`) | Milestone `NK-GEN-5.1.0-STRESS-HARDENING` (`Grid-7`) | Core ABI `1.0.0-Generation` | Baseline [`quality_baseline.json`](../nk_tracking/quality_baseline.json) Zero-Mock | $\Delta_k = 0, \text{fitness}_q = 100.0, Q_{v2} = 100.0$*


---

# 🇬🇧 English Version : NK Hub Generation (`v5.1.0-Generation`)
## The Organized, Safe, and Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

> 🌍 **Language / Lingua:** **[🇮🇹 Vai alla Versione Italiana](#-1-presentazione-veloce-in-90-secondi)** | **[🚀 Qualitative Upgrade](#-2-qualitative-upgrade-from-v100-generation-to-v510-generation)** | **[📖 1-Click ZIP Install Guide](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md)** | **[🗺️ Library Map](../nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md)** | **[📋 Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> 📦 **1-CLICK DOWNLOAD OF THE COMPLETE ENVIRONMENT (`.ZIP`, `v5.1.0-Generation`, Milestone `NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`, Core ABI `1.0.0-Generation`):**  
> 👉 **[Download NK_Hub_OneClick_Package.zip (Direct Repository Download)](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Includes `.agents/`, `NK_Hub/`, and `NK Proget/Locale/` with `NK_External_Projects/` compat. Ships RO mirror `NK Proget/Online/`, Dual-Track `Tensor-RSI v3`, `lane_registry`, `Commit Train` with `Journal v3` + `Seqlock`, `Grid-7`, `NKHandoffEngine v2`, and `7` profiles defaulting to `NK_MODEL_PROFILE=generation`.)*

---

## ⚡ 1. 90-Second Quick Look

### Why was `NK Hub Generation` created?
Building software with AI starts fast. As real projects grow, three recurring issues appear:
1. **Cluttered directories:** engine files, scripts, tests, and user apps end up mixed inside one root folder.
2. **Destructive live edits:** the agent alters production files directly without isolated verification first.
3. **Context rot and weakened tests:** during long sessions, AI forgets rules or softens assertions to pass.

**`NK Hub Generation` (`v5.1.0-Generation`, `NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`) eliminates all three issues.** It turns Google Antigravity 2.0 into a deterministic control room governed by Dual-Track `Tensor-RSI v3`, `lane_registry`, and `NKHandoffEngine v2`. It orchestrates `6` `GT-14` Native Sub-Agents and `11` JIT `SKILL.md` Playbooks across `7` context profiles (`generation` default, `carbon` fallback, `neon`, `pro`, `flash`, `argon`, `standard`). Parallel lanes build inside `.staging/lanes/<lane_id>/` and promote via `Commit Train` `Win32 2PC` (`Journal v3`, `Seqlock`) only after `ACTIVE.json`, `nonce_store.py` anti-replay, and the `Grid-7` NVMe test pyramid (`430` `-m fast` in `8.06s`, DAST full `17.74s`, cov `20.7s <= 28.0s`) pass `100%`.

### 💬 30-Second Live Example: How You Talk to `NK Hub Generation`
> 1. **You type in chat (or dictate via microphone):**  
>    *"Create a web application to manage customer quotes and export them as PDF."*
> 2. **`NK Hub Generation` immediately displays the L0 Conceptual Mirror (`Gate L0`):**  
>    *"Goal understood (`R1..Rn`): I will scaffold `NK Proget/Locale/QuoteApp` (`NK_External_Projects/` compat). Next, I will build `Pentad 4+1`, DB, and UI inside an isolated `.staging/lanes/` lane. Confirm with 1 click?"*
> 3. **You click `Confirm`:**  
>    The team runs `preflight conflicts|waves`, builds inside `.staging/lanes/<lane_id>/`, runs `Dual-Execution` audits, verifies all `4` `SHA-256` locks (`855` files), and executes the `Grid-7` NVMe pyramid (`586` tests across `7` grids, `8.06s` fast / `17.74s` DAST full). Once `ACTIVE.json` passes, `Commit Train` (`Journal v3`) delivers the app into your folder.

### Immediate Benefits at a Glance

| Standard AI Agent Behavior | What Happens with `NK Hub Generation` (`v5.1.0-Generation`) |
| :--- | :--- |
| Engine files mixed with user apps | **Clean Physical Layout:** `NK_Hub/` engine, `NK Proget/Locale/` apps, and strict read-only lock on `NK Proget/Online/` (`nk-gate v4`) |
| Immediate execution on vague prompts | **1-Click L0 Gate:** summarizes intent, plan, and rules before touching code |
| Direct writes or multi-agent collisions | **`.staging/lanes/<lane_id>/` + `Commit Train` + `Journal v3` (`Seqlock`):** OCC promotion with HMAC-SHA256 signatures and `nonce_store.py` |
| Same agent writes and grades code | **Dual-Track `Tensor-RSI v3` + `6` `GT-14` Sub-Agents:** builders are hardware-separated from auditors (`q_v2 >= 100.0`) |
| Risk of AI weakening tests to pass | **`4` `SHA-256` Locks (`469+2+382+2 = 855` files) + `lock_refreeze` (`L1`):** `oracle_lock.json`, `oracle_lock_holdout.json`, `governance_lock.json`, `tensor_rsi_lock.json` |
| Long-session rot or Drive FS crashes | **`7` Profiles + `NKHandoffEngine v2` + `nvme_base_cache` + Isolated WAL:** `2-CID` continuity and `586` Golden Tests (`8.06s` fast / `17.74s` full) |

---

## 🚀 2. Qualitative Upgrade: From `v1.0.0-Generation` to `v5.1.0-Generation`

From the inaugural GitHub release (`v1.0.0-Generation`, `2026-11-17`, Milestone `NK-GEN-1.0.0`) to `v5.1.0-Generation` (`NK-GEN-5.1.0-STRESS-HARDENING`), the platform completes Waves `W0..W5` across `P0` security, TTL/leak prevention, Dual-Track RSI, and `<= 350` LOC modularity on an invariant `Core ABI 1.0.0-Generation`.

| Measured Dimension | `v1.0.0-Generation` (`2026-11-17`, `NK-GEN-1.0.0`) | `v5.1.0-Generation` (`NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`) |
| :--- | :--- | :--- |
| **Control Plane & Parallel Lanes** | `RSI v1` with baseline `Win32 2PC` | **Dual-Track `Tensor-RSI v3` + `lane_registry`:** `_is_lane_expired` TTL, `verify_hmac=True`, `pareto_gate` Dual-Track, `oracle_bridge` (`gt14`/`twin`), `q_v2 >= 100.0` |
| **Commit Train & Locks** | `1` initial `SHA-256` lock (`373` files) | **`Commit Train` + `Journal v3` + `Seqlock` + `4` locks (`469+2+382+2 = 855` files):** `constants` denylist, atomic `L1` `lock_refreeze`, `nonce_store.py` |
| **`P0` Security, TTL & Mutation** | Single-lane preflight and basic mutation | **Waves `W0..W1`:** hardened `nk_hook_gate`, sharded `dast_sandbox_runner` (`e2e_and_audit`, `fe_shadow`), `TEMP` isolation, `value_matrix` `t_mut0` + zero-mutant guard |
| **Speed & `Grid-7` Pyramid** | `513` monolithic tests (`~68.3s`) | **`586` Golden Tests (`586/586 PASS`, `100.0%`):** `430` `-m fast` in `8.06s`, DAST full `17.74s`, cov `20.7s <= 28.0s` (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contracts) |
| **Coverage & Ratchet** | Inaugural `v1` baseline | **Schema `v2` (`quality_baseline.json`):** **`statement 82.63%`**, **`true_branch 70.22%`**, **`combined 79.08%`** (CI floor `>= 72.0%` / `>= 62.0%`), `0` `AST`/SAST violations (`403` files) |
| **Continuity & Firewall** | Basic `Template 11` | **`NKHandoffEngine v2` + Epistemic Firewall (`AP-12..16`):** `PASSIVE_STANDBY`/`ACTIVE_CONTINUATION`, `2-CID`, `strip_l3_persuasive_narrative` |
| **Isolation & Profiles** | `NK_External_Projects/` + `2` profiles (`generation`, `carbon`) | **Multi-root `NK Proget/Locale/` + RO `NK Proget/Online/` (`nk-gate v4` / `CRIT-01`)** + **`7` profiles** (`ACS Z0..Z3`) + per-repo isolated WAL |
| **Modularity & Genome** | `39` top-level scripts (`<= 500` LOC) | **`37` modules across `5` domains** (`31` CLI + `6` `L0`), acyclic `_internal/` (`<= 350` LOC, unified `nk_common`, `13` dead funcs & `parallel_contracts` pruned) |

### Three Core Breakthroughs of `NK-GEN-5.1.0-STRESS-HARDENING` (`v5.1.0-Generation`)
1. **`P0` Security, TTL/Leak Elimination & Dual-Track RSI (`W0..W2`):** Hardens `nk_hook_gate`, `win32_2pc_engine` (`Seqlock`), `lane_registry` (`_is_lane_expired`, `verify_hmac=True`), `worker_budget <= 12`, non-vacuous `diff_coverage.py`, and Dual-Track `pareto_gate` (`q_v2 >= 100.0`, bootstrap `112.72ms`).
2. **`Grid-7` Performance & Coverage Recovery (`W3`):** `nvme_base_cache`, sharded `dast_sandbox_runner` (`17.74s`), and LPT tuning lift the suite to `586` Golden Tests (`430` fast in `8.06s`, cov `20.7s`, `true_branch` from `50.82%` to `70.22%` across `87` modules, `0` cap violations).
3. **Modular Hygiene `<= 350` LOC & SSOT Sync (`W4..W5`):** Prunes `13` dead functions and `parallel_contracts.py`, consolidates `nk_common` (`facade_boot`, `win32_mutex`, `api_cache_helpers`, `paths`), splits all submodules `<= 350` LOC (`0` AST violations on `403` files), and updates `855` seals + bilingual manuals.

> *Historical Note:* compared to the legacy `v5.x` model (`5` agents, `16` skills, `15` nodes, `93` tests, `Tetralogy`), `NK Hub Generation` preserves the flat `2-Tier` topology (`11` JIT skills, `6` `GT-14` sub-agents, `10` nodes, `Pentad 4+1`) on `Core ABI 1.0.0-Generation`.

---

## 📦 3. Quick Installation Guide (3 Steps + Workspace + 16 Triggers)

Download **`v5.1.0-Generation`**: **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** and inspect the included [GUIDA_INSTALLAZIONE.md](../nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

### Setup in 3 Easy Steps
1. **Extract the ZIP:** extract `NK_Hub_OneClick_Package.zip` into your main workspace folder (e.g. `Antigravity/`). You get `.agents/`, `NK_Hub/`, `NK Proget/Locale/` (`NK_External_Projects/` compat), and RO `NK Proget/Online/`.
2. **Run the Automated Installer:** open a terminal inside `NK_Hub/` and run your OS installer.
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
   *(Configures one of the `7` supported profiles — `generation` default, `carbon` fallback, `neon`, `pro`, `flash`, `argon`, `standard` — installs [`requirements.txt`](../nk_docs_and_setup/requirements.txt), syncs `.agents/`, and runs bootstrap, `O(1)` verify, and `--strict-verify`.)*
3. **Open the Workspace & Launch the Engine:** open [`nk_docs_and_setup/Antigravity.code-workspace`](../nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 and type any of the **`16` Startup Triggers**:
   * **Legacy Triggers (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Generation Triggers (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
   * The **10-Node Dashboard (`[0]`..`[9]`)** opens in under `50 ms`.

---

## 🎯 4. Two Ways to Experience It, 6 Core Pillars & Real `Mode A` Pipeline

`NK Hub Generation` (`v5.1.0-Generation`) serves non-technical creators with a guided surface while enforcing strict parallel deterministic guarantees for senior engineers.

### 🧑‍💻 4.A For Vibe Coders (Guided and Effortless)

| What You Want to Do | What You Type in Antigravity Chat | What `NK Hub Generation` (`v5.1.0-Generation`) Does Automatically |
| :--- | :--- | :--- |
| **Start the control room** | `"start generation"` or `"avvia generation"` | Validates bootstrap and registry in `112.72 ms` (`< 30 ms` cached) and opens the `[0]..[9]` dashboard. |
| **Build a brand-new app** | *"Create an app to track client deadlines"* | Scaffolds `NK Proget/Locale/` (`NK_External_Projects/` compat), writes `Pentad 4+1`, builds UI in `.staging/lanes/`. |
| **Make a quick tweak (`Mode C`)** | *"Add a green button to export the table to CSV"* | Activates the fast lane (`<= 150` LOC), checks the AST, and stages a safe lane edit. |
| **Research or analyze (`Mode D`)** | *"Analyze bottlenecks in the SQLite cache module"* | Runs the read-only `Mode D` lane with zero writes and zero `2PC` overhead. |
| **Fix a defect (`Mode B`)** | *"Clicking Save triggers a 500 error, fix it"* | Pinpoints the faulty line via `SBFL Ochiai`, patches with `--lane-id` in `.staging/`, and certifies NVMe tests. |

* **Voice dictation friendly:** the built-in voice normalizer (`scripts/vibe_sprint_router.py`) splits glued STT words before routing.
* **Seamless continuity (`NKHandoffEngine v2`):** resumes across sessions in 1 step while protecting concurrent edits (`EXTERNAL_CONCURRENT`).
* **Protected workspace:** user apps live in `NK Proget/Locale/`. `NK Proget/Online/` stays read-only (`nk-gate v4` / `CRIT-01`) and `NK_Hub/` edits use `.staging/lanes/`.

### 🛠️ 4.B For Senior Architects (Engineering Guarantees)

| Standard AI Coding Limitation | Deterministic Solution in `NK Hub Generation` (`v5.1.0-Generation`) |
| :--- | :--- |
| **Collisions across concurrent builders** | **`.staging/lanes/<lane_id>/` + `lane_registry` + `preflight conflicts\|waves`:** disjoint write-sets, `_is_lane_expired` TTL, `verify_hmac=True`, and wave scheduling. |
| **Self-grading & Reward Hacking** | **Dual-Track `Tensor-RSI v3` + `4` `SHA-256` Locks:** `strip_l3_persuasive_narrative` & `AP-12..16` strip bias; `469+2+382+2 = 855` files sealed with `L1` `lock_refreeze`. |
| **I/O corruption & token replay** | **`Commit Train` + `Journal v3` + `Seqlock` + `nonce_store.py`:** `--commit-train` / `--consolidate-sublanes`, `Win32NamedMutex`, per-repo WAL, `ACTIVE.json` gate. |
| **Accidental writes to release mirror** | **`NK Proget/` Isolation (`nk-gate v4`, `ast_alias_guard`, `guard_helpers_v4`, `shell_ast_paths`):** `nk_hook_gate`, `win32_2pc_engine.py`, and scaffolder keep `Online/` read-only. |
| **Drive FS crashes & slow suites** | **`Grid-7` NVMe Pyramid + `nvme_base_cache`:** `--pytest-isolated` on `%TEMP%` (`worker_budget <= 12`) passes `586` tests (`430` fast in `8.06s`, DAST `17.74s`). |

### 🌟 4.C The 6 Engineering Pillars & Measured SLAs

1. **Physical Isolation (`NK Proget/`) & Parallel Lanes (`.staging/lanes/<lane_id>/`):**
   Engine lives in `NK_Hub/`, active apps in `NK Proget/Locale/<Name>/` (`NK_External_Projects/` compat), and protected RO mirror (`nk-gate v4`) in `NK Proget/Online/`. `scripts/tensor_rsi.py --step lane-register|lane-claim|lane-authorize-child|lane-release|lane-list` governs `lane_registry` (`_is_lane_expired`, `verify_hmac=True`) atop the `3-Tier` genome (`Pentad Sovrana 4+1`).
2. **Hardware `GT-14` Boundary, `nk-gate v4` (`ast_alias_guard`, `guard_helpers_v4`) & Epistemic Firewall:**
   [`.agents/plugins.json`](../.agents/plugins.json) mounts [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json). All `6` leaf sub-agents disable `enable_subagent_tools` and `enable_mcp_tools`. `epistemic_firewall_rules.py` enforces `AP-12..16` and `strip_l3_persuasive_narrative` toward `DOM-04`.
3. **DAG Preflight (`conflicts|waves`), Server Leases, Scoped Cache & `NKHandoffEngine v2`:**
   `scripts/preflight_health_check.py conflicts|waves` predicts write collisions and builds parallel waves. `safe_cleanup_dev_servers.py --lease-op` manages server leases, `deterministic_api_cache.py --scope` uses `api_cache_helpers.py` for isolated WAL namespaces, and `auto_heal_pipeline.py --lane-id/--stage-dir` heals inside isolated lanes.
4. **$100\times$ Epistemic Honesty & `SAST-GAMING-D01..D04` Guards:**
   `scripts/ast_guard_validator.py` blocks `PYTEST_CURRENT_TEST` (`D01`), stack frame inspection (`D02`), hardcoded fixtures (`D03`), and test-size branching (`D04`). Scoring grants `+100` for real fixes, `0` for `report-conflict` (`HALT_EPISTEMIC_CONFLICT`), and `-10,000` for test gaming.
5. **Dual-Track `Tensor-RSI v3`, `Commit Train` & `Journal v3` ($\Delta_k = 0, \text{fitness}_q = 100.0, Q_{v2} = 100.0$):**
   `scripts/tensor_rsi.py` and `scripts/rsi_convergence_engine.py` compute `14` `G_hard` gates, `Q_v2(S_k)`, non-vacuous `diff_coverage.py`, Dual-Track `pareto_gate`, `oracle_bridge` (`gt14`/`twin`), HMAC `trsi1` tickets, and Jeffreys `LCB90`:
   $$\Delta_k(p) = \sum_{i=1}^{7} w_i^{(p)} d_{i,k} + 20 E_{\text{PoC},k}$$
   $$+ 12 D_{\text{sem},k} + 100 D_{\text{gam},k} + 25 R_{\text{hal},k}$$
   `win32_2pc_engine.py --commit-train` and `--consolidate-sublanes` promote via `Journal v3` (HMAC-SHA256), `commit_train_store.py` (`Seqlock`), `constants` denylist, `ACTIVE.json`, `nonce_store.py`, and atomic `lock_refreeze` inside `L1`.
6. **Measured Performance & Coverage (`v5.1.0-Generation`, SSOT `quality_baseline.json` Schema `v2`):**
   * **Fast-Stat Bootstrap & `O(1)` Registry:** `nk_session_bootstrap.py` in `112.72 ms` (`< 30 ms` cached `TTL 900s`); `nk_registry_indexer.py --verify` (`37` modules across `5` domains, `_internal/` `<= 350` LOC, `0` Tarjan SCC cycles, unified `nk_common` helpers).
   * **`4` `SHA-256` Anti-Tamper Seals (`469+2+382+2 = 855` files) with `L1` `lock_refreeze`:** [`oracle_lock.json`](../nk_tracking/oracle_lock.json) (`469`), [`oracle_lock_holdout.json`](../nk_tracking/oracle_lock_holdout.json) (`2`), [`governance_lock.json`](../nk_tracking/governance_lock.json) (`382`), and [`tensor_rsi_lock.json`](../nk_tracking/tensor_rsi_lock.json) (`2`).
   * **Permanent Zero-Mock `Grid-7` Suite (`tests/`):** **`586` tests (`586/586 PASS`, `100.0%`, `0` failed, `0` skipped)** across `7` grids (`18` files, `G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contracts, `0` cap violations) with `430` `-m fast` in **`8.06s`**, DAST full **`17.74s`**, and coverage run **`20.7s <= 28.0s`**.
   * **Ratchet Coverage & Static Guards:** **`statement 82.63%`**, **`true_branch 70.22%`**, **`combined 79.08%`** (`threshold_min 81.63% / 69.22% / 78.08%`; CI floor `>= 72.0%` combined / `>= 62.0%` true_branch), `0` `AST`/SAST violations across `403` files.

### 🚀 4.D Real End-to-End `Mode A` Pipeline in `v5.1.0-Generation` (`Pentad 4+1`, `Parallel Lanes` & `Commit Train`)

Here is the exact lifecycle of a new app or major architectural evolution in `Mode A`:
1. **Turn 1 (`Gate L0` & `Mode D` Ideation):** `NK-Orchestrator` compiles the L0 Conceptual Mirror via `vibe_sprint_router.py --meta-prompt-gate`. `NK-Arch-Specifier` (`NK-Ideator`, read-only) executes `SCAMPER` and `STORM` ideation over `DOM-01` `research` payloads.
2. **Turn 2 (`Draft`, `Pentad Sovrana 4+1` & `Preflight`):** `NK-Specifier-Agent` (`NK-System-Architect`) writes `Pentad 4+1` in `.staging/nk_genome/`, defining `8px/HSL` WCAG AAA tokens, `Generative UI`, acyclic Kahn DAGs, and OpenAPI `3.0` / Pydantic v2 contracts. `preflight_health_check.py conflicts|waves` schedules parallel waves.
3. **Turns 3 & 4 (`Attack Swarm` & `1:1` Alignment):** `NK-RSI-Auditor` and `NK-Security-DAST-Auditor` (shielded by `strip_l3_persuasive_narrative`) verify `1:1` `Pentad 4+1` alignment, DAG acyclicity ($C_k = 0$), and freeze tests via `oracle-lock freeze`.
4. **Turn 5 (`Lane Build` & `.staging/lanes/<lane_id>/`):** `tensor_rsi.py --step lane-register|lane-claim|lane-authorize-child` allocates isolated lanes. `NK-Builder-Agent` builds inside `.staging/lanes/<lane_id>/` (`NK Proget/Locale/`) and runs `auto_heal_pipeline.py --lane-id/--stage-dir`, `builder_mutation_gate.py` (`value_matrix` `t_mut0` post-pool), and `--pytest-isolated`.
5. **`Dual-Execution` Audit, `Commit Train` (`Journal v3`) & `Handoff V2`:** `DOM-01` runs `ast_guard_validator.py`, sharded `dast_sandbox_runner.py`, `browser` E2E, and `--emit-gt14-bundle --with-dast`. Once `G_hard == 1`, $\Delta_k = 0$, $\text{fitness}_q = 100.0$, and $Q_{v2} = 100.0$, `win32_2pc_engine.py --commit-train` / `--consolidate-sublanes` promotes via `Journal v3` (`Seqlock`) with atomic `L1` `lock_refreeze`. `NK-Scribe-Agent` updates `repo_map.md`, `PATCH_NOTES.md`, `3-Tier` RRF memory, and serializes `NKHandoffEngine v2`.

---

## 🔬 5. Complete Technical Reference

```mermaid
flowchart LR
    U["User Prompt (Text / Voice)"] --> HG["Plugin nk-gate v4 (python -S -B -u)"]
    HG --> R["NK-Orchestrator + O(1) Router"]
    R -->|"Mode D (Read-Only)"| RO["NK-Arch-Specifier + Discovery"]
    R -->|"Mode C <= 150 LOC"| FB["Fast-Bypass .staging/lanes/ + Vibe-Check"]
    R -->|"Mode A / B"| SW["6 GT-14 Sub-Agents + 11 JIT Skills + preflight conflicts/waves"]
    SW --> AU["6-Gate Dual-Execution + 4 SHA-256 Locks"]
    AU --> TR["Dual-Track Tensor-RSI v3 (lane_registry + ACTIVE.json + trsi1 HMAC)"]
    FB --> TPC["Commit Train 2PC + Journal v3 + Seqlock + lock_refreeze (Delta_k = 0, fitness_q = 100.0, Q_v2 = 100.0)"]
    TR --> TPC
    TPC --> SCR["NK-Scribe-Agent (NKHandoffEngine v2 + 3-Tier Memory)"]
```

### 5.1 The `4` Automatic Operating Modes (`scripts/vibe_sprint_router.py`)

| Mode | Trigger Condition | Execution Lane | Verification Gates |
| :--- | :--- | :--- | :--- |
| **`Mode D` (Discovery & Audit)** | Questions, audits, benchmarks, research | Read-only `Single-Gate` (`NK-Arch-Specifier` / Auditors) | `O(1)` Lookup (`< 1.0 ms`) + `DOM-01` payloads |
| **`Mode C` (Vibe-Sprint Fast Lane)** | Small edits (`<= 150` LOC, `max_depth <= 1`) | Fast-Bypass or `NK-Builder-Agent` in `.staging/lanes/` | AST Guard (`D01..D04`) + `--vibe-check` |
| **`Mode B` (Bugfix & Refactor)** | Targeted bugfix or multi-file refactor | `NK-Builder-Agent` (`--lane-id`) + `Dual-Execution` Audit | `4` `oracle-lock` + `SBFL Ochiai` (`< 80` tok) |
| **`Mode A` (Full-Stack Project)** | New external app or major evolution | Parallel `6`-Agent `GT-14` Swarm (`conflicts\|waves`) | `Pentad 4+1`, 5-Turn FSM, `Commit Train`, `Journal v3` |

### 5.2 The `6` Native Sub-Agents (`.agents/agents/*/agent.md` + `nk-gate v4` Plugin)

All `6` leaf sub-agents run in a flat `2-Tier` topology with `enable_subagent_tools: false` and `enable_mcp_tools: false` (`RULE-01` / `CRIT-01`). Only `DOM-01 Orchestrator-Direct` invokes built-in `research`, `browser` (`chrome-devtools-mcp`), and `image-generator`, writing payloads into `nk_diagnostics/` for read-only inspection.

| Native Sub-Agent | Domain | Permissions (`GT-14`) | Exact Role & Write Perimeter |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`**, `mcp: false` | L0 ideation (`NK-Ideator`), `SCAMPER` analysis, `Mode D` discovery, and deep analysis of `DOM-01` payloads (does NOT write DAG/OpenAPI). |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true`, `mcp: false` | Systemic UX/UI (`8px`/HSL WCAG AAA, `Generative UI`), acyclic Kahn DAGs, OpenAPI `3.0` / Pydantic v2, and `Pentad Sovrana 4+1` in `.staging/nk_genome/`. |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true`, `mcp: false` | Async Python / SQLite WAL backends, React/Next.js/Tailwind frontends, and Playbook forging inside `.staging/` or `.staging/lanes/<lane_id>/`. |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | `SAST L1/L2/L3` audits, sharded DAST sandbox stress analysis, Browser E2E telemetry (`DOM-01` / `chrome-devtools-mcp`), and `SBFL Ochiai` RCA. |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Read-only critic for `6` `CRV` Gates, Turn 4 `1:1` alignment, Kahn DAG integrity, Dual-Track `diff/global`, and `q_v2 >= 100.0`. |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true`, `mcp: false` | SSOT synchronization in `.staging/`, `Pentad 4+1`, AST `repo_map.md`, `PATCH_NOTES.md`, `NKHandoffEngine v2`, and 3-Tier `RRF` memory. |

### 5.3 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skill Playbooks (`.agents/skills/NK-*/SKILL.md`)

| Node | Skill Playbook | Domain | Assigned Sub-Agent | Procedural Responsibility |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Governs `2-Tier` routing, `5`-turn FSM, `lane_registry`, `Dual-Execution`, `Tensor-RSI v3`, and `Commit Train` `2PC`. |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | Drives L0 ideation (`idea_canvas.md`), `SCAMPER`, `STORM`, and `Mode D` discovery. |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | Designs `Pentad Sovrana 4+1`, `8px/HSL` UI, `Generative UI`, Kahn DAGs, and OpenAPI `3.0`. |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Authors and updates `SKILL.md` and `agent.md` in ASD-STE100 standard. |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Builds async Python backends, strict Pydantic v2, SQLite WAL, and `Fast-Healing` in `.staging/`. |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Builds Full-Stack UIs (`TypeScript`, `React`, `Next.js`, `Tailwind`) and surgical refactors. |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Audits `SAST L1/L2/L3`, `D01..D04` gaming vectors, and CLI `CoVe` flags. |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | Evaluates `6` CRV Gates, Turn 4 `1:1` alignment, Kahn DAGs, and `SHA-256` integrity. |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Audits DAST Windows sandbox reports and `DOM-01` Browser E2E telemetry. |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Pinpoints root causes via `SBFL Ochiai` (`< 80` tok) and filters false bug reports. |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Syncs `3-Tier` Genome, JSON shards, `repo_map.md`, `PATCH_NOTES.md`, `Handoff V2`, and `RRF` memory. |

### 5.4 `scripts/` Architecture (`37` Modules across `5` Domains) & `Grid-7` Suite (`7` Grids, `18` Files)

The registry [`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indexes **`37` modules** (`31` CLI facades + `6` Pydantic v2 `L0` schemas) across `5` domains, using `facade_boot.init_nk_facade` and acyclic `scripts/_internal/` submodules (`<= 350` LOC, `0` Tarjan SCC cycles):

1. **`DOM-01` (Governance, Routing, Hooks & `Commit Train 2PC` — `8` scripts + `5` `L0` schemas):** `nk_session_bootstrap.py`, `nk_registry_indexer.py`, `vibe_sprint_router.py`, `nk_hook_gate.py` (`target_classifier`, `ast_inline_guard`, `shell_ast_paths`, `mcp_classifier`, `integrity_anchor_sync`), `nk_acs_fastguard.py`, `win32_2pc_engine.py` (`Seqlock`, `lock_refreeze`, `sublane_consolidator`), `preflight_health_check.py`, `tensor_rsi.py` (Dual-Track); `L0` schemas: `schemas/dual_ledgers.py`, `schemas/dual_ledgers_models.py`, `schemas/nk_catalog_contracts.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py`.
2. **`DOM-02` (Ideation, AST & Scaffolding — `3` scripts):** `ast_repo_mapper.py`, `env_capability_probe.py`, `external_project_scaffolder.py` (isolates apps in `NK Proget/Locale/`, `NK_External_Projects/` compat, blocks `NK Proget/Online/`).
3. **`DOM-03` (Build, Fast-Healing, Leases, `Grid-7` & NVMe Runner — `9` scripts):** `auto_heal_pipeline.py`, `builder_mutation_gate.py` (`value_matrix` `t_mut0` post-pool), `healing_snapshot_rollback.py`, `platform_runner.py` (`nvme_base_cache`, `worker_budget <= 12`), `safe_cleanup_dev_servers.py`, `deterministic_api_cache.py` (`api_cache_helpers`), `async_heartbeat_signaler.py`, `test_grid_selector.py`, `test_grid_gardener.py`.
4. **`DOM-04` (Security, Sandbox & RSI Convergence — `6` scripts):** `ast_guard_validator.py` (`0` violations across `403` files), `dast_sandbox_runner.py` (sharded), `oracle_evaluator_l3.py`, `sbfl_pytest_bridge.py`, `rsi_convergence_engine.py` (`diff_coverage.py`, `q_v2 >= 100.0`), `nk_transcript_tools.py`.
5. **`DOM-05` (3-Tier Memory, Handoff V2 & Baseline — `5` scripts + `1` `L0` schema):** `memory_3tier_engine.py`, `quality_baseline_manager.py`, `nk_context_sentry.py`, `nk_compliance_checker.py`, `nk_session_handoff.py`; `L0` schema: `schemas/handoff_contracts.py` (`NKHandoffManifestV1`, `NKHandoffEnvelopeV2`).
6. **Permanent `Grid-7` Suite (`7` grids, `18` files, `586` tests) & `4` `SHA-256` Locks:** [`nk_tracking/quality_baseline.json`](../nk_tracking/quality_baseline.json) records `586/586 PASS` (`100.0%`). `-m fast` runs `430` tests in `8.06s`, DAST full in `17.74s`, and coverage run in `20.7s <= 28.0s`. Grids (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`) cover `70/70` contracts at `82.63% / 70.22% / 79.08%`. CI enforces `tier 1 <= 45.0s`, `tier 1+2 <= 120.0s`, `>= 72.0%` Combined, and `>= 62.0%` Branch in [`.github/workflows/ci.yml`](workflows/ci.yml).

---

## 📋 6. Patch Notes: Evolution from `v1.0.0-Generation` to `v5.1.0-Generation`

Reverse chronological summary of certified milestones in [`nk_genome/PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md):

* **`v5.1.0-Generation` (`NK-GEN-5.1.0-STRESS-HARDENING`, `2026-11-28`):** completes Waves `W0..W5` across `P0` security (`nk_hook_gate`, `win32_2pc_engine` `Seqlock`, `dast_sandbox_runner`), TTL/resource leaks (`_is_lane_expired`, `verify_hmac=True`, `worker_budget <= 12`, `value_matrix`), Dual-Track RSI (`diff_coverage.py`, `q_v2 >= 100.0`, bootstrap `112.72ms`), `Grid-7` performance (`nvme_base_cache`, sharded DAST `17.74s`, `586` tests, `430` fast in `8.06s`, cov `20.7s`, `82.63% / 70.22% / 79.08%`), `<= 350` LOC split (`13` dead funcs & `parallel_contracts` pruned, `0` AST violations on `403` files), and `855` sealed files (`469+2+382+2`).
* **`v5.0.1-Generation` (`NK-GEN-5.0.1-OPT-MERGED`, `2026-11-27`):** completes `5/5` mutation hardening (`quality_diff_checker.py`, `profiles.py`, `value_matrix.py`, `grid_tia.py`, `pytest_parallel.py`) and expands `L1` tests (`138 -> 161`, `67.72% / 50.82% / 62.86%`).
* **`NK-GEN-4.1.6-POST-V4-HARDENING` (`2026-11-26`):** adds `ast_alias_guard.py` (`-S`), hardens `14` post-V4 modules, and certifies `138/138 PASS` (`14.88s`, `65.83% / 48.46% / 60.84%`).
* **`NK-GEN-5.0.0-GRID7` (`2026-11-26`):** rebuilds `tests/` via `3` `Win32 2PC` batches onto `7` `Grid-7` suites (`18` files, `70/70` contracts, `4` NVMe workers) retiring `51` legacy test files.
* **`v4.1.0-Generation` (`NK-GEN-4.1`, `NK-Parallel Sovereign v4`, `2026-11-25..26`):** activates isolated `.staging/lanes/<lane_id>/` + `lane_registry`, `Commit Train` over `Journal v3`, atomic `L1` `lock_refreeze`, `preflight conflicts|waves`, and `nk-gate v4` (`guard_helpers_v4`).
* **`v3.0.2-Generation` (`NK-GEN-3.0.2-FORENSIC-HARDENING-CLEAN`, `2026-11-24`):** `Wave 0..3` forensic hardening on `Tensor-RSI`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, JUnit XML wall-time, NVMe sharding (`385/385`), `18`-file orphan pruning, and post-compaction `2PC_ATOMIC_PROMOTION` precedence.
* **`v3.0.1` (`NK-GEN-3.0.1-PROGET-MIGRATION`, `2026-11-24`):** read-only lock on `NK Proget/Online/` (`CRIT-01`), `.staging/` support in `NK Proget/Locale/`, and `526/526 PASS` across `4` external apps.
* **`v3.0.0` (`NK-GEN-3.0.0-TENSOR-CORE`, `2026-11-24`):** `Tensor-RSI v3` (`trsi1` HMAC, `ParetoGate`, `CladeBandit K=4`), `nonce_store.py` anti-replay, `ACTIVE.json` gate, `4th` lock `tensor_rsi_lock.json`, and `strip_l3_persuasive_narrative`.
* **`v2.1.0` (`NK-GEN-2.1.0-W6`, `2026-11-23`):** `Wave 5` modular refactor (`23` files `<= 350` LOC, `0` SCC cycles), `--audit-full-module` at `97.22%`, and `4` `@pytest.mark.fast` suites.
* **`v2.0.0 W0..W3` (`NK-GEN-2.0.0-W0`..`W3`, `2026-11-22..23`):** `RSI v2` engine (`Q_v2`, `14` `G_hard` gates, `-10,000` gaming), `fast`/`integration`/`stress` pyramid, Schema `v2` `14` metrics, `3` `SHA-256` locks, and `4` Anti-Bias guards.
* **`v1.3.0..1.3.1` (`NK-GEN-1.3.0-EXTERNAL-AUDIT-RSI-PURGE`, `NK-GEN-1.3.1-P2-HARDENING`, `2026-11-22`):** CLI debloat (`39 -> 33` scripts `<= 400` LOC), `GT-14` `P1-A..E` fixes, fail-closed DAST, `NVMe` holdout isolation, and latency halved.
* **`v1.2.0` (`NK-GEN-1.2.0-BUILDER-RSI-EVOLUTION`, `2026-11-22`):** `DOM-03` upgrade with `--diagnose-slice` `Ochiai`, `REFACTOR_EQUIVALENT`, `quality_diff_checker`, `frontend_static_checker`, and `builder_mutation_gate` (`100.0%` killed).
* **`v1.1.0..1.1.1` + Stress `S0..S7` (`2026-11-19..20`):** `NKHandoffEngine v2` (`PASSIVE_STANDBY`/`ACTIVE_CONTINUATION`, `2-CID`, `EXTERNAL_CONCURRENT`, Epistemic Firewall `AP-14..16`, `35`-key whitelist) and federated `S0..S7` certification (`487/487`, `274.61 RPS`, Browser E2E `0` errors).
* **`v1.0.1..1.0.3` (`NK-GEN-1.0.1-RSI`..`1.0.3-RSI`, `2026-11-18`):** `HookGateV2` hardening, sibling NVMe isolation (`overlay_siblings=False`), explicit SAST path resolution, and `gt14_probes.py --strict-verify` guard.
* **`v1.0.0-Generation` (`NK-GEN-1.0.0`, `2026-11-17`):** inaugural `Core ABI 1.0.0-Generation` release (`11` JIT skills, `6` `GT-14` sub-agents, `10` nodes, `16` triggers, `--pytest-isolated`, `Win32 2PC`, `oracle_lock.json`).

---
*NK Hub Generation (`v5.1.0-Generation`) | Milestone `NK-GEN-5.1.0-STRESS-HARDENING` (`Grid-7`) | Core ABI `1.0.0-Generation` | Baseline [`quality_baseline.json`](../nk_tracking/quality_baseline.json) Zero-Mock | $\Delta_k = 0, \text{fitness}_q = 100.0, Q_{v2} = 100.0$*
