# REMEDIATION_PLAN — Phase 3 Architect + Critic Consensus (`ext_cert_nk_hub_v1`)

> **Generato:** `2026-12-20T02:50:13.404271+00:00`
> **Processo:** Confronto a 2 agenti (`nk_architect` -> `nk_critic_rsi_auditor`, `Model="inherit"`).
> **Stato finding mappati (`143` totali):** `nk_cert_s1_verify=74`, `nk_cert_s2_router=37`, `nk_cert_s3_gov_tests=24`, `CABINA_HANDOFF=8`.
> **Disgiunzione:** `VERIFICATA MATHEMATICALLY` (`0` overlap tra sub-lane, `0` overlap con tutti i `28` file di `cabina_remed_r1`, `0` overlap con i `3` lock).

## 1. Matrice Decisionale Architect + Critic (Cluster 1..6)

| Cluster | Opzioni Valutate | Scelta Finale | Verdetto Critic | Vincoli Obbligatori Critic per Fase 4 |
| :--- | :--- | :--- | :--- | :--- |
| **C1: `prover_sandbox.py`** (`s1`) | A) Patch denylist · B) Import allowlist + PEP 578 pre-import + pre-copy secret filter · C) Container OS | **B** | `ADOPTED_WITH_CONSTRAINTS` | **Mantenere `format`/`format_map` bloccati** (gadget C-level attr traversal), restringere solo `replace`; mantenere `import pytest` bloccato in AST gate (`:587`); provare hook pre-`import pytest` in subprocess `-I -S` reale Windows; preservare token `_SANDBOX_BOOTSTRAP` (`:590`) e fix `\\?\UNC\`; aggiornare `:262,471` se si introduce marker `NK_REPRO_ASSERT_FAIL`. |
| **C2: `NK-Verify / TAS v7`** (`s1`+`s3`) | A) Solo mypy/UTF-8 · B) Allineamento contratti fail-closed + scoping + wiring M1/M2 · C) Wrapper solo SARIF | **B** | `ADOPTED_WITH_CONSTRAINTS` | Riallineare le `5` asserzioni in `test_nk_verify_cleanroom_fast.py` (`handoff_contract:494-497`, `lens_panel:502-504`, `M6:309`, `blast_radius:443`, `dynamic_probes:460`); coordinare `calibration.py` (`s1`) con `manifest.json` (`s3`) (`recall>=0.80, fpr==0.0`); preservare exit `0` su `UNVERIFIED` (`:370`), non-zero solo su `FAIL`; `# nosec B105` mirato solo se necessario su `lens_panel.py:21`. |
| **C3: `Write-Lite` Phase 2, Cleanroom & 2PC** (`s2`) | A) Patch denylist · B) Allowlist fail-closed + guard hardening + reparse pre-`.resolve()` · C) Revert ADR-0047 | **B (reworked)** | `ADOPTED_AFTER_REWORK` | **Mantenere `is_validator_cleanroom_prompt` PRE-HMAC in `pre_invocation_l0.py:617`** (no regressione UX `/validate` `:73-76`); rafforzare `validator_cleanroom_guard.py` (`NFKC`, `\u00ad`, verbi/distruttivi, charset `run_id`); per `B-09` usare TTL stateless su `generated_at` in `validator_routing.py` senza rompere `handoff_contract.v1`; per `B-10` (`changed_lines=None`) stimare LOC dai file su disco oppure aggiornare esplicitamente `:141-143,490,761`; per `B-03` decidere chiaramente root `*.py` nelle app esterne (allineando `:488,559,586,612,655,715,757`); `B-07` `GetLongPathNameW` solo `os.name=='nt'`; `B-39` non rimuovere parsing `<USER_REQUEST>`; verificare `B-37/B-38` contro `test_g2*`/`test_ws5*`. |
| **C4: `AppSec` & `nk_appsec_doctor`** (`s2`) | A) Solo `'scripts'` · B) Fix fail-closed completo + regex lineari + opengrep rules · C) Solo esterni | **B** | `ADOPTED_WITH_CONSTRAINTS` | `B-20`: bandit `rc!=0` con JSON vuoto -> **`UNVERIFIED`** (coerente con `sarif_normalizer.py:159` e `:557`); preservare `-s B101` (`test_startup_optimization_fast.py:642`) e firma `appsec_engine._resolve_opengrep_bin` (usata da `s1`); riallineare `test_nk_verify_cleanroom_fast.py:152-155` se `_CORE_TOOLS` include `opengrep`/`hypothesis`. |
| **C5: QBM `v4.3`, ADR, Docs & Tests** (`s3`) | A) Alzare soglie JSON · B) Fix root-cause `ratchet_helpers:185` + `benchmark_runner:494,594` + sync docs/grid/tests · C) Schema v5 | **B** | `ADOPTED_WITH_CONSTRAINTS` | **NON aggiungere `invoke_subagent`/`run_command` a `NK-Security-Auditor/SKILL.md`** (`registry_taxonomy.py:85,89` li vieta!): correggere solo la prosa di `validate.md`/`SKILL.md` (orchestratore lancia CLI/subagenti). `invariants.py:392` fail-closed **solo** se `DECISIONS.md` è cancellato, reparse o assente su `HUB_SOVEREIGN`. Aggiornare path esatti (`.agents/plugins/nk-gate/agents/NK-Builder-Agent.md`, `NK-Scribe-Agent.md`, `.agents/skills/NK-Security-Auditor/references/mode_validate_cleanroom.md`) e `test_vibe_eval_and_coverage_fast.py:228` (`v4.2` -> `v4.3`), mantenendo i tetti byte/LF/STE su `:217`. Zero tocchi ai `10` metadati condivisi di `cabina_remed_r1`. |
| **C6: `cabina_remed_r1`** (`CABINA_HANDOFF`) | Solola scrittura del dossier handoff | **Handoff** | `ADOPTED_WITH_CONSTRAINTS` | Inventario corretto: **`28` file staged (`18` `declared_write_set` + `10` metadati condivisi)**. Zero modifiche a `.staging/lanes/cabina_remed_r1/`. |

