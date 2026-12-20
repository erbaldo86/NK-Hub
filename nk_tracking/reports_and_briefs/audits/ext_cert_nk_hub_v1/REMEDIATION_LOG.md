# REMEDIATION_LOG — Phase 4 Consolidated Staging (`ext_cert_nk_hub_v1`)

> **Generato:** `2026-12-20T03:14:14.660536+00:00`
> **Lane Master:** `.staging/lanes/nk_cert_audit_r1/` (**`46` file**, `0` `__pycache__`, `0` collisioni con `cabina_remed_r1`)
> **Stato finding (`143` totali):** **`135` `FIXED_IN_STAGING`** · **`8` `DEFERRED_CABINA_HANDOFF`**
> **Integrità produzione:** `100% RO` — `0` file di produzione modificati fuori staging/audit.

## 1. Verifica Finale sul Mirror Isolato (`scratch/mirror_nk_cert_r1/`)

| Controllo | RC | Esito |
| :--- | :---: | :--- |
| `adr_engine.py --verify --check-invariants --json` | `0` | **`PASS`** (`count=49`, `epoch8=bf26f0b3`, `errors=[]`, `violations=[]`) |
| `ast_guard_validator.py --quality-diff --json` | `0` | **`PASS`** (`files_scanned=286`, `violations=0`, `sast_critical=0`) |
| `bandit -ll -q` (tutti i `.py` `scripts/` della lane) | `0` | **`PASS`** (`0` finding MEDIUM/HIGH) |
| `platform_runner.py --pytest-isolated --json` | `0` | **`PASS`** (**`1073 passed, 0 failed, 0 errors, 0 skipped`** in `35.428s`) |
| `nk_verify_engine.py --calibrate` | `0` | **`PASS`** (`tp=29`, `fp=0`, `tn=13`, `fn=1`, `recall=0.9667`, `precision=1.0`, `F2=0.9732`, `fpr=0.0`) |
| `nk_session_handoff.py --sync-registry` (mirror only) | `0` | **`PASS`** (da rieseguire live dopo promozione 2PC) |

### Note Trasparenti per Fase 5 (RSI Hardening)
* **Coverage (`08_qbm_live_cov.json` pre-fix):** `v4.3` ha eliminato completamente le regressioni `[120..1050]` e `pytest_duration_s`. Restano da riportare in Fase 5 statement/branch/combined coverage da `92.35% / 86.08% / 90.53%` a `>= 92.46% / 86.22% / 90.64%` (coprendo le nuove branch di hardening) e da risolvere l'eventuale `POS-023` (`cases/.../Dockerfile`) in `calibration.py` + `ruff` cleanup residuo.
* **Lock drift nel mirror:** `oracle_lock.json` e `governance_lock.json` si ri-congelano automaticamente durante la promozione 2PC reale (`win32_2pc_engine.py`). `oracle_lock_holdout.json` non è mai stato toccato.

## 2. File Consolidati in `.staging/lanes/nk_cert_audit_r1/` (`46` file)

| Percorso | LOC |
| :--- | :---: |
| `.agents/AGENTS.md` | `26` |
| `.agents/plugins/nk-gate/agents/NK-Builder-Agent.md` | `22` |
| `.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md` | `18` |
| `.agents/rules/rsi_and_sovereign_cli.md` | `11` |
| `.agents/skills/NK-Python-Async-Builder/SKILL.md` | `27` |
| `.agents/skills/NK-Security-Auditor/references/mode_validate_cleanroom.md` | `26` |
| `.agents/skills/NK-Security-Auditor/SKILL.md` | `26` |
| `.agents/workflows/validate.md` | `35` |
| `DECISIONS.md` | `528` |
| `nk_genome/configs/opengrep_rules/nk_core_security.yml` | `244` |
| `nk_genome/configs/tensor_rsi/test_grid_manifest.json` | `289` |
| `nk_genome/validator/CHARTER.md` | `52` |
| `nk_genome/validator/memories.md` | `13` |
| `nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json` | `350` |
| `scripts/_internal/adr_engine/invariants.py` | `425` |
| `scripts/_internal/ast_guard_validator/appsec_engine.py` | `818` |
| `scripts/_internal/nk_hook_gate/pre_invocation_l0.py` | `654` |
| `scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py` | `140` |
| `scripts/_internal/nk_session_handoff/registry_taxonomy.py` | `600` |
| `scripts/_internal/nk_verify_engine/__init__.py` | `20` |
| `scripts/_internal/nk_verify_engine/blast_radius.py` | `280` |
| `scripts/_internal/nk_verify_engine/calibration.py` | `186` |
| `scripts/_internal/nk_verify_engine/dynamic_probes.py` | `338` |
| `scripts/_internal/nk_verify_engine/handoff_contract.py` | `239` |
| `scripts/_internal/nk_verify_engine/lens_panel.py` | `420` |
| `scripts/_internal/nk_verify_engine/prover_sandbox.py` | `333` |
| `scripts/_internal/nk_verify_engine/sarif_normalizer.py` | `533` |
| `scripts/_internal/quality_baseline_manager/benchmark_runner.py` | `598` |
| `scripts/_internal/quality_baseline_manager/ratchet_core.py` | `565` |
| `scripts/_internal/quality_baseline_manager/ratchet_helpers.py` | `599` |
| `scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py` | `613` |
| `scripts/_internal/vibe_sprint_router/envelope_builder.py` | `625` |
| `scripts/_internal/vibe_sprint_router/intent_track_classifier.py` | `620` |
| `scripts/_internal/vibe_sprint_router/validator_routing.py` | `524` |
| `scripts/_internal/win32_2pc_engine/tier_classifier.py` | `653` |
| `scripts/nk_appsec_doctor.py` | `411` |
| `scripts/nk_verify_engine.py` | `394` |
| `tests/test_g0_fast.py` | `2791` |
| `tests/test_g2_fast.py` | `1606` |
| `tests/test_g3_fast.py` | `2354` |
| `tests/test_g6_fast.py` | `2474` |
| `tests/test_nk_verify_cleanroom_fast.py` | `802` |
| `tests/test_startup_optimization_fast.py` | `712` |
| `tests/test_vibe_eval_and_coverage_fast.py` | `248` |
| `tests/test_write_lite_phase2_fast.py` | `960` |
| `tests/test_ws1_ws4_security_e2e_fast.py` | `413` |

> **Totale pacchetto `scripts/_internal/nk_verify_engine/**/*.py`:** `2349 / 2400` (`ADR-0048`).
