# Regolamento Operativo Windows e Sicurezza I/O (`v1.0.0-Generation`)

> **Ambito:** Regole tecniche anti-crash Windows e Drive FS per tutti i sottoprocessi (`S-OMEGA v1.1`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`).  
> **Standard:** `[RULE-STE100]` (regole complementari a `.agents/AGENTS.md`).

---

## 1. Sicurezza I/O Windows (`[WinError 32]`, `0xC000013A`, SQLite WAL)
* Prima di modificare file, ferma i server attivi con `python -B -u NK_Hub/scripts/safe_cleanup_dev_servers.py --workspace-root "<root>" --lane-id <id> --lease-op <op>` o `manage_task(Action="kill", TaskId="<id>")`.
* `[RULE-WIN32-ISOLATED-PYTEST]`: Esegui `pytest` solo su NVMe locale via `python -B -u NK_Hub/scripts/platform_runner.py --pytest-isolated`.
* Non avviare mai `pytest` diretto su Drive FS (`G:\`) per evitare crash `0xC000013A` su `conhost.exe`.
* Mantieni una sola connessione SQLite WAL per istanza in `NK_Hub/scripts/deterministic_api_cache.py`.

## 2. Sottoprocessi, Batch I/O e Fast-Path `TIER_A`
* Avvia ogni comando shell o script Python con `-B -u`, `reconfigure_streams()`, `batch <= 3` e modalità non interattiva.
* Imposta sempre `WaitMsBeforeAsync <= 5000` nelle chiamate `run_command` e usa `schedule()` per attese asincrone.
* Il fast-path `TIER_A` promuove senza `ACTIVE.json`; solo `TIER_B` esige `ACTIVE.json` (`accepted == True`, hash corrente), `6` prove RAM e token `v2-bound:`.
* Applica `[RULE-EPISTEMIC-HONESTY]`, `[RULE-EVIDENCE]`, `[RULE-DATA-PROVENANCE]` e `[RULE-ORACLE-LOCK]` rispettando `.agents/AGENTS.md`.
