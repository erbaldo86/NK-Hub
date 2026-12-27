---
title: "Idea Canvas: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Idea Canvas`: Visione e Requisiti EARS (`1.0.0-Generation`)

## 1. Identità, Problema e Visione `Generation-Native`

`NK Hub` (`2.0.4-Showcase-And-Docs-Sync`, Core ABI `1.0.0-Generation`) governa un runtime multi-agente deterministico su NTFS `C:\Antigravity\` (`G:\` backup DR freddo).
I `2` profili (`generation`, `standard`) e `4` livelli (`TIER_A`, `TIER_B`, `TIER_C`, `TIER_REDLINE`) regolano `5` workflow (`/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate`).
La `Pentad 4+1`, i `3` lock `SHA-256` (`+` EX-06 `gov-seal-v1`) e `DECISIONS.md` (`ADR-0001..ADR-0057`) separano spec, `.staging/lanes/` e audit read-only.
Suite `Grid-7` Schema `v4.3` (HEAD `fe9bf9d`): `1.208/1.208 PASS` in `41.06s` (`98/98` contratti, `92.63%` stmt, `86.72%` true-branch, `90.91%` comb); floor QBM in [quality_baseline.json](../nk_tracking/quality_baseline.json).

## 2. Pilastri Ingegneristici Invarianti

| ID | Pilastro | Meccanismo Principale | Modulo Attuatore | Vincolo Chiave |
| :--- | :--- | :--- | :--- | :--- |
| `PIL-01` | Confinamento I/O | Corsie `.staging/lanes/` e `2PC` | `scripts/win32_2pc_engine.py` | Named Mutex (`[RULE-00]`) |
| `PIL-02` | Topologia `2-Tier` | Hub `DOM-01` e `4` foglie `Single-SSOT` | `NK-Orchestrator` (`nk_hook_gate.py`, `tensor_rsi.py`) | Zero sub-orchestratori (`ADR-0061/0063`) |
| `PIL-03` | Isolamento App | `NK Proget/Locale/` su NTFS `C:\` | `scripts/nk_session_bootstrap.py` | Blocco `Online/` e `NK_Cabina` |
| `PIL-04` | Processi e Pytest | Runner UTF-8 NVMe CoW | `scripts/platform_runner.py` | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `PIL-05` | Onestà e ADR | `3` lock `SHA-256` e `DECISIONS.md` | `scripts/adr_engine.py` | `4` invarianti `G_hard` |

## 3. Requisiti EARS Non Volatili (`1.0.0-Generation`)

* **R1:** `DEVE` esporre `00_GENOME_INDEX.md` entro `950` token al Turno `0`.
* **R2:** `DEVE` mantenere ogni file `Pentad` entro `1.100` token stimati.
* **R3:** `QUANDO` gira con `python -S`, `DEVE` usare fast-path zero-import e `saturation_thresholds.json`.
* **R4:** `MENTRE` usa `generation`, `DEVE` applicare ACS `250k/375k/480k` token e `150/200/250` step.
* **R5:** `QUANDO` girano sessioni parallele, `DEVE` isolare lo stato con `nk_janitor.py`.
* **R6:** `QUANDO` esegue `pytest` Windows, `DEVE` isolare NVMe via `--pytest-isolated`.
* **R7:** `SE` un path temp non è espanso, `DEVE` bloccarlo (`[RULE-NO-LITERAL-ENV-PATH]`).
* **R8:** `QUANDO` usa `Write-Lite Phase 1/2` o `Night-Shift`, `DEVE` invocare `nk_night_queue.py` (`TIER_C` stop).
* **R9:** `DEVE` separare `/validate` (`nk_verify_engine.py`, `opengrep v2.2.0`) dai `3` writer.
* **R10:** `DEVE` mantenere `0` cicli Tarjan su `229` `.py` (`<= 600` top, `800/1200` `_internal`).
* **R11:** `DEVE` orchestrare `nk-sovereign-mcp` (`9` tool) proteggendo `Online/` e `NK_Cabina v3.0`.
* **R12:** `DEVE` validare `DECISIONS.md` (`ADR-0001..ADR-0057`) con catena `64-hex`.

## 4. Target Architetturali `SSOT`

| ID | Ambito | Specifica `2.0.4` | Verifica |
| :--- | :--- | :--- | :--- |
| `SLA-01` | Contesto | `Tier-0 <= 950`, `Tier-1 <= 1.100`, `6` skill | `ast_guard_validator.py --repo-map` |
| `SLA-02` | Moduli | `0` cicli, `229` `.py` (`24` indicizzati, `800/1200`) | `ast_guard_validator.py` |
| `SLA-03` | Grid-7 | `v4.3` (`1.208`, `98` contr., `41.06s`, `92.63/86.72/90.91%`, `0.4332`) | `quality_baseline_manager.py` |
| `SLA-04` | Sigilli | [oracle_lock.json](../nk_tracking/oracle_lock.json), holdout, `gov-seal-v1` | `nk_transcript_tools.py` |
| `SLA-05` | ADR | `Delta_k = 0`, `G_hard == 1`, `Q_v2 == 100.0`, `ADR-0001..0057` | `rsi_convergence_engine.py` |
