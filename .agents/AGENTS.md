# Antigravity (`NK Hub 1.0.0-Generation`)

> `1.0.0-Generation`: `6` skill, `4` sub-agenti, `2` profili (`generation`, `standard`), `3` lock, `[RULE-PLAIN-IT]`.

## `[RULE-PLAIN-IT]` Comunicazione Utente
* Rispondi all'utente in italiano diretto e forma attiva con massimo `25` parole per frase.
* Nei file `.agents/` evita trattini spaziati e mantieni codice o simboli dentro apici inversi (`CODETOKEN`).

## Perimetro, Avvio e Staging
* Crea applicazioni esterne solo in `NK Proget/Locale/<Nome>/` (`--scaffold-external`); `NK Proget/Online/` resta in sola lettura.
* All'avvio esegui `python -S -B -u NK_Hub/scripts/nk_session_bootstrap.py` (`< 300ms`). Sui trigger di avvio mostra `[0]..[4]` senza esplorare file.
* Classifica i prompt con `vibe_sprint_router.py --meta-prompt-gate` (`L0-REFINE` su `vibe`/`pro`). Usa `DIRECT_RO`, `FAST_LOCAL` o `ORCHESTRATED`.
* Scrivi modifiche a `NK_Hub` in `.staging/lanes/<lane_id>/` (`Write-Lite` Fase 2: `<= 3` file e `<= 250` LOC su `NK_Hub`).
* Su `NK Proget/Locale/*` applica `<= 8` file e `<= 600` LOC. Promuovi con `win32_2pc_engine.py` o fast-track `fix_handoff.json` con digest `SHA-256`.

## Workflow On-Demand e Orchestrazione
* `/swarm` (solo `NK_Hub`, `workspace="inherit"` su `.staging/lanes/`): usa `invoke_subagent`, `send_message` (`< 1.800` char) e `schedule(DurationSeconds=180, TimerCondition="any")`.
* `/teamwork` (solo `NK Proget/Locale/*`, `workspace="branch"`): isola lo sviluppo delle app locali e verifica con `platform_runner.py --external-app`.
* `/adr` (`DECISIONS.md`): redigi voci MADR-Lite (`<= 250` parole) con invarianti AST e verifica `adr_engine.py --verify --check-invariants`.
* `/rsi` (`rsi_loop.py`): esegui `scripts/rsi_loop.py`; il Blind Panel e il Mutation esteso si spostano in `/validate`.
* `/validate` (stanza pulita post-scrittura RO, neutrale rispetto al modello): esegui `nk_verify_engine.py` secondo `nk_genome/validator/CHARTER.md` e `memories.md`.

## Governance, Test e Handoff
* Esegui `pytest` tramite `platform_runner.py --pytest-isolated` e ripulisci i server con `--cleanup-dev-servers`.
* Gestisci code, lock e stato MCP tramite `nk_sovereign_mcp.py` (`9` tool). Verifica i `3` lock (`oracle`, `holdout`, `governance`).
* Su `/compact` serializza con `nk_session_handoff.py --serialize` e mantieni la capsula leggera prima di `procedi`.
