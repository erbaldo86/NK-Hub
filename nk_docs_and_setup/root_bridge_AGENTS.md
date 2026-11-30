# Bridge di Scoperta Root: Ecosistema Antigravity (NK Hub Generation v1.0.0-Generation)

> **Root Sovrana:** `NK_Hub` | **Costituzione Completa:** `NK_Hub/.agents/AGENTS.md`.  
> **Versione:** `1.0.0-Generation` / `S-OMEGA v1.1` | **Milestone:** `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` | **Profilo:** `generation` (fallback `carbon`).  
> **Standard:** `[RULE-STE100]` (`<= 20` parole per frase, zero trattini spaziati).

---

## 1. Indirizzamento Immediato Zero-Discovery (`O1`)
* La root sovrana di `NK_Hub` risiede in `NK_Hub/`; la costituzione completa è `NK_Hub/.agents/AGENTS.md`.
* I manifesti `.agents/skills.json` e `.agents/plugins.json` montano `11 skill`, `6 sub-agenti` e `nk-gate`.
* I progetti attivi risiedono in `NK Proget/Locale/<Nome>/`; `NK Proget/Online/` è in sola lettura.
* Nessun agente scansiona la directory padre prima del bootstrap.

## 2. Bootstrap Fast-Stat e Onboarding Single-Pass (`O2` + `O3`)

### [RULE-00.4] SESSION_BOOTSTRAP_ENFORCEMENT
* Se `SessionStart` riporta `cache_hit=True`, salta il bootstrap manuale.
* Altrimenti esegui `python -B -u NK_Hub/scripts/nk_session_bootstrap.py` (`TTL 900s`, `NK_MODEL_PROFILE=generation`, fallback `carbon`).
* Blocca ogni operazione se il bootstrap restituisce `FAIL`.

### [RULE-00.5] UNIFIED_ONBOARDING_DASHBOARD_MANDATE
* I `16` trigger d'avvio (`8` legacy, `8` generation) attivano `ONBOARDING_BYPASS_VERIFIED` in un singolo passaggio.
* Esponi subito la dashboard `NK-Orchestrator` a `10 nodi` (`[0]..[9]`) con `Modalità Diretta` e `Modalità Goal-Driven`.
* Non invocare un secondo round-trip su `NK_Hub/scripts/vibe_sprint_router.py` per i trigger d'avvio.

## 3. Regole Invarianti, `TIER_A` e Sicurezza I/O Windows
* Per prompt non esenti esegui `python -B -u NK_Hub/scripts/vibe_sprint_router.py --meta-prompt-gate --prompt "<testo>" --conversation-id <id>`.
* Se modifichi requisiti approvando un piano, riesegui `--meta-prompt-gate` e mostra lo Specchio L0.
* Opera in `NK_Hub/.staging/lanes/<lane_id>/` (`batch <= 3`) e promuovi via `NK_Hub/scripts/win32_2pc_engine.py` (`[RULE-00]`).
* Il fast-path `TIER_A` è esente da `ACTIVE.json`; rispetta topologia `2-Tier` (`[RULE-01]`) e `[RULE-STE100]`.

### [RULE-WIN32-ISOLATED-PYTEST] NVME_ISOLATED_PYTEST_MANDATE
* Esegui `pytest` solo su NVMe locale via `python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated` (mai su Drive FS).
