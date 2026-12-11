# Implementation Plan: `NK-GEN-10.0.0-SOVEREIGN-LEAN` (`ADR-0002`)

> **Milestone:** `NK-GEN-10.0.0-SOVEREIGN-LEAN` | **ABI:** `1.0.0-Generation` | **Standard:** `[RULE-STE100]`  
> **Baseline Certificata:** `Grid-7 7/7 GREEN` (`909` test, `95/95` contratti, `<= 28.0s` NVMe), `172` `.py` (`<= 600` LOC), `.agents/` `24.5 KB`, `DECISIONS.md` (`ADR-0001/0002`)

---

## 1. Stato Consolidato (`v10.0-Sovereign-Lean` + `ADR-0002`)

1. **Core Lean e `Dual-Track ADR` (`ADR-0001`):** Consolida `17` script top-level (con `_boot.py`) e `3` foglie `L0` in `scripts/schemas/`. Tutti i `172` file `.py` restano entro `600` LOC con `scc_cycle_count = 0`.
2. **Dieta `.agents/` (`24.5 KB`):** Unifica il catalogo in `6` skill canoniche, `5` nodi `[0]..[4]` e `4` sub-agenti `Single-SSOT`. Include `2` regole e `2` profili (`generation`, `standard`).
3. **Sicurezza `S-OMEGA v2.0` & `3` Lock:** Protegge il sistema con `3` lock unificati (`oracle_lock`, `oracle_lock_holdout`, `governance_lock`). Include `9` tool MCP e `DECISIONS.md` a catena `64-hex`.
4. **Migrazione NTFS `C:\Antigravity\` (`ADR-0002`):** Trasferisce `NK_Hub`, `NK Proget/Locale`, `NK Proget/Online` RO e `.agents` su NTFS locale senza junction né symlink. Abilita hardlink CoW su `Grid-7` e preserva `G:\` come backup DR freddo.

---

## 2. Avanzamento Consolidato

| Traguardo | Scope Principale | Perimetro | Stato |
| :--- | :--- | :---: | :--- |
| **`v10.0-Sovereign-Lean`** | Core `172` `.py` (`<= 600` LOC), `17` top-level + `_boot.py`, `6` skill, `4` agenti, `2` profili | `TIER_C` | `CERTIFIED` |
| **`Dual-Track ADR`** | `3-Lane` (`DIRECT_RO`/`FAST_LOCAL`/`ORCHESTRATED`), `adr_engine.py`, `4` invarianti `G_hard` | `TIER_C` | `ACCEPTED (ADR-0001)` |
| **`Grid-7 & Ratchet v3`** | `909/909` test `PASS` (`95/95` contratti, stmt `92.16%`, true branch `85.43%`, `0` SAST) | `TIER_B+C` | `7/7 GREEN` |
| **`NTFS C:\Antigravity\`** | Migrazione da Drive FS a NTFS locale, riallineamento runner, `DECISIONS.md` e handoff | `R2 / 2PC` | `ACCEPTED (ADR-0002)` |

---

## 3. Invarianti Critiche di Sicurezza

1. Nessuna modifica diretta in produzione: ogni patch transita in `.staging/lanes/<lane_id>/` con promozione atomica `win32_2pc_engine.py`.
2. Ogni file in `scripts/` resta `<= 600` LOC (`C_k = 0`) e supera `ast_guard_validator.py --quality-diff` e `adr_engine.py --verify --check-invariants`.
3. La suite `Grid-7` (`909` test, `95` contratti) gira su NVMe isolato (`<= 28.0s`) con zero `MagicMock` e triplo lock `SHA-256` integro.
