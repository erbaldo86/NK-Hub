# NK Hub Generation (v9.2.0)
### Organized, Safe, Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v9.2.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--9.2.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-684%2F684_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigation:** **[English (Active)](README.md)** · **[Italiano](README.it.md)** · [90s Quick Start](#quick-start-en) · [Qualitative Leap](#upgrade-en) · [3-Step Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [Install Guide](GUIDA_INSTALLAZIONE.md) · [Library Map](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **1-Click Download (`v9.2.0`, `NK-GEN-9.2.0-CLEAN-CHECKPOINT`, Core ABI `1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Choose your track:** Start with **[90s Quick Start](#quick-start-en)** for a clear overview. Jump to **[Technical Deep-Dive](#deep-dive-en)** for contracts, `4-Tier`, `R0..R4`, and security internals.

---

<a id="quick-start-en"></a>
## 1. 90-Second Quick Start (Non-Expert Track)

### Why `NK Hub Generation` Exists
Building software with AI starts fast, yet growing projects hit three common issues:
1. **Cluttered folders:** engine scripts, local apps, and tests get mixed in the same root.
2. **Risky live edits:** the assistant overwrites working files without testing changes in isolation.
3. **Forgotten rules and softened tests:** long chats lose track of rules or weaken checks.

**`NK Hub Generation` (`v9.2.0`) solves these three issues at the root.**  
It separates design, isolated coding, and read-only verification before any change reaches production.

```text
NK_Hub/            -> Core engine, rules, automated checks, and memory
NK Proget/Locale/  -> Your active applications and local projects
NK Proget/Online/  -> Protected read-only reference mirrors (Online RO)
```

### 30-Second Real Dialogue Example
> 1. **You type in chat (or dictate by voice):**  
>    *"Create a web application to manage customer quotes and export them as PDF."*
> 2. **`NK Hub Generation` summarizes the goal and plan before acting:**  
>    *"I will create `NK Proget/Locale/QuoteApp` inside an isolated trial lane and verify everything first. Confirm with 1 click?"*
> 3. **You click `Confirm`:**  
>    The system builds in staging, runs automated checks, and delivers verified clean code.

### Immediate Benefits

| Traditional AI Behavior | `NK Hub Generation` (`v9.2.0`) Solution |
| :--- | :--- |
| Engine files mixed with apps | **Separated Spaces:** engine in `NK_Hub/`, apps in `NK Proget/Locale/`, `NK Proget/Online/` RO |
| Hasty start on vague prompts | **1-Click Confirmation:** summarizes goal and plan before creating or editing files |
| Direct edits on healthy code | **Isolated Trial Lanes:** edits build in `.staging/lanes/` and promote only after checks pass |
| Same assistant grading itself | **Independent Verification:** security and RSI auditors stay read-only relative to writers |
| Risk of altered tests | **Automated Seals:** `4` `SHA-256` locks protect tests, thresholds, and verifier scripts |
| Long-chat context saturation | **Compact Resume:** `/compact -> procedi` resumes safely via `PAUSED_COMPACT` and `compaction_epoch` |

---

<a id="upgrade-en"></a>
## 2. Qualitative Leap: From `v3.0.2-Generation` to `v9.2.0`

From `v3.0.2-Generation` to `v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`), the platform preserves `Core ABI 1.0.0-Generation` across **5 pillars**:

1. **`4-Tier` Autonomy & `S-OMEGA v2.0`:** Autonomous `TIER_C` via `TIER_ALL` (`9` RAM proofs, strict un-overlaid canary, rollback) and immutable `TIER_REDLINE`; `TIER_B` captures CAS T0 head seq.
2. **`9` MCP Tools & `nk_git_push`:** `nk-sovereign-mcp` exposes `9` tools including `nk_git_push` with `4`-lock verify, circuit breaker, and HMAC ledger (`git push` shell triggers `TURBO_GIT_DENIED`).
3. **`5` Regimes `R0..R4` & Compact Resume:** `regime_selector.py` routes `R0..R4` (`/swarm` `R3`, `/teamwork` `R4`, `R3 <-> R4` exclusive). `/compact -> procedi` uses `PAUSED_COMPACT`, `--compact-checkpoint`, and `7200s` lease.
4. **Single-SSOT `.agents/` & Hook Fast-Path:** Consolidates `6` agents in `.agents/plugins/nk-gate/agents/*.md`, aligns `11/11` skills, and enforces zero-import hook fast-path.
5. **`Grid-7` (`684/684 PASS`) & `483` Modules (`<= 350` LOC):** Covers `91/91` contracts (`91.28%` stmt / `82.80%` branch / `88.87%` combined) across `29` `_internal/` packages.