---

## 2. Architettura Swarm a `3` Sub-Lane Disgiunte (Fase 4)

### Sub-Lane 1: `nk_cert_s1_verify` (`74` finding)
* **`declared_write_set` (`10` file):**
  * `scripts/nk_verify_engine.py`
  * `scripts/_internal/nk_verify_engine/__init__.py`
  * `scripts/_internal/nk_verify_engine/prover_sandbox.py`
  * `scripts/_internal/nk_verify_engine/sarif_normalizer.py`
  * `scripts/_internal/nk_verify_engine/dynamic_probes.py`
  * `scripts/_internal/nk_verify_engine/lens_panel.py`
  * `scripts/_internal/nk_verify_engine/calibration.py`
  * `scripts/_internal/nk_verify_engine/handoff_contract.py`
  * `scripts/_internal/nk_verify_engine/blast_radius.py`
  * `tests/test_nk_verify_cleanroom_fast.py`
* **Budget LOC (`ADR-0048`):** `nk_verify_engine.py` `285 -> ~365 / 400`, pacchetto `nk_verify_engine/**/*.py` `1599 -> ~2120 / 2400`.
* **Test chiave da aggiungere/aggiornare:** esecuzione reale subprocess `-I -S` su `nk_sandbox_` per `B-01` (`_pickle`, `logging.config`), `B-02` (parent `_getfinalpathname`), `A-18/B-15` (exit code `1`), `A-19` (`str.replace` OK, `str.format` bloccato); test `A-26` (hunk `'---'`/`'+++'`), `A-31` (`DISPROVED` bassa confidenza), `A-40/41` (calibrazione), `F-002/003/004/005` (`--base-ref` untracked, `gitleaks` scoped, UTF-8, `M1/M2`).

