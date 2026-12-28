---
name: adr
description: Redazione e verifica MADR-Lite di decisioni architetturali in DECISIONS.md con invarianti AST.
---
# Workflow `/adr` (MADR-Lite & Invarianti AST)

1. **Scope:** Decisioni strutturali in `platform/NK Core/DECISIONS.md`. I log CI e le note di patch appartengono esclusivamente a `nk_genome/PATCH_NOTES.md`.
2. **Capsula:** Redigi voce MADR-Lite concisa (`<= 250` parole) con contesto, almeno `2` opzioni valutate, decisione, conseguenze e condizione `Revisit-If`.
3. **Esecuzione:** Allega invarianti AST reali (`require_file`, `forbid_import`, `forbid_path`, `max_loc`, `max_package_loc`, `forbid_import_cycle`, `forbid_layer_dep`, `require_symbol`). Gli ADR `ACCEPTED` con `invariants: []` falliscono `--check-invariants`.
4. **Ricevuta:** Esegui `python scripts/adr_engine.py --verify --check-invariants --json` e riporta `epoch8`, esito booleano e violazioni nulle in meno di `1.800` caratteri.
