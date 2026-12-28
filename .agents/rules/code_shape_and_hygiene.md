---
trigger: glob
globs: "**/*.py, **/*.js, **/*.mjs, **/*.ts, **/*.tsx, **/*.css, **/tests/**"
description: "Regole NK-CodeShape-v3.1 dual-profile, complessita, modularita e igiene."
---
# `[RULE-CODE-SHAPE]` Forma Codice, Complessita e Igiene

Standard `NK-CodeShape-v3.1` dual-profile con SSOT in `nk_genome/configs/code_shape_policy.json`, preset `nk_genome/configs/presets/ruff_nk_v3.toml` e `ruff.toml`.

## Profilo `control-plane` (`platform/NK Core`, `control/NK Cabina`)
* Mantieni ogni file entro `<= 750` righe `ruff(100)` e `<= 42` KB (soft target `450` SLOC).
* Esenzione dichiarativa AST-verified fino a `<= 780` righe e `<= 44` KB solo con `max_cc <= 3` e `zero_io`. Vieta esenzioni per solo suffisso.
* Limiti funzione: `CogC <= 15`, `CC <= 10` warn e `<= 15` hard, `Nest <= 4`, `Params <= 6` warn e `<= 8` hard.
* Mantieni `0` SCC nel grafo import e vieta accessi privati cross-package.
* Vieta golfing sintattico: niente `;` multi-statement, niente tab, niente suite su `1` riga.
* Vieta alias opachi di `1` o `2` caratteri e codice impacchettato in stringhe compresse o lookup codificati.

## Profilo `app-repo-fullstack` (alias `app-repo`, `projects/NK Progetti/*`)
* Applica `NK-DeepModule-v1` e `ADR-0021` Role Bands con `ruff(100)` e stesse soglie `CogC`, `CC`, `Nest`, `Params`.
* Bande backend: `Router` `450/28KB`, `Service` `600/36KB`, `Repo/Domain` `600/44KB`.
* Banda `Declarative`: `800-1000/44KB` solo se AST-verified (`max_cc <= 3`, `zero_io`, niente esenzioni solo suffisso).
* Banda `Test`: `400/600/44KB` (`400` warn, `600` hard, `44` KB).
* Dichiara i limiti frontend (`.js`, `.mjs`, `.ts`, `.tsx`, `.css`) in `nk_project.json`.
* Mantieni `tools/nk_code_shape.py` fuori dal build Docker tramite `.dockerignore`.

## Test, Copertura e Igiene Modulo
* Vieta nomi test append-only: `test_w<N>*`, `test_ws<N>*`, `test_round<N>*` (regex `^test_(w|ws|round)\d+`).
* Profilo `generic`: applica limiti base di igiene, anti-golfing e divieto test append-only ai repository generici fuori da `control-plane` e `app-repo-fullstack`.
* Rispetta Diff-Coverage minima `80%` linea e `75%` branch sui file modificati.
* Includi nei moduli di produzione header `# [ROLE]`, docstring di modulo e `__all__` esplicito.
