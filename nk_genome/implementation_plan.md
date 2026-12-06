# Implementation Plan: `NK-GEN-9.1.0-CLEAN-CHECKPOINT`

> **Milestone:** `NK-GEN-9.1.0-CLEAN-CHECKPOINT` (`IB-20261202-104DA3`) | **ABI:** `1.0.0-Generation` | **Standard:** `[RULE-STE100]`  
> **Baseline Target:** `Grid-7 7/7 GREEN` (`684` test, `<= 28.0s` NVMe, `91/91` contratti), `483` moduli (`<= 350` LOC), `.agents/` `62.1 KB`

---

## 1. Obiettivi di Consolidamento (`Wave 0..Wave 6`)

1. **Hardening Sicurezza e Latenze (`W0`):** Chiude `Select-String`, evasioni shell, race `TokenBroker` e mutex co-swap. Attiva HMAC fail-closed, fast-path hook e smoke a `9` tool.
2. **FSM `/compact`, Mission Hub e QBM (`W1`):** Allinea doppio epoch, `Z3`, `--compact-checkpoint` e routing `M05`/`M13`. Attiva Gate 2, ratchet QBM strict e chiusura `_probe_*`.
3. **Split Modulare `<= 350` LOC e `Grid-7` (`W2..W3`):** Suddivide `24` moduli `_internal/*.py` e attiva `QD-INTERNAL-MAX-LOC`. Ribilancia `Grid-7` a `7/7 GREEN` (`684` test, `91` contratti, `<= 28.0s`).
4. **Token `.agents/` e Sync Finale (`W4..W6`):** Riduce `.agents/` a `62.1 KB`, bonifica import AST e azzera staging su `DOM-00..06.json`. Pota baseline e `memory_3tier/`, certifica NVMe e crea commit locale.

---

## 2. Avanzamento Roadmap (`Wave 0..Wave 6`)

| Wave | Scope Principale | Perimetro | Stato |
| :--- | :--- | :---: | :--- |
| **`Wave 0`** | Security P0/P1, latenze hook, `TokenBroker`/2PC/`nk_git_push`, installer `== 9` | `TIER_C` | `PROMOTED` |
| **`Wave 1`** | FSM `/compact`, `regime_selector`/`nk_mission_hub`, QBM strict e `_probe_*` | `TIER_C` | `PROMOTED` |
| **`Wave 2`** | Split `24` moduli `_internal/*.py <= 350` LOC e `QD-INTERNAL-MAX-LOC` | `TIER_C` | `PROMOTED` |
| **`Wave 3`** | Ribilanciamento `Grid-7 7/7 GREEN` (`684` test, `91` contratti, `<= 28.0s`) | `TIER_B+C` | `PROMOTED (seq 64)` |
| **`Wave 4`** | Snellimento `.agents/` (`90.7 -> 62.1 KB`) e armonizzazione SSOT | `TIER_C` | `PROMOTED (seq 65)` |
| **`Wave 5`** | Bonifica codice morto AST, registry `0` staging, capsula `<= 350` tok, pulizia tracking e Pentad/docs | `TIER_B+C` | `PROMOTED (seq 66)` |
| **`Wave 6`** | Pacchetto ZIP, batteria NVMe finale, doppio `GT-14`, handoff e commit Git locale | `R0 / GT-14` | `CERTIFIED` |

---

## 3. Invarianti Critiche di Sicurezza

1. Nessuna modifica diretta in produzione: ogni patch transita in `.staging/lanes/<lane_id>/` con promozione atomica `win32_2pc_engine.py`.
2. Ogni `_internal/*.py` resta `<= 350` LOC e supera `ast_guard_validator.py --quality-diff` (`QD-INTERNAL-MAX-LOC`).
3. La suite `Grid-7` (`18` file test, `91` contratti) gira solo su NVMe isolato (`<= 28.0s`) con zero `MagicMock`.
