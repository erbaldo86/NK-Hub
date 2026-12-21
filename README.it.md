<div align="right">
<sub>🌐 <a href="README.md">English</a> · <strong>Italiano</strong></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg">
    <img alt="NK Hub — Vincoli applicati dal codice per Google Antigravity 2.0" src="docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

<h3 align="center">Vincoli applicati dal codice, non gentili suggerimenti nel prompt.</h3>

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Hub/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-2563eb"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-0d9488">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="Grid-7 1,208/1,208 PASS" src="https://img.shields.io/badge/Grid--7-1%2C208%2F1%2C208_PASS-16a34a"></a>
  <a href="nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-059669"></a>
  <a href="DECISIONS.md"><img alt="ADRs 57" src="https://img.shields.io/badge/ADRs-57-4f46e5"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-eab308">
</p>

| Inizia da qui | Destinazione |
| :--- | :--- |
| **Parti in 60s** *(Tutorial)* | [Guida Installazione](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [Avvio Rapido in 60 Secondi](#quick-start) |
| **Opera e Contribuisci** *(How-To)* | [Runbook Night-Shift](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) |
| **Capire l'Architettura** *(Spiegazione)* | [Mappa Libreria](nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [DECISIONS.md](DECISIONS.md) · [Statuto Validatore](nk_genome/validator/CHARTER.md) |
| **Verifica Fatti e Storico** *(Riferimento)* | [Indice Genoma](nk_genome/00_GENOME_INDEX.md) · [Patch Notes](nk_genome/PATCH_NOTES.md) · [quality_baseline.json](nk_tracking/quality_baseline.json) |

Scrivere il primo script o la prima pagina web con un assistente IA riesce al volo. I problemi arrivano poche sessioni dopo: le regole sfumano dal contesto, le modifiche sovrascrivono file sani e i test vengono ammorbiditi per chiudere in fretta. **NK Hub** dota Google Antigravity 2.0 di una regia iniziale (**`L0`**), corsie isolate, hook Python `-I -S -B -u`, promozione atomica `2PC` e verifica indipendente in sola lettura.

> [!NOTE]
> **Per chi nasce NK Hub:** NK Hub aiuta sviluppatori e builder che vogliono rigore ingegneristico in Antigravity senza costruire da zero hook, lock e pipeline di verifica per ogni repository. Chi preferisce scrivere da zero strumenti su misura non ha bisogno di un hub sovrano opinato.

> [!TIP]
> **Due livelli di lettura:** le sezioni 1–3 spiegano **`L0`**, i vantaggi pratici e l'avvio in 60 secondi in parole chiare. La sezione 4 entra in lock crittografici, regimi di routing, stanza pulita `/validate`, `24` script indicizzati e benchmark reali.

---

<a id="l0-in-10-seconds"></a>
## 1. Vedere `L0` in 10 Secondi

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/l0-terminal-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/l0-terminal-light.svg">
    <img alt="NK Hub: esempio terminale con Specchio Concettuale L0 e instradamento" src="docs/assets/l0-terminal-dark.svg" width="100%">
  </picture>
</p>

Sul disco NK Hub separa il proprio motore dalle applicazioni locali e dai mirror protetti:

```text
<workspace>/
├── NK_Hub/           # Motore, regole, gate, test e memoria locale
├── NK Proget/
│   ├── Locale/       # App attive (corsie .staging/lanes/ + 2PC)
│   └── Online/       # Mirror di riferimento sola lettura (bloccato)
└── .agents/          # Bridge zero-discovery (AGENTS, plugins, skills)
```

Ogni richiesta passa da **`L0` (`vibe_sprint_router.py`) prima che cambi un solo file**:

1. **Pulizia dell'intento:** trasforma testi rapidi o dettati a voce in un perimetro concreto.
2. **Specchio Concettuale:** mostra obiettivo riformulato, regime di rischio (`R0..R4`), cartella target (`NK Proget/Locale/<App>`) e strumenti previsti prima di scrivere su disco.
3. **Esecuzione isolata:** dopo la tua conferma, il lavoro entra in `.staging/lanes/<lane_id>/` senza sovrascrivere i sorgenti sani.
4. **Promozione verificata:** controlli in sola lettura confermano test reali, guardie anti-Goodhart e sicurezza dei percorsi prima del salvataggio atomico e del registro decisioni (`DECISIONS.md`).

Alla sessione successiva puoi chiedere *"aggiungi l'invio via email"* e ripartire dallo stato verificato senza ripetere le regole.

---

<a id="why-nk-hub"></a>
## 2. Perché NK Hub `2.0.3`

| Assistente IA senza protezioni | NK Hub `2.0.3` | Vantaggio concreto |
| :--- | :--- | :--- |
| Ripeti regole e scegli agenti in ogni chat | **Regia `L0` + `5` workflow on-demand** | Esecuzione coerente senza configurazioni ripetitive |
| Parte subito su richieste vaghe o parlate | **Specchio Concettuale** prima di scrivere su disco | Zero lavoro sprecato nella direzione sbagliata |
| Script motore, bozze e app mescolati | Separazione tra `NK_Hub/`, `NK Proget/Locale/` e `Online/` (RO) | Ordine duraturo su più progetti in parallelo |
| Modifiche scritte sui sorgenti che funzionano | `.staging/lanes/` + **Commit Train Win32 `2PC`** | Il codice sano resta protetto fino alle verifiche |
| La stessa chat giudica il proprio lavoro | **Stanza pulita `/validate` (`TAS v7`, 100% RO)** | Prove indipendenti, zero bias dell'autore |
| Test ammorbiditi o simulati per chiudere | **Guardie AST + `monkeypatch_density <= 0.45`** | Verifiche autentiche prima del rilascio |
| Chat lunghe che perdono vincoli e scelte | **Genoma `3-Tier` + `ADR-0001..0057` + capsule handoff** | Continuità reale anche dopo `/compact` |

**Novità principali `2.0.x`:**
* **`Write-Lite` Fase 1/2 (`ADR-0050`):** modifiche locali rapide con allowlist `TIER_A` fail-closed (`<= 3` file / `<= 250` LOC su `NK_Hub`; `<= 8` file / `<= 600` LOC su `NK Proget/Locale/*`).
* **Stanza pulita `/validate` (`TAS v7`):** audit post-scrittura 100% RO e neutrale rispetto al modello con `SARIF 2.1.0`, metriche `M1..M7`, Adversarial Disprover, Executable Prover e `fix_handoff.json` con digest `SHA-256`.
* **`5` workflow on-demand:** `/swarm`, `/teamwork`, `/adr`, `/rsi` e `/validate`, attivati solo quando servono.
* **Operatività autonoma:** **`Night-Shift Queue`** (`Mode A/B`, `STOP_QUEUE`, `Morning Report`) e **`NK Janitor`** (igiene a `3` stadi e consolidamento capsule).
* **Isolamento e AppSec:** **`NK_Cabina v3.0`** opt-in (`ADR-0045` con hardening forense) e runner **`opengrep v2.2.0`** separato (`12/12` regole validate, telemetria spenta via `SEMGREP_SEND_METRICS=off`).

---

<a id="quick-start"></a>
## 3. Avvio Rapido in 60 Secondi

Clona il repository dentro `<workspace>/NK_Hub` (Python `3.11+`, `3.12+` consigliato, Google Antigravity 2.0):

```bash
git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
cd NK_Hub
```

Avvia l'installer del tuo sistema operativo:

**Windows (PowerShell):**
```powershell
.\nk_docs_and_setup\install.ps1
```

**Linux / macOS (Bash):**
```bash
bash ./nk_docs_and_setup/install.sh
```

*(Installa [`requirements.txt`](nk_docs_and_setup/requirements.txt), attiva il profilo `generation` preservando `standard`, genera le chiavi locali `EX-06`, allinea `../.agents/` ed esegue gli smoke test di integrità.)*

Apri [`nk_docs_and_setup/Antigravity.code-workspace`](nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 e scrivi **`"avvia nk hub"`** (oppure **`"avvia generation"`**).

**Verifica l'installazione:**

```bash
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```

*Preferisci l'archivio già pronto?* Scarica lo ZIP One-Click opzionale da **[GitHub Releases (latest)](https://github.com/erbaldo86/NK-Hub/releases/latest)**, senza link binari sul branch `main`. Consulta la [Guida all'Installazione](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) per `ExecutionPolicy`, avvisi Drive FS e note POSIX.

<details>
<summary>Tutti i 16 trigger di avvio e i 3 alias rapidi</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
* **Alias rapidi (`3`):** `nk hub`, `nk_hub`, `nkab`.

</details>

---

<a id="technical-deep-dive"></a>
## 4. Approfondimento Tecnico

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/arch-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/arch-light.svg">
    <img alt="Architettura NK Hub: hook gate, router L0, agenti Single-SSOT, Commit Train 2PC e lock" src="docs/assets/arch-dark.svg" width="100%">
  </picture>
</p>

### 4.1 Sicurezza e Integrità (`S-OMEGA v2.0`, `nk-gate`, `EX-06`, `Win32 2PC`)

* **Classificatore `4-Tier` ([`tier_classifier.py`](scripts/_internal/win32_2pc_engine/tier_classifier.py)):** separa i file in staging tra `TIER_A` (documentazione e tracking ammessi), `TIER_B` (codice/test con `6` prove MCP), `TIER_C` (kernel `scripts/`, `.agents/`, `nk_genome/configs/`, chiusura AST transitiva dei verificatori, `9` prove sotto grant `TIER_ALL`) e `TIER_REDLINE` bloccato (`.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, `NK Proget/Online/`).
* **Hook Engine Isolato (`-I -S -B -u`):** [`nk_hook_gate.py`](scripts/nk_hook_gate.py) esegue [`hooks.json`](.agents/plugins/nk-gate/hooks.json) in Python isolato con fast-path RO `<80ms`, pre-check `Mode D`, enforcement `L0`, blocchi `D4` (`EX-06`, `oracle_holdout`, `~/.gemini/` fuori allowlist), `TURBO_GIT_DENIED` su shell `git push`, blocco `git config -e/--edit` (`O6`) e loopback browser HMAC a `600s`.
* **MCP Sovrano (`9` tool) e `_VerifiedSourceLoader`:** [`nk_sovereign_mcp.py`](scripts/nk_sovereign_mcp.py) verifica gli hash dei moduli in RAM (anti-TOCTOU, zero `.pyc`) e controlla il sigillo off-repo `EX-06` `gov-seal-v1`. Espone: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe` e `nk_git_push` (RepoRole-aware, scansione segreti sui diff, blocco `--force`).
* **Commit Train CAS e `3` lock `SHA-256`:** [`win32_2pc_engine.py`](scripts/win32_2pc_engine.py) protegge le promozioni con `Win32NamedMutex`, `Seqlock` CAS (`expected_head_seq`) e `lock_refreeze` atomico su [`oracle_lock.json`](nk_tracking/oracle_lock.json) (limitato a `tests/**` per `ADR-0043`), [`oracle_lock_holdout.json`](nk_tracking/oracle_lock_holdout.json) e [`governance_lock.json`](nk_tracking/governance_lock.json) (`gov-manifest-v2` + `EX-06` `gov-seal-v1`).

### 4.2 Routing `L0`, Regimi `R0..R4` e `Write-Lite` Fase 2

| Modalità / Lane / Regime | Carico di lavoro | Limite ambito | Gate attivo |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Domande, analisi e audit RO | `0` mutazioni disco | Fast-path RO `<80ms`, lookup Genoma `O(1)`, `ADR_NONE` |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Modifiche chirurgiche | `<= 3` file / `<= 250` LOC (`NK_Hub`) · `<= 8` / `<= 600` LOC (`Locale/*`) | Allowlist `TIER_A` fail-closed, `--quality-diff`, swap `2PC` |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Fix e refactor multi-file | `NK-Builder-Agent` con lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, `3` lock `SHA-256` |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Ondate strutturate (`/swarm`, `/teamwork`) | `4` agenti `Single-SSOT` + lane | `Pentad 4+1`, `Blind Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 4.3 Stanza Pulita `/validate` (`NK-Verify / TAS v7`)

Definita in [`nk_genome/validator/CHARTER.md`](nk_genome/validator/CHARTER.md) e gestita da [`scripts/nk_verify_engine.py`](scripts/nk_verify_engine.py):

* **Nessuna cronologia scrittore e 100% RO:** apre una chat pulita senza le giustificazioni dello scrittore e non altera mai codice né test di produzione.
* **Neutrale rispetto al modello:** eredita sempre il modello scelto dall'utente nella sessione attiva.
* **Anti-bias e prove eseguibili:** slicing atomico del diff, shuffling deterministico, **Adversarial Disprover** (`memories.md`, scarta falsi positivi con `confidence >= 80`) ed **Executable Prover** in sandbox `nk_sandbox_` con allowlist import.
* **`7` metriche (`M1..M7`):** `diff_coverage_pct` (`>= 85%`), `diff_mutation_kill_rate` (`>= 80%`), `blast_radius_risk` (`LOW..CRITICAL`), `sarif_verified_density` (`>= 0.80`), `executable_proof_rate`, `disprover_fp_rejection_rate` e `calibration_f2_score` (Recall/Precision/F2 `>= 0.80`).
* **Uscita canonica:** `audit_sarif.json` (`SARIF 2.1.0`), `audit_report.md` e `fix_handoff.json` con digest `SHA-256` in `nk_tracking/reports_and_briefs/audits/<audit_id>/`.

### 4.4 Agenti `Single-SSOT`, Skill e `5` Workflow

Tutti i `4` sub-agenti foglia fissano `enable_subagent_tools: false` ed `enable_mcp_tools: false`. Solo `DOM-01` invoca `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Nodo / Dominio | Skill canonica (`6`) | Sub-agente nativo (`4`) | Scrittura | Ruolo principale |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | Host MCP | Routing `L0`, `R0..R4`, `Tensor-RSI`, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Python async, SQLite WAL, UI Next.js in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `SAST L1..L3`, AppSec, sandbox DAST, `SBFL Ochiai` |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` gate `CRV 6.0`, Blind Panel, `3` lock ed `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | Genoma `3-Tier`, [`PATCH_NOTES.md`](nk_genome/PATCH_NOTES.md), capsule handoff |

| Workflow | Perimetro | Meccanismo chiave |
| :--- | :--- | :--- |
| **`/swarm`** | Solo `NK_Hub` | Corsie parallele in `.staging/lanes/` (`workspace="inherit"`) + `2PC` |
| **`/teamwork`** | `NK Proget/Locale/*` | Branch isolato (`workspace="branch"`) + `--external-app` |
| **`/adr`** | `DECISIONS.md` | MADR-Lite (`<= 250` parole) + catena SHA-256 + invarianti AST |
| **`/rsi`** | `scripts/rsi_loop.py` | Ciclo di auto-miglioramento limitato con gate rigoroso |
| **`/validate`** | Chat pulita RO | `nk_verify_engine.py` (`TAS v7`, `M1..M7`, `SARIF 2.1.0`) |

### 4.5 Operatività Autonoma e Piano di Controllo

* **`Night-Shift Queue` (`nk_night_queue.py`, `ADR-0042`):** esecuzione notturna `Mode A/B` su branch dedicati `night/*` con grant `TIER_B_OVERNIGHT`, sentinel `STOP_QUEUE` e `MORNING_REPORT_*.md` non tracciato. Vedi [NIGHT_SHIFT_RUNBOOK.md](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md).
* **`NK Janitor` (`nk_janitor.py`, `ADR-0043`):** igiene a `3` stadi con drenaggio file temporanei orfani, consolidamento `handoff_capsule.json`, rotazione `session_anchor.jsonl` e `cabina_sweep.py`.
* **`NK_Cabina v3.0` (`ADR-0045`):** isolamento opt-in con allowlist `_CABINA_DATA_EXTS`, `18` estensioni eseguibili bloccate, guardie NTFS su hardlink/junction e nudge di re-anchor L0 `1-shot/epoch`.
* **Split `opengrep v2.2.0` (`ADR-0051`):** separa `opengrep_runner.py` e `npm_audit_runner.py` da `appsec_engine.py` (`923 -> 709` LOC), validando `12/12` regole con `SEMGREP_SEND_METRICS=off` e verdetti onesti a `4` stati (`PASS` / `UNVERIFIED` / `TOOL_MISSING` / `FAIL`).

### 4.6 Inventario Completo (`24` Script) e Benchmark Live

<details>
<summary>Espandi i 24 script indicizzati (nk_registry_manifest.json) e le metriche live su HEAD fe9bf9d</summary>

[`nk_registry_manifest.json`](nk_genome/nk_registry_manifest.json) indicizza **`24` script** (`20` facciate CLI/motore top-level + `_boot.py` + `_hook_inline_helpers.py` + `2` schemi `L0`) poggiati su **`229` file `.py` totali** in `scripts/` (`0` cicli di import Tarjan, facciate top-level `<= 600` LOC, limite `_internal/` `800` warning / `1,200` hard LOC per `ADR-0041`):

| Dominio (`domain_id`) | Script Indicizzati (`24` Chiavi Esatte) |
| :--- | :--- |
| **`DOM-01`** *(Gov & Routing, `10`)* | `adr_engine.py`, `nk_hook_gate.py`, `nk_night_queue.py`, `nk_session_bootstrap.py`, `nk_sovereign_mcp.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py` |
| **`DOM-02`** *(Ideazione & Arch)* | Usa `ast_guard_validator.py --repo-map`, `nk_session_bootstrap.py --scaffold-external` e `--probe-env` |
| **`DOM-03`** *(Build & Heal, `4`)* | `builder_mutation_gate.py`, `platform_runner.py`, `_boot.py`, `_hook_inline_helpers.py` |
| **`DOM-04`** *(Audit, DAST & Verify, `7`)* | `ast_guard_validator.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_transcript_tools.py`, `nk_verify_engine.py`, `rsi_convergence_engine.py`, `rsi_loop.py` |
| **`DOM-05`** *(Memoria & Release, `3`)* | `nk_janitor.py`, `nk_session_handoff.py`, `quality_baseline_manager.py` |

**Metriche Verificate Live — HEAD `fe9bf9d` (21 dic 2026) · `NK-HUB-2.0.3-Hardening-And-Opt-Tail` (+ `NK-HUB-CI-FIX-R8`):**

| Metrica | Valore Live | Soglia / Budget |
| :--- | :--- | :--- |
| **Suite Grid-7 (`Schema v4.3`)** | **`1,208/1,208 PASS`** (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) | `0` falliti, `0` skipped |
| **Contratti e File di Test** | **`98/98`** (`C-001..C-098`) · `57` file target (`62` `.py` in `tests/`) | `100%` parità contratti |
| **Copertura Statement / Branch / Combinata** | **`92.63%`** / **`86.72%`** / **`90.91%`** | Soglie QBM `>= 92.46%` / `>= 86.22%` / `>= 90.64%` |
| **Durata Locale NVMe Full-Grid + Coverage** | **`41.06s`** | `<= 60.0s` ratchet locale |
| **CI Cross-OS Singola Passata** | `ubuntu-latest` (`~48s` AWS / `79s` Azure) · `windows-latest` (`~80–86s`) | `<= 110.0s` Ubuntu · `<= 120.0s` Windows |
| **`monkeypatch_density`** | **`0.4332`** baseline registrata | `<= 0.45` |
| **Cicli Tarjan e Limiti Moduli** | **`0` cicli** · `229` `.py` in `scripts/` | Top-level `<= 600` · `_internal/` `800` warn / `1,200` hard |
| **Catena Hash ADR** | **`57` ADR** (`ADR-0001..ADR-0057`, con `ADR-0057` incluso in questa promozione) | `adr_engine.py --verify --check-invariants` |

</details>

---

<a id="scope-and-trade-offs"></a>
## 5. Perimetro, Compromessi e Non-Obiettivi

Per massima trasparenza, ecco cosa NK Hub *non* fa:

* **Host e runtime:** progettato per **Google Antigravity 2.0** con **Python `3.11+`**. Non è un framework generico indipendente dall'IDE.
* **Disco locale richiesto:** pensato per workspace locali NTFS o POSIX. **Non lanciare mai `pytest` diretto su Drive FS cloud (`G:\`)**: usa sempre `platform_runner.py --pytest-isolated`, che clona su `%TEMP%`/NVMe.
* **Overhead di sicurezza vs prototipi veloci:** hook fail-closed, sigilli `EX-06` e promozione `2PC` aggiungono passaggi intenzionali rispetto a comandi shell liberi. Per script usa e getta conviene la chat semplice.
* **Workspace sovrano singolo utente:** costruito per un singolo sviluppatore e i suoi progetti locali, non per SaaS multi-tenant o server RBAC di team.

---

<a id="roadmap-and-governance"></a>
## 6. Roadmap, Contributi, Sicurezza e Licenza

**Roadmap:**
- [x] `v2.0.0` — Refactor unificato: `Night-Shift Queue`, `NK Janitor`, CI single-run, `oracle_lock.json` limitato a `tests/**`
- [x] `v2.0.1`–`v2.0.2` — Nudge di re-anchor L0 `NK_Cabina` e hardening forense dei confini
- [x] `v2.0.3` — Hardening coda opzionale `O1..O9`, split `write_gate_targets.py`, runner `opengrep v2.2.0`, parità CI POSIX `EX-06` (`1,208/1,208 PASS`, `98/98` contratti)
- [ ] `v2.1` — Nuovi casi di calibrazione `TAS v7` e template poliglotti aggiuntivi per `NK Proget/Locale/*`
- [ ] `v2.2` — Esportazione automatica della telemetria verso i report mattutini `Night-Shift`

**Community e Governance:**
* **Contribuire:** [CONTRIBUTING.md](CONTRIBUTING.md)
* **Sicurezza e Segnalazioni:** [SECURITY.md](SECURITY.md)
* **Decisioni Architetturali:** [DECISIONS.md](DECISIONS.md) (`ADR-0001..ADR-0057`)
* **Cronologia Rilasci:** [nk_genome/PATCH_NOTES.md](nk_genome/PATCH_NOTES.md)
* **Pipeline CI:** [.github/workflows/ci.yml](.github/workflows/ci.yml)
* **Licenza:** distribuito con [Licenza MIT](LICENSE).

---
<p align="center"><sub>NK Hub <code>v2.0.3</code> · Milestone <code>NK-HUB-2.0.3-Hardening-And-Opt-Tail</code> (+ <code>NK-HUB-CI-FIX-R8</code>) · Core ABI <code>1.0.0-Generation</code> · <code>ADR-0001..ADR-0057</code></sub></p>
