# Bridge Root: Antigravity (`NK Hub` / `1.0.0-Generation`)

> Costituzione: `NK_Hub/.agents/AGENTS.md` | Regole: `NK_Hub/.agents/rules/` | Standard: `[RULE-PLAIN-IT]`.

## Avvio e Perimetro
* Catalogo `NK_Hub/.agents/`: `6` skill, `4` sub-agenti nativi, `5` nodi (`[0]..[4]`), `2` profili (`generation`, `standard`), `3` lock e `nk-gate`.
* Su `"avvia nk"`, `"nk hub"` o `"nkab"`, salta `--meta-prompt-gate` ed esegui `python -S -B -u NK_Hub/scripts/nk_session_bootstrap.py --prompt "<prompt>"`.
* Crea nuove applicazioni solo in `NK Proget/Locale/<Nome>/`. Mantieni `NK Proget/Online/` in sola lettura.

## Scrittura, Comandi e Test
* `[RULE-PLAIN-IT]`: rispondi all'utente in italiano chiaro, forma attiva e frasi di massimo `25` parole.
* Workflow on-demand: `/swarm` su `NK_Hub` (`.staging/lanes/`), `/teamwork` su `NK Proget/Locale/*` (`ws=branch`), `/adr` (`DECISIONS.md`) e `/rsi` (`rsi_loop.py`).
* Valida il routing con `vibe_sprint_router.py --meta-prompt-gate`, gli ADR con `adr_engine.py`, la promozione 2PC con `win32_2pc_engine.py` e i test con `platform_runner.py --pytest-isolated`.
