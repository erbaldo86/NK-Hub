# Antigravity (`NK Core` / `1.0.0-Generation`)

> `NK Core` (`1.0.0-Generation`): Schema `5.0`, Diff-Coverage `80%/75%`, hook write-gate e PostToolUse advisory (`NK Proget/Online/` e segreti), `[RULE-PLAIN-IT]`.

## `[RULE-PLAIN-IT]` Comunicazione Utente
* Rispondi all'utente in italiano diretto e forma attiva con massimo `25` parole per frase.
* Nei file `.agents/` evita trattini spaziati e mantieni codice o simboli dentro apici inversi (`CODETOKEN`).

## `[RULE-CODE-SHAPE]` Forma Codice e Modularita
* Applica `NK-CodeShape-v4.0` secondo `.agents/rules/code_shape_and_hygiene.md` con SSOT `nk_genome/configs/code_shape_policy.json` e `ruff.toml`.
* Profilo `control-plane`: `<= 750` righe `ruff(100)`, `<= 42` KB, `CogC <= 15`, `CC <= 15`, `Nest <= 4`, `Params <= 8`, `0` SCC.
* Profilo `app-repo-fullstack` (alias `app-repo`): soft advisory `> 800` SLOC; restano attivi `CogC`, `CC`, `Nest`, `Params`, anti-golfing e divieto test append-only.

## Perimetro e Sviluppo Locale
* Crea applicazioni esterne solo in `projects/NK Progetti/<Nome>/`; `NK Proget/Online/` resta in sola lettura.
* L'hook `nk_hook_gate.py write-gate` protegge `NK Proget/Online/`, segreti/env e isolamento esterno.
* Usa branch Git standard e test diretti su disco NTFS locale con `python -B -m pytest -q --tb=short --no-header --maxfail=3`.

## Strategie On-Demand: ADR, RSI e Validazione
* `/adr` (`DECISIONS.md`): redigi voci MADR-Lite (`<= 250` parole) con invarianti AST e verifica `adr_engine.py --verify --check-invariants`.
* `/rsi` (`rsi_loop.py` e `tensor_rsi.py`): esegui convergenza RSI con SBFL Ochiai e Blind Panel su modifiche critiche.
* `/validate` (`nk_verify_engine.py`, opt-in o pre-release): validazione pulita in sola lettura secondo `nk_genome/validator/CHARTER.md`.
* `/swarm` e `/teamwork`: orchestrazione multi-agente utilizzabile liberamente su tutti i piani dell'ecosistema.

## Test, Qualita e Lock
* Mantieni i test modulari per dominio (`<= 750` righe / `<= 42` KB su `control-plane` per `ADR-0064`; soft `> 800` SLOC su `app-repo-fullstack`). Vieta file append-only `test_w<N>*`, `test_ws<N>*`, `test_round<N>*`.
* `oracle_lock.json` opera in modalita `pinned_subset` proteggendo P0 e infrastruttura test core.
* `quality_baseline.json` Schema `5.0` richiede `100%` pass, `0` SAST critici e Diff-Coverage `>= 80%` linea / `>= 75%` branch.
