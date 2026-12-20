---
name: validate
description: Validazione post-scrittura NK-Verify / TAS v7 in sola lettura e stanza pulita.
---
# Workflow `/validate` (`NK-Verify / TAS v7`)

Alias: `/audit`, `/verify`, `valida codice`, `controllo finale`, `audit post-scrittura`.
Il validatore è neutrale rispetto al modello ed eredita il modello scelto dall'utente.

## Stadio 0: Isolamento
1. Apri una stanza pulita e opera in sola lettura (`100% RO`) sul codice.
2. Leggi `nk_genome/validator/CHARTER.md` e `nk_genome/validator/memories.md`.
3. Ignora le prove prodotte nella chat di scrittura.

## Stadio 1: Analisi Deterministica (`SARIF 2.1.0`)
1. L'orchestratore lancia `nk_verify_engine.py --run-deterministic --root <r> --files <f...> --diff-file <d> --profile <p> --coverage-file <cov.json> --test-targets <t...> --with-mutation --with-pbt --json`.
2. Normalizza i risultati statici in `SARIF 2.1.0`.

## Stadio 2: Copertura, Grafo e Mutazioni
1. Stima `blast_radius_risk` sul call-graph a `2` hop.
2. Misura `diff_coverage_pct` sulle righe modificate e avvia mutation testing e PBT.

## Stadio 3: Lenti Ortogonali
1. L'orchestratore lancia `nk_verify_engine.py --prepare-lenses --root <r> --files <f...> --diff-file <d> --profile <p> --json`.
2. L'orchestratore avvia revisori paralleli `NK-RSI-Auditor` (`Model="inherit"`, sola lettura) con diff shuffling.

## Stadio 4: Confutazione e Prova
1. L'orchestratore lancia `nk_verify_engine.py --prepare-disprover --root <r> --diff-file <d> --candidates-file <c> --json`.
2. Scarta falsi positivi noti in `memories.md`, rilievi confutati (`confidence >= 80`) e `nit`/`P3`.
3. Verifica i candidati rimasti in `nk_sandbox_` con `--run-prover --root <r> --repro-file <repro> --json`.
4. Stati ammessi: `CONFIRMED_EXEC`, `VERIFIED_STATIC`, `DISPROVED` o `DISPROVED_EXEC`.

## Stadio 5: Uscita Canonica
1. L'orchestratore lancia `nk_verify_engine.py --finalize --root <r> --audit-id <id> --files <f...> --diff-file <d> --coverage-file <cov.json> --test-targets <t...> --with-mutation --candidates-file <c> --verdicts-file <v> --repro-file <p> --json`.
2. Verifica `audit_sarif.json`, `audit_report.md` e `fix_handoff.json` (`SHA-256`) in `nk_tracking/reports_and_briefs/audits/<audit_id>/`.
