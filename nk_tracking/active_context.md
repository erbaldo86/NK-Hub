# Contesto Operativo Attivo NK Hub

## Stato Corrente della Sessione
1. **Prodotto / ABI:** `NK Hub` (`Core ABI 2.0.0-Unified`, retrocompatibile `1.0.0-Generation`).
2. **Profilo Modello:** `generation` (`standard` supportato).
3. **Milestone Attivo:** `NK-HUB-2.0.0-UNIFIED-REFACTOR` (`ADR-0041..ADR-0043`).
4. **Toolchain Core:** `7` entrypoint TCB (`tier_classifier.py`), `nk_hook_gate.py` inline Zero-RO default (`PostToolUse` `invoke_subagent|swarm`), `9` tool MCP (`nk_sovereign_mcp.py`), `rsi_loop.py` + `run_ochiai_heal_step`, `nk_night_queue.py` (Mode A/B Z0), `nk_janitor.py` (3-stadi + LS `UpdateConversation`).
5. **Governance & CI:** `3` lock `SHA-256` (`oracle_lock` solo `tests/**`, `oracle_lock_holdout`, `governance_lock` + EX-06 `gov-seal-v1`), `95/95` contratti `Grid-7`, CI single-run `platform_runner.py --coverage`.

## Regole Operative Prioritarie
1. Esegui le modifiche su `NK_Hub` esclusivamente in `.staging/lanes/<lane_id>/`.
2. Valida con `ast_guard_validator.py --quality-diff` (`_internal <= 800/1200` LOC) e `adr_engine.py --verify --check-invariants`.
3. Verifica con `rsi_loop.py --check-gate` e promuovi via `win32_2pc_engine.py` / `nk_session_handoff.py`.
