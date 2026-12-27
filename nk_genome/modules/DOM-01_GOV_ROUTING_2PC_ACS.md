# DOM-01: Governance, Routing, Win32 2PC e ACS (`1.0.0-Generation`)

## 1. Perimetro e Facciate `DOM-01` (`ADR-0064..0068`)

Il dominio `DOM-01` governa routing, `3-Lane`, `Dual-Track ADR`, bootstrap, `Win32 2PC`, `Tensor-RSI`, `worker-fence/v1` e `NK-CodeShape-v3.1`.
I `317` moduli produzione non-`__init__` (`23` pacchetti `_internal/`, `23` script indicizzati) seguono il DAG a `4` layer (`0` SCC). Ogni modulo rispetta `<= 750` righe `ruff(100)` e `<= 42` KB.

| ID | Asset `DOM-01` | Layer / Tipo | Perimetro Reale |
| :--- | :--- | :--- | :--- |
| `G-01` | `NK-Orchestrator` | Skill (`Hub`) | Orchestrazione `6` skill, `4` sub-agenti, `5` nodi e workflow `/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate` |
| `G-02` | `scripts/adr_engine.py` | `L0` CLI | Valida `DECISIONS.md` (`ADR-0001..0068`, `64-hex`) e invarianti AST zero-exec (`ADR-0064..0067`) |
| `G-03` | `scripts/nk_hook_gate.py` | `L1` Facciata | `_internal/nk_hook_gate/`: `write-gate` (`PreToolUse`), `post-tool-use` (`PostToolUse`) e `worker_fence_state.py` |
| `G-04` | `scripts/nk_worker_fence.py` | `L1` CLI | Isolamento sovrano `worker-fence/v1` (`fence-issue`, `fence-check-write`, `fence-check-cmd`, `fence-revoke`) |
| `G-05` | `scripts/win32_2pc_engine.py` | `L3` Facciata | `_internal/win32_2pc_engine/`: promozione 2PC, `preswap_adr_gate.py`, commit train e canary pre-swap |
| `G-06` | `scripts/nk_session_bootstrap.py` | `L3` Facciata | `_internal/nk_session_bootstrap/`: cold bootstrap, `preflight_ssot.py`, `temp_gc.py` e `wal_hygiene.py` |
| `G-07` | `scripts/_boot.py` | `L0` Bootstrap | `resolve_prod_scripts_dir` e `boot_facade` pure stdlib (`-I -S`) |
| `G-08` | `scripts/schemas/` | `L0` Foglie | `nk_ipc_contracts.py` e `test_grid_contracts.py` (Pydantic `strict=True, extra="forbid"`) |
| `G-09` | `scripts/_internal/nk_common/` | `L0` Runtime | `code_shape.py`, `code_shape_metrics.py`, `governance_seal.py`, `oracle_lock.py`, `catalog.py`, `io.py` |
| `G-10` | `scripts/tensor_rsi.py` | `L2` Facciata | `_internal/tensor_rsi/`: `co_executor.py`, `oracle_bridge.py`, `pareto_gates.py`, ticket `trsi1` HMAC |
| `G-11` | `scripts/nk_night_queue.py` | `L3` CLI | `_internal/nk_night_queue/`: coda notturna `Mode A/B`, `STOP_QUEUE` e telemetria |

## 2. Shortcut Onboarding (`16` Trigger + `3` Alias)

`scripts/_internal/nk_common/catalog.py` espone `ONBOARDING_TRIGGERS` (`8` legacy, `8` Generation) e `ONBOARDING_ALIASES` (`nk hub`, `nk_hub`, `nkab`).
Su NTFS locale `C:\Antigravity\`, `nvme_base_cache.py` (hardlink CoW `os.link`) e `PIDFileLock` prevengono contese I/O.

## 3. Policy `NK-CodeShape-v3.1`, `3-Lane` e `Dual-Track ADR`

1. **SSOT Shape:** [code_shape_policy.json](../configs/code_shape_policy.json), [ruff_nk_v3.toml](../configs/presets/ruff_nk_v3.toml) (`target-version = "py312"`) e [ruff.toml](../../ruff.toml) governano `control-plane` (`<= 750` righe / `<= 42` KB) e `app-repo`.
2. **Pre-Swap 2PC Incondizionato:** `scripts/_internal/win32_2pc_engine/preswap_adr_gate.py` verifica catena `DECISIONS.md` e canary `TIER_C` anche senza attestazione broker (`ADR-0065`).
3. **Soglie ACS:** [saturation_thresholds.json](../configs/saturation_thresholds.json) mantiene profili `generation` (`250k/375k/480k` token, `150/200/250` step) e `standard`.
4. **DAG a `4` Layer:** `ADR-0066` e `ADR-0067` bloccano tutte le `186/186` coppie ascendenti `_internal.*` (`L0 -> L1 -> L2 -> L3`).
5. **Handoff L0 in `1` Step:** `scripts/nk_session_handoff.py --serialize` e `scripts/nk_session_bootstrap.py --handoff-verify` validano `envelope_sha256`.

Dati operativi e SHA-256 risiedono in [DOM-01.json](../shards/DOM-01.json), [ADR_ACTIVE_INDEX.md](../../ADR_ACTIVE_INDEX.md) e [00_GENOME_INDEX.md](../00_GENOME_INDEX.md).
