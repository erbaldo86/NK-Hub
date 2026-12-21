# Implementation Plan: `NK-HUB-2.0.4-Showcase-And-Docs-Sync` (`ADR-0057`)

> **Milestone:** `NK-HUB-2.0.4-Showcase-And-Docs-Sync` (su `2.0.3-Hardening-And-Opt-Tail` + `CI-FIX-R8`) | **ABI:** `1.0.0-Generation`  
> **Baseline Live (HEAD `fe9bf9d`):** `Grid-7` Schema `v4.3` (`1.208/1.208 PASS`, `41.06s` NVMe, `98/98` contratti, `92.63%/86.72%/90.91%`, floor QBM `92.46%/86.22%/90.64%`, `density 0.4332 <= 0.45`), `229` `.py` (`24` indicizzati), `ADR-0001..ADR-0057`

---

## 1. Stato Consolidato (`2.0.0..2.0.4` + `ADR-0057`)

1. **Core Modulare & `ADR-0041`:** `24` script indicizzati in `nk_registry_manifest.json` e `229` `.py` in `scripts/` con `0` cicli Tarjan. Facciate top-level `<= 600` LOC e moduli `_internal/` entro `800/1200` LOC.
2. **Catalogo `Single-SSOT` & `5` Workflow:** Unifica `6` skill, `4` agenti, `5` nodi `[0]..[4]`, `2` profili (`generation`, `standard`) e `5` workflow (`/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate`).
3. **Sicurezza `S-OMEGA v2.0` & `NK_Cabina v3.0`:** Protegge `tests/`, `oracle_holdout/` e `governance_lock.json` (`gov-manifest-v2` + EX-06 `gov-seal-v1`). Integra `/validate` (`nk_verify_engine.py`), `opengrep v2.2.0` e confine `NK_Cabina v3.0` (`ADR-0040/0045/0048/0051`).
4. **Automazione Notturna & Vetrina GitHub:** Introduce `Write-Lite Phase 1/2`, `Night-Shift Queue` (`nk_night_queue.py`) e `NK Janitor` (`nk_janitor.py`). Aggiunge `README.md` (EN), `README.it.md` (IT), `LICENSE` (MIT), `CONTRIBUTING.md`, `SECURITY.md` e `6` SVG Dark/Light (`docs/assets/*.svg`) rimuovendo i link ZIP 404.

---

## 2. Avanzamento Consolidato

| Traguardo | Scope Principale | Perimetro | Stato |
| :--- | :--- | :---: | :--- |
| **`2.0.0-Unified-Refactor`** | `nk_night_queue.py`, `nk_janitor.py`, CI single-run, `oracle_lock` solo `tests/**`, `density <= 0.45` | `TIER_C` | `CERTIFIED (ADR-0042..0043)` |
| **`2.0.1..2.0.2-Cabina-v3`** | Confine `NK_Cabina v3.0`, nudge L0, harden shell/AST/MCP | `TIER_C` | `CERTIFIED (ADR-0045..0051)` |
| **`2.0.3-Hardening + CI-FIX-R8`** | `O1..O9`, split `write_gate_targets`, POSIX parity, `1.208/1.208` (`41.06s`), `98/98` contratti | `TIER_B+C` | `CERTIFIED (ADR-0052..0056)` |
| **`2.0.4-Showcase-And-Docs-Sync`** | `README.md`/`README.it.md`, `6` SVG, `LICENSE`/`CONTRIBUTING`/`SECURITY`, Issue template, sync Pentad & `ADR-0057` | `W1..W2 / 2PC` | `ACTIVE (ADR-0057)` |

---

## 3. Invarianti Critiche di Sicurezza

1. Ogni modifica transita in `.staging/lanes/<lane_id>/` con promozione atomica `win32_2pc_engine.py`.
2. Ogni file in `scripts/` mantiene `0` cicli Tarjan (`<= 600` top-level, `800/1200` `_internal`) e supera `ast_guard_validator.py` e `adr_engine.py --verify --check-invariants`.
3. `Grid-7` Schema `v4.3` (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`, `98/98` contratti) rispetta `<= 60.0s` NVMe, `<= 110.0s` Ubuntu e `<= 120.0s` Windows con `3` lock `SHA-256` integri.
