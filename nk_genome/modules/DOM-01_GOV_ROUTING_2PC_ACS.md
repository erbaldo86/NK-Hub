# DOM-01: Governance, Routing, Win32 2PC e ACS (`v1.0.0-Generation`)

## 1. Perimetro e Facciate `DOM-01` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)

Il dominio `DOM-01` governa routing `Single-Gate`, `16` shortcut, bootstrap, `Win32 2PC`, schemi IPC, `Tensor-RSI`, `nk-sovereign-mcp` e `ACS`.
Tutti i sottomoduli `scripts/_internal/` restano entro `350` LOC con `0` cicli Tarjan e dead-code potato.

| ID | Asset `DOM-01` | Tipo | Perimetro Reale |
| :--- | :--- | :--- | :--- |
| `G-01` | `NK-Orchestrator` | Skill (`Hub`) | Orchestrazione `2-Tier` (`11` skill, `6` foglie, `10` nodi), `call_mcp_tool` e `ACS` |
| `G-02` | `scripts/vibe_sprint_router.py` | Facciata CLI | `_internal/vibe_sprint_router/`: `domain_matcher`, `domain_matcher_helpers`, `router_core` |
| `G-03` | `scripts/nk_registry_indexer.py` | Facciata CLI | `_internal/nk_registry_indexer/`: `shards`, `shards_helpers`, `lookup`, `lookup_helpers` |
| `G-04` | `scripts/nk_hook_gate.py` | Facciata CLI | `_internal/nk_hook_gate/`: lazy CLI, `cli_dispatch`, `write_gate`, `stop_evidence_cli`, `turbo_policy_guard` |
| `G-05` | `scripts/win32_2pc_engine.py` | Facciata CLI | `_internal/win32_2pc_engine/`: `promoter`, `promoter_broker_helpers`, `tier_classifier`, `tier_ast_closure`, `ipc_fallback` |
| `G-06` | `scripts/nk_session_bootstrap.py` | Facciata CLI | `_internal/nk_session_bootstrap/`: `root_hygiene`, `root_hygiene_helpers`, Fast-Stat `TTL 900s` |
| `G-07` | `scripts/nk_acs_fastguard.py` | Facciata CLI | `_internal/nk_acs_fastguard/`: `z2_and_l0`, `anchor_reader`, soglie `250k/375k/480k` |
| `G-08` | `scripts/preflight_health_check.py` | Modulo Core | Igiene preflight baseline Schema `v2`, `4` lock `SHA-256` e WAL |
| `G-09` | `scripts/schemas/` | `7` Foglie `L0` | `dual_ledgers`, `dual_ledgers_models`, `handoff_contracts`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts` |
| `G-10` | `scripts/_internal/nk_common/` | Runtime | `chain_anchor`, `session_grant_validation`, `commit_train_io`, `report_signing`, `autonomous_queue` |
| `G-11` | `scripts/tensor_rsi.py` | Facciata CLI | `_internal/tensor_rsi/`: Dual-Track `pareto_gate`, `oracle_bridge`, ticket `trsi1` HMAC |
| `G-12` | `scripts/nk_sovereign_mcp.py` | Server MCP `-I -S` | `_internal/nk_sovereign_mcp/`: `handlers_core`, `handlers_exec`, `handlers_schema`, `win32_job`, `token_broker`, `broker_proofs` |

## 2. Shortcut Onboarding (`16` Trigger) e Runner Isolato NVMe

`scripts/_internal/nk_common/constants.py` definisce `ONBOARDING_TRIGGERS` (`8` legacy e `8` Generation):
* **Legacy:** `avvia ambiente nk`, `avvia nk hub`, `avvia nk`, `avvia hub`, `start nk`, `start hub`, `attiva nk`, `attiva ambiente nk`.
* **Generation:** `avvia generation`, `avvia nk generation`, `avvia nk hub generation`, `avvia ambiente generation`, `start generation`, `start nk generation`, `attiva generation`, `attiva ambiente generation`.

La difesa Windows (`0xC000013A`) usa `mirror_workspace_to_nvme()`, `nvme_base_cache.py`, `is_temp_workspace` e `PIDFileLock`.

## 3. Hardening `ACS`, `S-OMEGA v1.1` e Split `<= 350` LOC

Sotto `python -S`, `scripts/nk_acs_fastguard.py` carica `nk_genome/configs/saturation_thresholds.json` (`250k/375k/480k` token, `150/200/250` step).
Il compilatore SSOT estrae `SKILL_ROUTING_RULES` e `DASHBOARD_NODE_MAP` via `nk_common.catalog`.

1. **Isolamento sessioni:** Salva checkpoint in `nk_tracking/sessions/<conversation_id>/fastguard_<conv_id>.json`.
2. **Coerenza `Tensor-RSI`:** `pareto_gate.py` e `oracle_bridge.py` usano [tensor_rsi_lock.json](../../nk_tracking/tensor_rsi_lock.json) e `saturation_thresholds.json`.
3. **Hardening `S-OMEGA v1.1`:** `session_grant_validation.py` e `broker_proofs.py` blindano `SessionAuthGrantV1` e `6` prove RAM.
4. **Autonomia `3-Tier` e Cap `Stop`:** `tier_classifier.py` abilita fast-path `TIER_A` con `NK Proget/Locale/` e blocca `TIER_C`.
5. **Anchor e Lazy CLI:** `chain_anchor.py` condivide `chain_anchor_sha256` chunked; `win32_2pc_engine.py` avvia `--help` senza import pesanti.
6. **Foglie acicliche `L0`:** I `7` schemi `scripts/schemas/` prevengono cicli Tarjan e rifiutano `NaN` o `Inf`.

## 4. Routing L0 `NKHandoffEngine v2` e Ricezione in `1` Step

1. **Trigger `EXECUTE_HANDOFF_SERIALIZE`:** `scripts/vibe_sprint_router.py --meta-prompt-gate --prompt "<testo>"` instrada l'handoff su `NK-Scribe-Agent`.
2. **Comando Serializzatore:** Il router emette `scripts/nk_session_handoff.py --serialize --ecosystem-scan` in `PASSIVE_STANDBY` o `ACTIVE_CONTINUATION`.
3. **Verifica `1` Step:** `scripts/nk_session_bootstrap.py --handoff-verify --project-root "<root>"` valida `envelope_sha256` via `FAST_STAT_HIT`.
4. **Firewall (`AP-12..16`):** `scripts/_internal/nk_common/epistemic_firewall_rules.py` applica `AP-12/13`, `strip_l3_persuasive_narrative` e `AP-14..16`.
5. **Ricezione L0:** `PASSIVE_STANDBY` attiva `STATE_HANDOFF_STANDBY` (`BYPASSED`). `ACTIVE_CONTINUATION` impone `AWAIT_CONFIRM`.

Dati operativi e SHA-256 risiedono in [DOM-01.json](../shards/DOM-01.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
