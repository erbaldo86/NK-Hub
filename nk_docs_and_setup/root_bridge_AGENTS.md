# Bridge Root: Antigravity (`NK Hub Generation 1.0.0-Generation`)

> **Costituzione:** `NK_Hub/.agents/AGENTS.md` | **Regole:** `NK_Hub/.agents/rules/` | **Standard:** `[RULE-STE100]`.

* **Catalogo:** `NK_Hub/.agents/` monta 11 skill, 6 sub-agenti Single-SSOT, 10 nodi (`[0]..[9]`) e `nk-gate`.
* **Spazi:** Crea app in `NK Proget/Locale/<Nome>/`; `NK Proget/Online/` resta in sola lettura (`RO`).
* **Bootstrap:** Esegui `python -B -u NK_Hub/scripts/nk_session_bootstrap.py` se `cache_hit` non risulta `True`.
* **Onboarding:** I `16` trigger d'avvio aprono la Dashboard a `10 nodi` in singolo passaggio.
* **Gate e Staging:** Esegui `vibe_sprint_router.py --meta-prompt-gate`; scrivi solo in `.staging/lanes/<lane_id>/`.
* **2PC e Test NVMe:** Promuovi con `win32_2pc_engine.py`; esegui `pytest` solo con `platform_runner.py --pytest-isolated`.
