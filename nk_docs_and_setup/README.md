# NK Hub Generation (v7.1.0)
### Organized, Safe, Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-v7.1.0-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--GEN--7.1.0-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-583%2F583_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Language / Navigation:** **[English (Active)](README.md)** · **[Italiano](README.it.md)** · [90s Quick Start](#quick-start-en) · [Qualitative Leap](#upgrade-en) · [3-Step Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [1-Click Install Guide](GUIDA_INSTALLAZIONE.md) · [Library Map](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)
>
> **1-Click Download (`v7.1.0`, `NK-GEN-7.1.0-INDEX-AND-HARDENING`, Core ABI `1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**

> [!TIP]
> **Choose your track:** new to multi-agent architectures? Start with **[90s Quick Start (Non-Expert)](#quick-start-en)**. Want diagrams, contracts, modules, and security internals right away? Jump to **[Technical Deep-Dive (Expert)](#deep-dive-en)**.

---

<a id="quick-start-en"></a>
## 1. 90-Second Quick Start (Non-Expert Track)

### Why `NK Hub Generation` Exists
Building software with AI starts fast, but as a real project grows three issues appear:
1. **Cluttered folders:** engine scripts, local apps, and tests get mixed together in the same root.
2. **Risky live edits:** the assistant overwrites working files without testing changes in a protected area first.
3. **Forgotten rules and softened tests:** during long chats AI loses track of rules or weakens checks just to look green.

**`NK Hub Generation` (`v7.1.0`) solves these three issues at the root.**  
It organizes Google Antigravity 2.0 like a clean workshop with separate roles: whoever designs is not whoever writes code, and whoever checks quality inspects in read-only mode before any edit touches your real project.

```text
NK_Hub/            -> Core engine, rules, automated checks, and memory
NK Proget/Locale/  -> Your active applications and local projects
NK Proget/Online/  -> Protected read-only reference mirrors (Online RO)
```

### 30-Second Real Dialogue Example: How You Talk to the System
> 1. **You type in chat (or dictate by voice):**  
>    *"Create a web application to manage customer quotes and export them as PDF."*
> 2. **`NK Hub Generation` immediately shows a clear summary before acting:**  
>    *"Got it: I will create the new app inside `NK Proget/Locale/QuoteApp`. I will build database, logic, and UI in an isolated trial lane and verify everything before delivery. Confirm with 1 click?"*
> 3. **You click `Confirm`:**  
>    The system works inside its separate trial area, runs automated checks and security tests, and delivers the final result only once everything is verified and clean.

### Immediate Benefits

| Traditional AI Behavior | `NK Hub Generation` (`v7.1.0`) Solution |
| :--- | :--- |
| Engine files mixed with user apps | **Separated Spaces:** engine in `NK_Hub/`, apps in `NK Proget/Locale/`, read-only `NK Proget/Online/` |
| Hasty start on vague requests | **1-Click Clear Confirmation:** summarizes goal and plan before creating or editing files |
| Direct edits on healthy code | **Isolated Trial Area:** every edit is built in a separate lane and promoted only after passing checks |
| Same assistant grading itself | **Independent Verification:** quality and security reviewers stay read-only relative to code writers |
| Risk of altered or bypassed tests | **Automated Seals:** `4` cryptographic checks protect tests, thresholds, and verification scripts |
| Memory loss or Windows crashes | **Persistent Memory & Isolation:** remembers decisions across sessions and runs tests on fast local disk |

---

<a id="upgrade-en"></a>
## 2. Qualitative Leap: From `v3.0.2-Generation` to `v7.1.0`

From the previous GitHub release (`v3.0.2-Generation`) through `v7.0.0` up to `v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`), the platform preserves `Core ABI 1.0.0-Generation` while achieving a structural leap across **5 high-value macro-categories**:

1. **`O(1)` Indexing & AST Mapping (`v7.1.0`):** deep instant lookup across `_internal/`, `configs/`, `tests/`, and `DOM-00..06` shards; `repo_map.md` aligned (`27/27` internal packages) and `11` skills disambiguated.
2. **`3-Tier` Autonomy & `S-OMEGA v1.1` Security:** introduces the three-tier model (`TIER_A` autonomous fast-path, `TIER_B` Broker with `6` RAM proofs, `TIER_C` human lock), sovereign MCP server `nk-sovereign-mcp` (`8` tools) with runtime `CRIT-01` guard, and `4` `SHA-256` locks including `saturation_thresholds.json`.
3. **Modularity, Router & Lean Context:** `434` `.py` files with all `_internal/ <= 350` LOC and zero Tarjan import-time cycles; `.agents/` trimmed by `-22.37%` with `6/6` twin parity and Italian router hardened for enclitics, infinitives, and STT voice transcripts.
4. **`Grid-7` Quality & NVMe Isolation:** `Grid-7` suite `7/7 GREEN` across `76` contracts (`C-001..C-076`), `583/583` tests `PASS` (`100.0%` in `23.09s`), `90.74% / 82.30% / 88.33%` coverage, `0` critical SAST violations, Windows `--pytest-isolated` execution, and streamlined cross-OS CI.
5. **`3-Tier` Memory & SSOT Hygiene:** `generation` active capsule capped at `1.200` tokens, `8` configurable context profiles, clean tracking/archive, and updated 1-Click package.

> For full chronological wave and file history, see [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md).

---

<a id="setup-en"></a>
## 3. Quick Setup in 3 Steps

1. **Extract the ZIP:** unpack `NK_Hub_OneClick_Package.zip` into your workspace root to obtain `.agents/`, `NK_Hub/`, and `NK Proget/Locale/` (see [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Run the Installer:** open a terminal inside `NK_Hub/` and launch your OS script.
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
   *(Configures `NK_MODEL_PROFILE=generation` with `carbon` fallback, installs [`requirements.txt`](requirements.txt), and verifies `--strict-verify`.)*
3. **Start the Hub:** open [`Antigravity.code-workspace`](Antigravity.code-workspace) and type one of the `2` recommended triggers: **`"avvia generation"`** or **`"avvia nk hub"`**.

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
    HG --> R["NK-Orchestrator + O(1) Router & Lookup"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| SW["6 GT-14 Agents + 11 Skills"]
    SW --> AU["Dual-Execution + S-OMEGA v1.1 MCP + 4 Locks"]
    FB --> TPC["Commit Train 2PC (Journal v3 + Seqlock + lock_refreeze)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + 3-Tier Memory)"]
```

### 4.1 `S-OMEGA v1.1` & `v7.1.0` Core Pillars

1. **Deep `O(1)` Indexing & AST Map (`v7.1.0`):** `scripts/nk_registry_indexer.py` and `scripts/ast_repo_mapper.py` index `39` modules (`32` CLI + `7` `L0` schemas), `27` `_internal/*` packages (`repo_map.md` `27/27`), `configs/`, and `tests/` into `DOM-00..06` and `00_GENOME_INDEX.md`.
2. **Physical Isolation & Parallel Lanes:** `NK Proget/Locale/` holds active apps; `NK Proget/Online/` stays read-only (`Online RO`). `scripts/tensor_rsi.py` manages `.staging/lanes/<lane_id>/` via `lane_registry` with TTL and HMAC.
3. **`S-OMEGA v1.1` `3-Tier` & Runtime `[CRIT-01]` Guard:** Only `DOM-01` invokes `scripts/nk_sovereign_mcp.py` (`python -I -S -B -u`, `8` tools) with runtime `[CRIT-01]` enforcement. `TIER_A` uses autonomous fast-path, `TIER_B` requires `TokenBroker` with `6` RAM proofs, and `TIER_C` enforces a human lock on `Security Core` AST closure.
4. **`nk-gate` Plugin (`6/6` Twins) & Epistemic Firewall:** [`.agents/plugins.json`](../.agents/plugins.json) mounts [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json) using **`python -I -S -B -u`** and [mcp_config.json](../.agents/plugins/nk-gate/mcp_config.json).
5. **`100x` Epistemic Honesty & `SAST-GAMING-D01..D04`:** `scripts/ast_guard_validator.py` blocks `PYTEST_CURRENT_TEST` (`D01`), stack inspection (`D02`), hardcoded fixtures (`D03`), and size branching (`D04`) across all `434` `.py` files (`_internal/ <= 350` LOC, `0` Tarjan import-time cycles).
6. **`Tensor-RSI v3`, `Commit Train` & `4` `SHA-256` Locks:** `scripts/win32_2pc_engine.py` promotes via `Journal v3`, `Seqlock`, and `L1` `lock_refreeze` covering `nk_genome/configs/saturation_thresholds.json`. The `4` locks protect `oracle_lock.json` (`523` files), `governance_lock.json` (`434` files), `tensor_rsi_lock.json` (`2` files), and `oracle_lock_holdout.json` (blind holdout).
7. **`8` Context Profiles & Live `SSOT` Telemetry:** Supports `generation` (default, `1.200`-token capsule), `carbon` (fallback), `carbon_gen`, `neon`, `pro`, `flash`, `argon`, `standard`. Live metrics reside in [`quality_baseline.json`](../nk_tracking/quality_baseline.json); [`.gitignore`](../.gitignore) excludes `nk_diagnostics/` and `nk_tracking/tensor_sessions/`.

### 4.2 Operating Modes (`scripts/vibe_sprint_router.py`)

| Mode | Trigger | Execution Lane | Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Questions, audits, research | Read-only (`NK-Arch-Specifier` or Auditors) | `O(1)` lookup and `DOM-01` payloads |
| **`Mode C`** | Small edits (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | AST Guard (`D01..D04`) and `--vibe-check` |
| **`Mode B`** | Bugfix or surgical refactors | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` `oracle-lock` and `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | New app or evolution | `6`-Agent Swarm (`conflicts\|waves`) | `Pentad 4+1`, 5-turn FSM, `Commit Train` (`Journal v3`/`Seqlock`) |

### 4.3 The `6` Native Sub-Agents (`GT-14`, `6/6` Twin Parity)

All `6` leaf sub-agents enforce `enable_subagent_tools: false` and `enable_mcp_tools: false` (`RULE-01`). Only `DOM-01` runs `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Sub-Agent | Domain | Flags (`GT-14`) | Role |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | `L0` ideation, `SCAMPER`, `Mode D` discovery |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), Kahn DAG, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Python async, UI, surgical refactors, tests in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `6` CRV Gates, `1:1` alignment, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | SSOT docs, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 4.4 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skills (`-22.37%`)

| Node | Skill Playbook | Domain | Sub-Agent | Responsibility |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, 5-turn FSM, MCP, `Commit Train` |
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

### 4.5 `scripts/` Inventory (`434` `.py`, `39` Indexed Modules) & `Grid-7` (`583/583 PASS`)

[`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) indexes **`39` modules** (`32` CLI + `7` `L0` schemas), with `27` `_internal/*` packages, `platform_runner_cache.py`, and `__init__.py` (`434` `.py`, `_internal/ <= 350` LOC, `0` Tarjan import-time cycles):

1. **`DOM-01` (`15` modules: `9` CLI + `6` `L0`):** `nk_session_bootstrap`, `nk_registry_indexer`, `vibe_sprint_router`, `nk_hook_gate`, `nk_acs_fastguard`, `win32_2pc_engine`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`; schemas `dual_ledgers`, `dual_ledgers_models`, `nk_catalog_contracts`, `nk_ipc_contracts`, `nk_sovereign_contracts`, `test_grid_contracts`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `env_capability_probe`, `external_project_scaffolder`.
3. **`DOM-03` (`7` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`.
4. **`DOM-04` (`8` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`, `test_grid_selector`, `test_grid_gardener`.
5. **`DOM-05` (`6` modules: `5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `76` Contracts `C-001..C-076`):** `22` test files (`18` `G0..G6` suites + `4` support files). Live baseline [`quality_baseline.json`](../nk_tracking/quality_baseline.json): `583/583 PASS` (`100.0%`, `0` failed, `0` skipped, `23.09s`), `90.74% / 82.30% / 88.33%`, `0` critical SAST violations. CI in [ci.yml](../.github/workflows/ci.yml).

### 4.6 Recent Milestones Summary

* **`v7.1.0` (`NK-GEN-7.1.0-INDEX-AND-HARDENING`, `2026-11-30`):** deep indexing across `_internal/`/`configs/`/`tests/`, `repo_map.md` `27/27`, `DOM-03=7` / `DOM-04=8` fix, `lock_refreeze` refinement on `saturation_thresholds.json`, normalized `3-Tier` memory, and `583/583 PASS` baseline (`90.74% / 82.30% / 88.33%`).
* **`v7.0.0` (`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `2026-11-30`):** completes `Sub-Wave 1..4` (`Security Core`, `8` dead-code purge, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` on `76` contracts).
* **`v6.1.0` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`, `2026-11-30`):** completes `S-OMEGA v1.1` (HMAC grants, `TIER_A` fast-path, writable queue, `deferred_z2`).
* **`v6.0.0` (`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY`, `2026-11-29`):** introduces `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tools, `TIER_C` human lock).
* **Full History:** active notes in **[PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)** and pre-`5.0.0` archive in **[PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md)**.

---
*NK Hub Generation (`v7.1.0`) | Milestone `NK-GEN-7.1.0-INDEX-AND-HARDENING` | Core ABI `1.0.0-Generation`*