> Full chronological history resides in [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-en"></a>
## 3. Quick Setup in 3 Steps

1. **Extract the ZIP:** unpack `NK_Hub_OneClick_Package.zip` into your workspace root (see [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Run the Installer:** open a terminal inside `NK_Hub/` and launch your OS script.
   ```powershell
   cd NK_Hub
   .\nk_docs_and_setup\install.ps1
   ```
   ```bash
   cd NK_Hub
   bash ./nk_docs_and_setup/install.sh
   ```
   *(Configures `NK_MODEL_PROFILE=generation` with `carbon` fallback, installs [`requirements.txt`](requirements.txt), asserts `== 9` MCP tools, and runs `--strict-verify`.)*
3. **Start the Hub:** open [`Antigravity.code-workspace`](Antigravity.code-workspace) and type **`"avvia generation"`** or **`"avvia nk hub"`**.

<details>
<summary>Show all 16 recognized launch triggers (8 Generation + 8 Legacy)</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.

</details>

---

<a id="deep-dive-en"></a>
## 4. Technical Deep-Dive (Expert Track)

```mermaid
flowchart LR
    U["User Prompt"] --> HG["nk-gate Plugin (python -I -S -B -u)"]
    HG --> R["NK-Orchestrator + regime_selector (R0..R4)"]
    R -->|"R0 / Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"R1 / Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"R2..R4 / Mode A,B"| SW["6 Single-SSOT Agents + 11 Skills"]
    SW --> AU["Dual-Execution + S-OMEGA v2.0 MCP (9 tools) + 4 Locks"]
    FB --> TPC["Commit Train 2PC + TokenBroker (6/9 proofs)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + PAUSED_COMPACT)"]
```

### 4.1 `S-OMEGA v2.0` & `v9.2.0` Core Pillars

1. **`4-Tier` Matrix & AST Closure:** `TIER_A` uses fast-path and `TIER_B` uses `6` proofs. `TIER_C` uses `TIER_ALL` (`9` proofs, strict un-overlaid canary, rollback); `TIER_REDLINE` blocks.
2. **`9` MCP Tools & `nk_git_push`:** Only `DOM-01` invokes `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`); shell `git push` triggers `TURBO_GIT_DENIED`.
3. **`5` Execution Regimes (`R0..R4`):** `regime_selector.py` dispatches `R0..R4` with mutual exclusion `R3 <-> R4` (`/swarm` `R3` vs `/teamwork` `R4` `[skip-interview]`).
4. **Compact Resume & Leases:** `/compact -> procedi` resumes cleanly via `PAUSED_COMPACT`, `--compact-checkpoint`, and `7200s` lane leases.
5. **Single-SSOT & `.agents/`:** [`.agents/AGENTS.md`](../.agents/AGENTS.md) pairs with [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md) and [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md). `.agents/plugins.json` mounts [hooks.json](../.agents/plugins/nk-gate/hooks.json).
6. **Epistemic Honesty & `4` `SHA-256` Locks:** `ast_guard_validator.py` enforces `QD-INTERNAL-MAX-LOC` (`<= 350` LOC) and `_probe_*` transitive closure while `4` locks protect oracle, holdout, governance, and `Tensor-RSI v4`.
7. **`8` Context Profiles & `3-Tier` Memory:** Defaults to `generation` (`1.200` tokens) with `carbon` fallback; standard capsule stays `<= 350` tokens; live telemetry resides in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

### 4.2 Operating Modes (`scripts/vibe_sprint_router.py`) & Regimes (`R0..R4`)

| Mode / Regime | Trigger | Execution Lane | Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `R0`** | Questions, audits, research | Read-only (`NK-Arch-Specifier` or Auditors) | `O(1)` lookup and `DOM-01` payloads |
| **`Mode C` / `R1`** | Small edits (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | AST Guard (`D01..D04`) and `--vibe-check` |
| **`Mode B` / `R2`** | Bugfix or surgical refactors | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` and `SBFL Ochiai` |
| **`Mode A` / `R3..R4`** | Multi-wave `/swarm` or `/teamwork` | `6`-Agent Swarm (`R3`) or Pod (`R4`) | `Pentad 4+1`, 5-turn FSM, `Commit Train` |

### 4.3 The `6` Single-SSOT Sub-Agents (`GT-14`, `.agents/plugins/nk-gate/agents/`)

All `6` leaf sub-agents enforce `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only `DOM-01` runs `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Sub-Agent (Single-SSOT) | Domain | Flags (`GT-14`) | Role |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/plugins/nk-gate/agents/NK-Arch-Specifier.md)** | `DOM-02` | **`write: false`** | `L0` ideation, `SCAMPER`, `Mode D` discovery |
| **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), Kahn DAG, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** | `DOM-03` | `write: true` | Python async, UI, surgical refactors in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/plugins/nk-gate/agents/NK-Security-DAST-Auditor.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** | `DOM-04` | **`write: false`** | `6` CRV Gates, `1:1` alignment, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** | `DOM-05` | `write: true` | SSOT docs, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skills

| Node | Skill Playbook | Domain | Sub-Agent | Responsibility |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, `R0..R4`, MCP, `Commit Train` |
| **`[0]`** | [NK-Ideator](../.agents/skills/NK-Ideator/SKILL.md) | `DOM-02` | `NK-Arch-Specifier` | `L0` ideation, `SCAMPER`, `Mode D` |
| **`[1]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | `Pentad 4+1`, `8px/HSL`, DAG, OpenAPI |
| **`[2]`** | [NK-Agent-Instruction-Forge](../.agents/skills/NK-Agent-Instruction-Forge/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | ASD-STE100 skills and agent rules |
| **`[3]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Async Python backends and SQLite WAL |
| **`[4]`** | [NK-Delta-Architect](../.agents/skills/NK-Delta-Architect/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Full-stack UI and surgical refactors |
| **`[5]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SAST L1..L3` and `CoVe` read-only audit |
| **`[6]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` CRV Gates, `1:1`, `4` locks |
| **`[7]`** | [NK-Dynamic-Sandbox-StressTester](../.agents/skills/NK-Dynamic-Sandbox-StressTester/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | DAST sandbox and E2E telemetry audit |
| **`[8]`** | [NK-Bug-Diagnostic-Engine](../.agents/skills/NK-Bug-Diagnostic-Engine/SKILL.md) | `DOM-04` | `NK-Security-DAST-Auditor` | `SBFL Ochiai` root cause isolation |
| **`[9]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | `PATCH_NOTES.md`, shards, `3-Tier` `RRF` memory |

### 4.5 `scripts/` Inventory (`40` Facades, `483` Modules) & `Grid-7` (`684/684 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indexes **`40` facades** (`33` CLI + `7` `L0` schemas) backed by `29` `_internal/*` packages (`483` `.py` modules total, `_internal <= 350` LOC, `0` Tarjan cycles):

1. **`DOM-01` (`16` modules: `10` CLI + `6` `L0`):** `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`, `nk_mission_hub`. Schemas: `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder`.
3. **`DOM-03` (`7` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`.
4. **`DOM-04` (`8` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener`.
5. **`DOM-05` (`6` modules: `5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `91/91` Contracts):** `22` test files (`18` `G0..G6` suites + `4` support files), `684/684 PASS` (`91.28%` stmt, `82.80%` branch, `88.87%` combined, `0` SAST critical). CI in [ci.yml](../.github/workflows/ci.yml).

### 4.6 Recent Milestones Summary

* **`v9.2.0` (`NK-GEN-9.2.0-CLEAN-CHECKPOINT`, `2026-12-07`):** Full ecosystem audit, `.git/` & holdout hardening, `install.ps1`/`F-COVE` fixes, AST node sharding, `11/11` skill parity, and `684/684 PASS` (`91.28%`/`82.80%`/`88.87%`).
* **`v9.1.0` (`NK-GEN-9.1.0-CLEAN-CHECKPOINT`, `2026-12-03`):** `P0/P1` security hardening, zero-import hook fast-path, non-opt-in `QD-INTERNAL-MAX-LOC` (`483` modules `<= 350` LOC), zero staging shards, and `Grid-7` `684/684 PASS` (`91` contracts).
* **`v9.0.0` (`NK-GEN-9.0.0-SOVEREIGN-AUTONOMY`, `2026-12-01`):** `S-OMEGA v2.0` (`4-Tier`, autonomous `TIER_C` via `TIER_ALL`, `9` MCP tools, `nk_git_push`, `/compact -> procedi`, `R0..R4`).
* **`v8.1.0` (`NK-GEN-8.1.0-SELF-HEALING-RSI`, `2026-12-01`):** Self-healing RSI, `basetemp` NVMe isolation, monotonic `stall_count`, and `77` `Grid-7` contracts.
* **Full History:** active notes in **[PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)** and pre-`5.0.0` archive in **[PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md)**.

---
*NK Hub Generation (`v9.2.0`) | Milestone `NK-GEN-9.2.0-CLEAN-CHECKPOINT` | Core ABI `1.0.0-Generation`*
