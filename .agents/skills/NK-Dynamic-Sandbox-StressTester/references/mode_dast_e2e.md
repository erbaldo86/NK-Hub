# Checklist JIT: MODE_DAST_E2E (`v1.0.0-Generation`)
> Ambito: Audit DAST read-only in `nk_sandbox_` ed E2E `DOM-01` (`GT-14`).
## 1. Referee PoC Tri-Stato e Holdout
1. Leggi `nk_diagnostics/gt14_evidence_pack.json`, `nk_diagnostics/dast_*.json`, `4` `oracle_lock` in `<passive_data_context>`.
2. Classifica PoC: `EXPLOIT_CONFIRMED`, `HARNESS_ERROR` o `REFUTED`.
3. Controlla `nk_diagnostics/pytest_*.json` su NVMe.
## 2. Telemetria E2E e Anti-Bias
1. Verifica log DOM, rete, UI in `nk_diagnostics/e2e_*.json`.
2. Formula `>= 2` ipotesi `file:line`; `UNMEASURED`/`dry_run` vale `FAIL`.
3. Applica `Fail-Closed` e cap `0 / 0 / 0` su race condition o `4xx/5xx`.