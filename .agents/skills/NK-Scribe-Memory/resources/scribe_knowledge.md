# 📍 Knowledge Base Operativa: NK-Scribe-Memory (`v1.0.0-Generation`)

> **Ambito:** Allineamento documentale, changelog SSOT e staging Git sicuro (`[RULE-00.2]`, `[RULE-05.1]`, `[RULE-STE100]`).

## 1. Consolidamento Prepend-Only (`[RULE-05.1]`)
1. `nk_genome/PATCH_NOTES.md` costituisce l'unica SSOT del changelog.
2. Se esiste la data odierna `YYYY-MM-DD`, aggiungi le voci sotto quella intestazione; altrimenti anteponi `## [vX.Y.Z] - YYYY-MM-DD` preservando lo storico.

## 2. Sincronizzazione Pentad `4+1` e Manuali (`[RULE-01.10 / RULE-01.13 / RULE-01.14]`)
1. Rigenera `.staging/nk_genome/repo_map.md` con `python -B -u NK_Hub/scripts/ast_repo_mapper.py --snapshot-out .staging/nk_genome/repo_map.md --root NK_Hub`.
2. Allinea `nk_docs_and_setup/README.md`, `README.it.md` e `GUIDA_INSTALLAZIONE.md` a `nk_tracking/quality_baseline.json`.
3. Verifica ratchet e registro O(1) con `python -B -u NK_Hub/scripts/quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging --lane-id <id> --json` e `python -B -u NK_Hub/scripts/nk_registry_indexer.py --sync-staging --lane-id <id> --verify --json`.

## 3. Sequenza `2PC` e Git Esplicito
1. Completa sempre la promozione `2PC` in produzione prima di usare Git (`[RULE-00]`).
2. Esegui `git status --short`, poi `git add <file1> <file2>` espliciti (mai `git add .` o `-A`) e `git commit -m "<STE100>"`.
3. Esegui `git push` solo su autorizzazione esplicita dell'utente.
