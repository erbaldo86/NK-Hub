# Contesto Operativo Attivo NK Hub

## Stato Corrente della Sessione
1. **Prodotto / ABI:** `NK Hub` (`Core ABI 1.0.0-Generation`, retrocompatibile).
2. **Profilo Modello:** `generation` (`standard` supportato).
3. **Milestone Attivo:** `NK-HUB-1.1.3-CI-CROSS-OS-PARITY` (`ADR-0039`, post `CI Round 1..14`).
4. **Certificazione Ibrida:** `Layer-1` Lean Kernel `Grid-7` (`938/938` test [`857` fast + `81` integration] su floor `>= 874`, `57` `.py` test, `204` `.py` script [`16` CLI + `_boot.py` + `__init__.py` + `_internal/` con `cov_combine.py`], Schema `v4.2` `[120..1050]`, `95/95` contratti, `7/7` cap `T2`, `17.76s` fast / `26.92s` non-cov / `31.04s` cov `<= 60.0s`, `93.44%` stmt, `87.60%` true_branch, `91.75%` combined, `monkeypatch_density 0.4984 <= 0.50`) + `Layer-2` Blind Verifier Panel (`k >= 2`).
5. **Governance & CI:** `3` lock `SHA-256` attivi + sigillo EX-06 `gov-seal-v1`, `ADR-0001..ADR-0039` in `DECISIONS.md`, CI GitHub Actions `4/4` verde (`ubuntu-latest` + `windows-latest`, `verify` + `clean-room-install`, `0` errori, `0` warning) e pacchetto `NK_Hub_OneClick_Package.zip` (`gov-manifest-v2`).

## Regole Operative Prioritarie
1. Esegui tutte le modifiche esclusivamente nella directory `.staging/lanes/<lane_id>/`.
2. Valida ogni modifica con `ast_guard_validator.py --quality-diff` prima della promozione.
3. Verifica la convergenza matematica con `rsi_convergence_engine.py --strict-verify`.
4. Promuovi i file in produzione tramite `win32_2pc_engine.py` / `nk_promote_and_refreeze` e sincronizza `nk_session_handoff.py`.
