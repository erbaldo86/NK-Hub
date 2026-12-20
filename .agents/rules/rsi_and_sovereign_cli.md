---
trigger: model_decision
description: "CLI sovrane NK Hub, ADR MADR-Lite, RSI loop, AppSec e 2PC."
---
# CLI Sovrane e Verifica
* Gestisci i `9` tool MCP con `nk_sovereign_mcp.py --repo-root NK_Hub`.
* Gli hook usano `nk_hook_gate.py` (`--ro-only` opt-in). Avvio rapido con `nk_session_bootstrap.py` e routing con `vibe_sprint_router.py --meta-prompt-gate`.
* Valida architettura e codice con `adr_engine.py --verify --check-invariants`, `ast_guard_validator.py --quality-diff` e `dast_sandbox_runner.py`.
* Avvia convergenza e gate statici con `rsi_loop.py --check-gate`. Promuovi lane con `win32_2pc_engine.py --consolidate-sublanes --merge-only`.
* Separa `Write-Lite` Fase 2 (`<= 8` file, `<= 600` LOC su `NK Proget/Locale/*`, fast-track `fix_handoff.json`) dalla validazione `/validate`.
* Sincronizza registro e baseline con `nk_session_handoff.py --sync-registry` e `quality_baseline_manager.py check --live --with-coverage` (`v4.3`, `120..100000`, `density <= 0.50`).
