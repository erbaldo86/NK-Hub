# Activity Anchor Schema (`session_anchor.jsonl`)
> `[9] NK-Scribe-Memory`, `preflight_health_check.py` (`v1.0.0-Generation`, `[RULE-STE100]`).
## 1. JSONL Obbligatorio
```json
{"ts":"2026-11-30T12:00:00Z","act":"MODIFY","target":"scripts/rsi_convergence_engine.py","detail":"v1.0.0-Generation","skill":"NK-Python-Async-Builder","status":"OK"}
```
## 2. Azioni (`VALID_ANCHOR_ACTS`) e Stato
* `act`: `CREATE`, `MODIFY`, `DELETE`, `REFACTOR`, `AUDIT`, `FIX`, `SYNC`.
* `status`: `OK`, `WARN`, `FAIL`.