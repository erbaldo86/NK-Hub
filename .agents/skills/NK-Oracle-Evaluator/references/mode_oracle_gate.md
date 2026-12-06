# Checklist JIT: MODE_ORACLE_GATE (`v1.0.0-Generation`)
> 6-Gate CRV 6.0 (`GT-14`), Turno 4, DAG Kahn, `tasks_tas_v2.json`.
## 1. Anti-Bias e Quadruplo Lock
1. Leggi `nk_diagnostics/gt14_evidence_pack.json` senza `last_summary` (`strip_l3_persuasive_narrative`); verifica `4` lock (`oracle_lock`, `tensor_rsi_lock`).
2. Formula `>= 2` ipotesi `file:line`; `UNMEASURED`/`dry_run` vale `FAIL`.
3. Quorum cieco `Mode A`, `Fail-Closed`, `Minority-Veto` (`-10.000`).
## 2. Pentad, Gate 1..6 e Coverage
1. Valida `Milestone Anchor ID`, `repo_map.md` (`C_k==0`), `nk_diagnostics/repo_map_cache.json`.
2. Valida `Gate 1..4` (`ast_guard_*.json`), `Gate 5` (`tasks_tas_v2.json`, `qbm_*.json`).
3. `true_branch >= 82.0%` (`>= 80.5%` legacy), `G_hard==1`, `Q_v2==100.0` in `rsi_*.json` (`0 / 0 / 0`).