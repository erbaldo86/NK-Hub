---
title: "Idea Canvas: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Idea Canvas`: Visione e Requisiti EARS (`v1.0.0-Generation`)

## 1. Identità, Problema e Visione `Generation-Native`

`NK Hub Generation` attua un ambiente multi-agente deterministico per Windows e Drive FS (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`).
Il profilo `generation` (alias `carbon`, `neon`, `pro`, `argon`) estende il contesto operativo (`flash`, `standard`).
Il modello a `4` livelli (`TIER_A`, `TIER_B`, `TIER_C`, `TIER_REDLINE`) e il Genoma `3-Tier` isolano sicurezza, build e verifiche.
La `Pentad Sovrana 4+1` separa i pilastri stabili (`Why`) dalla topologia `AST` (`What`).
I contatori live di test, copertura e durata risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json).

## 2. Pilastri Ingegneristici Invarianti

| ID | Pilastro | Meccanismo Principale | Modulo Attuatore | Vincolo Chiave |
| :--- | :--- | :--- | :--- | :--- |
| `PIL-01` | Confinamento I/O | Corsie `.staging/lanes/` e `2PC` atomico | `scripts/win32_2pc_engine.py` | Named Mutex (`[RULE-00]`) |
| `PIL-02` | Topologia `2-Tier` | Hub `DOM-01` e `6` foglie `Single-SSOT` | `scripts/vibe_sprint_router.py` | Zero sub-orchestratori |
| `PIL-03` | Isolamento App | App in `NK Proget/Locale/` | `scripts/nk_session_bootstrap.py --scaffold-external` | Blocco `Online/` RO |
| `PIL-04` | Processi e Pytest | Runner UTF-8 su NVMe `%TEMP%` | `scripts/platform_runner.py` | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `PIL-05` | Onestà Epistemica | `3` lock SHA-256 e `report-conflict` | `scripts/nk_transcript_tools.py` | Evidenza reale verificabile |

## 3. Requisiti EARS Non Volatili (`v1.0.0-Generation`)

* **R1:** `IL SISTEMA DEVE` esporre al Turno `0` un solo indice `Tier-0` entro `950` token stimati.
* **R2:** `IL SISTEMA DEVE` mantenere `idea_canvas.md`, `concept_map.md` e `structural_tree.md` entro `1.100` token.
* **R3:** `QUANDO` gli hook girano sotto `python -S`, `IL SISTEMA DEVE` usare fast-path zero-import e leggere `saturation_thresholds.json`.
* **R4:** `MENTRE` opera `generation` o `carbon`, `IL SISTEMA DEVE` applicare soglie ACS `250k/375k/480k` token e `150/200/250` step.
* **R5:** `QUANDO` sessioni parallele usano Drive FS, `IL SISTEMA DEVE` isolare lo stato in `nk_tracking/sessions/<conversation_id>/`.
* **R6:** `QUANDO` esegue `pytest` su Windows, `IL SISTEMA DEVE` isolare il mirror su NVMe via `--pytest-isolated`.
* **R7:** `SE` uno script usa path temp non espansi, `IL SISTEMA DEVE` bloccarlo con `[RULE-NO-LITERAL-ENV-PATH]`.
* **R8:** `QUANDO` riceve un prompt `Mode D`, `IL SISTEMA DEVE` attivare `Single-Gate` senza conferme doppie.
* **R9:** `IL SISTEMA DEVE` separare `NK-Arch-Specifier` read-only `GT-14` dal writer confinato `NK-Specifier-Agent`.
* **R10:** `IL SISTEMA DEVE` garantire grafo Python aciclico (`C_k = 0`) con `_internal/ <= 350` LOC (`QD-INTERNAL-MAX-LOC`).
* **R11:** `IL SISTEMA DEVE` coordinare `S-OMEGA v2.0` (`nk-sovereign-mcp` `9` tool, solo `DOM-01`) bloccando `NK Proget/Online/`.

## 4. Target Architetturali `SSOT` (`Non Volatili`)

| ID | Ambito Target | Specifica `v1.0.0-Generation` | Verifica Deterministica |
| :--- | :--- | :--- | :--- |
| `SLA-01` | Budget Contesto | `Tier-0 <= 950`, `Tier-1 <= 1.100`, `.agents/` `62.1 KB` | `scripts/ast_guard_validator.py --repo-map` |
| `SLA-02` | Topologia Moduli | Zero cicli (`C_k = 0`) e `_internal/ <= 350` LOC non opt-in | `scripts/ast_guard_validator.py` |
| `SLA-03` | Griglie & CI | `Grid-7` `7/7 GREEN` (`684` test, `91` contratti, `<= 28.0s`) | `scripts/quality_baseline_manager.py` |
| `SLA-04` | Triplo Sigillo | [oracle_lock.json](../nk_tracking/oracle_lock.json) (include `configs/tensor_rsi/*.json`), holdout e governance | `scripts/nk_transcript_tools.py` |
| `SLA-05` | Convergenza RSI | Stato `Delta_k = 0` con `G_hard == 1` e `Q_v2 == 100.0` | `scripts/rsi_convergence_engine.py` |
