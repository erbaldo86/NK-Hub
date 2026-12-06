# Checklist JIT: MODE_SAST_AUDIT (`v1.0.0-Generation`)
> Audit SAST read-only L1/L2/L3 (`GT-14`) su `.staging/`, `nk_diagnostics/*.json`.
## 1. Anti-Bias e Gate 0/1
1. Leggi `nk_diagnostics/gt14_evidence_pack.json`, `ast_guard_*.json`, `4` `oracle_lock` in `<passive_data_context>`.
2. Formula `>= 2` ipotesi `file:line`; `UNMEASURED`/`dry_run` vale `FAIL`.
## 2. Livelli SAST L1, L2, L3
1. L1: blocca `eval`, `exec`, `pickle.loads`, `yaml.load`, `MagicMock`, gaming (`-10.000`).
2. L2: valida `ConfigDict(strict=True, extra="forbid")`, profondità `<= 3`, race, deadlock.
3. L3: `XSS`, `CSRF`, `Auth`, `Data-Contract Drift`, `Cascade L3->L2->L1`.
## 3. Verdetto e Cap
1. `Fail-Closed` e `Minority-Veto` (`G_hard==1`, `0 / 0 / 0`); invia `SAST_k` via `send_message` (`<= 1.800` char).