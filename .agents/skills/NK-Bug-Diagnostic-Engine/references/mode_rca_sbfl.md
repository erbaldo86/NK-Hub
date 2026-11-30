# Checklist JIT: MODE_RCA_SBFL (`v1.0.0-Generation`)

> **Ambito:** Diagnosi RCA read-only con SBFL Ochiai ibrido e False Bug Rejection Gate (`GT-14`).

## 1. False Bug Rejection Gate e Anti-Bias
1. Leggi `nk_diagnostics/gt14_evidence_pack.json`, traceback e i `4` `oracle_lock` dentro `<passive_data_context>`.
2. Verifica il perimetro su `concept_map.md` e `implementation_plan.md`; rigetta richieste fuori scopo come `FEATURE_REQUEST`.
3. Formula almeno `2` ipotesi falsificabili `file:line`; tratta `UNMEASURED` o `dry_run` come `FAIL`.

## 2. SBFL Ibrido e Telemetria NVMe
1. Esamina `nk_diagnostics/pytest_*.json` e `nk_diagnostics/sbfl_*.json` prodotti da `DOM-01`.
2. Isola `<file>:<line>` (`Ochiai >= 0.80`) con `Fail-Closed` e cap `0 / 0 / 0`.
