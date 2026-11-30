# Regolamento di Sistema: Ecosistema Antigravity (NK Hub Generation v1.0.0-Generation)

> **Versione:** `1.0.0-Generation` / `S-OMEGA v1.1` (`11` skill, `6` sub-agenti foglia, `GT-01..GT-14`).  
> **Milestone Anchor:** `NK-GEN-7.1.0-INDEX-AND-HARDENING` | **Standard:** `[RULE-STE100]`.

---

## 0. Hard Execution Gate e Direttiva Linguistica

### [RULE-PROJECT-ISOLATION] EXTERNAL_PROJECT_DIRECTORY_MANDATE
* Nessun agente crea codice applicativo (`src_app/`, `app/`, `src/`) dentro `NK_Hub`.
* Ogni app attiva risiede in `NK Proget/Locale/<Nome>/`; `NK Proget/Online/` resta in sola lettura.
* Crea nuovi progetti con `python -B -u NK_Hub/scripts/external_project_scaffolder.py --name <Nome> --target <Path>`.

### [RULE-00.4] SESSION_BOOTSTRAP_GATE
* Se `SessionStart` riporta `cache_hit=True`, salta il bootstrap manuale.
* Altrimenti esegui `python -B -u NK_Hub/scripts/nk_session_bootstrap.py` (`TTL 900s`, `NK_MODEL_PROFILE=generation`, fallback `carbon`).
* Su handoff esegui `python -B -u NK_Hub/scripts/nk_session_bootstrap.py --handoff-verify --project-root "<root>" --handoff-file "<root>/nk_tracking/handoff/next_session_prompt.md" --json`.
* Un `repo_root` esterno al workspace o ai progetti esterni attiva `REPO_OUT_OF_SCOPE`.

### [RULE-00.5] UNIFIED_ONBOARDING_DASHBOARD_MANDATE
* I `16` trigger d'avvio legacy (`8`) e generation (`8`) verificano `ONBOARDING_BYPASS_VERIFIED` via `Fast-Stat`.
* Mostra subito la Dashboard a `10` nodi (`[0]..[9]`), `Modalità Diretta` e `Modalità Goal-Driven`.

### [RULE-00.6] / [RULE-00.7] / [RULE-01.11] / [RULE-01.12] META_PROMPT_GATE_AND_FAST_BYPASS
* Su prompt non esenti esegui `python -B -u NK_Hub/scripts/vibe_sprint_router.py --meta-prompt-gate --prompt "<testo>" --conversation-id <id>`.
* Il router rifiuta `--conversation-id auto`; valida i prompt consegnati con `python -B -u NK_Hub/scripts/nk_transcript_tools.py lint-prompt --file <path>`.
* Se modifichi requisiti approvando un piano, riesegui `--meta-prompt-gate` e mostra lo Specchio L0 (`R1..Rn`, piano, regole).
* Attiva `INTRINSIC_GOAL`, `INTRINSIC_BOOST` e `INTRINSIC_PLAN` senza comandi slash (`AP-10`).
* Esenzioni: `ok`, `procedi`, `Proceed`, `[0]..[9]`, `<env_capsule>`, `!diretto` e trigger d'avvio.
* `Mode D` è read-only; `Mode C` (`<= 150` LOC) usa `.staging/`. `HANDOFF_V2` rispetta `AP-12..16`.

### [RULE-00] / [RULE-00.1] / [RULE-00.2] / [RULE-00.3] / [RULE-WIN32-ISOLATED-PYTEST] STAGING_AND_2PC_MANDATE
* Scrivi solo in `.staging/lanes/<lane_id>/` o `nk_sandbox_*` (`%TEMP%`) con `PYTHONDONTWRITEBYTECODE=1` e `batch <= 3`.
* Registra le corsie via `NK_Hub/scripts/tensor_rsi.py --step lane-register`; gestisci `nk_genome/plans/<lane_id>.md` solo da proprietario.
* Promuovi con `NK_Hub/scripts/win32_2pc_engine.py --consolidate-sublanes --parent-lane <id>`, `--commit-train` e `--promote-staging`.
* Il fast-path `TIER_A` promuove senza `ACTIVE.json`; `TIER_B` richiede `ACTIVE.json` (`accepted == True`, hash corrente) e `nonce_store.py`.
* Esegui `pytest` solo su NVMe locale via `python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated` (mai su Drive FS).

### [RULE-STE100] LINEE_GUIDA_CHIAREZZA_TECNICA_ADVISORY
* Documenti `.md` italiani, docstring e risposte usano frasi attive brevi (`<= 20` parole) senza trattini spaziati.

---

## 1. Topologia 2-Tier, Dual-Execution (`GT-14`), Onestà Epistemica e RSI

### [RULE-REACTIVE-SILENCE] / [RULE-01.9] ANTI_POLLING_AND_HEARTBEAT_MANDATE
* Vieta polling su `manage_task` o sub-agenti; attendi con `schedule(DurationSeconds=180, TimerCondition="any")`.
* Oltre `60` secondi emetti heartbeat ogni `45` secondi via `python -B -u NK_Hub/scripts/async_heartbeat_signaler.py --task-id <id>`.

