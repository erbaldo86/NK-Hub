<a id="italian-version"></a>
# NK Hub
### Sviluppo assistito in Google Antigravity 2.0 con regia L0, corsie isolate e verifiche reali

![Release](https://img.shields.io/badge/Release-NK_Hub-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--HUB--1.1.3--CI--CROSS--OS--PARITY-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-938%2F938_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigazione:** [Come Funziona](#quick-start-it) · [Esempio Pratico (L0)](#example-it) · [Perché Usarlo](#why-it) · [Setup in 3 Passi](#setup-it) · [Approfondimento Tecnico](#deep-dive-it) · [English Version](#english-version)  
> **Documentazione:** [Guida Installazione](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Mappa Libreria](nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](nk_genome/PATCH_NOTES.md) · [Decisioni (ADR)](DECISIONS.md)
>
> **DOWNLOAD DIRETTO (`NK Hub 1.1.3`, Core ABI `1.0.0-Generation`):**  
> **[Scarica NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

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

Scarica **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** e consulta la [Guida all'Installazione](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) per i dettagli su Windows, Linux o macOS.

1. **Scompatta lo ZIP** nella cartella radice scelta come `<workspace>/` per ottenere `.agents/`, `NK_Hub/` e l'area dedicata ai progetti locali.
2. **Avvia lo script di configurazione** da terminale dentro `NK_Hub/`:
   ```powershell
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Installa le dipendenze in [`requirements.txt`](nk_docs_and_setup/requirements.txt), attiva il profilo `generation` preservando `standard`, genera le chiavi locali, allinea `.agents/` ed esegue il preflight iniziale.)*
3. **Apri [`Antigravity.code-workspace`](nk_docs_and_setup/Antigravity.code-workspace)** in Google Antigravity 2.0 e scrivi **`"avvia nk hub"`** (oppure **`"avvia generation"`**).

<details>
<summary>Tutti i 16 trigger di avvio e alias riconosciuti (8 Generation + 8 Legacy)</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8` + alias rapidi):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"` (e gli alias brevi `nk hub`, `nk_hub`, `nkab`).

</details>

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

* **Classificatore `4-Tier` (`tier_classifier.py`):** ogni file in staging viene instradato in [`tier_classifier.py`](scripts/_internal/win32_2pc_engine/tier_classifier.py) tra `TIER_A` (documentazione e tracking ammesso), `TIER_B` (moduli/test con `6` prove MCP), `TIER_C` (kernel `scripts/`, `.agents/`, `nk_genome/configs/`, file nella chiusura AST transitiva dei verificatori, gestito in autonomia con `9` prove sotto grant `TIER_ALL`) e `TIER_REDLINE` bloccato (`.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, mirror Online in sola lettura).
* **Hook Engine Isolato (`python -I -S -B -u`):** [`nk_hook_gate.py`](scripts/nk_hook_gate.py) esegue [`hooks.json`](.agents/plugins/nk-gate/hooks.json) in interprete isolato (`-I -S -B -u`). Include fast-path RO `<80ms` su `NK_Hub/`, regole `PreInvocation` `Mode D` Q&A e gate `L0`, blocco `D4` su segreti/holdout/`~/.gemini/` fuori allowlist, `TURBO_GIT_DENIED` su `git push` diretto e sandbox loopback browser HMAC a `600s`.
* **MCP Sovrano (`9` Tool) & `Win32 2PC`:** [`nk_sovereign_mcp.py`](scripts/nk_sovereign_mcp.py) carica il codice in RAM tramite `_VerifiedSourceLoader` (anti-TOCTOU, blocco `.pyc`), verifica il sigillo off-repo EX-06 `gov-seal-v1` ed espone `9` tool: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe` e `nk_git_push` (RepoRole-aware, scansione segreti sui diff, rate-limit circuit breaker e blocco `--force` su `main`). [`win32_2pc_engine.py`](scripts/win32_2pc_engine.py) protegge lo swap atomico con `Win32NamedMutex`, CAS su `expected_head_seq` e `lock_refreeze` su [`oracle_lock.json`](nk_tracking/oracle_lock.json), [`oracle_lock_holdout.json`](nk_tracking/oracle_lock_holdout.json) e [`governance_lock.json`](nk_tracking/governance_lock.json).
* **Guardie Anti-Goodhart, AppSec Onesto & Profili:** [`ast_guard_validator.py`](scripts/ast_guard_validator.py) e [`nk_appsec_doctor.py`](scripts/nk_appsec_doctor.py) impongono il tetto `<= 600` LOC e `0` cicli Tarjan sui sorgenti, bloccano helper mega-test (`QD-TEST-HELPER-MAX-LOC=50`) e wrapper di assert, ed emettono verdetti tri-stato onesti (`PASS` / `UNVERIFIED` / `TOOL_MISSING` / `FAIL`). I profili in [`tensor_rsi_v3.json`](nk_genome/configs/tensor_rsi/tensor_rsi_v3.json) usano budget Tier-1 da `1.200` token (`CARBON_GEN`/`generation`) e `350` token (`STANDARD`/`FLASH`).

### 5.2 Routing L0 `vibe_sprint_router.py`, `3-Lane` e Regimi `R0..R4`

| Modalità / Lane / Regime | Caso d'Uso | Corsia Operativa | Garanzie e Gate Attivi |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Domande, analisi e audit sola lettura | Accesso RO `<80ms` | Lookup `O(1)` Genoma, `ADR_NONE`, zero mutazioni |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Interventi chirurgici `<= 250` LOC | `.staging/lanes/<lane_id>/` | `ast_guard_validator --quality-diff`, `--vibe-check`, `2PC` diretto |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Fix o refactor multi-file | `NK-Builder-Agent` con lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, triplo lock `SHA-256` |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Sviluppi strutturati (`/swarm` o `/teamwork`) | `4` Agenti `Single-SSOT` + lane | `Pentad 4+1`, `Blind Verifier Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 5.3 Sub-Agenti `Single-SSOT` (`GT-14`) e Dashboard a `5` Nodi

Tutti i `4` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`; soltanto `DOM-01` invoca `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Nodo / Dominio | Playbook Skill | Sub-Agente | Permessi (`GT-14`) | Compito Principale |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | Orchestratore MCP | Routing `2-Tier`, `3-Lane`, `R0..R4`, FSM `Tensor-RSI`, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, UX/UI (`8px/HSL`), DAG Kahn, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Python async, SQLite WAL, UI Next.js, Refactor, Forge in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | Audit `SAST L1..L3`, AppSec, sandbox DAST, `SBFL Ochiai`, Blind Panel |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` Gate `CRV 6.0`, parità `1:1`, `3` lock `SHA-256` & `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | Genoma `3-Tier`, [`PATCH_NOTES.md`](nk_genome/PATCH_NOTES.md), `Handoff V2`, memoria `RRF` |

### 5.4 Inventario `scripts/`, Certificazione `Grid-7` (`938/938`) e `ADR-0001..ADR-0039`

[`nk_registry_manifest.json`](nk_genome/nk_registry_manifest.json) indicizza **`19` script** (`16` facciate CLI + `_boot.py` + `2` schemi `L0`, per `18` top-level in `scripts/` con `__init__.py`) poggiati su `_internal/*` per **`204` moduli `.py`** (`<= 600` LOC, `0` cicli Tarjan):

| Dominio | Facciate CLI e Moduli di Controllo in `scripts/` |
| :--- | :--- |
| **`DOM-01`** | `adr_engine.py`, `nk_hook_gate.py`, `nk_session_bootstrap.py`, `nk_sovereign_mcp.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`, `schemas/test_grid_contracts.py` |
| **`DOM-02`** | `ast_guard_validator.py --repo-map`, `nk_session_bootstrap.py --scaffold-external`, `nk_session_bootstrap.py --probe-env` |
| **`DOM-03`** | `builder_mutation_gate.py`, `platform_runner.py` (`--pytest-isolated`, `--grid-select`, `--check-grid-caps`), `_boot.py`, `_internal/nk_common/cov_combine.py` |
| **`DOM-04`** | `ast_guard_validator.py` (`--audit-tests`, `--quality-diff`), `nk_appsec_doctor.py`, `dast_sandbox_runner.py`, `rsi_convergence_engine.py`, `nk_transcript_tools.py` |
| **`DOM-05`** | `nk_session_handoff.py` (`--verify-registry`, `--build-release-zip`), `quality_baseline_manager.py`, `schemas/nk_ipc_contracts.py` |

La suite **`Grid-7`** (Schema `v4.2` in [`quality_baseline.json`](nk_tracking/quality_baseline.json)) raccoglie `938` test (`857` fast + `81` integration) distribuiti su `57` moduli `.py` (su floor `>= 874` nell'intervallo `[120..1050]`, `95/95` contratti `C-001..C-095`, `7/7` cap `T2`), completando l'esecuzione locale in `17.76s` fast, `26.92s` senza coverage e `31.04s` con coverage (`<= 60.0s`). Le metriche live registrano `93.44%` di copertura statement, `87.60%` true-branch e `91.75%` combinata, densità `monkeypatch_density` pari a `0.4984` (`<= 0.50`), `0` violazioni AST/SAST critiche, `8/8` mutanti uccisi in `builder_mutation_gate.py`, `6/6` canary holdout, convergenza `Tensor-RSI v4` a `q_v2 = 100.0` (`CERTIFIED_PASS`), catena `ADR-0001..ADR-0039` integra in [`DECISIONS.md`](DECISIONS.md) e pipeline CI cross-OS `4/4` verde (`0` errori, `0` warning) su [ci.yml](.github/workflows/ci.yml).

---
*NK Hub | Milestone `NK-HUB-1.1.3-CI-CROSS-OS-PARITY` | Core ABI `1.0.0-Generation` | `ADR-0001..ADR-0039`*

---

<a id="english-version"></a>
# NK Hub (English Version)
### Guided AI Development in Google Antigravity 2.0 with L0 Intent Control, Isolated Lanes, and Real Checks

![Release](https://img.shields.io/badge/Release-NK_Hub-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--HUB--1.1.3--CI--CROSS--OS--PARITY-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-938%2F938_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigation:** [How It Works](#quick-start-en) · [Concrete Example (L0)](#example-en) · [Why Choose NK Hub](#why-en) · [3-Step Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [Versione Italiana](#italian-version)  
> **Resources:** [Installation Guide](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Library Map](nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](nk_genome/PATCH_NOTES.md) · [Decisions (ADR)](DECISIONS.md)
>
> **DIRECT DOWNLOAD (`NK Hub 1.1.3`, Core ABI `1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

Getting a first script or web page running with an AI coding assistant usually feels effortless. Problems show up a few sessions later: rules slip out of context, edits land directly on healthy source files, and checks get loosened just to finish a long task. **NK Hub** organizes Google Antigravity 2.0 around an upfront routing layer (**L0**), isolated work lanes, and independent reviewers that inspect changes before production files move.

> [!NOTE]
> **Who NK Hub is built for:** this environment is not meant for the Antigravity veteran who prefers hand-crafting custom rules, hooks, and pipelines for every repository. It is built for developers and builders who want clean structure, safety, and solid engineering outcomes in Antigravity without a staff-level systems background, and without assembling every guardrail from scratch.

> [!TIP]
> **Two tracks for two audiences:** the first part walks through **L0**, automated orchestration, a concrete project example, and practical trade-offs in plain language. The [Technical Deep-Dive](#deep-dive-en) covers security seals, routing regimes, state machines, and test metrics.

---

<a id="quick-start-en"></a>
## 1. How It Works (Quick Overview)

On disk, NK Hub keeps its own engine separate from your projects with a minimal folder layout:

```text
<workspace>/
├── NK_Hub/            -> Core engine, rules, automated checks, and operational memory
├── Workspace/Local/   -> Your active projects (web apps, backends, utilities)
└── Workspace/Online/  -> Protected read-only reference copies
```

The real shift, though, happens **before any file is touched**. Every prompt goes through **L0** (the entry gate with a *Conceptual Mirror* and automatic router). L0 cleans up vague phrasing or voice notes, estimates scope and risk, pairs the right tools and specialists, and puts a short summary in front of you for confirmation.

Once you approve, **L0 coordinates execution on its own**, picking the right track (fast read-only inspection, small isolated fix, or full multi-step build). Code and real checks are written inside a temporary staging copy, then reviewed by read-only auditors to rule out faked tests or basic gaps before files move into your live app and decisions are logged for future sessions.

---

<a id="example-en"></a>
## 2. Concrete Example: How L0 Orchestrates a Project from One Prompt

Open the workspace and dictate, or type, an informal request:

> *"Build a web app where I can prepare client quotes, store them in an archive, and export clean PDFs."*

Left unguided, an ordinary assistant tends to generate scattered files right away, pick ad-hoc packages without clarifying details, and consider a rough preview done.

In **NK Hub**, **L0** intercepts the prompt first. It strips out ambiguity and recognizes that this is not a small tweak, but a full application combining storage, web UI, and PDF generation. Before writing to disk, L0 displays its *Conceptual Mirror* with the clarified goal, the tools it plans to run, and the target app (`Workspace/Local/QuoteApp`), waiting for one click to proceed.

As soon as you confirm, you do not need to pick commands or wire agents by hand: L0 orchestrates the whole chain. Architecture planning maps out data storage and routes; the builder writes the app along with genuine tests (database persistence, input validation, PDF export) inside an isolated staging lane without touching other apps or `Workspace/Online/`. Read-only reviewers then inspect the package for mocked checks or broken paths before promoting the finished app. Technical decisions stay saved locally, so asking *"add email delivery"* the next day lets L0 continue from verified state rather than starting over.

---

<a id="why-en"></a>
## 3. Why Choose NK Hub

When building real software with an AI assistant, you often end up acting as project manager, code reviewer, and prompt engineer at the same time: repeating rules in every chat, guessing which tools to invoke, and checking that a new feature did not quietly break yesterday's work.

NK Hub moves that discipline into the workspace itself. Thanks to **L0 and automatic orchestration**, you describe what needs to be built while the environment selects the workflow, specialists, and checks for you, leaving standard readable software (`Python`, `Next.js/TypeScript`, regular Git repos) in your hands with zero vendor lock-in.

| Without Guardrails | Inside NK Hub (`1.1.3`) | Practical Advantage |
| :--- | :--- | :--- |
| You have to know which prompts, agents, and checks to run manually | **L0 routing + automatic tool & agent orchestration** | Consistent engineering discipline without building custom pipelines |
| Assistant rushes ahead on rough or spoken requests | Upfront *Conceptual Mirror* asking explicit confirmation before disk writes | Clear alignment on scope before files are created |
| Tooling scripts, drafts, and apps mixed in one folder | Clean split across `NK_Hub/`, `Workspace/Local/`, and read-only `Workspace/Online/` | Projects stay organized across months of parallel work |
| Edits written straight over working source files | Isolated development in `.staging/lanes/` followed by atomic promotion | Healthy code stays safe until updates pass checks |
| Author assistant acting as judge of its own work | Read-only reviewers separated from builders | Logic regressions, broken paths, and security bugs caught early |
| Risk of skipped checks or softened tests to finish fast | Integrity guards verifying real test execution and blocking shortcuts | Dependable code before shipping or pushing to GitHub |
| Long chats losing constraints and prior decisions | Local decision log and structured checkpoint recovery | Multi-session work continues without re-explaining everything |

---

<a id="setup-en"></a>
## 4. 3-Step Setup

Download **[NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)** and check the [Installation Guide](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) for OS-specific notes and troubleshooting.

1. **Extract the ZIP** into your chosen root workspace folder (`<workspace>/`) to unpack `.agents/`, `NK_Hub/`, and the separate folder for local projects.
2. **Run the installer** from a terminal inside `NK_Hub/`:
   ```powershell
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Installs [`requirements.txt`](nk_docs_and_setup/requirements.txt), configures `generation` while keeping `standard` compatibility, provisions local integrity keys, syncs `.agents/`, and runs startup health checks.)*
3. **Open [`Antigravity.code-workspace`](nk_docs_and_setup/Antigravity.code-workspace)** in Google Antigravity 2.0 and type **`"avvia nk hub"`** (or **`"avvia generation"`**).

<details>
<summary>All 16 recognized launch triggers and aliases (8 Generation + 8 Legacy)</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8` + short aliases):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"` (plus shorthand aliases `nk hub`, `nk_hub`, `nkab`).

</details>

---

<a id="deep-dive-en"></a>
## 5. Technical Deep-Dive (Expert Track)

```mermaid
flowchart LR
    U["User Request"] --> HG["nk-gate Hook Engine (python -I -S -B -u)"]
    HG --> R["L0 vibe_sprint_router (R0..R4) + NK-Orchestrator"]
    R -->|"R0 / DIRECT_RO"| RO["NK-Specifier-Agent / NK-RSI-Auditor RO"]
    R -->|"R1 / FAST_LOCAL"| FB["Isolated Lane .staging/lanes/ (<= 250 LOC)"]
    R -->|"R2..R4 / ORCHESTRATED"| SW["4 Single-SSOT Agents + 6 Canonical Skills"]
    SW --> AU["Layer-1 Lean Kernel v4.2 + Layer-2 Blind Panel + 3 Locks + EX-06"]
    FB --> TPC["Win32 2PC Commit Train + TokenBroker (6/9 proofs)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + ADR-0001..0039 + PAUSED_COMPACT)"]
```

### 5.1 `S-OMEGA v2.0` Autonomy, `nk-gate` TCB & Off-Repo `EX-06` Seal

* **`4-Tier` Path Classifier (`tier_classifier.py`):** [`tier_classifier.py`](scripts/_internal/win32_2pc_engine/tier_classifier.py) partitions staged files into `TIER_A` (docs/tracking), `TIER_B` (code/tests requiring `6` MCP proofs), `TIER_C` (kernel `scripts/`, `.agents/`, `nk_genome/configs/`, AST transitive closure hits from verifiers, gated autonomously by `9` proofs under `TIER_ALL` grants), and immutable `TIER_REDLINE` (`.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, read-only Online mirror).
* **Isolated Hook Gate (`python -I -S -B -u`):** [`nk_hook_gate.py`](scripts/nk_hook_gate.py) runs [`hooks.json`](.agents/plugins/nk-gate/hooks.json) under Python `-I -S -B -u`, providing `<80ms` read-only fast-path on `NK_Hub/`, `Mode D` Q&A pre-checks, `L0` gate enforcement, `D4` confidentiality protection (`EX-06`, `~/.gemini/` outside allowlist, `oracle_holdout`), `TURBO_GIT_DENIED` on raw shell `git push`, and `600s` HMAC browser loopback sessions.
* **Sovereign MCP (`9` Tools) & `Win32 2PC`:** [`nk_sovereign_mcp.py`](scripts/nk_sovereign_mcp.py) loads verified code into RAM via `_VerifiedSourceLoader` (anti-TOCTOU, blocking `.pyc`), checks the off-repo EX-06 `gov-seal-v1`, and exposes `9` tools: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe`, and `nk_git_push` (RepoRole-aware, commit secret scan, rate-limit circuit breaker, protected-branch force guard). [`win32_2pc_engine.py`](scripts/win32_2pc_engine.py) guards promotion with `Win32NamedMutex`, Commit Train Seqlock `expected_head_seq` CAS, and lock refreeze across [`oracle_lock.json`](nk_tracking/oracle_lock.json), [`oracle_lock_holdout.json`](nk_tracking/oracle_lock_holdout.json), and [`governance_lock.json`](nk_tracking/governance_lock.json).
* **Anti-Goodhart Guards, Honest AppSec & Profiles:** [`ast_guard_validator.py`](scripts/ast_guard_validator.py) and [`nk_appsec_doctor.py`](scripts/nk_appsec_doctor.py) enforce `<= 600` LOC and `0` Tarjan cycles across Python modules, forbid test mega-helpers (`QD-TEST-HELPER-MAX-LOC=50`) and assert wrappers, and report tri-state status (`PASS` / `UNVERIFIED` / `TOOL_MISSING` / `FAIL`). [`tensor_rsi_v3.json`](nk_genome/configs/tensor_rsi/tensor_rsi_v3.json) configures Tier-1 caps at `1,200` tokens (`CARBON_GEN`/`generation`) and `350` tokens (`STANDARD`/`FLASH`).

### 5.2 `L0` Routing Modes (`vibe_sprint_router.py`), `3-Lane` & Regimes `R0..R4`

| Mode / Lane / Regime | Workload | Execution Lane | Active Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Questions, codebase inspection, RO audit | `<80ms` read-only access | `O(1)` Genome index, `ADR_NONE`, zero disk mutation |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Surgical edits `<= 250` LOC | `.staging/lanes/<lane_id>/` | `ast_guard_validator --quality-diff`, `--vibe-check`, `2PC` swap |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Targeted fixes or multi-file refactors | `NK-Builder-Agent` with lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, triple `SHA-256` locks |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Structured waves (`/swarm` or `/teamwork`) | `4` `Single-SSOT` Agents + lanes | `Pentad 4+1`, `Blind Verifier Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 5.3 `Single-SSOT` Sub-Agents (`GT-14`) & `5`-Node Dashboard

All `4` leaf sub-agents lock `enable_subagent_tools: false` and `enable_mcp_tools: false`; only `DOM-01` invokes `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Node / Domain | Skill Playbook | Native Sub-Agent | Flags (`GT-14`) | Core Responsibility |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | MCP Orchestrator | `2-Tier` routing, `3-Lane`, `R0..R4`, `Tensor-RSI` FSM, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, Kahn DAG, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Async Python, SQLite WAL, Next.js UI, Refactor, Forge in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `SAST L1..L3`, AppSec, DAST sandbox, `SBFL Ochiai`, Blind Panel |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` `CRV 6.0` Gates, `1:1` parity, `3` `SHA-256` locks & `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | `3-Tier` Genome, [`PATCH_NOTES.md`](nk_genome/PATCH_NOTES.md), `Handoff V2`, `RRF` memory |

### 5.4 `scripts/` Inventory, `Grid-7` Certification (`938/938`) & `ADR-0001..ADR-0039`

[`nk_registry_manifest.json`](nk_genome/nk_registry_manifest.json) indexes **`19` scripts** (`16` CLI facades + `_boot.py` + `2` `L0` schemas, `18` top-level files in `scripts/` including `__init__.py`) backed by `_internal/*` across **`204` `.py` modules** (`<= 600` LOC each, `0` Tarjan cycles):

| Domain | Primary CLI Facades & Modules in `scripts/` |
| :--- | :--- |
| **`DOM-01`** | `adr_engine.py`, `nk_hook_gate.py`, `nk_session_bootstrap.py`, `nk_sovereign_mcp.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`, `schemas/test_grid_contracts.py` |
| **`DOM-02`** | `ast_guard_validator.py --repo-map`, `nk_session_bootstrap.py --scaffold-external`, `nk_session_bootstrap.py --probe-env` |
| **`DOM-03`** | `builder_mutation_gate.py`, `platform_runner.py` (`--pytest-isolated`, `--grid-select`, `--check-grid-caps`), `_boot.py`, `_internal/nk_common/cov_combine.py` |
| **`DOM-04`** | `ast_guard_validator.py` (`--audit-tests`, `--quality-diff`), `nk_appsec_doctor.py`, `dast_sandbox_runner.py`, `rsi_convergence_engine.py`, `nk_transcript_tools.py` |
| **`DOM-05`** | `nk_session_handoff.py` (`--verify-registry`, `--build-release-zip`), `quality_baseline_manager.py`, `schemas/nk_ipc_contracts.py` |

The **`Grid-7`** suite (Schema `v4.2` tracked in [`quality_baseline.json`](nk_tracking/quality_baseline.json)) spans `57` `.py` test modules (`938/938` passing tests — `857` fast + `81` integration — above the `>= 874` floor within `[120..1050]`, `95/95` contracts `C-001..C-095`, `7/7` `T2` caps), completing locally in `17.76s` fast, `26.92s` non-cov, and `31.04s` with coverage (`<= 60.0s`). Certified metrics hold at `93.44%` statement coverage, `87.60%` true-branch coverage, `91.75%` combined, `monkeypatch_density = 0.4984` (`<= 0.50`), `0` critical AST/SAST violations, `8/8` killed mutants in `builder_mutation_gate.py`, `6/6` canary holdout checks, `Tensor-RSI v4` convergence at `q_v2 = 100.0` (`CERTIFIED_PASS`), `ADR-0001..ADR-0039` verified in [`DECISIONS.md`](DECISIONS.md), and `4/4` green cross-OS CI (`0` errors, `0` warnings) in [ci.yml](.github/workflows/ci.yml).

---
*NK Hub | Milestone `NK-HUB-1.1.3-CI-CROSS-OS-PARITY` | Core ABI `1.0.0-Generation` | `ADR-0001..ADR-0039`*
