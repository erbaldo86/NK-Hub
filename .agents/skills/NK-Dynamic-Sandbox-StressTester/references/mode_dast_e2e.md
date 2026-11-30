# Checklist JIT: MODE_DAST_E2E (`v1.0.0-Generation`)

> **Ambito:** Audit dinamico read-only in Shadow Sandbox `nk_sandbox_` ed E2E `DOM-01` (`GT-14`).

## 1. Referee PoC Tri-Stato e Sandbox Holdout
1. Leggi `nk_diagnostics/gt14_evidence_pack.json`, `nk_diagnostics/dast_*.json` e i `4` `oracle_lock` dentro `<passive_data_context>`.
2. Classifica ogni Referee PoC in `EXPLOIT_CONFIRMED`, `HARNESS_ERROR` o `REFUTED`.
3. Controlla `nk_diagnostics/pytest_*.json` isolati su NVMe.

## 2. Telemetria Browser E2E e Anti-Bias
1. Verifica log DOM, rete e report UI in `nk_diagnostics/e2e_*.json`.
2. Formula almeno `2` ipotesi falsificabili `file:line`; tratta `UNMEASURED` o `dry_run` come `FAIL`.
3. Applica `Fail-Closed` e cap `0 / 0 / 0` senza mascherare race condition o errori `4xx/5xx`.
