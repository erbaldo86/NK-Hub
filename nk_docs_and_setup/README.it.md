# NK Hub
### Sviluppo assistito in Google Antigravity 2.0 con regia L0, corsie isolate e verifiche reali

![Release](https://img.shields.io/badge/Release-NK_Hub-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--HUB--1.1.3--CI--CROSS--OS--PARITY-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-938%2F938_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigazione:** **[Italiano (Attivo)](README.it.md)** · **[English](README.md)** · [Come Funziona](#quick-start-it) · [Esempio Pratico (L0)](#example-it) · [Perché Usarlo](#why-it) · [Setup in 3 Passi](#setup-it) · [Approfondimento Tecnico](#deep-dive-it) · [Guida ZIP](GUIDA_INSTALLAZIONE.md) · [Mappa](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)

Scrivere un primo script o una prima pagina con un assistente IA riesce quasi sempre al volo. I guai arrivano dopo: istruzioni dimenticate da una chat all'altra, modifiche scritte direttamente sui sorgenti già funzionanti e verifiche ammorbidite pur di chiudere la sessione. **NK Hub** organizza Google Antigravity 2.0 attorno a una regia iniziale (**L0**), corsie di lavoro isolate e revisori indipendenti che controllano il codice prima del salvataggio finale.

> [!NOTE]
> **Per chi nasce NK Hub:** questo ambiente non è pensato per il veterano di Antigravity che preferisce scrivere regole, hook e pipeline su misura per ogni singolo repository. È pensato per chi vuole lavorare con Antigravity ottenendo ordine, sicurezza e risultati solidi anche senza un profilo da senior architect e senza dover progettare da zero tutto l'apparato di controllo.

> [!TIP]
> **Due livelli di lettura:** la prima parte spiega in parole piane come lavorano **L0** e l'ambiente, con un esempio concreto e i motivi per adottarlo. L'[Approfondimento Tecnico](#deep-dive-it) entra invece in profili, lock crittografici, macchine a stati e metriche.

---

<a id="quick-start-it"></a>
## 1. Come Funziona (Spiegazione Rapida)

Sul disco l'ambiente separa il proprio motore dai tuoi programmi con una struttura minima:

```text
<workspace>/
├── NK_Hub/             -> Motore, regole, controlli automatici e memoria operativa
├── Workspace/Locale/   -> I tuoi progetti attivi (web app, backend, utilità)
└── Workspace/Online/   -> Copie di riferimento in sola lettura
```

Il punto chiave avviene però **prima di toccare qualsiasi file**. Ogni richiesta entra attraverso **L0** (il livello con *Specchio Concettuale* e smistamento automatico): L0 ripulisce frasi imprecise o dettate a voce, stima portata e rischio dell'intervento, abbina gli specialisti e gli strumenti necessari e ti presenta un riepilogo chiaro su cui dare conferma.

Dal tuo sì in poi, **L0 coordina l'esecuzione in autonomia** scegliendo la corsia adatta (lettura rapida, modifica locale ridotta o costruzione completa). Il lavoro si svolge in un'area isolata dove nascono sia il codice sia verifiche reali sul suo comportamento; infine un controllo in sola lettura accerta che non ci siano test finti o sviste elementari prima di aggiornare il progetto vero e registrare le decisioni per le sessioni successive.

---

<a id="example-it"></a>
## 2. Esempio Pratico: Come L0 Orchestra un Progetto da Zero

Apri il workspace e scrivi in chat (o detti al microfono) una richiesta informale:

> *"Fammi una web app per preparare i preventivi dei clienti, salvarli in archivio ed esportarli in PDF."*

Senza una regia a monte, un assistente tipico comincerebbe subito a creare file sparsi, scegliendo librerie sul momento e limitandosi magari a verificare che la schermata iniziale si apra.

In **NK Hub**, la richiesta passa prima da **L0**. Il filtro elimina le ambiguità della frase e capisce che non si tratta di un ritocco veloce, ma di un'applicazione completa con archivio, interfaccia web ed esportazione PDF. Prima ancora di scrivere su disco, L0 ti mostra lo *Specchio Concettuale* con l'obiettivo riformulato, l'elenco degli strumenti da attivare e la destinazione finale (`Workspace/Locale/PreventiviApp`), restando fermo in attesa di una tua conferma.

Appena dai l'ok, non devi impostare comandi né scegliere manualmente quali agenti avviare: L0 orchestra tutta la sequenza. Prima viene definita la struttura dei dati e delle rotte; poi il costruttore genera applicazione e test veri sul salvataggio, sulla validazione degli input e sulla creazione del PDF dentro una corsia temporanea, senza toccare altri progetti né `Workspace/Online/`. A fine costruzione intervengono i revisori in sola lettura per verificare l'autenticità dei test e l'assenza di percorsi rotti o falle banali, promuovendo l'app pronta solo a verifica superata. Le scelte tecniche restano salvate in locale, così il giorno dopo potrai chiedere *"aggiungi l'invio via email"* e L0 ripartirà da quel contesto verificato.

---

<a id="why-it"></a>
## 3. Perché Scegliere NK Hub

Quando lavori con un assistente IA su un progetto reale, di solito finisci per fare insieme il lavoro di project manager, revisore e prompt engineer: devi ricordare le regole in ogni messaggio, scegliere quali strumenti far usare e controllare che una modifica nuova non rompa ciò che funzionava ieri.

NK Hub sposta questo carico nell'ambiente locale. Grazie a **L0 e all'orchestrazione automatica**, descrivi il risultato che vuoi ottenere e l'ambiente seleziona flusso, specialisti e verifiche al posto tuo, lasciandoti comunque tra le mani software standard (`Python`, `Next.js/TypeScript`, repository Git ordinari) leggibile ed esportabile ovunque.

| Senza Protezioni Strutturate | Con NK Hub (`1.1.3`) | Vantaggio Concreto |
| :--- | :--- | :--- |
| Devi sapere tu quali prompt, agenti e controlli attivare ogni volta | **Regia `L0` + orchestrazione automatica** di corsie, specialisti e verifiche | Qualità ingegneristica costante anche senza configurare pipeline a mano |
| L'assistente parte subito interpretando richieste vaghe o parlate | *Specchio Concettuale* iniziale con conferma chiara prima di scrivere | Niente lavoro sprecato nella direzione sbagliata |
| Motore, bozze e codice buono finiscono mescolati insieme | Separazione pulita tra `NK_Hub/`, `Workspace/Locale/` e `Workspace/Online/` | Ordine duraturo anche gestendo più applicazioni in parallelo |
| Modifiche scritte direttamente sui sorgenti che funzionano | Sviluppo isolato in `.staging/lanes/` con passaggio finale atomico | Il progetto sano non rischia fino al superamento delle prove |
| Chi ha scritto il codice valida anche la propria consegna | Controllo finale affidato a revisori in sola lettura | Bug logici, errori di percorso e falle individuati prima del rilascio |
| Rischio di test finti o controlli saltati per chiudere in fretta | Guardie automatiche contro scorciatoie e test simulati | Risultato verificato prima di consegnare o pubblicare |
| Chat lunghe che fanno dimenticare vincoli e decisioni prese | Registro locale delle scelte e ripresa guidata dopo la compressione | Continuità reale su progetti articolati e in più sessioni |

---

<a id="setup-it"></a>
## 4. Installazione in 3 Passi

1. **Scompatta [`NK_Hub_OneClick_Package.zip`](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** nella cartella `<workspace>/` desiderata (vedi [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Avvia lo script di configurazione** da terminale dentro `NK_Hub/`: `.\nk_docs_and_setup\install.ps1` (Windows) oppure `bash ./nk_docs_and_setup/install.sh` (Linux/macOS).
3. **Apri [`Antigravity.code-workspace`](Antigravity.code-workspace)** in Google Antigravity 2.0 e digita **`"avvia nk hub"`** (oppure **`"avvia generation"`**).

---

<a id="deep-dive-it"></a>
## 5. Approfondimento Tecnico (Architettura Interna)

```mermaid
flowchart LR
    U["Richiesta Utente"] --> HG["Hook Engine nk-gate (python -I -S -B -u)"]
    HG --> R["L0 vibe_sprint_router (R0..R4) + NK-Orchestrator"]
    R -->|"R0 / DIRECT_RO"| RO["NK-Specifier-Agent / NK-RSI-Auditor RO"]
    R -->|"R1 / FAST_LOCAL"| FB["Corsia Isolata .staging/lanes/ (<= 250 LOC)"]
    R -->|"R2..R4 / ORCHESTRATED"| SW["4 Agenti Single-SSOT + 6 Skill Canoniche"]
    SW --> AU["Layer-1 Lean Kernel v4.2 + Layer-2 Blind Panel + 3 Lock + EX-06"]
    FB --> TPC["Win32 2PC Commit Train + TokenBroker (6/9 prove)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + ADR-0001..0039 + PAUSED_COMPACT)"]
```

### 5.1 Autonomia `S-OMEGA v2.0`, TCB `nk-gate` e Sigillo `EX-06`

* **Classificatore `4-Tier` (`tier_classifier.py`):** [`tier_classifier.py`](../scripts/_internal/win32_2pc_engine/tier_classifier.py) instrada i percorsi in staging tra `TIER_A`, `TIER_B` (`6` prove MCP), `TIER_C` (`9` prove, closure AST transitiva sotto grant `TIER_ALL`) e `TIER_REDLINE` bloccato (`.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, mirror Online in sola lettura).
* **Hook Engine Isolato (`python -I -S -B -u`):** [`nk_hook_gate.py`](../scripts/nk_hook_gate.py) esegue [`hooks.json`](../.agents/plugins/nk-gate/hooks.json) in interprete isolato con fast-path RO `<80ms` su `NK_Hub/`, regole `L0`, protezione `D4` su `EX-06`/`~/.gemini/`, `TURBO_GIT_DENIED` su shell `git push` e loopback browser HMAC `600s`.
* **MCP Sovrano (`9` Tool) & `Win32 2PC`:** [`nk_sovereign_mcp.py`](../scripts/nk_sovereign_mcp.py) (`_VerifiedSourceLoader` in RAM, sigillo `EX-06` `gov-seal-v1`) espone `9` tool inclusa `nk_git_push` RepoRole-aware con secret hygiene. [`win32_2pc_engine.py`](../scripts/win32_2pc_engine.py) gestisce swap atomico sotto `Win32NamedMutex`, CAS Commit Train Seqlock e `lock_refreeze` su [`oracle_lock.json`](../nk_tracking/oracle_lock.json), [`oracle_lock_holdout.json`](../nk_tracking/oracle_lock_holdout.json) e [`governance_lock.json`](../nk_tracking/governance_lock.json).

### 5.2 Routing L0 `vibe_sprint_router.py`, `3-Lane` e Regimi `R0..R4`

| Modalità / Lane / Regime | Caso d'Uso | Corsia Operativa | Garanzie e Gate Attivi |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Domande, analisi e audit sola lettura | Accesso RO `<80ms` | Lookup `O(1)` Genoma, `ADR_NONE`, zero mutazioni |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Interventi chirurgici `<= 250` LOC | `.staging/lanes/<lane_id>/` | `ast_guard_validator --quality-diff`, `--vibe-check`, `2PC` |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Fix o refactor multi-file | `NK-Builder-Agent` con lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, `3` lock `SHA-256` |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Sviluppi strutturati (`/swarm` o `/teamwork`) | `4` Agenti `Single-SSOT` + lane | `Pentad 4+1`, `Blind Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 5.3 Sub-Agenti `Single-SSOT` (`GT-14`) e Dashboard a `5` Nodi

Tutti i `4` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`; soltanto `DOM-01` invoca `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Nodo / Dominio | Playbook Skill | Sub-Agente | Permessi (`GT-14`) | Compito Principale |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | Orchestratore MCP | Routing `2-Tier`, `3-Lane`, `R0..R4`, FSM `Tensor-RSI`, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, DAG Kahn, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Python async, SQLite WAL, UI Next.js, Refactor, Forge in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | Audit `SAST L1..L3`, AppSec, sandbox DAST, `SBFL Ochiai`, Blind Panel |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` Gate `CRV 6.0`, `1:1`, `3` lock `SHA-256` & `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | Genoma `3-Tier`, [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md), `Handoff V2`, memoria `RRF` |

### 5.4 Inventario `scripts/`, Certificazione `Grid-7` (`938/938`) e `SSOT`

* **Inventario (`19` script indicizzati, `204` `.py <= 600` LOC):** `16` facciate CLI (`adr_engine.py`, `ast_guard_validator.py`, `builder_mutation_gate.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_hook_gate.py`, `nk_session_bootstrap.py`, `nk_session_handoff.py`, `nk_sovereign_mcp.py`, `nk_transcript_tools.py`, `platform_runner.py`, `quality_baseline_manager.py`, `rsi_convergence_engine.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`), `_boot.py` e `2` schemi `L0` in [`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) (`0` cicli Tarjan).
* **Certificazione `Grid-7` Schema `v4.2` (`938/938` test su `57` `.py`):** `857` fast + `81` integration su floor `>= 874` in [`quality_baseline.json`](../nk_tracking/quality_baseline.json), `95/95` contratti, `7/7` cap `T2`, `17.76s` fast / `26.92s` non-cov / `31.04s` cov `<= 60.0s`, `93.44%` stmt, `87.60%` branch, `91.75%` comb, `monkeypatch_density 0.4984 <= 0.50`, `builder_mutation_gate.py` `8/8`, `canary_holdout 6/6`, `q_v2 = 100.0` (`CERTIFIED_PASS`), `ADR-0001..ADR-0039` in [`DECISIONS.md`](../DECISIONS.md) e CI `4/4` verde (`0` errori, `0` warning) in [ci.yml](../.github/workflows/ci.yml).
* **Regole SSOT:** [`.agents/AGENTS.md`](../.agents/AGENTS.md), [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md), [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md) e profili `generation` (`1.200` tok) / `standard` (`350` tok) in [`tensor_rsi_v3.json`](../nk_genome/configs/tensor_rsi/tensor_rsi_v3.json).

---
*NK Hub | Milestone `NK-HUB-1.1.3-CI-CROSS-OS-PARITY` | Core ABI `1.0.0-Generation` | `ADR-0001..ADR-0039`*
