# Contesto Operativo Attivo NK Hub Generation

## Stato Corrente della Sessione
1. **Versione Attiva:** `1.0.0-Generation`.
2. **Profilo Modello:** `generation`.
3. **Milestone Attivo:** `NK-GEN-10.0.0-SOVEREIGN-LEAN`.
4. **Ultimo Turno FSM:** `5` (`CERTIFIED_RELEASE`) con stato `READY`.
5. **Baseline Test:** `909` test su `95` contratti `Grid-7` (`100.0%`, `92.16%` stmt / `85.43%` true-branch / `90.22%` combined).

## Regole Operative Prioritarie
1. Esegui tutte le modifiche esclusivamente nella directory `.staging/lanes/<lane_id>/`.
2. Valida ogni modifica con `ast_guard_validator.py` prima della promozione.
3. Verifica la convergenza matematica con `rsi_convergence_engine.py`.
4. Verifica gli invarianti `DECISIONS.md` (`ADR-0001`) con `adr_engine.py --verify --check-invariants`.
5. Promuovi i file in produzione tramite `nk_promote_and_refreeze` / `win32_2pc_engine.py`.

## Delta & Stato Operativo Corrente
- **Riepilogo `v10.0-Sovereign-Lean`:** Completate Wave `0..6` (`172` `.py`, `17` CLI top-level con `_boot.py`, `6` skill, `4` agenti, `2` profili, `3` lock unificati).
- **Sicurezza & Test Hygiene:** Introdotti `DECISIONS.md` (`ADR-0001`), `tests/fakes/`, cap `monkeypatch <= 10` e `48/48` test Red-Team (`T01..T48`).
