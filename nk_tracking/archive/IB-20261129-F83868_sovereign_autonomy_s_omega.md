# Intent Brief: `S-OMEGA v1.0` (`IB-20261129-F83868`)

> **Milestone Target:** `NK-GEN-6.0.0-SOVEREIGN-AUTONOMY` | **Standard:** `[RULE-STE100]`
> **Fonti:** Fusione di `Neon (A3*)`, `Carbon (C3)`, `Opus (5-Layer)` e audit forense su `NK_Hub`.

## 1. Diagnosi e Obiettivi Approvati
1. **Causa Radice Risolta:** Elimina i blocchi manuali PowerShell su token `v2:`, `NK_ALLOW_GOVERNANCE_OVERRIDE=1` e `oracle-lock freeze`. Preserva `Turbo` e Gate `L0`.
2. **Controllo Minimo (`A2`):** Autonomia `Tier A+B` solo dopo Gate RSI `PASS` (`Q_v2 == 100.0`, `G_hard == 1`, `f_holdout == 0`, ratchet non decrescente). Blocco umano su `Tier C` (`Security Core` + AST reverse-closure), `git push`, delete distruttivi e fallimenti critici.
3. **Wave `W0` Hygiene:** Verificato `--promote-staging --dry-run` (`to_promote: []`, precedenti `69` file già promossi in `NK-GEN-5.2.0-WD3` seq `18`). Verificato `--quarantine-staging` (`quarantined_count: 0`, `.staging/` pulita). Verificato `oracle-lock verify` (`476` file `PASS`) e `-m fast` (`328/328 PASS` in `7.419s <= 7.5s`).
