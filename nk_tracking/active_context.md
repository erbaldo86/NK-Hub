# Contesto Operativo Attivo NK Hub Generation

## Stato Corrente della Sessione
1. **Versione Attiva:** `1.0.0-Generation`.
2. **Profilo Modello:** `generation`.
3. **Milestone Attivo:** `NK-GEN-9.2.0-CLEAN-CHECKPOINT`.
4. **Ultimo Turno FSM:** `0` (`IDLE_CHECKPOINT`) con stato `READY`.
5. **Baseline Test:** `684` test con pass rate `100.0%`.

## Regole Operative Prioritarie
1. Esegui tutte le modifiche esclusivamente nella directory `.staging/`.
2. Valida ogni modifica con `ast_guard_validator.py` prima della promozione.
3. Verifica la convergenza matematica con `rsi_convergence_engine.py`.
4. Promuovi i file in produzione tramite `win32_2pc_engine.py`.

## Delta & Stato Operativo Corrente
- **Ultimo Riepilogo:** Auto-checkpoint Template 12 su NK-GEN-9.2.0-CLEAN-CHECKPOINT.
- **File in .staging/ (14):**
  - `.staging/lanes/w_bl/nk_tracking/quality_baseline.json`
  - `.staging/lanes/w_post/nk_docs_and_setup/README.it.md`
  - `.staging/lanes/w_post/nk_docs_and_setup/README.md`
  - `.staging/lanes/w_post/nk_genome/PATCH_NOTES.md`
  - `.staging/lanes/w_post/nk_genome/SKILL_INDEX.md`
  - `.staging/lanes/w_post/nk_genome/nk_registry_manifest.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-00.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-01.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-02.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-03.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-04.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-05.json`
  - `.staging/lanes/w_post/nk_genome/shards/DOM-06.json`
  - `.staging/lanes/w_post/nk_tracking/internal_integrity_index.json`
