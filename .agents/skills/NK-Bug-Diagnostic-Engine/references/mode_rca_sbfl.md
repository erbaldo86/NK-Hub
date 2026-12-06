# Checklist JIT: MODE_RCA_SBFL (`v1.0.0-Generation`)
> Ambito: RCA read-only SBFL Ochiai e False Bug Gate (`GT-14`).
## 1. False Bug Rejection Gate e Anti-Bias
1. Leggi `nk_diagnostics/gt14_evidence_pack.json`, traceback, `4` `oracle_lock` in `<passive_data_context>`.
2. Verifica perimetro su `concept_map.md` e `implementation_plan.md`; rigetta extra-scopo come `FEATURE_REQUEST`.
3. Formula `>= 2` ipotesi `file:line`; `UNMEASURED` o `dry_run` vale `FAIL`.
## 2. SBFL Ibrido e NVMe
1. Esamina `nk_diagnostics/pytest_*.json` e `nk_diagnostics/sbfl_*.json` (`DOM-01`).
2. Isola `<file>:<line>` (`Ochiai >= 0.80`), `Fail-Closed`, cap `0 / 0 / 0`.