---
trigger: glob
globs: "**/*.py, **/tests/**"
description: "Regole Win32 I/O, WAL, boundary e pytest isolato su NVMe."
---
# Windows, Boundary e Test NVMe
* Esegui sempre i test su NVMe con `platform_runner.py --pytest-isolated` (oppure `--external-app`) e pulisci i processi con `--cleanup-dev-servers`.
* Su Windows usa `python -B -u`, `PYTHONUTF8=1`, `reconfigure_streams()`, `batch <= 3`, SQLite WAL retry e `schedule()` senza polling.
* `tier_classifier.py` applica il ruolo repository (`TIER_A`, `TIER_B`, `TIER_C`). `fe_shadow` usa `%LOCALAPPDATA%/nk_fe_cache/`.
* `TIER_A` salta il broker, `TIER_B` richiede `6` prove e `TIER_C` (`TIER_ALL`) richiede `9` prove con i `3` lock.
