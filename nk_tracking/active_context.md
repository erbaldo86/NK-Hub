# Contesto Operativo Attivo NK Hub

## Stato Corrente della Sessione
1. **Prodotto / ABI:** `NK Hub` (`Core ABI 1.0.0-Generation`, retrocompatibile).
2. **Profilo Modello:** `generation` (`standard` supportato).
3. **Milestone Attivo:** `NK-HUB-1.0.0-UNIFIED-RELEASE` (post `NK-HUB-1.0.0-P2B-LEAN-KERNEL`, `seq: 13`).
4. **Certificazione Ibrida:** `Layer-1` Lean Kernel `Grid-7` (`335/335 PASS`, `95/95` contratti, `7/7 GREEN`, `21.923s <= 25.0s`, `stmt 93.37%`, `true_branch 86.73%`, `combined 91.46%`) + `Layer-2` Blind Verifier Panel (`monkeypatch_density 0.2181 <= 0.50`, quorum `k >= 2`).
5. **Governance:** `3` lock `SHA-256` attivi, `ADR-0001..ADR-0006` in `DECISIONS.md`, Cold DR `G:\Il mio Drive\Antigravity\NK_Hub` (`53ae9e7`) intatto RO.

## Regole Operative Prioritarie
1. Esegui tutte le modifiche esclusivamente nella directory `.staging/lanes/<lane_id>/`.
2. Valida ogni modifica con `ast_guard_validator.py --quality-diff` prima della promozione.
3. Verifica la convergenza matematica con `rsi_convergence_engine.py --strict-verify`.
4. Promuovi i file in produzione tramite `win32_2pc_engine.py` / `nk_promote_and_refreeze` e sincronizza `nk_session_handoff.py`.
