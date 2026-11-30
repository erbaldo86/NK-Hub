# Contesto Operativo Attivo NK Hub Generation

## Stato Corrente della Sessione
1. **Versione Attiva:** `1.0.0-Generation`.
2. **Profilo Modello:** `generation`.
3. **Milestone Attivo:** `NK-SUPER-PLAN-W0.1`.
4. **Ultimo Turno FSM:** `0` (`IDLE_CHECKPOINT`) con stato `READY`.
5. **Baseline Test:** `583` test con pass rate `100.0%`.

## Regole Operative Prioritarie
1. Esegui tutte le modifiche esclusivamente nella directory `.staging/`.
2. Valida ogni modifica con `ast_guard_validator.py` prima della promozione.
3. Verifica la convergenza matematica con `rsi_convergence_engine.py`.
4. Promuovi i file in produzione tramite `win32_2pc_engine.py`.

## Delta & Stato Operativo Corrente
- **Ultimo Riepilogo:** Auto-checkpoint Template 12 su NK-SUPER-PLAN-W0.1.
- **File in .staging/ (28):**
  - `.staging/lanes/lane_nk_gh_v71/.agents/AGENTS.md`
  - `.staging/lanes/lane_nk_gh_v71/.agents/plugins/nk-gate/agents/NK-Arch-Specifier.md`
  - `.staging/lanes/lane_nk_gh_v71/.agents/plugins/nk-gate/agents/NK-Builder-Agent.md`
  - `.staging/lanes/lane_nk_gh_v71/.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md`
  - `.staging/lanes/lane_nk_gh_v71/.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md`
  - `.staging/lanes/lane_nk_gh_v71/.agents/plugins/nk-gate/agents/NK-Security-DAST-Auditor.md`
  - `.staging/lanes/lane_nk_gh_v71/.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md`
  - `.staging/lanes/lane_nk_gh_v71/.github/ISSUE_TEMPLATE/bug_report.yml`
  - `.staging/lanes/lane_nk_gh_v71/.github/ISSUE_TEMPLATE/feature_request.yml`
  - `.staging/lanes/lane_nk_gh_v71/.github/README.md`
  - `.staging/lanes/lane_nk_gh_v71/nk_docs_and_setup/GUIDA_INSTALLAZIONE.md`
  - `.staging/lanes/lane_nk_gh_v71/nk_docs_and_setup/README.it.md`
  - `.staging/lanes/lane_nk_gh_v71/nk_docs_and_setup/README.md`
  - `.staging/lanes/lane_nk_gh_v71/nk_docs_and_setup/root_bridge_AGENTS.md`
  - `.staging/lanes/lane_nk_gh_v71/nk_genome/PATCH_NOTES.md`
  - *(+13 altri file in .staging/)*
