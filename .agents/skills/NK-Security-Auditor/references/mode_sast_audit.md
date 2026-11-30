# Checklist JIT: MODE_SAST_AUDIT (`v1.0.0-Generation`)

> **Ambito:** Audit statico read-only L1/L2/L3 (`GT-14`) su `.staging/` e `nk_diagnostics/*.json`.

## 1. Guardie Anti-Bias e Gate 0/1
1. Leggi `nk_diagnostics/gt14_evidence_pack.json`, `nk_diagnostics/ast_guard_*.json` e i `4` `oracle_lock` in `<passive_data_context>`.
2. Formula almeno `2` ipotesi falsificabili `file:line`; tratta `UNMEASURED` o `dry_run` come `FAIL`.

## 2. Livelli SAST L1, L2 e L3
1. **L1 Modulo:** Blocca `eval`, `exec`, `pickle.loads`, `yaml.load`, `MagicMock` e gaming (`-10.000`).
2. **L2 IPC:** Valida schemi `ConfigDict(strict=True, extra="forbid")`, profondità `<= 3`, race e deadlock.
3. **L3 Full-Stack:** Controlla barriere `XSS`, `CSRF`, `Auth`, `Data-Contract Drift` e `Cascade L3->L2->L1`.

## 3. Verdetto e Cap Retry
1. Applica `Fail-Closed` e `Minority-Veto` con `G_hard == 1` e zero retry (`0 / 0 / 0`).
2. Invia il vettore `SAST_k` tramite `send_message` entro `1.800` caratteri.
