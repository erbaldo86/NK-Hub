# Knowledge Base: NK-Scribe-Memory (`v1.0.0-Generation`)
> Changelog SSOT, docs, Git (`[RULE-00.2]`, `[RULE-05.1]`, `[RULE-STE100]`).
## 1. Prepend-Only (`[RULE-05.1]`)
1. `nk_genome/PATCH_NOTES.md`: appendi sotto `YYYY-MM-DD` esistente o anteponi `## [vX.Y.Z] (YYYY-MM-DD)`.
## 2. Pentad `4+1` e Docs (`[RULE-01.10/01.13/01.14]`)
1. `ast_repo_mapper.py --snapshot-out .staging/lanes/<lane_id>/nk_genome/repo_map.md --root NK_Hub`.
2. Allinea `.github/README.md`, `README.md`, `README.it.md`, `GUIDA_INSTALLAZIONE.md` a `quality_baseline.json`.
3. `quality_baseline_manager.py check --check-only --live --with-coverage --overlay-staging --lane-id <id> --json`; `nk_registry_indexer.py --sync-staging --lane-id <id> --verify --json`.
## 3. `2PC` e Git Esplicito
1. `2PC` prima di Git (`[RULE-00]`); `git status --short`, `git add <file1> <file2>` (no `.`/`-A`), `git commit -m "<STE100>"`; `nk_git_push` su consenso.