### Sub-Lane 2: `nk_cert_s2_router` (`37` finding)
* **`declared_write_set` (`11` file):**
  * `scripts/_internal/vibe_sprint_router/validator_routing.py`
  * `scripts/_internal/vibe_sprint_router/intent_track_classifier.py`
  * `scripts/_internal/vibe_sprint_router/envelope_builder.py`
  * `scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py`
  * `scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py`
  * `scripts/_internal/nk_hook_gate/pre_invocation_l0.py`
  * `scripts/_internal/win32_2pc_engine/tier_classifier.py`
  * `scripts/_internal/ast_guard_validator/appsec_engine.py`
  * `scripts/nk_appsec_doctor.py`
  * `nk_genome/configs/opengrep_rules/nk_core_security.yml`
  * `tests/test_write_lite_phase2_fast.py`
* **Budget LOC (`ADR-0048`/`ADR-0049`):** `validator_routing.py` `446 -> ~555 / 580`, `intent_track_classifier.py` `599 -> ~655 / 680`, `envelope_builder.py` `599 -> ~640 / 680`, `ast_risk_and_capsule.py` `565 -> ~615 / 650`, `validator_cleanroom_guard.py` `128 -> ~195 / 220`, `nk_appsec_doctor.py` `397 -> ~437 / 600` (`ADR-0041`).
* **Test chiave da aggiungere/aggiornare:** test negativi `B-03` (`active.json`, `canary_v1.json`, `foo/.git/config`, `setup.py` -> non-`TIER_A`), `B-07` (8.3 `os.name=='nt'`), `B-08` (missing `workspace_root`), `B-09` (TTL stale `fix_handoff.json`), `B-16/17/18` (`NFKC`, `\u00ad`, `del`, `lancia`, BiDi `run_id`), `B-24/25/26` (`read_only`/`/validate`/`tests/holdout/`), `B-31/32/33` (junction pre-`.resolve()`, 8.3, untrusted `adr_engine`), `B-05/19/20/21/22` (`appsec_engine` `'scripts'`, finding non vuoti, bandit `rc!=0` -> `UNVERIFIED`).

### Sub-Lane 3: `nk_cert_s3_gov_tests` (`24` finding)
* **`declared_write_set` (`21` file):**
  * `DECISIONS.md`
  * `scripts/_internal/quality_baseline_manager/ratchet_helpers.py`
  * `scripts/_internal/quality_baseline_manager/benchmark_runner.py`
  * `scripts/_internal/quality_baseline_manager/ratchet_core.py`
  * `scripts/_internal/adr_engine/invariants.py`
  * `scripts/_internal/nk_session_handoff/registry_taxonomy.py`
  * `nk_genome/configs/tensor_rsi/test_grid_manifest.json`
  * `nk_genome/validator/CHARTER.md`
  * `nk_genome/validator/memories.md`
  * `nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json`
  * `.agents/AGENTS.md`
  * `.agents/workflows/validate.md`
  * `.agents/rules/rsi_and_sovereign_cli.md`
  * `.agents/plugins/nk-gate/agents/NK-Builder-Agent.md`
  * `.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md`
  * `.agents/skills/NK-Python-Async-Builder/SKILL.md`
  * `.agents/skills/NK-Security-Auditor/SKILL.md`
  * `.agents/skills/NK-Security-Auditor/references/mode_validate_cleanroom.md`
  * `tests/test_g0_fast.py`
  * `tests/test_startup_optimization_fast.py`
  * `tests/test_vibe_eval_and_coverage_fast.py`
