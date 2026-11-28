# NK Hub Generation (`v5.1.0-Generation` / `NK-GEN-5.1.0-STRESS-HARDENING`)
## The Organized, Safe, and Autonomous Multi-Agent Environment for Google Antigravity 2.0

> 🌍 **Language / Lingua:** **[🇬🇧 English (Active)](README.md)** | **[🇮🇹 Versione Italiana](README.it.md)** | **[📖 1-Click ZIP Install Guide](GUIDA_INSTALLAZIONE.md)** | **[🗺️ Library Map](00_MAPPA_LIBRERIA_NK.md)** | **[📋 Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> 📦 **1-CLICK DOWNLOAD OF THE COMPLETE ENVIRONMENT (`.ZIP`, `v5.1.0-Generation`, Milestone `NK-GEN-5.1.0-STRESS-HARDENING`, `Grid-7`, `Core ABI 1.0.0-Generation`):**  
> 👉 **[Download NK_Hub_OneClick_Package.zip (Direct Repository Download)](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Contains `.agents/`, `NK_Hub/`, and multi-root configuration targeting `NK Proget/Locale/` with default `NK_MODEL_PROFILE=generation` and `carbon` fallback.)*

---

## ⚡ 1. 90-Second Quick Look

### Why `NK Hub Generation` Exists
Building software with AI starts fast. As projects grow, three recurring problems slow progress:
1. **Messy folders:** engine files, scripts, tests, and user apps mix in one root directory.
2. **Unsafe live edits:** the agent alters production files directly without isolated verification.
3. **Context loss and test gaming:** long sessions forget constraints or weaken tests.

**`NK Hub Generation` (`v5.1.0-Generation`, Milestone `NK-GEN-5.1.0-STRESS-HARDENING`, `Core ABI 1.0.0-Generation`) eliminates these problems.**
It organizes Google Antigravity 2.0 around `6` `GT-14` Native Sub-Agents and `11` JIT `SKILL.md` Playbooks.
The default profile sets `NK_MODEL_PROFILE=generation` (fallback `carbon`, plus `neon`, `pro`, `flash`, `argon`, `standard`).
Parallel lanes build inside `.staging/lanes/<lane_id>/` and promote via atomic `Win32 2PC` Commit Train (`Journal v3`, `Seqlock`).

### Immediate Benefits at a Glance

| Standard AI Agent Behavior | What Happens with `NK Hub Generation` (`v5.1.0-Generation`) |
| :--- | :--- |
| Mixed engine files and user apps | **Clean Multi-Root Isolation:** `.agents/` bridge, `NK_Hub/` engine, `NK Proget/Locale/` apps (compat `NK_External_Projects/`), and read-only `NK Proget/Online/` mirror |
| Immediate execution on ambiguous prompts | **1-Click L0 Gate:** summarizes requirements, plan, and rules before starting |
| Direct live edits or multi-agent collisions | **Isolated `.staging/lanes/<lane_id>/` + Commit Train `2PC`:** `lane_registry` (TTL + HMAC) and `Journal v3` (`Seqlock`) serialize commits while `NK Proget/Online/` stays read-only |
| Single agent writes and self-grades code | **`Dual-Execution` (`GT-14`):** read-only Auditors inspect JSON telemetry under Dual-Track `Tensor-RSI v3` (`q_v2 >= 100.0`) |
| Risk of weakening tests to pass | **`4` `SHA-256` Locks (`469+2+382+2 = 855` files) + Atomic `lock_refreeze` (`L1`):** seal `tests/` (`469`), `oracle_holdout/` (`2`), `scripts/` (`382`), and `configs/tensor_rsi/` (`2`) |
| Drive FS `conhost.exe` crashes on Windows | **NVMe Isolated Pytest (`[RULE-WIN32-ISOLATED-PYTEST]`):** mirrors via `nvme_base_cache` to `%TEMP%` with `worker_budget <= 12` and per-repo isolated WAL |

---

## ✨ 2. Upgrade & Qualitative Leap (`v1.0.0-Generation` -> `NK-GEN-5.1.0-STRESS-HARDENING`)

`NK Hub Generation` keeps `Core ABI 1.0.0-Generation` intact (`6` Sub-Agents, `11` Skills, `10` nodes, `16` triggers, `5` domains).
This release completes Waves `W0..W5` across `Grid-7` (`586` tests), Dual-Track RSI, resource-leak hardening, and `<= 350` LOC modularity:

| Measured / Architectural Dimension | `v1.0.0-Generation` (`NK-GEN-1.0.0`, `2026-11-17`) | `NK-GEN-5.1.0-STRESS-HARDENING` (`v5.1.0-Generation`, `Grid-7`) |
| :--- | :--- | :--- |
| **Control Plane & Parallel Lanes** | Base `Win32 2PC` + `RSI` foundation | **Dual-Track `Tensor-RSI v3` + `lane_registry`:** `_is_lane_expired` TTL, `verify_hmac=True`, `pareto_gate` Dual-Track, `oracle_bridge` (`gt14`/`twin`), `q_v2 >= 100.0` |
| **Commit Train & Promotion Locks** | `1` initial lock (`oracle_lock.json`) | **Commit Train + `Journal v3` + `Seqlock`:** **`4` `SHA-256` locks (`469+2+382+2 = 855` files)** with `L1` `lock_refreeze`, `constants` denylist, `nonce_store.py` |
| **Security `P0`, TTL & Mutation** | Single-lane preflight and basic mutation | **Waves `W0..W1`:** hardened `nk_hook_gate`, `dast_sandbox_runner` sharded (`e2e_and_audit`, `fe_shadow`), `TEMP` isolation, `value_matrix` `t_mut0` post-pool + zero-mutant guard |
| **Closed `Grid-7` Suite (`tests/`)** | Initial baseline (`522/522` in `70.43s`) | **`586` Golden Tests (`430` `-m fast` in `8.06s`):** DAST full **`17.74s`**, cov **`20.7s <= 28.0s`** (`G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contracts) |
| **Code Coverage & Ratchet `Schema v2`** | `stmt 89.29%`, `true_branch 80.09%`, `combined 86.56%` | **`statement 82.63%`**, **`true_branch 70.22%`**, **`combined 79.08%`** (`threshold_min 81.63% / 69.22% / 78.08%`), `0` `AST`/SAST violations (`403` files) |
| **External Apps & `NK Proget/`** | Legacy `NK_External_Projects/` isolation | **`NK Proget/Locale/`** isolated lanes (`compat NK_External_Projects/`) and **`NK Proget/Online/`** locked read-only (`nk-gate v4` / `CRIT-01`) |
| **Indexed `scripts/` & Genome** | `39` pre-debloat scripts, `Pentad 4+1` | **`37` modules** across **`5` domains**, acyclic `_internal/` (`<= 350` LOC, `nk_common` helpers, `13` dead funcs & `parallel_contracts` pruned), `7` shards (`DOM-00..06`) |

---

## 📦 3. Quick Setup in 3 Steps

1. **Extract the ZIP:** extract `NK_Hub_OneClick_Package.zip` alongside `NK Proget/Locale/` to obtain `.agents/` and `NK_Hub/`.
2. **Run the Installer:** open a terminal inside `NK_Hub/` and run the installer for your OS.
   ```powershell
   # Windows (PowerShell)
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   # Linux or macOS (Bash)
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Sets `NK_MODEL_PROFILE=generation` with `carbon` fallback, installs [`requirements.txt`](requirements.txt), syncs the `.agents/` root bridge, and runs `--strict-verify`.)*
3. **Start the Hub:** open [`nk_docs_and_setup/Antigravity.code-workspace`](Antigravity.code-workspace) in Google Antigravity 2.0. Type any of the `16` startup triggers to open the **10-Node Dashboard (`[0]`..`[9]`)**:
   * **Legacy Triggers (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Generation Triggers (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

---

## 🎯 4. `NK-Parallel Sovereign v4` & `Stress Hardening 5.1.0` Pillars

1. **Isolated Parallel Lanes (`.staging/lanes/<lane_id>/`) & `lane_registry`:** `python -B -u scripts/tensor_rsi.py --step lane-register|lane-claim|lane-authorize-child|lane-release|lane-list` manages isolated lanes with `_is_lane_expired` TTL and `verify_hmac=True`.
2. **Commit Train, `Journal v3`, `Seqlock` & `lock_refreeze`:** `scripts/win32_2pc_engine.py --commit-train` and `--consolidate-sublanes` orchestrate OCC promotions via `Journal v3` (HMAC-SHA256), `commit_train_store.py` (`Seqlock`), and atomic `L1` refreeze.
3. **Preflight, Hook `-S` & I/O/Cache Isolation:**
   * `scripts/preflight_health_check.py conflicts|waves` predicts write-set collisions and builds parallel Kahn execution waves.
   * `scripts/safe_cleanup_dev_servers.py --lease-op` tracks server leases per lane, while `scripts/deterministic_api_cache.py --scope` uses `api_cache_helpers.py` for isolated SQLite WAL namespaces.
   * `scripts/auto_heal_pipeline.py --lane-id/--stage-dir` heals isolated lanes. `nk-gate v4` (`ast_alias_guard.py`, `guard_helpers_v4.py`, `shell_ast_paths.py`) keeps `NK Proget/Online/` read-only.
4. **Multi-Profile Support (`NK_MODEL_PROFILE=generation`) & Dual-Track `GT-14`:** `saturation_thresholds.json` unifies thresholds across Context Sentry and `Tensor-RSI`. [`.agents/plugins.json`](../.agents/plugins.json) mounts [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) in `python -S -B -u` isolating read-only Auditors.
5. **Windows NVMe Isolated Pytest (`--pytest-isolated`):** `scripts/platform_runner.py --pytest-isolated` reuses `nvme_base_cache` in `%TEMP%` (`worker_budget <= 12`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`), preventing Drive FS `0xC000013A` crashes.
6. **Verified SLA Gates & SSOT Telemetry:**
   * **Fast-Stat Bootstrap & `O(1)` Registry:** `scripts/nk_session_bootstrap.py` (`112.72ms`, `TTL 900s`) and `scripts/nk_registry_indexer.py --verify` validate `37` modules, `11` skills, `5` domains, and `7` shards (`DOM-00..06`).
   * **Quadruple SHA-256 Lock & Baseline Schema `v2`:** `4` locks ([`oracle_lock.json`](../nk_tracking/oracle_lock.json) `469`, `oracle_lock_holdout.json` `2`, `governance_lock.json` `382`, `tensor_rsi_lock.json` `2` = `855` files) seal code and tests. Live metrics (`586/586 PASS`, `430` `-m fast` in `8.06s`, DAST full `17.74s`, cov `20.7s`, `82.63% / 70.22% / 79.08%`) reside in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 🔬 5. Technical Reference: 4 Modes, 6 Sub-Agents, 11 Skills & `scripts/` + `tests/` Map

```mermaid
flowchart LR
    U["User Prompt"] --> HG["nk-gate v4 Plugin (python -S -B -u)"]
    HG --> R["NK-Orchestrator + O(1) Router"]
    R -->|"Mode D (Read-Only)"| RO["NK-Arch-Specifier + Discovery"]
    R -->|"Mode C <= 150 LOC"| FB["Fast-Bypass .staging/lanes/ + Vibe-Check"]
    R -->|"Mode A / B"| S["6 GT-14 Sub-Agents + 11 JIT Skills + preflight conflicts/waves"]
    S --> A["Dual-Execution 6 Gates + Dual-Track Tensor-RSI v3 + 4 SHA-256 Locks"]
    FB --> C["Commit Train 2PC + Journal v3 + Seqlock + lock_refreeze (Delta_k = 0, fitness_q = 100.0, Q_v2 = 100.0)"]
    A --> C
    C --> SCR["NK-Scribe-Agent (NKHandoffEngine v2 + 3-Tier Memory)"]
```

### 5.1 The `4` Automatic Operating Modes (`scripts/vibe_sprint_router.py`)

| Mode | Trigger Condition | Execution Lane | Verification Gates |
| :--- | :--- | :--- | :--- |
| **`Mode D` (Discovery & Audit)** | Questions, audits, benchmarks, web research | Read-only `Single-Gate` (`NK-Arch-Specifier` / Auditors) | `O(1)` Lookup + `DOM-01` payloads |
| **`Mode C` (Vibe-Sprint Fast Lane)** | Small tweaks (`<= 150` LOC, `max_depth <= 1`) | Fast-Bypass or `NK-Builder-Agent` in `.staging/lanes/` | AST Guard (`D01..D04`) + `--vibe-check` |
| **`Mode B` (Bugfix & Refactor)** | Targeted bugfix or multi-file refactor | `NK-Builder-Agent` (`--lane-id`) + `Dual-Execution` | `4` SHA-256 locks + `SBFL Ochiai` (`< 80` tok) |
| **`Mode A` (Full-Stack Project)** | New app in `NK Proget/Locale/` or evolution | Parallel `6`-Agent `GT-14` Swarm (`conflicts\|waves`) | `Pentad 4+1`, 5-Turn FSM, `Commit Train`, `Journal v3` |

### 5.2 The `6` Native Sub-Agents (`.agents/agents/*/agent.md` + `nk-gate` Plugin)

All `6` leaf sub-agents enforce `enable_subagent_tools: false` and `enable_mcp_tools: false` (`RULE-01` / `CRIT-01`). Only `DOM-01 Orchestrator-Direct` executes built-in `research`, `browser` (`chrome-devtools-mcp`), and `image-generator`, routing payloads to `nk_diagnostics/`.

| Native Sub-Agent | Domain | Permissions (`GT-14`) | Role and Authorized Write Perimeter |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`**, `mcp: false` | Drives L0 ideation (`NK-Ideator`), `SCAMPER`, `Mode D` discovery, and research analysis over `DOM-01` payloads (does NOT write DAG/OpenAPI). |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true`, `mcp: false` | Designs systemic UX/UI (`8px/HSL` WCAG AAA, `Generative UI`), acyclic Kahn DAGs, OpenAPI `3.0` / Pydantic v2, and `Pentad Sovrana 4+1` in `.staging/nk_genome/*`. |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true`, `mcp: false` | Builds async Python / SQLite WAL backends, React/Next.js/Tailwind UIs, and Playbook skills strictly inside `.staging/` or `.staging/lanes/<lane_id>/`. |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Audits `SAST L1/L2/L3`, sharded DAST sandbox stress reports, Browser E2E telemetry (`DOM-01` / `chrome-devtools-mcp`), and `SBFL Ochiai` RCA. |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`**, `mcp: false` | Read-only critic auditing `6` CRV Gates, Turn 4 `1:1` alignment, Kahn DAG integrity, Dual-Track `diff/global`, and `q_v2 >= 100.0`. |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true`, `mcp: false` | Updates SSOT docs in `.staging/`, `Pentad 4+1`, AST `repo_map.md`, `PATCH_NOTES.md`, ratchet, and 3-Tier `RRF` memory. |

### 5.3 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Playbook Skills

| Node | Skill Playbook | Domain | Native Sub-Agent | Core Responsibility |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | Governs `2-Tier` routing, `5`-turn FSM, `lane_registry`, `Dual-Execution`, and `Commit Train` `2PC`. |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | Drives L0 ideation, `SCAMPER`, `STORM`, and `Mode D` discovery. |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | Designs `Pentad Sovrana 4+1`, `8px/HSL`, `Generative UI`, Kahn DAG, and OpenAPI `3.0`. |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Forges skills and agent instructions in ASD-STE100 standard. |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Builds async Python backends and SQLite WAL modules in `.staging/`. |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Implements Full-Stack UI and surgical refactors in `.staging/`. |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Audits `SAST L1/L2/L3` and CLI `CoVe` flags in read-only mode. |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | Evaluates `6` Cold Review Gates, `1:1` alignment, and `4` `SHA-256` locks. |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Inspects DAST sandbox reports and `DOM-01` Browser E2E telemetry. |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | Isolates root causes from `SBFL Ochiai` payloads (`< 80` tok). |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | Synchronizes `PATCH_NOTES.md`, shards, `repo_map.md`, and 3-Tier `RRF` memory. |

### 5.4 `scripts/` Architecture (`37` Modules / `5` Domains / `6` `L0` Schemas) & `Grid-7` Suite

Every top-level facade uses `facade_boot.init_nk_facade` and delegates to acyclic `scripts/_internal/` submodules (`<= 350` LOC, `0` Tarjan SCC cycles). Together with `scripts/schemas/` (`6` strict Pydantic v2 `L0` schemas), the registry indexes `37` modules across `5` domains:

1. **`DOM-01` (Governance, Routing, `Tensor-RSI v3` & `Commit Train 2PC`):** Includes `nk_session_bootstrap.py`, `nk_registry_indexer.py`, `vibe_sprint_router.py`, `nk_hook_gate.py` (`target_classifier`, `ast_inline_guard`, `shell_ast_paths`, `mcp_classifier`, `integrity_anchor_sync`), `nk_acs_fastguard.py`, and `win32_2pc_engine.py` (`Seqlock`, `lock_refreeze`, `sublane_consolidator`). Also includes `preflight_health_check.py`, `tensor_rsi.py` (Dual-Track), and `scripts/schemas/` (`dual_ledgers*`, `nk_catalog_contracts.py`, `nk_ipc_contracts.py`, `test_grid_contracts.py`).
2. **`DOM-02` (Ideation, AST Map & Scaffolding):** `ast_repo_mapper.py`, `external_project_scaffolder.py` (targets `NK Proget/Locale/`, compat `NK_External_Projects/`, blocks `NK Proget/Online/`), and `env_capability_probe.py`.
3. **`DOM-03` (Build, Healing, Leases & NVMe Runner):** `auto_heal_pipeline.py`, `builder_mutation_gate.py` (`value_matrix` `t_mut0` post-pool), `healing_snapshot_rollback.py`, `platform_runner.py` (`nvme_base_cache`, `worker_budget <= 12`), `safe_cleanup_dev_servers.py`, `deterministic_api_cache.py` (`api_cache_helpers`), `async_heartbeat_signaler.py`, `test_grid_selector.py`, and `test_grid_gardener.py`.
4. **`DOM-04` (Security, DAST & RSI Convergence):** `ast_guard_validator.py` (`0` violations across `403` files), `dast_sandbox_runner.py` (sharded), `oracle_evaluator_l3.py`, `sbfl_pytest_bridge.py`, `rsi_convergence_engine.py` (`diff_coverage.py`, `q_v2 >= 100.0`), and `nk_transcript_tools.py`.
5. **`DOM-05` (Memory, Handoff, Telemetry & Ratchet):** `memory_3tier_engine.py`, `quality_baseline_manager.py`, `nk_context_sentry.py`, `nk_compliance_checker.py`, `nk_session_handoff.py`, and `scripts/schemas/handoff_contracts.py`.
6. **`Grid-7` Pyramid (`7` Grids, `18` Test Files):** Runs `586` Golden Tests (`430` `-m fast` in `8.06s`, DAST full `17.74s`, coverage `20.7s <= 28.0s`, `G0:87 G1:87 G2:83 G3:80 G4:74 G5:88 G6:87`, `p0_count: 12`, `70/70` contracts, `0` cap violations). Cross-OS CI ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) verifies `4` locks (`469` / `2` / `382` / `2` = `855` files) and floor `>= 72.0% / >= 62.0%`. [`quality_baseline.json`](../nk_tracking/quality_baseline.json) records `82.63% / 70.22% / 79.08%`.

---

## 📋 6. Patch Notes Summary (`v1.0.0` -> `NK-GEN-5.1.0-STRESS-HARDENING`)

* **`NK-GEN-1.0.0..1.0.3` (`2026-11-17..18`):** Inaugurates `NK Hub Generation` (`Core ABI 1.0.0-Generation`), `GT-14` topology, isolated NVMe runner, and `HookGateV2`.
* **`NK-GEN-1.1.0..1.1.1` (`HANDOFF-V2`, `2026-11-19`):** Introduces `NKHandoffEngine v2` (`35`-key whitelist) and pure-stdlib `Epistemic Firewall` (`AP-14..16`).
* **`NK-GEN-1.2.0..1.3.1` (`BUILDER-RSI` & `HARDENING`, `2026-11-22`):** Prunes top-level scripts (`39 -> 33`), halves live latency (`131.38s -> 57.46s`), and enforces fail-closed DAST + holdouts.
* **`NK-GEN-2.0.0-W0..W3` & `NK-GEN-2.1.0-W6` (`2026-11-22..23`):** Establishes the NVMe pyramid (`<= 8.0s` / `<= 28.0s`), `Schema v2` ratchet, `3` `SHA-256` locks, and `97.22%` Mutation Audit.
* **`NK-GEN-3.0.0` (`TENSOR-CORE`, `2026-11-24`):** Activates `Tensor-RSI v3`, signed `trsi1` HMAC tickets, `nonce_store.py` anti-replay, `4`th lock `tensor_rsi_lock.json`, and `82.0%` branch floor.
* **`NK-GEN-3.0.1` (`PROGET-MIGRATION`, `2026-11-24`):** Locks `NK Proget/Online/` read-only (`CRIT-01`), enables `.staging/` in `NK Proget/Locale/`, and verifies `526/526` tests across `4/4` external apps.
* **`NK-GEN-3.0.2-FORENSIC-HARDENING-CLEAN` (`2026-11-24..25`):** Enforces `NaN/Inf` clamp, `Jeffreys LCB90`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, orphan pruning (`18` files), post-compaction precedence, and `384/384 PASS` (`20.0s`).
* **`NK-GEN-4.1.0` (`Parallel Sovereign v4`, `2026-11-25..26`):** Adds `.staging/lanes/`, `Journal v3`, `lock_refreeze` `L1`, `nk-gate v4` (`guard_helpers_v4`), and `<= 400` LOC modules.
* **`NK-GEN-5.0.0-GRID7` (`2026-11-26`):** Rebuilds `tests/` onto `7` `Grid-7` suites (`18` files, `70` contracts, `4` NVMe workers). Retires `51` legacy test files.
* **`NK-GEN-4.1.6-POST-V4-HARDENING` (`2026-11-26`):** Adds `ast_alias_guard.py`, hardens `14` post-V4 modules, and certifies `138/138 PASS` (`14.88s`, `65.83% / 48.46% / 60.84%`).
* **`NK-GEN-5.0.1-OPT-MERGED` (`2026-11-27`):** Hardens `5/5` mutation targets and expands `L1` tests (`138 -> 161`, `67.72% / 50.82% / 62.86%`).
* **`NK-GEN-5.1.0-STRESS-HARDENING` (`2026-11-28`):** Completes `W0..W5` across `P0` security, TTL/resource leaks, Dual-Track RSI (`q_v2 >= 100.0`, `diff_coverage.py`), `nvme_base_cache`, sharded DAST (`17.74s`), `<= 350` LOC split (`13` dead funcs & `parallel_contracts` pruned, `0` AST violations on `403` files), `586` Golden Tests (`430` fast in `8.06s`, cov `20.7s`, `82.63% / 70.22% / 79.08%`), and `855` sealed files. History in **[📋 PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)**.

---
*NK Hub Generation (`v5.1.0-Generation`) | Milestone `NK-GEN-5.1.0-STRESS-HARDENING` | Core ABI `1.0.0-Generation` | SSOT: `nk_tracking/quality_baseline.json` | $\Delta_k = 0, \text{fitness}_q = 100.0, Q_{v2} = 100.0$*
