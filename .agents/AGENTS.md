# Antigravity (`NK Hub LeanCore v5.1`)

> `LeanCore v5.1`: Schema `5.0`, Diff-Coverage `80%/75%`, hook write-only (`NK Proget/Online/` e segreti), `[RULE-PLAIN-IT]`.

## `[RULE-PLAIN-IT]` Comunicazione Utente
* Rispondi all'utente in italiano diretto e forma attiva con massimo `25` parole per frase.
* Nei file `.agents/` evita trattini spaziati e mantieni codice o simboli dentro apici inversi (`CODETOKEN`).

## Perimetro e Sviluppo Locale
* Crea applicazioni esterne solo in `NK Proget/Locale/<Nome>/`; `NK Proget/Online/` resta in sola lettura.
* L'hook `nk_hook_gate.py write-gate` protegge `NK Proget/Online/`, segreti/env e isolamento esterno.
* Usa branch Git standard e test diretti su disco NTFS locale con `python -B -m pytest -q --tb=short --no-header --maxfail=3`.

## Strategie On-Demand: ADR, RSI e Validazione
* `/adr` (`DECISIONS.md`): redigi voci MADR-Lite (`<= 250` parole) con invarianti AST e verifica `adr_engine.py --verify --check-invariants`.
* `/rsi` (`rsi_loop.py` e `tensor_rsi.py`): esegui convergenza RSI con SBFL Ochiai e Blind Panel su modifiche critiche.
* `/validate` (`nk_verify_engine.py`, opt-in o pre-release): validazione pulita in sola lettura secondo `nk_genome/validator/CHARTER.md`.
* `/swarm` e `/teamwork`: orchestrazione multi-agente su richiesta.
* `Autopilot v2.3` (`autopilot_runner.py`): STRICT OPT-IN solo su richiesta utente esplicita; mai attivarlo autonomamente su task o piani normali.

## Test, Qualita e Lock
* Mantieni i file test modulari per dominio (`<= 400` LOC, `<= 25` KB). Vieta file append-only `test_w*`, `test_ws*`, `test_round*`.
* `oracle_lock.json` opera in modalita `pinned_subset` proteggendo P0 e infrastruttura test core.
* `quality_baseline.json` Schema `5.0` richiede `100%` pass, `0` SAST critici e Diff-Coverage `>= 80%` linea / `>= 75%` branch.