* **Azioni chiave:** append `ADR-0048` + `ADR-0049` in `DECISIONS.md` (Gate 0 prima del consolidamento!); fix `ratchet_helpers.py:185` (`>= (4,3) -> EXTERNAL_APP_TESTS_CEIL`) e `benchmark_runner.py:494,594` (no copia coverage wall-time in `pytest_duration_s`, verifica `_format_qbm_live_result` con `None`); fix `invariants.py:392` (`HUB_SOVEREIGN`/deleted/reparse only); aggiornamento `test_grid_manifest.json` (`test_write_lite_phase2_fast.py`, `carbon` -> neutrale, cap stale); aggiornamento `CHARTER.md` (`M4`/`M6`/`DISPROVED_EXEC`), `memories.md` (schema ancorato + TTL + `FP-003` caveat), `manifest.json` (`POS-022/026`, hints `POS-023/029/030`, near-miss negatives); fix `test_g0_fast.py` (mutex univoco per processo, `F-011`), `test_startup_optimization_fast.py:646` (pragma `gitleaks:allow`, `B-45`), `test_vibe_eval_and_coverage_fast.py:217,228` (`v4.3` preservando byte/LF/STE).
* **Nota igiene `F-015`:** i `19` file scratch residui in `nk_tracking/reports_and_briefs/audits/rsi_panel_*` non rientrano nelle 3 lane di codice (eventuale cleanup separato solo a chiusura).

### Prova Automatica di Disgiunzione
```json
{
  "s1_vs_s2": [],
  "s1_vs_s3": [],
  "s2_vs_s3": [],
  "s1_vs_cabina": [],
  "s2_vs_cabina": [],
  "s3_vs_cabina": [],
  "all_vs_redline": []
}
```

---

## 3. Testi Definitivi Pre-Validati (`ADR-0048` & `ADR-0049` — `ADR-0050` NON necessario)

> Validati in memoria tramite `parse_decisions_md` + `compute_adr_event_sha256` (`raw_phase3/adr_draft_validation.json`): entrambi `<= 250` parole, zero token di modelli/vendor, `supersedes` in formato testuale separato da virgola (compatibile con `chain_and_prompt.py:64-66`), tutti gli invarianti pregressi preservati.

