---
trigger: glob
globs: "**/*.py, **/tests/**"
description: "Regole Win32 I/O, WAL, boundary, fe_shadow e pytest NVMe."
---
# Windows, Boundary e Test NVMe
* `[RULE-WIN32-ISOLATED-PYTEST]`: `pytest` su NVMe via `platform_runner.py --pytest-isolated` e `--cleanup-dev-servers`.
* Usa `-B -u`, `reconfigure_streams()`, `batch <= 3`, SQLite WAL retry, `schedule()` (`[RULE-REACTIVE-SILENCE]`).
* `tier_classifier.py` impone `RepoRole` (`TIER_A/B/C`); `fe_shadow` usa `%LOCALAPPDATA%/nk_fe_cache/`.
* `TIER_A` salta Broker; `TIER_B` (`6` prove); `TIER_C` (`TIER_ALL`, `9` prove, `[RULE-ORACLE-LOCK]`).
