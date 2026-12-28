---
name: rsi
description: Loop deterministico di convergenza RSI con BlindVerifierPanel nativo k=2 RO.
---
# Workflow `/rsi` (Convergenza & Blind Verifier Panel)

1. **Scope:** Verifica e ottimizzazione su `platform/NK Core` tramite `scripts/rsi_loop.py` (`G_hard`, `Q_v2`, snapshot SHA-256 e `run_ochiai_heal_step`).
2. **Capsula:** Prepara il diff sanificato eseguendo `python scripts/rsi_loop.py --prepare-panel --root . --json`.
3. **Esecuzione:** Lancia `k=2` revisori `NK-RSI-Auditor` in sola lettura con `invoke_subagent` sul payload preparato. Aggrega i verdetti firmati con `python scripts/rsi_loop.py --aggregate-panel` e verifica `python scripts/rsi_loop.py --check-gate --json`.
4. **Ricevuta:** Registra l'esito finale tramite `--record` e restituisci una ricevuta inferiore a `1.800` caratteri con `G_hard`, `Q_v2` e quorum `k=2`.