```markdown
## ADR-0048: Hardened NK-Verify Clean-Room Engine, Sandbox Allowlist & Cleanroom Guard
- status: ACCEPTED
- date: 2026-12-20
- supersedes: ADR-0046
- invariants: [{"type":"require_file","path":"scripts/nk_verify_engine.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py"},{"type":"require_file","path":"nk_genome/validator/CHARTER.md"},{"type":"require_file","path":".agents/workflows/validate.md"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","symbol":"build_validator_cleanroom_nudge"},{"type":"max_loc","scope_glob":"scripts/nk_verify_engine.py","limit":400},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","limit":220},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*vibe_sprint_router*"},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py"},{"type":"max_package_loc","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py","limit":2400}]
- prev_event_sha256: fa4c09c57189568d07c3cef8703c687572554fcbc4fd37f3cc75f4a8a4bbc0bb
- event_sha256: 72e5bd6bfe1f9f19593aa282a1b98e2a8b85fa23ac457c951e50905414011030

Context: External Clean-Room audit found P0/P1 defects in prover_sandbox.py (unsafe import blocklist, lexical write fallback), nk_verify_engine.py (untracked diff gap, missing M1/M2 CLI wiring, 22k scanner noise, DISPROVED fall-through, calibration skew), and validator_cleanroom_guard.py (NFKC and verb gaps), while ADR-0046 LOC caps sit at 1599/1600.
Opzioni: A) Patch blocklists inside existing 1600 LOC cap; B) Rewrite engine as external container wrapper; C) Adopt strict sandbox import allowlist, fail-closed pre-import audit hooks, scoped SARIF/calibration parity, and hardened cleanroom guard with bounded LOC headroom.
Decision: Adopt Option C, raising nk_verify_engine.py to 400 LOC, validator_cleanroom_guard.py to 220 LOC, and nk_verify_engine package to 2400 LOC while keeping format/format_map blocked and preserving every ADR-0046 symbol, import, and cycle invariant.
Conseguenze: Closes sandbox escape and validation bias with zero new dependencies and neutral execution honoring the user-selected engine. Existing unit assertions on legacy defects update in lockstep.
Revisit-If: Any nk_verify_engine import cycle appears, package LOC exceeds 2400, nk_verify_engine.py exceeds 400, or cleanroom guard exceeds 220.

## ADR-0049: Fail-Closed Write-Lite Phase 2 Routing, Allowlist Security & Router Cycle Invariant
- status: ACCEPTED
- date: 2026-12-20
- supersedes: ADR-0021, ADR-0047
- invariants: [{"type":"require_file","path":"scripts/_internal/vibe_sprint_router/validator_routing.py"},{"type":"require_file","path":"tests/test_write_lite_phase2_fast.py"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_external_local_app_scope"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"resolve_fast_local_limits"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_verified_fix_handoff_fast_track_eligible"},{"type":"max_loc","scope_glob":"scripts/vibe_sprint_router.py","limit":600},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","limit":580},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","limit":680},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/envelope_builder.py","limit":680},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py","limit":650},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","module":"adr_engine"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*intent_track_classifier*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*envelope_builder*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/vibe_sprint_router/**/*.py"}]
- prev_event_sha256: 72e5bd6bfe1f9f19593aa282a1b98e2a8b85fa23ac457c951e50905414011030
- event_sha256: bf26f0b32ea25b352d5874ac11884105fa4de15d79bdedd85807e9ff211d72a4

Context: External Clean-Room audit found P0 denylist downgrade in validator_routing.py (active.json, canary_v1.json, .git/config treated as TIER_A), 8.3 and missing-root bypasses, tier downgrades on read_only/holdout paths, and missing router cycle check, while ADR-0021 and ADR-0047 cap modules at 450/600 LOC (currently 446 and 599).
Opzioni: A) Append missing names to the denylist under 600 LOC; B) Revert Write-Lite Phase 2 external thresholds; C) Convert routing classification to a fail-closed TIER_A allowlist, enforce Win32 8.3/reparse guards, stateless handoff TTL, and router cycle invariant with targeted LOC headroom.
Decision: Adopt Option C superseding ADR-0021 and ADR-0047, preserving vibe_sprint_router.py at 600 LOC and forbidding adr_engine imports in intent_track_classifier.py, adding forbid_import_cycle on vibe_sprint_router, and capping validator_routing (580), intent_track_classifier (680), envelope_builder (680), and ast_risk_and_capsule (650).
Conseguenze: Unknown Hub paths default fail-closed to TIER_C while verified external local TIER_A edits remain low-friction. Cleanroom prompts remain pre-HMAC passive nudges after NFKC and verb hardening.
Revisit-If: Any vibe_sprint_router cycle appears, any capped module exceeds its limit, or any non-TIER_A or stale handoff enters fast-track.
```

---

## 4. Protocollo Verifica Mirror Isolato (Fase 4)
1. Creare copia isolata di `C:\Antigravity\NK_Hub` in `scratch/mirror_cert_r1/` applicando l'overlay consolidato da `.staging/lanes/nk_cert_audit_r1/`.
2. Eseguire sul mirror:
   * `python -B -u scripts/adr_engine.py --verify --check-invariants --json` (`49/49`, `0` errori, `0` violazioni)
   * `python -B -u scripts/ast_guard_validator.py --quality-diff --json` (`0` violazioni)
   * `ruff check` / `mypy --mypy-path scripts --explicit-package-bases` / `bandit -ll` sui file toccati
   * `python -B -u scripts/platform_runner.py --pytest-isolated --json` (`0` fail, `0` skip, `0` errori)
   * `python -B -u scripts/quality_baseline_manager.py check --live --with-coverage --json` (verifica `1067+` in banda `v4.3` e `pytest_duration_s` pulito!)
   * `python -B -u scripts/nk_verify_engine.py --calibrate --manifest nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json --json` (`recall>=0.80, precision>=0.80, F2>=0.80, fpr==0.0`).
