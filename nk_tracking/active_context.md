# Contesto Operativo Attivo NK Hub

## Stato Corrente della Sessione
1. **Prodotto / ABI:** `NK Hub` (`Core ABI 1.0.0-Generation`, retrocompatibile).
2. **Profilo Modello:** `generation` (`standard` supportato).
3. **Milestone Attivo:** `NK-HUB-1.1.2-AUDIT-CLEANUP` (post `W0..W2`, `ADR-0025`).
4. **Certificazione Ibrida:** `Layer-1` Lean Kernel `Grid-7` (`894/894` test su floor `>= 874`, `57` `.py` test, `203` `.py` script [`16` CLI + `_boot.py` + `__init__.py`], Schema `v4.2` `[120..1050]`, `95/95` contratti, `7/7` cap `T2`, `38.44s` non-cov / `47.34s` cov `<= 60.0s`, `92.90%` stmt, `86.54%` true_branch, `91.05%` combined) + `Layer-2` Blind Verifier Panel (`monkeypatch_density <= 0.50`, quorum `k >= 2`).
5. **Governance:** `3` lock `SHA-256` attivi + sigillo EX-06 `gov-seal-v1`, `ADR-0001..ADR-0025` in `DECISIONS.md`, Cold DR `G:\Il mio Drive\Antigravity\NK_Hub` (`53ae9e7`) intatto RO.

## Regole Operative Prioritarie
1. Esegui tutte le modifiche esclusivamente nella directory `.staging/lanes/<lane_id>/`.
2. Valida ogni modifica con `ast_guard_validator.py --quality-diff` prima della promozione.
3. Verifica la convergenza matematica con `rsi_convergence_engine.py --strict-verify`.
4. Promuovi i file in produzione tramite `win32_2pc_engine.py` / `nk_promote_and_refreeze` e sincronizza `nk_session_handoff.py`.
