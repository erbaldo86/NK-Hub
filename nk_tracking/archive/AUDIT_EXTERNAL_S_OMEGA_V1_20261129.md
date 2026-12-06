# Audit Esterno `S-OMEGA v1.0` e Hardening `S-OMEGA v1.1` (`2026-11-29`)

> **Milestone:** `NK-GEN-6.1.0-SOVEREIGN-HARDENING` | **Base:** `S-OMEGA v1.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`) | **Standard:** `[RULE-STE100]`

## 1. Sintesi Audit Esterno su `S-OMEGA v1.0`

L'audit esterno su `S-OMEGA v1.0` conferma la validità del modello `3-Tier` e del `TokenBroker`.
Restano però cinque aree di hardening operativo e documentale.
La release `S-OMEGA v1.1` risolve ogni rilievo preservando `Turbo`, `Gate L0` e blocco `TIER_C`.

| Area Audit | Rilievo su `S-OMEGA v1.0` | Risoluzione `S-OMEGA v1.1` |
| :--- | :--- | :--- |
| **Integrità `grant_usage` e `L0`** | `grant_usage` e `l0_gate` richiedono verifica HMAC stretta. | Firma HMAC obbligatoria su `grant_usage` e `l0_gate`. |
| **Percorsi `TIER_A` e `Locale/`** | Target `TIER_A` ed esterni `Locale/` rallentano il flusso. | Fast-path `TIER_A` ed estensione sicura `NK Proget/Locale/`. |
| **Coda `nk_queue_and_handoff`** | Tool MCP limitato alla sola lettura `queue_status`. | Azioni scrivibili controllate sotto mutex HMAC. |
| **Hook `Stop` e Latch `Z2`** | Cap `Stop` condiviso e `deferred_z2` singolo globale. | Cap `Stop` disaccoppiato e `deferred_z2` per-conversazione post-mutex. |
| **Wiring `DOM-01`, Installer e `STE100`** | Tool `call_mcp_tool` omesso, soglie ACS vecchie, `3` errori `STE100`. | Sync `SKILL.md`, `250k/375k/480k`, smoke `-I -S` e `0` violazioni. |

## 2. Decisioni Pareto `D1..D5`

1. **`D1` (`Grant & L0 HMAC`):** Firma HMAC-SHA256 obbligatoria su `grant_usage_<gid>.json` e record `l0_gate_<cid>.json` in produzione.
2. **`D2` (`TIER_A Fast-Path & Locale/`):** Promozione autonoma `TIER_A` rapida con supporto ai workspace esterni `NK Proget/Locale/`.
3. **`D3` (`Writable Queue & Stop Cap`):** Azioni scrivibili su `nk_queue_and_handoff` e cap `Stop` disaccoppiato tra evidenze e coda.
4. **`D4` (`Post-Mutex Per-Conv Z2`):** Isolamento `deferred_z2` per `conv_id` ed esecuzione differita dopo il rilascio mutex `2PC`.
5. **`D5` (`SSOT, Smoke -I -S e STE100`):** Aggiunge `call_mcp_tool` in `NK-Orchestrator`, aggiorna `DOM-01` (`250k/375k/480k`) e aggiunge smoke JSON-RPC cross-OS.

## 3. Matrice Interventi `S-OMEGA v1.1` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`)

1. **Governance & Security (`W1..W3`):** Protegge `grant_usage`, `l0_gate`, coda autonoma, cap `Stop` e flush `deferred_z2`.
2. **Documentazione & Setup (`W4`):** Allinea `SKILL.md`, `sovereign_autonomy.md`, `DOM-01_GOV_ROUTING_2PC_ACS.md`, `AGENTS.md`, `implementation_plan.md` e brief `IB-20261129-F83868`.
3. **Verifica Cross-OS (`W4`):** `install.ps1`, `install.sh` e `ci.yml` verificano `mcp_config.json`, chiavi HMAC e JSON-RPC `-I -S -B -u`.
4. **Suite `Grid-7` (`W5`):** `605` test `100% PASS`, `0` falliti, `90.74%` statement, `82.22%` branch, `88.31%` combined.
