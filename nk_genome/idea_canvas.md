---
title: "Idea Canvas: NK Hub Generation"
version: "1.0.0-Generation"
tier: "Tier-1"
profile: "generation"
standard: "ASD-STE100"
---

# `Idea Canvas`: Visione e Requisiti EARS (`1.0.0-Generation`)

## 1. Identità, Problema e Visione `Generation-Native`

`NK Hub` (`1.0.0-Generation`) attua un ambiente multi-agente deterministico su NTFS locale `C:\Antigravity\` (`ADR-0002`, `G:\` backup DR freddo).
I `2` profili (`generation` e `standard`) governano il contesto operativo con `4` livelli (`TIER_A`, `TIER_B`, `TIER_C`, `TIER_REDLINE`).
La `Pentad Sovrana 4+1`, i `3` lock unificati (`+` EX-06 `gov-seal-v1`) e `DECISIONS.md` (`ADR-0001..ADR-0025`) separano design, `.staging/lanes/` e audit read-only.
I contatori live di test (`894` su floor `>= 874` in Schema `v4.2` `[120..1050]`), copertura e durata (`<= 60.0s`) risiedono in [quality_baseline.json](../nk_tracking/quality_baseline.json) e nei report HMAC.

## 2. Pilastri Ingegneristici Invarianti

| ID | Pilastro | Meccanismo Principale | Modulo Attuatore | Vincolo Chiave |
| :--- | :--- | :--- | :--- | :--- |
| `PIL-01` | Confinamento I/O | Corsie `.staging/lanes/` e `2PC` atomico | `scripts/win32_2pc_engine.py` | Named Mutex (`[RULE-00]`) |
| `PIL-02` | Topologia `2-Tier` | Hub `DOM-01` e `4` foglie `Single-SSOT` | `scripts/vibe_sprint_router.py` | Zero sub-orchestratori |
| `PIL-03` | Isolamento App | App in `NK Proget/Locale/` su NTFS `C:\` | `scripts/nk_session_bootstrap.py --scaffold-external` | Blocco `Online/` RO |
| `PIL-04` | Processi e Pytest | Runner UTF-8 su NVMe con CoW hardlink | `scripts/platform_runner.py` | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` |
| `PIL-05` | Onestà e ADR | `3` lock SHA-256 e catena `DECISIONS.md` | `scripts/adr_engine.py` | `4` invarianti `G_hard` |

## 3. Requisiti EARS Non Volatili (`1.0.0-Generation`)

* **R1:** `IL SISTEMA DEVE` esporre al Turno `0` un solo indice `Tier-0` entro `950` token stimati.
* **R2:** `IL SISTEMA DEVE` mantenere `idea_canvas.md`, `concept_map.md` e `structural_tree.md` entro `1.100` token.
* **R3:** `QUANDO` gli hook girano sotto `python -S`, `IL SISTEMA DEVE` usare fast-path zero-import e leggere `saturation_thresholds.json`.
* **R4:** `MENTRE` opera `generation`, `IL SISTEMA DEVE` applicare soglie ACS `250k/375k/480k` token e `150/200/250` step.
* **R5:** `QUANDO` girano sessioni parallele, `IL SISTEMA DEVE` isolare lo stato in `nk_tracking/sessions/<conversation_id>/`.
* **R6:** `QUANDO` esegue `pytest` su Windows, `IL SISTEMA DEVE` isolare il mirror su NVMe via `--pytest-isolated`.
* **R7:** `SE` uno script usa path temp non espansi, `IL SISTEMA DEVE` bloccarlo con `[RULE-NO-LITERAL-ENV-PATH]`.
* **R8:** `QUANDO` riceve un prompt `Mode D`, `IL SISTEMA DEVE` attivare `Single-Gate` senza conferme doppie.
* **R9:** `IL SISTEMA DEVE` separare `NK-RSI-Auditor` read-only `GT-14` dai `3` writer confinati (`Specifier`, `Builder`, `Scribe`).
* **R10:** `IL SISTEMA DEVE` garantire grafo Python aciclico (`C_k = 0`) con `203` moduli `.py` entro `600` LOC (`QD-INTERNAL-MAX-LOC`).
* **R11:** `IL SISTEMA DEVE` coordinare `S-OMEGA v2.0` (`nk-sovereign-mcp` `9` tool in RAM) bloccando `NK Proget/Online/` ed env override EX-06 fuori `TEMP`.
* **R12:** `IL SISTEMA DEVE` validare `DECISIONS.md` (`ADR-0001..ADR-0025`) con catena `64-hex` e scudo 5-layer in `Single-Pass`.

## 4. Target Architetturali `SSOT` (`Non Volatili`)

| ID | Ambito Target | Specifica `1.0.0-Generation` | Verifica Deterministica |
| :--- | :--- | :--- | :--- |
| `SLA-01` | Budget Contesto | `Tier-0 <= 950`, `Tier-1 <= 1.100`, `.agents/` `24.5 KB` | `scripts/ast_guard_validator.py --repo-map` |
| `SLA-02` | Topologia Moduli | Zero cicli (`C_k = 0`) su `203` `.py` e `<= 600` LOC | `scripts/ast_guard_validator.py` |
| `SLA-03` | Griglie & CI | `Grid-7` `7/7` cap `T2` Schema `v4.2` (`894` su floor `>= 874` in `[120..1050]`, `95` contratti, `<= 60.0s`) | `scripts/quality_baseline_manager.py` |
| `SLA-04` | Triplo Sigillo | [oracle_lock.json](../nk_tracking/oracle_lock.json) (policy `oracle_policy`), holdout e `gov-seal-v1` EX-06 | `scripts/nk_transcript_tools.py` |
| `SLA-05` | Convergenza & ADR | Stato `Delta_k = 0`, `G_hard == 1`, `Q_v2 == 100.0`, `ADR` validi | `scripts/rsi_convergence_engine.py` |
