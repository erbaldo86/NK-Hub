# Implementation Plan: `NK-HUB-1.1.2-AUDIT-CLEANUP` (`ADR-0025`)

> **Milestone:** `NK-HUB-1.1.2-AUDIT-CLEANUP` | **ABI:** `1.0.0-Generation` | **Standard:** `[RULE-STE100]`  
> **Baseline Certificata:** `Grid-7 7/7` cap `T2` Schema `v4.2` (`894` test su floor `>= 874` in `[120..1050]`, `95/95` contratti, `<= 60.0s` NVMe), `203` `.py` (`<= 600` LOC), `DECISIONS.md` (`ADR-0001..ADR-0025`)

---

## 1. Stato Consolidato (`v1.1.2-Audit-Cleanup` + `ADR-0025`)

1. **Core Lean e `Dual-Track ADR` (`ADR-0001..0025`):** Consolida `16` script CLI (`+ _boot.py + __init__.py = 18` top-level; `19` indicizzati) e `3` foglie `L0` in `scripts/schemas/`. Tutti i `203` file `.py` restano entro `600` LOC con `scc_cycle_count = 0`.
2. **Dieta `.agents/` (`<= 17.85 KB`):** Unifica il catalogo in `6` skill canoniche, `5` nodi `[0]..[4]` e `4` sub-agenti `Single-SSOT`. Include `2` regole LF-only e `2` profili (`generation`, `standard`).
3. **Sicurezza `S-OMEGA v2.0`, EX-06 & `3` Lock:** Protegge `tests/`, `oracle_holdout/` e `scripts/` + `hooks.json` (`gov-manifest-v2` + EX-06 `gov-seal-v1`). Include `_VerifiedSourceLoader`, `9` tool MCP, passthrough `strict_ci` e snapshot `repo_root`.
4. **Certificazione Onesta & Schema `v4.2`:** Applica tetto onesto `<= 60.0s` senza bypass `coverage_pass`, parità tri-stato onesta (`UNVERIFIED`/`None`), marcatura `Grid-7` completa (`57` `.py`, `894` test), `dead_code_guard`, Anti-Goodhart e Blind Verifier Panel.

---

## 2. Avanzamento Consolidato

| Traguardo | Scope Principale | Perimetro | Stato |
| :--- | :--- | :---: | :--- |
| **`v10.1.1-Clean-Remediation`** | Core Lean (`<= 600` LOC), `6` skill, `4` agenti, EX-06 `gov-seal-v1` | `TIER_C` | `CERTIFIED` |
| **`Dual-Track ADR`** | `3-Lane` (`DIRECT_RO`/`FAST_LOCAL`/`ORCHESTRATED`), `adr_engine.py`, invarianti `G_hard` | `TIER_C` | `ACCEPTED (ADR-0001..0025)` |
| **`Grid-7 & Schema v4.2`** | `894/894` suite (`[120..1050]`, `<= 60.0s`, `95/95` contratti, `7/7` cap `T2`, `92.90%` stmt, `86.54%` branch) | `TIER_B+C` | `7/7 T2 OK` |
| **`Audit Cleanup W0..W2`** | Fix snapshot/MCP, tri-stato onesto, marker griglie, `FLASH` 350 tok, `install.ps1/.sh`, `20` test `G3` e Genoma | `W0..W2 / 2PC` | `ACCEPTED (ADR-0025)` |

---

## 3. Invarianti Critiche di Sicurezza

1. Nessuna modifica diretta in produzione: ogni patch transita in `.staging/lanes/<lane_id>/` con promozione atomica `win32_2pc_engine.py`.
2. Ogni file in `scripts/` resta `<= 600` LOC (`C_k = 0`) e supera `ast_guard_validator.py --quality-diff` e `adr_engine.py --verify --check-invariants`.
3. La suite `Grid-7` (`894` test su floor `>= 874` in `[120..1050]`, `95` contratti, cap `T2` rispettati) gira su NVMe isolato (`<= 60.0s`). Garantisce `0` violazioni Anti-Goodhart e `3` lock `SHA-256` integri.
