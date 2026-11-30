# 📋 Activity Anchor Schema (`nk_tracking/anchor/session_anchor.jsonl`)

> **Proprietario:** `[9] NK-Scribe-Memory` e `NK_Hub/scripts/preflight_health_check.py` (`v1.0.0-Generation`, `[RULE-STE100]`).

## 1. Struttura JSONL Obbligatoria
Ogni riga di `nk_tracking/anchor/session_anchor.jsonl` contiene un oggetto JSON su singola riga:

```json
{
  "ts": "2026-11-30T12:00:00Z",
  "act": "MODIFY",
  "target": "scripts/rsi_convergence_engine.py",
  "detail": "Allineamento release v1.0.0-Generation",
  "skill": "NK-Python-Async-Builder",
  "status": "OK"
}
```

## 2. Codici Azione (`VALID_ANCHOR_ACTS`) e Stato
- `act`: `CREATE`, `MODIFY`, `DELETE`, `REFACTOR`, `AUDIT`, `FIX`, `SYNC`.
- `status`: `OK` (verificato), `WARN` (avviso non bloccante), `FAIL` (fallito o rollback).
