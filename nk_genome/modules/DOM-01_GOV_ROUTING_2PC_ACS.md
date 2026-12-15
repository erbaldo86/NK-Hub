# DOM-01: Governance, Routing, Win32 2PC e ACS (`v1.0.0-Generation`)

## 1. Perimetro e Facciate `DOM-01` (`1.0.0-Generation`, `ADR-0001..ADR-0025`)

Il dominio `DOM-01` governa routing `Single-Gate`, `3-Lane`, `Dual-Track ADR`, `16+3` shortcut, bootstrap, `Win32 2PC`, `Tensor-RSI`, `nk-sovereign-mcp` e `ACS` su `C:\Antigravity\`.
I `203` file `.py` in `scripts/` (`16` CLI + `_boot.py` + `__init__.py`) rispettano aciclicità Tarjan (`C_k = 0`) e soglia `<= 600` LOC (`QD-INTERNAL-MAX-LOC`).

| ID | Asset `DOM-01` | Tipo | Perimetro Reale |
| :--- | :--- | :--- | :--- |
| `G-01` | `NK-Orchestrator` | Skill (`Hub`) | Orchestrazione `2-Tier` (`6` skill, `4` foglie, `5` nodi), `3-Lane`, `call_mcp_tool` e `ACS` |
| `G-02` | `scripts/vibe_sprint_router.py` | Facciata CLI | `_internal/vibe_sprint_router/`: `intent_track_classifier`, `prompt_linter`, `router_core` |
| `G-03` | `scripts/adr_engine.py` | Motore `ADR` | Valida `DECISIONS.md` (`ADR-0001..0025`, `64-hex`), `4` invarianti `G_hard`, `--lane-id` e scudo PI 5-layer |
| `G-04` | `scripts/nk_hook_gate.py` | Facciata Unica | `_internal/nk_hook_gate/`: `--ro-only`, `pregate_fast`, `pregate_stop`, `browser_loopback_state`, `orchestration_gate` |
| `G-05` | `scripts/win32_2pc_engine.py` | Facciata CLI | `_internal/win32_2pc_engine/`: `promoter`, `canary_preswap`, `hooks_canary_validator`, `external_tier_rules` |
| `G-06` | `scripts/nk_session_bootstrap.py` | Facciata CLI | `_internal/nk_session_bootstrap/`: `preflight`, `temp_gc` (`--preflight gc-drain`), `wal_hygiene`, Fast-Stat |
| `G-07` | `scripts/_boot.py` | Bootstrap Pure-Stdlib | `resolve_prod_scripts_dir`, `boot_facade` per esecuzione `-I -S` |
| `G-09` | `scripts/schemas/` | `3` Foglie `L0` | `__init__`, `nk_ipc_contracts`, `test_grid_contracts` |
| `G-10` | `scripts/_internal/nk_common/` | Runtime | `governance_seal`, `release_packager`, `oracle_lock`, `oracle_policy`, `host_adapter`, `session_grant_store` |
| `G-11` | `scripts/tensor_rsi.py` | Facciata CLI | `_internal/tensor_rsi/`: Dual-Track `co_executor`, `oracle_bridge`, `cold_warm_bandit`, ticket `trsi1` HMAC |
| `G-12` | `scripts/nk_sovereign_mcp.py` | Server MCP `-I -S` | `_VerifiedSourceLoader`, blocco `.pyc`, sigillo EX-06 `gov-seal-v1`, `git_push_ops`, `strict_ci` passthrough, `9` tool |

## 2. Shortcut Onboarding (`16` Trigger + `3` Alias) e Runner Isolato NVMe

`scripts/_internal/nk_common/catalog.py` definisce `ONBOARDING_TRIGGERS` (`8` legacy, `8` Generation) e `ONBOARDING_ALIASES` (`nk hub`, `nk_hub`, `nkab`):
* **Legacy:** `avvia ambiente nk`, `avvia nk hub`, `avvia nk`, `avvia hub`, `start nk`, `start hub`, `attiva nk`, `attiva ambiente nk`.
* **Generation:** `avvia generation`, `avvia nk generation`, `avvia nk hub generation`, `avvia ambiente generation`, `start generation`, `start nk generation`, `attiva generation`, `attiva ambiente generation`.

Su NTFS locale `C:\Antigravity\`, `mirror_workspace_to_nvme()`, `nvme_base_cache.py` (hardlink CoW `os.link` + `head.json`), `is_temp_workspace` e `PIDFileLock` eliminano crash `0xC000013A`.

## 3. Hardening `ACS`, `S-OMEGA v2.0`, `3-Lane` e `Dual-Track ADR`

Sotto `python -I -S`, `scripts/nk_hook_gate.py pre-invocation` carica `nk_genome/configs/saturation_thresholds.json` (`250k/375k/480k` token, `150/200/250` step; `velocity_floor=375000`, `velocity_step_floor=185`, `velocity_jump=60000`).
Il compilatore SSOT estrae `SKILL_ROUTING_RULES` e `DASHBOARD_NODE_MAP` via `nk_common.catalog`.

1. **Isolamento sessioni:** Salva checkpoint in `nk_tracking/sessions/<conversation_id>/fastguard_<conv_id>.json`.
2. **Coerenza `Tensor-RSI`:** `cold_warm_bandit.py` e `oracle_bridge.py` usano [oracle_lock.json](../../nk_tracking/oracle_lock.json) (include `nk_genome/configs/tensor_rsi/*.json`) e `saturation_thresholds.json`.
3. **Hardening `S-OMEGA v2.0`:** `token_broker.py` cattura `expected_head_seq` CAS T0 (`verify_hmac=True`); `canary_preswap` esegue canary un-overlaid e valida `PreToolUse` + `PreInvocation`.
4. **Matrice `4-Tier`, `3-Lane` & `ADR`:** `tier_classifier.py` separa `TIER_A/B/C/REDLINE`; le lane `DIRECT_RO`/`FAST_LOCAL`/`ORCHESTRATED` attivano `ADR_NONE`, `ADR_LITE` o `ADR_COUNCIL` su `DECISIONS.md`.
5. **Anchor e Lazy CLI:** `io.py` condivide `sha256` chunked; `win32_2pc_engine.py` e `nk_hook_gate.py` avviano senza import pesanti.
6. **Foglie acicliche `L0`:** I `3` file in `scripts/schemas/` prevengono cicli Tarjan e rifiutano `NaN` o `Inf`.

## 4. Routing L0 `NKHandoffEngine v2` e Ricezione in `1` Step

1. **Trigger `EXECUTE_HANDOFF_SERIALIZE`:** `scripts/vibe_sprint_router.py --meta-prompt-gate --prompt "<testo>"` instrada l'handoff su `NK-Scribe-Agent`.
2. **Comando Serializzatore:** Il router emette `scripts/nk_session_handoff.py --serialize --ecosystem-scan` con `--compact-checkpoint`.
3. **Verifica `1` Step:** `scripts/nk_session_bootstrap.py --handoff-verify --project-root "<root>"` valida `envelope_sha256` via `FAST_STAT_HIT`.
4. **Firewall (`AP-12..16`):** `scripts/_internal/nk_common/epistemic_firewall_rules.py` applica `AP-12/13`, `strip_l3_persuasive_narrative` e `AP-14..16`.
5. **Ricezione L0:** `PASSIVE_STANDBY` attiva `STATE_HANDOFF_STANDBY` (`BYPASSED`). `ACTIVE_CONTINUATION` impone `AWAIT_CONFIRM`.

Dati operativi e SHA-256 risiedono in [DOM-01.json](../shards/DOM-01.json) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
