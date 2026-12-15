# Bridge Root: Antigravity (`NK Hub` / `1.0.0-Generation`)

> **Costituzione:** `NK_Hub/.agents/AGENTS.md` | **Regole:** `NK_Hub/.agents/rules/` | **Standard:** `[RULE-STE100]`.

* **Catalogo:** `NK_Hub/.agents/` monta `6` `skill`, `4` `sub-agenti` Single-SSOT, `5` `nodi` (`[0]..[4]`), `2` profili (`generation`, `standard`), `3` lock e `nk-gate`.
* **Onboarding Zero-Discovery:** Trigger/alias (`"avvia nk"`, `"nk hub"`, `"nkab"`) saltano `--meta-prompt-gate`, eseguono `1` chiamata `python -S -B -u NK_Hub/scripts/nk_session_bootstrap.py --prompt "<prompt>"` e aprono `[0]..[4]`.
* **Spazi:** Crea app in `NK Proget/Locale/<Nome>/`; `NK Proget/Online/` resta `RO`.
* **Gate e Staging:** `vibe_sprint_router.py --meta-prompt-gate` (`DIRECT_RO`, `FAST_LOCAL`, `ORCHESTRATED`); scrivi in `.staging/lanes/<lane_id>/`.
* **ADR e 2PC:** `adr_engine.py` valida `DECISIONS.md` (`64-hex`); promuovi con `win32_2pc_engine.py`; esegui `pytest` via `platform_runner.py --pytest-isolated`.