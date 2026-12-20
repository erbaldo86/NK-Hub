# JIT: `MODE_VALIDATE_CLEANROOM` (`NK-Verify / TAS v7`)

> Validazione indipendente post-scrittura in sola lettura (`100% RO`) e stanza pulita.
> Il validatore è neutrale rispetto al modello ed eredita sempre il modello scelto dall'utente.

## Riferimenti
* Statuto e metriche `M1..M7`: [`CHARTER.md`](../../../../nk_genome/validator/CHARTER.md).
* Registro falsi positivi: [`memories.md`](../../../../nk_genome/validator/memories.md).
* Procedura operativa `/validate`: [`validate.md`](../../../workflows/validate.md).
* Motore CLI: [`nk_verify_engine.py`](../../../../scripts/nk_verify_engine.py).

## Flag CLI di `scripts/nk_verify_engine.py`
* `--doctor`: verifica strumenti, sandbox e prerequisiti locali.
* `--profile <quick|standard|deep>`: seleziona il profilo (`standard` predefinito).
* `--prepare-capsule`: estrae il diff sanificato in unità atomiche.
* `--run-deterministic`: esegue l'analisi statica in formato `SARIF 2.1.0`.
* `--prepare-lenses`: prepara le lenti ortogonali con diff shuffling deterministico.
* `--prepare-disprover`: costruisce il payload per confutare i falsi positivi.
* `--run-prover`: esegue le prove di riproduzione nella sandbox `nk_sandbox_`.
* `--finalize`: emette `audit_sarif.json`, `audit_report.md` e `fix_handoff.json` (`SHA-256`).
* `--calibrate`: misura Recall, Precision e `calibration_f2_score` sui casi noti.

## Stati e Output
* Accetta solo `CONFIRMED_EXEC` e `VERIFIED_STATIC`. Scarta `DISPROVED`, `DISPROVED_EXEC`, `nit` e `P3`.
* L'orchestratore esegue `nk_verify_engine.py` e avvia i revisori `NK-RSI-Auditor` in sola lettura con `Model="inherit"`.
* Salva tutto in `nk_tracking/reports_and_briefs/audits/<audit_id>/`.
