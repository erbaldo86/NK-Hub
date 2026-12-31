<div align="right">
<sub><a href="README.md">English</a> · <strong>Italiano</strong></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg">
    <img alt="NK Hub by Kronos &amp; Kairos: controlli automatici, corsie isolate e verifica indipendente per Google Antigravity 2.0" src="docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

<h3 align="center">Controlli automatici e corsie isolate per Google Antigravity 2.0, di Kronos &amp; Kairos.</h3>

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Core/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-185862?style=flat-square"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-13161B?style=flat-square">
  <a href="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml"><img alt="Grid-7 1,208 Tests" src="https://img.shields.io/badge/Grid--7-1%2C208_Tests-22583F?style=flat-square"></a>
  <a href="nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-22583F?style=flat-square"></a>
  <a href="DECISIONS.md"><img alt="ADRs 58" src="https://img.shields.io/badge/ADRs-58-2F357F?style=flat-square"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-4A545E?style=flat-square"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-8F4C19?style=flat-square">
</p>

| Da dove iniziare | Destinazione |
| :--- | :--- |
| **Installa in 60s** | [Avvio Rapido](#quick-start) · [Guida Installazione](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) |
| **Operatività Quotidiana** | [Runbook Night-Shift](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) |
| **Architettura e Scelte** | [Mappa Libreria](nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [DECISIONS.md](DECISIONS.md) · [Statuto Validatore](nk_genome/validator/CHARTER.md) |
| **Dati e Cronologia** | [Indice Genoma](nk_genome/00_GENOME_INDEX.md) · [Patch Notes](nk_genome/PATCH_NOTES.md) · [quality_baseline.json](nk_tracking/quality_baseline.json) |

Scrivere il primo prototipo con un assistente IA è rapido. Tenere il progetto in ordine dieci sessioni dopo è molto più complicato: le istruzioni si perdono nel contesto, una modifica frettolosa rovina file che funzionavano e i test finiscono riempiti di mock pur di arrivare in fondo. **NK Hub** sposta quei controlli dentro script Python eseguiti da Google Antigravity 2.0 prima che qualsiasi modifica tocchi il codice sorgente.

> [!NOTE]
> **A chi serve:** sviluppatori indipendenti e builder che lavorano in Google Antigravity 2.0 e vogliono verifiche ripetibili senza dover ricreare hook, manifest di lock e pipeline in ogni repository. Chi preferisce configurare strumenti minimali progetto per progetto può usare Antigravity senza NK Hub.

> [!TIP]
> **Come leggere questa pagina:** le sezioni 1–3 spiegano il flusso di lavoro, i vantaggi quotidiani e l'installazione. La sezione 4 scende nei dettagli tecnici: motore hook, lock crittografici, revisione indipendente, elenco script e benchmark misurati.

---

<a id="l0-in-10-seconds"></a>
## 1. Come passa una richiesta da `L0`

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/l0-terminal-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/l0-terminal-light.svg">
    <img alt="NK Hub: esempio dello Specchio Concettuale L0" src="docs/assets/l0-terminal-dark.svg" width="100%">
  </picture>
</p>

Sul disco il motore resta separato dalle app attive e dalle copie di riferimento in sola lettura:

```text
<workspace>/
├── NK_Hub/           # Motore, regole, gate, test e memoria locale
├── NK Proget/
│   ├── Locale/       # App attive (corsie .staging/lanes/ + promozione 2PC)
│   └── Online/       # Mirror di riferimento in sola lettura (scrittura bloccata)
└── .agents/          # Bridge IDE (AGENTS, plugin, skill)
```

Prima che venga modificato un solo file, il router **`L0` (`vibe_sprint_router.py`)** si ferma e prepara un riepilogo breve:

1. **Pulizia dell'input.** Sistema testi scritti di fretta o dettati a voce e definisce un perimetro chiaro.
2. **Specchio Concettuale.** Mostra obiettivo, livello di rischio (`R0..R4`), cartella target (`NK Proget/Locale/<App>`) e strumenti previsti prima di toccare il disco.
3. **Lavoro in corsia isolata.** Dopo la tua conferma, tutte le modifiche finiscono dentro `.staging/lanes/<lane_id>/`. I sorgenti stabili restano fermi finché non arrivano le verifiche.
4. **Verifiche e promozione.** Le verifiche in sola lettura esaminano test reali, limiti anti-mock e sicurezza dei percorsi. Solo alla fine uno scambio atomico porta i file in produzione e aggiorna `DECISIONS.md`.

Il giorno dopo, chiedendo di aggiungere l'invio email, riparti dallo stato già verificato e dal registro delle decisioni senza dover spiegare di nuovo le regole.

---

<a id="why-nk-hub"></a>
## 2. Cosa cambia lavorando ogni giorno

| Senza protezioni | Con NK Hub `2.0.3` | Effetto pratico |
| :--- | :--- | :--- |
| Ripeti regole e agenti a ogni chat | **Router `L0` + `5` workflow su richiesta** | Stesse regole tra sessioni diverse |
| Prompt vaghi o dettati a voce partono subito | **Specchio Concettuale** prima della scrittura | Meno modifiche nella direzione sbagliata |
| Motore, bozze e app nella stessa cartella | Separazione `NK_Hub/`, `NK Proget/Locale/` e `Online/` (RO) | Progetti paralleli più puliti |
| Modifiche scritte sui sorgenti funzionanti | `.staging/lanes/` + **Commit Train Win32 `2PC`** | Codice stabile protetto fino ai controlli |
| La stessa chat valuta il proprio codice | **Audit indipendente `/validate` (`TAS v7`, RO)** | Revisione senza il bias di chi ha scritto il codice |
| Test svuotati per chiudere in fretta | **Guardie AST + `monkeypatch_density <= 0.45`** | Controlli che verificano logica reale |
| Chat lunghe che perdono vincoli e scelte | **Genoma `3-Tier` + `ADR-0001..0058` + capsule** | Continuità anche dopo `/compact` |

**Novità principali della linea `2.0.x`:**

* **Modifiche locali leggere (`Write-Lite` Fase 2, `ADR-0050`).** I ritocchi piccoli scorrono senza attrito dentro limiti `TIER_A` fail-closed (`<= 3` file / `<= 250` LOC su `NK_Hub`; `<= 8` file / `<= 600` LOC su `NK Proget/Locale/*`).
* **Revisione indipendente (`/validate`, `TAS v7`).** Una chat separata in sola lettura esamina il diff senza leggere le giustificazioni di chi ha scritto il codice, esegue il filtro anti falsi positivi e una sandbox isolata, poi genera `SARIF 2.1.0`, metriche `M1..M7` e `fix_handoff.json` con hash SHA-256.
* Cinque workflow (`/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate`) restano inattivi finché un task non li richiama.
* `Night-Shift Queue` esegue lavori `Mode A/B` di notte con interruttore `STOP_QUEUE` e report mattutino, mentre `NK Janitor` pulisce file temporanei orfani, consolida le capsule di handoff e ruota i log.
* `NK_Cabina v4` aggiunge isolamento opzionale dei confini su disco (`ADR-0045`), e `opengrep v2.2.0` gira offline (`SEMGREP_SEND_METRICS=off`) in un modulo dedicato (`ADR-0051`) con `12/12` regole validate.

---

<a id="quick-start"></a>
## 3. Avvio rapido (circa 60 secondi)

Servono **Python `3.11+`** (`3.12+` consigliato) e **Google Antigravity 2.0**. Clona il repository dentro `<workspace>/NK_Hub`:

```bash
git clone https://github.com/erbaldo86/NK-Core.git NK_Hub
cd NK_Hub
```

Lancia l'installer del tuo sistema operativo:

**Windows (PowerShell):**
```powershell
.\nk_docs_and_setup\install.ps1
```

**Linux / macOS (Bash):**
```bash
bash ./nk_docs_and_setup/install.sh
```

Lo script installa [`requirements.txt`](nk_docs_and_setup/requirements.txt), attiva il profilo `generation` mantenendo compatibilità con `standard`, genera le chiavi locali `EX-06`, aggiorna `../.agents/` ed esegue i primi controlli di integrità.

Apri [`nk_docs_and_setup/Antigravity.code-workspace`](nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 e scrivi **`"avvia nk hub"`** (oppure **`"avvia generation"`**).

Per controllare l'ambiente da terminale:

```bash
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```

Lo ZIP One-Click opzionale è disponibile su **[GitHub Releases (latest)](https://github.com/erbaldo86/NK-Core/releases/latest)**. Nella [Guida all'Installazione](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) trovi le note su `ExecutionPolicy`, Drive FS e ambiente POSIX.

<details>
<summary>Tutti i 16 trigger di avvio e i 3 alias rapidi</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
* **Alias rapidi (`3`):** `nk hub`, `nk_hub`, `nkab`.

</details>

---

<a id="technical-deep-dive"></a>
## 4. Approfondimento tecnico

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/arch-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/arch-light.svg">
    <img alt="Pipeline architetturale di NK Hub: hook gate, router L0, corsie operative, /validate in sola lettura, Win32 2PC e lock" src="docs/assets/arch-dark.svg" width="100%">
  </picture>
</p>

### 4.1 Sicurezza e integrità (`S-OMEGA v2.0`, `nk-gate`, `EX-06`, `Win32 2PC`)

Ogni modifica viene classificata prima di essere eseguita o promossa. Così la documentazione resta rapida, mentre gli script critici e i file di lock passano prove più severe:

* **Classificatore a quattro livelli ([`tier_classifier.py`](scripts/_internal/win32_2pc_engine/tier_classifier.py)).**
  * `TIER_A`: documentazione e file di tracking ammessi.
  * `TIER_B`: codice applicativo e test (`6` prove MCP).
  * `TIER_C`: kernel `scripts/`, `.agents/`, `nk_genome/configs/` e chiusura AST transitiva dei verificatori (`9` prove MCP sotto grant `TIER_ALL`).
  * `TIER_REDLINE`: `.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/` e `NK Proget/Online/` (sempre bloccati).
* **Motore hook isolato (`-I -S -B -u`).** [`nk_hook_gate.py`](scripts/nk_hook_gate.py) esegue [`hooks.json`](.agents/plugins/nk-gate/hooks.json) in Python isolato, così `PYTHONPATH` e pacchetti utente non possono interferire. Le letture seguono una corsia veloce sotto `80ms`. Le scritture controllano il gate `L0`, le aree riservate (`EX-06`, `oracle_holdout`, `~/.gemini/` fuori allowlist), il blocco di `git push` da shell (`TURBO_GIT_DENIED`), il blocco di `git config -e/--edit` e le sessioni browser loopback HMAC da `600s`.
* **Server MCP (`9` tool).** [`nk_sovereign_mcp.py`](scripts/nk_sovereign_mcp.py) controlla gli hash dei moduli in RAM (`_VerifiedSourceLoader`, senza fidarsi di `.pyc`) e verifica il sigillo esterno `EX-06` `gov-seal-v1`. Espone: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe` e `nk_git_push` (che rispetta il ruolo del repository, controlla i segreti sui diff e blocca `--force`).
* **Promozione atomica e tre lock SHA-256.** [`win32_2pc_engine.py`](scripts/win32_2pc_engine.py) serializza ogni scrittura con `Win32NamedMutex` e `Seqlock` CAS (`expected_head_seq`). Aggiorna poi in modo atomico [`oracle_lock.json`](nk_tracking/oracle_lock.json) (solo `tests/**` per `ADR-0043`), [`oracle_lock_holdout.json`](nk_tracking/oracle_lock_holdout.json) e [`governance_lock.json`](nk_tracking/governance_lock.json) (`gov-manifest-v2` + `EX-06` `gov-seal-v1`).

### 4.2 Routing `L0`, regimi `R0..R4` e `Write-Lite` Fase 2

| Modalità / Lane / Regime | Tipo di lavoro | Limite di ambito | Controllo attivo |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Domande, analisi e audit RO | `0` scritture su disco | Fast-path `<80ms`, lookup Genoma `O(1)`, `ADR_NONE` |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Modifiche mirate | `<= 3` file / `<= 250` LOC (`NK_Hub`) · `<= 8` / `<= 600` LOC (`Locale/*`) | Allowlist `TIER_A`, `--quality-diff`, swap `2PC` |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Fix e refactor su più file | Lease `NK-Builder-Agent` | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, `3` lock SHA-256 |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Ondate parallele (`/swarm`, `/teamwork`) | `4` agenti `Single-SSOT` + lane | `Pentad 4+1`, `Blind Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 4.3 Audit indipendente `/validate` (`NK-Verify / TAS v7`)

Quando chi scrive il codice lo controlla anche da solo, tende a difendere le proprie scelte. `/validate` separa i ruoli in modo netto (vedi [`nk_genome/validator/CHARTER.md`](nk_genome/validator/CHARTER.md) e [`scripts/nk_verify_engine.py`](scripts/nk_verify_engine.py)):

* **Contesto pulito e sola lettura.** Gira in una chat separata, ignora le spiegazioni di chi ha scritto la patch e non modifica sorgenti né test.
* **Indipendente dal modello.** Usa lo stesso modello attivo scelto dall'utente.
* **Riduzione dei bias.** Spezza il diff in unità atomiche e le riordina in modo deterministico. Un **Adversarial Disprover** confronta i falsi positivi noti in `memories.md` (scartando i casi con `confidence >= 80`), mentre un **Executable Prover** riproduce il problema dentro una sandbox `nk_sandbox_` con allowlist degli import.
* **Sette metriche (`M1..M7`).** `diff_coverage_pct` (`>= 85%`), `diff_mutation_kill_rate` (`>= 80%`), `blast_radius_risk` (`LOW..CRITICAL`), `sarif_verified_density` (`>= 0.80`), `executable_proof_rate`, `disprover_fp_rejection_rate` e `calibration_f2_score` (`>= 0.80`).
* **Output canonico.** Salva `audit_sarif.json` (`SARIF 2.1.0`), `audit_report.md` e `fix_handoff.json` con hash SHA-256 dentro `nk_tracking/reports_and_briefs/audits/<audit_id>/`.

### 4.4 Agenti, skill e workflow su richiesta

I `4` sub-agenti foglia mantengono `enable_subagent_tools: false` ed `enable_mcp_tools: false`. Solo l'orchestratore Hub (`DOM-01`) richiama `research`, `browser`, `image-generator` e `nk-sovereign-mcp`.

| Nodo / Dominio | Skill (`6`) | Sub-agente (`4`) | Scrittura | Ruolo |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | Host MCP | Routing `L0`, `R0..R4`, `Tensor-RSI`, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Python async, SQLite WAL, UI Next.js in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `SAST L1..L3`, AppSec, sandbox DAST, `SBFL Ochiai` |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` gate `CRV 6.0`, Blind Panel, `3` lock ed `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | Genoma `3-Tier`, [`PATCH_NOTES.md`](nk_genome/PATCH_NOTES.md), capsule di handoff |

| Workflow | Perimetro | Come funziona |
| :--- | :--- | :--- |
| **`/swarm`** | `NK_Hub` | Corsie parallele in `.staging/lanes/` (`workspace="inherit"`) + `2PC` |
| **`/teamwork`** | `NK Proget/Locale/*` | Branch isolato (`workspace="branch"`) + `--external-app` |
| **`/adr`** | `DECISIONS.md` | MADR-Lite (`<= 250` parole) + catena SHA-256 + invarianti AST |
| **`/rsi`** | `scripts/rsi_loop.py` | Ciclo limitato di auto-miglioramento con gate rigoroso |
| **`/validate`** | Sessione pulita RO | `nk_verify_engine.py` (`TAS v7`, `M1..M7`, `SARIF 2.1.0`) |

### 4.5 Operatività autonoma e controlli di confine

* **`Night-Shift Queue` (`nk_night_queue.py`, `ADR-0042`).** Esegue lavori `Mode A/B` su branch dedicati `night/*` con grant `TIER_B_OVERNIGHT`, sentinel `STOP_QUEUE` e report `MORNING_REPORT_*.md` non tracciati. Dettagli in [NIGHT_SHIFT_RUNBOOK.md](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md).
* **`NK Janitor` (`nk_janitor.py`, `ADR-0043`).** Elimina temporanei orfani, consolida `handoff_capsule.json`, ruota `session_anchor.jsonl` e richiama `cabina_sweep.py`.
* **`NK_Cabina v4` (`ADR-0045`).** Isolamento opzionale dei file con allowlist `_CABINA_DATA_EXTS`, `18` estensioni eseguibili bloccate, guardie NTFS su hardlink/junction e promemoria `L0` una volta per `epoch`.
* **`opengrep v2.2.0` (`ADR-0051`).** Separato in `opengrep_runner.py` e `npm_audit_runner.py` (`appsec_engine.py` sceso da `923` a `709` LOC), con `12/12` regole validate offline (`SEMGREP_SEND_METRICS=off`) e verdetti chiari a quattro stati (`PASS` / `UNVERIFIED` / `TOOL_MISSING` / `FAIL`).

### 4.6 Inventario degli script (`24` indicizzati) e benchmark verificati

<details>
<summary>Espandi i 24 script indicizzati (nk_registry_manifest.json) e le metriche v2.0.3</summary>

[`nk_registry_manifest.json`](nk_genome/nk_registry_manifest.json) elenca **`24` script** (`20` facade top-level, `_boot.py`, `_hook_inline_helpers.py` e `2` schemi `L0`) supportati da **`229` file `.py`** sotto `scripts/`. Il grafo degli import ha `0` cicli Tarjan, le facade restano `<= 600` LOC e i moduli `_internal/` stanno entro `800` warning / `1,200` hard LOC (`ADR-0041`).

| Dominio (`domain_id`) | Script indicizzati (`24` chiavi esatte) |
| :--- | :--- |
| **`DOM-01`** *(Gov & Routing, `10`)* | `adr_engine.py`, `nk_hook_gate.py`, `nk_night_queue.py`, `nk_session_bootstrap.py`, `nk_sovereign_mcp.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py` |
| **`DOM-02`** *(Ideazione & Arch)* | Usa `ast_guard_validator.py --repo-map`, `nk_session_bootstrap.py --scaffold-external` e `--probe-env` |
| **`DOM-03`** *(Build & Heal, `4`)* | `builder_mutation_gate.py`, `platform_runner.py`, `_boot.py`, `_hook_inline_helpers.py` |
| **`DOM-04`** *(Audit, DAST & Verify, `7`)* | `ast_guard_validator.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_transcript_tools.py`, `nk_verify_engine.py`, `rsi_convergence_engine.py`, `rsi_loop.py` |
| **`DOM-05`** *(Memoria & Release, `3`)* | `nk_janitor.py`, `nk_session_handoff.py`, `quality_baseline_manager.py` |

**Metriche verificate `v2.0.3` (Schema `v4.3`):**

| Metrica | Valore live | Soglia / Budget |
| :--- | :--- | :--- |
| **Suite Grid-7** | **`1,208/1,208` verdi** (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) | `0` falliti, `0` skipped |
| **Contratti e file di test** | **`98/98`** (`C-001..C-098`) · `57` file target (`62` `.py` in `tests/`) | `100%` parità contratti |
| **Copertura Statement / Branch / Combinata** | **`92.63%`** / **`86.72%`** / **`90.91%`** | Soglie QBM `>= 92.46%` / `>= 86.22%` / `>= 90.64%` |
| **NVMe locale Full-Grid + Coverage** | **`41.06s`** | `<= 60.0s` ratchet locale |
| **CI cross-OS a passata singola** | `ubuntu-latest` (`~48s` AWS / `79s` Azure) · `windows-latest` (`~80–86s`) | `<= 110.0s` Ubuntu · `<= 120.0s` Windows |
| **`monkeypatch_density`** | **`0.4332`** baseline registrata | `<= 0.45` |
| **Cicli Tarjan e limiti moduli** | **`0` cicli** · `229` `.py` in `scripts/` | Top-level `<= 600` · `_internal/` `800` warn / `1,200` hard |
| **Catena hash ADR** | **`58` ADR** (`ADR-0001..ADR-0058`) | `adr_engine.py --verify --check-invariants` |

</details>

---

<a id="scope-and-trade-offs"></a>
## 5. Limiti e compromessi

* **Legato ad Antigravity.** NK Hub è costruito per **Google Antigravity 2.0** con **Python `3.11+`**, appoggiandosi direttamente ai suoi hook e plugin.
* **Serve un disco locale.** Lavora su cartelle NTFS o POSIX locali. Non lanciare `pytest` direttamente su Drive FS cloud (`G:\`): usa `platform_runner.py --pytest-isolated`, che clona in sicurezza su `%TEMP%`/NVMe.
* **Più passaggi per gli script rapidi.** Hook fail-closed, sigilli `EX-06` e swap `2PC` ripagano sui progetti che durano settimane. Per uno script usa e getta si fa prima in chat libera.
* **Pensato per un singolo sviluppatore.** Non include orchestrazione multi-tenant né server RBAC di team.

---

<a id="roadmap-and-governance"></a>
## 6. Roadmap, contributi, sicurezza e licenza

**Roadmap:**
- [x] `v2.0.0` — Refactor unificato: `Night-Shift Queue`, `NK Janitor`, CI a passata singola, `oracle_lock.json` limitato a `tests/**`
- [x] `v2.0.1`–`v2.0.2` — Promemoria `L0` di `NK_Cabina` e hardening dei confini
- [x] `v2.0.3` — Split `write_gate_targets.py`, runner `opengrep v2.2.0`, parità POSIX `EX-06`, fix mirror `LICENSE`/`docs`, nuova grafica dark/light e vetrina bilingue (`1,208` test, `98/98` contratti, `58` ADR)
- [ ] `v2.1` — Nuove fixture di calibrazione `TAS v7` e altri template `NK Proget/Locale/*`
- [ ] `v2.2` — Esportazione automatica della telemetria verso i report mattutini `Night-Shift`

**Link utili:**
* [CONTRIBUTING.md](CONTRIBUTING.md)
* [SECURITY.md](SECURITY.md)
* [DECISIONS.md](DECISIONS.md) (`ADR-0001..ADR-0058`)
* [nk_genome/PATCH_NOTES.md](nk_genome/PATCH_NOTES.md)
* [.github/workflows/ci.yml](.github/workflows/ci.yml)
* [Licenza MIT](LICENSE)

---
<p align="center"><sub>NK Hub <code>v2.0.3</code> · by Kronos &amp; Kairos · Core ABI <code>1.0.0-Generation</code> · <code>ADR-0001..ADR-0058</code></sub></p>
