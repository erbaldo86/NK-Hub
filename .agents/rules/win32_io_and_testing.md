---
trigger: glob
globs: "**/*.py, **/tests/**"
description: "Regole Win32 I/O, WAL, isolamento e pytest veloce su NTFS locale."
---
# Windows, Isolamento e Test
* Su NTFS locale esegui `python -B -u -m pytest -q --tb=short --no-header --maxfail=3`.
* Usa `platform_runner.py --pytest-isolated` solo per percorsi cloud mount o compatibilita CLI esterna.
* Su Windows usa `PYTHONUTF8=1`, `reconfigure_streams()`, SQLite WAL retry e `schedule()` senza polling.
* Ogni test deve isolare env/TEMP senza mutare lo stato live dell'host.
