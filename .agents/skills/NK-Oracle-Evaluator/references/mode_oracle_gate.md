# Checklist JIT: MODE_ORACLE_GATE (`v1.0.0-Generation`)

> **Ambito:** Audit deterministico 6-Gate CRV 6.0 (`GT-14`), Turno 4, DAG di Kahn e `tasks_tas_v2.json`.

## 1. Guardie Anti-Bias e Quadruplo Lock
1. Ispeziona `nk_diagnostics/gt14_evidence_pack.json` senza `last_summary` (`strip_l3_persuasive_narrative`) e verifica i `4` lock (`oracle_lock`, `tensor_rsi_lock`).
2. Formula almeno `2` ipotesi falsificabili `file:line`; tratta `UNMEASURED` o `dry_run` come `FAIL`.
3. Applica quorum cieco in `Mode A` con `Fail-Closed` e `Minority-Veto` contro test-gaming (`-10.000`).

## 2. Allineamento Pentad, Gate 1..6 e Coverage
1. Valida `Milestone Anchor ID`, `repo_map.md` (`C_k == 0`) e `nk_diagnostics/repo_map_cache.json`.
2. Valida `Gate 1..4` su `nk_diagnostics/ast_guard_*.json` e `Gate 5` su `tasks_tas_v2.json` e `nk_diagnostics/qbm_*.json`.
3. Accerta `true_branch >= 82.0%` floor (`>= 80.5%` legacy), `G_hard == 1` e `Q_v2 == 100.0` da `nk_diagnostics/rsi_*.json` (`0 / 0 / 0`).