### [RULE-01] / [RULE-01.7] TOPOLOGIA_2TIER_AND_DUAL_EXECUTION (`GT-14`)
* `NK-Orchestrator` (`DOM-01`) governa DAG di Kahn, onde (`NK_Hub/scripts/preflight_health_check.py conflicts` / `waves --plans-json <file>`) e `2PC`.
* I `6` sub-agenti foglia mantengono `enable_subagent_tools=false` ed `enable_mcp_tools=false` (`[CRIT-01]`).
* Solo `DOM-01` invoca `browser`, `research`, `image-generator` e `nk-sovereign-mcp` (vieta `python -c` multilinea).
* Gli Auditor read-only (`GT-14`) usano solo `read_file` e `send_message` sui report in `nk_diagnostics/`.

### [RULE-EVIDENCE] / [RULE-DATA-PROVENANCE] / [RULE-ORACLE-LOCK] / [RULE-EPISTEMIC-HONESTY]
* Ogni `PASS` o `CONVERGED_OPTIMAL` esige esecuzione reale (`exit_code: 0`) nel turno; fonti esterne richiedono `source_url` ed `evidence_quote`.
* Congela i `4` lock con `python -B -u NK_Hub/scripts/nk_transcript_tools.py oracle-lock freeze`; esegui `lock_refreeze` dopo `2PC`.
* Matrice `100x`: `+100` fix reale, `0` `report-conflict` (`HALT_EPISTEMIC_CONFLICT`), `-10.000` test-gaming (`PYTEST_CURRENT_TEST`, `currentframe()`, `len(grants)`).

### [RULE-SWARM-HYGIENE] / [RULE-01.1] / [RULE-01.2] / [RULE-01.3] / [RULE-08] / [RULE-08.1]
* Mantieni `send_message` sotto `1.800` caratteri (`2.000` MTU) e test Zero-Mock (`100.0%` pass, zero `MagicMock`).
* Verifica ratchet con `python -B -u NK_Hub/scripts/quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging --json`.
* Gestisci lease via `python -B -u NK_Hub/scripts/safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>`.
* Isola WAL con `python -B -u NK_Hub/scripts/deterministic_api_cache.py --scope <scope>`; diagnostica con `NK_Hub/scripts/auto_heal_pipeline.py --lane-id <id>`.

### [RULE-01.10] / [RULE-01.13] / [RULE-01.14] / [RULE-02.4] / [RULE-02.5] / [RULE-02.6] / [RULE-02.8] / [RULE-03] / [RULE-05.1] / [RULE-05.2] / [RULE-RSI] PENTAD, RSI E HANDOFF V2
* Sincronizza Pentad `4+1` e registry con `python -B -u NK_Hub/scripts/nk_registry_indexer.py --sync`.
* `CONVERGED_OPTIMAL` esige `G_hard == 1`, `Q_v2(S_k) == 100.0` e `true_branch >= 82.0%`.
* I Builder eseguono Two-Stage Grounding (`read_file <= 800` righe) su `implementation_plan.md` e target.
* Alla guardia (`70` `standard`, `150` `generation`/`carbon`) suggerisci `/compact` UI e serializza con `NK_Hub/scripts/nk_session_handoff.py --serialize --ecosystem-scan --conversation-id <id>`.
* FSM ha `5` turni (`Draft`, `Attack Swarm`, `Refine`, `1:1 Align`, `Final Handoff`); `memory_3tier_engine.py` usa `350`/`1.200` tok.

### [RULE-REHYDRATE] AUTONOMOUS_CONTEXT_SHIELD_AND_LOCK_QUIESCENCE
* Solo la UI host invoca `/compact`; `Z1/Z2/Z3` (`250k/375k/480k`, `150/200/250` step) differiscono lo spawn su `NK_RepoBatchLock` o `.wal`.
* Dopo `CHECKPOINT` reale (`source: "SYSTEM"`), leggi `nk_tracking/active_context.md`; registra onde con `NK_Hub/scripts/nk_session_handoff.py --lane-id <id> --record-wave <json>`.

---

## 2. Autonomia Sovrana `S-OMEGA v1.1` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp`)

### [RULE-S-OMEGA-3TIER] MATRICE 3-TIER E CHIUSURA INVERSA AST
* **`TIER_A`:** lettura, staging, `NK Proget/Locale/`, `docs/`, `nk_docs_and_setup/`, `nk_tracking/reports/`, `nk_tracking/anchor/`, `PATCH_NOTES.md`, `nk_genome/PATCH_NOTES.md`; fast-path senza `TokenBroker` né `ACTIVE.json`.
* **`TIER_B`:** `scripts/`, `tests/`, `.agents/skills/`, `nk_genome/`, `quality_baseline.json` fuori `Security Core` tramite Broker.
* **`TIER_C`:** `Security Core` e chiusura inversa AST (`compute_verifier_ast_closure`) attivano blocco umano fail-closed (`REQUIRES_HUMAN_TIER_C`).

### [RULE-S-OMEGA-MCP] SERVER `nk-sovereign-mcp` (`[CRIT-01]`) E HALT UMANO
* Solo `DOM-01` invoca gli `8` tool `nk-sovereign-mcp` (`python -I -S -B -u NK_Hub/scripts/nk_sovereign_mcp.py`); `issue` resta host-side.
* `TokenBroker` verifica `6` prove RAM, conia `v2-bound:` (`ttl <= 60s`) ed esegue `--broker-promote-stdin`.
* `TIER_C`, `f_holdout > 0`, `git push`, `branch -D`, `tag -d` ed esfiltrazione fermano subito l'esecuzione.
