# Bridge Root: Antigravity (`NK Hub` / `1.0.0-Generation`)

> Costituzione: `NK_Hub/.agents/AGENTS.md` | Regole: `NK_Hub/.agents/rules/` | Standard: `[RULE-PLAIN-IT]`.

## Avvio e Perimetro
* Catalogo `NK_Hub/.agents/`: `6` skill, `4` sub-agenti nativi, `5` nodi (`[0]..[4]`), `2` profili (`generation`, `standard`), `3` lock e `nk-gate`.
* Su `"avvia nk"`, `"nk hub"` o `"nkab"`, esegui subito `python -S -B -u NK_Hub/scripts/nk_session_bootstrap.py --prompt "<prompt>"`.
* Crea nuove applicazioni solo in `NK Proget/Locale/<Nome>/`. Mantieni `NK Proget/Online/` in sola lettura.

## Scrittura, Comandi e Test
* `[RULE-PLAIN-IT]`: rispondi all'utente in italiano chiaro, forma attiva e frasi di massimo `25` parole.
* Forma codice: applica `NK-CodeShape-v3.1` (`ruff` e `scripts/_internal/nk_common/code_shape.py --check`, oppure `tools/nk_code_shape.py --check --json` su `app-repo`).
* Workflow on-demand: `/swarm` su `NK_Hub` (`.staging/lanes/`), `/teamwork` su `NK Proget/Locale/*` (`ws=branch`), `/adr` (`DECISIONS.md`), `/rsi` (`rsi_loop.py`) e `/validate`.
* Valida gli ADR con `adr_engine.py`, la promozione 2PC con `win32_2pc_engine.py` e i test con `pytest` diretto su NTFS locale (`python -B -u -m pytest -q --tb=short --no-header --maxfail=3`).
