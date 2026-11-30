# NK Hub Generation (`v7.0.0-Generation` / `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)
## Organized, Safe, Autonomous Multi-Agent Environment for Google Antigravity 2.0

> **Language:** **[English (Active)](README.md)** | **[Italiano](README.it.md)** | **[1-Click Install Guide](GUIDA_INSTALLAZIONE.md)** | **[Library Map](00_MAPPA_LIBRERIA_NK.md)** | **[Patch Notes](../nk_genome/PATCH_NOTES.md)**
>
> **1-Click Download (`v7.0.0-Generation`, `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`, `Core ABI 1.0.0-Generation`):**  
> **[Download NK_Hub_OneClick_Package.zip](https://github.com/erbaldo86/NK-Hub/raw/main/nk_docs_and_setup/NK_Hub_OneClick_Package.zip)**  
> *(Includes `.agents/`, `NK_Hub/`, `NK Proget/Locale/` layout, `S-OMEGA v1.1`, and `NK_MODEL_PROFILE=generation` with `carbon` fallback.)*

---

## 1. 90-Second Quick Look

### Why `NK Hub Generation` Exists
AI coding slows down when projects grow without guardrails:
1. **Cluttered roots:** engine scripts, tests, and user apps mix in one folder.
2. **Unsafe live edits:** agents overwrite production files without isolated verification.
3. **Context rot and test gaming:** long runs drop rules or weaken assertions.

**`NK Hub Generation` (`v7.0.0-Generation`, `Core ABI 1.0.0-Generation`) solves these issues.**
It structures Google Antigravity 2.0 around `6` `GT-14` Sub-Agents and `11` JIT `SKILL.md` Playbooks.
One `nk-gate` plugin mounts `6/6` twin agent profiles under `python -S -B -u`.
Parallel lanes build inside `.staging/lanes/<lane_id>/` and promote through `Win32 2PC` Commit Train.

### Immediate Benefits

| Standard AI Agent | `NK Hub Generation` (`v7.0.0-Generation`) |
| :--- | :--- |
| Engine files mixed with apps | **Multi-Root Isolation:** `.agents/` bridge, `NK_Hub/`, `NK Proget/Locale/`, and read-only `NK Proget/Online/` |
| Immediate edits on vague prompts | **1-Click L0 Gate:** summarizes requirements, plan, and rules first |
| Direct writes or lane collisions | **`.staging/lanes/<lane_id>/` + Commit Train:** `lane_registry` TTL, `Journal v3`, `Seqlock`, `S-OMEGA v1.1` |
| Self-grading code changes | **`Dual-Execution` (`GT-14`):** read-only Auditors inspect JSON telemetry (`q_v2 >= 100.0`) |
| Weakened tests or tampering | **`4` `SHA-256` Locks + `lock_refreeze`:** protect `tests/`, holdouts, `scripts/`, and `configs/tensor_rsi/` |
| Windows Drive FS crashes | **NVMe Isolated Pytest:** `--pytest-isolated` mirrors to `%TEMP%` (`worker_budget <= 12`) |

---

## 2. Qualitative Upgrade (`v1.0.0-Generation` -> `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT`)

`NK Hub Generation` preserves `Core ABI 1.0.0-Generation` (`6` Sub-Agents, `11` Skills, `10` nodes, `16` triggers).
Release `NK-GEN-7.0.0` completes `Sub-Wave 1..4` atop `S-OMEGA v1.1` (`NK-GEN-6.1.0-SOVEREIGN-HARDENING`).

| Dimension | `v1.0.0-Generation` (`NK-GEN-1.0.0`) | `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` |
| :--- | :--- | :--- |
| **Autonomy & MCP** | Manual `2PC` baseline | **`S-OMEGA v1.1`:** `3-Tier` (`TIER_A` fast-path), `nk-sovereign-mcp` (`8` tools `DOM-01`), `TokenBroker` |
| **Security & Hook `-S`** | Basic preflight checks | **Sub-Wave 1:** hardened `nk_hook_gate`, `ast_alias_guard`, `z2_and_l0`, `anchor_reader`, HMAC `l0_gate` |
| **Modularity & Dead Code** | `<= 500` LOC scripts | **Sub-Wave 2:** `8` dead symbols pruned, lazy CLI, all `_internal/ <= 350` LOC (`39` modules) |
| **`.agents/` Footprint** | Full verbose prompts | **Sub-Wave 3:** `-22.37%` size cut across `11` skills, `6` agents, `AGENTS.md`, `6/6` twin parity |
| **`Grid-7` & CI** | Initial suite (`522` tests) | **Sub-Wave 4:** `7/7 GREEN` across `76` contracts (`C-001..C-076`), streamlined CI (`>= 86% / >= 82%`) |
| **Hygiene & Archive** | Single `PATCH_NOTES.md` | **SSOT Hygiene:** `.gitignore` skips `nk_diagnostics/` and `tensor_sessions/`; pre-`5.0.0` archived |

Live test counts, timings, and coverage reside in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 3. Quick Setup in 3 Steps

1. **Extract the ZIP:** unpack `NK_Hub_OneClick_Package.zip` beside `NK Proget/Locale/` to get `.agents/` and `NK_Hub/`.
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
3. **Start the Hub:** open [`Antigravity.code-workspace`](Antigravity.code-workspace). Type one of the `16` triggers to launch the **10-Node Dashboard (`[0]`..`[9]`)**:
   * **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`. Also `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
   * **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`. Also `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.

---

## 4. `S-OMEGA v1.1` & `NK-GEN-7.0.0` Core Pillars

1. **Isolated Lanes & `S-OMEGA v1.1` `3-Tier`:** `scripts/tensor_rsi.py` manages `.staging/lanes/<lane_id>/`. `tier_classifier.py` separates `TIER_A` fast-path, `TIER_B` Broker, and `TIER_C` human lock.
2. **Sovereign MCP (`[CRIT-01]`):** Only `DOM-01` invokes `scripts/nk_sovereign_mcp.py` (`-I -S -B -u`, `8` tools). All `6` leaf sub-agents enforce `enable_mcp_tools: false`.
3. **Commit Train & `TokenBroker`:** `scripts/win32_2pc_engine.py` uses `Journal v3`, `Seqlock`, `6`-proof `TokenBroker`, and `L1` `lock_refreeze`.
4. **Hook `-S`, `ACS` & Cache:** [`.agents/plugins.json`](../.agents/plugins.json) mounts [`.agents/plugins/nk-gate/hooks.json`](../.agents/plugins/nk-gate/hooks.json). `saturation_thresholds.json` sets `250k/375k/480k` tokens and `150/200/250` steps.
5. **Windows NVMe Pytest (`--pytest-isolated`):** `scripts/platform_runner.py --pytest-isolated` mirrors to `%TEMP%` via `nvme_base_cache` (`worker_budget <= 12`).
6. **Streamlined CI & `.gitignore`:** [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) checks `-I -S` MCP smoke, `4` locks, and `>= 86.0% / >= 82.0%` coverage. `.gitignore` excludes `nk_diagnostics/` and `nk_tracking/tensor_sessions/`.

---

## 5. Technical Reference: Modes, Sub-Agents, Skills & Modules

```mermaid
flowchart LR
    U["User Prompt"] --> HG["nk-gate Plugin (python -S -B -u)"]
    HG --> R["NK-Orchestrator + O(1) Router"]
    R -->|"Mode D"| RO["NK-Arch-Specifier RO"]
    R -->|"Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"Mode A / B"| S["6 GT-14 Agents + 11 JIT Skills (-22.37%)"]
    S --> A["Dual-Execution + S-OMEGA v1.1 MCP + 4 Locks"]
    FB --> C["Commit Train 2PC + Journal v3 + lock_refreeze"]
    A --> C
    C --> SCR["NK-Scribe-Agent (Handoff V2 + 3-Tier Memory)"]
```

### 5.1 Operating Modes (`scripts/vibe_sprint_router.py`)

| Mode | Trigger | Execution Lane | Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D`** | Questions, audits, research | Read-only (`NK-Arch-Specifier` or Auditors) | `O(1)` lookup and `DOM-01` payloads |
| **`Mode C`** | Small edits (`<= 150` LOC) | Fast-Bypass in `.staging/lanes/` | AST Guard (`D01..D04`) and `--vibe-check` |
| **`Mode B`** | Bugfix or refactor | `NK-Builder-Agent` (`--lane-id`) + `GT-14` | `4` locks and `SBFL Ochiai` (`< 80` tok) |
| **`Mode A`** | New app or evolution | `6`-Agent Swarm (`conflicts\|waves`) | `Pentad 4+1`, `Commit Train`, `Journal v3` |

### 5.2 The `6` Native Sub-Agents (`6/6` Twin Parity)

All `6` leaf sub-agents keep `enable_subagent_tools: false` and `enable_mcp_tools: false` (`RULE-01`). Only `DOM-01` runs `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Sub-Agent | Domain | Flags (`GT-14`) | Role |
| :--- | :---: | :--- | :--- |
| **[NK-Arch-Specifier](../.agents/agents/NK-Arch-Specifier/agent.md)** | `DOM-02` | **`write: false`** | `L0` ideation, `SCAMPER`, `Mode D` discovery |
| **[NK-Specifier-Agent](../.agents/agents/NK-Specifier-Agent/agent.md)** | `DOM-02` | `write: true` | UX/UI (`8px/HSL`), Kahn DAG, `Pentad 4+1` |
| **[NK-Builder-Agent](../.agents/agents/NK-Builder-Agent/agent.md)** | `DOM-03` | `write: true` | Python async, UI, tests in `.staging/lanes/` |
| **[NK-Security-DAST-Auditor](../.agents/agents/NK-Security-DAST-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `SAST L1..L3`, DAST sandbox, E2E, `SBFL` |
| **[NK-RSI-Auditor](../.agents/agents/NK-RSI-Auditor/agent.md)** | `DOM-04` | **`write: false`** | `6` CRV Gates, `1:1` alignment, `q_v2 >= 100.0` |
| **[NK-Scribe-Agent](../.agents/agents/NK-Scribe-Agent/agent.md)** | `DOM-05` | `write: true` | SSOT docs, `repo_map.md`, `PATCH_NOTES.md`, `RRF` |

### 5.3 The `10`-Node Dashboard (`[0]`..`[9]`) & `11` Skills (`-22.37%`)

| Node | Skill Playbook | Domain | Sub-Agent | Responsibility |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, MCP, `Dual-Execution`, `2PC` |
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

### 5.4 `scripts/` (`39` Modules) & `Grid-7` (`76` Contracts, `7/7 GREEN`)

Every CLI facade (`32`) and `L0` schema (`7`) uses acyclic `scripts/_internal/` submodules (`<= 350` LOC, `0` Tarjan cycles):
1. **`DOM-01` (`9` CLI + `6` `L0`):** `nk_session_bootstrap`, `vibe_sprint_router`, `win32_2pc_engine`, `nk_hook_gate`, `nk_acs_fastguard`, `nk_registry_indexer`, `preflight_health_check`, `tensor_rsi`, `nk_sovereign_mcp`.
2. **`DOM-02` (`3` CLI):** `ast_repo_mapper`, `external_project_scaffolder`, `env_capability_probe`.
3. **`DOM-03` (`9` CLI):** `auto_heal_pipeline`, `builder_mutation_gate`, `healing_snapshot_rollback`, `platform_runner`, `safe_cleanup_dev_servers`, `deterministic_api_cache`, `async_heartbeat_signaler`, `test_grid_selector`, `test_grid_gardener`.
4. **`DOM-04` (`6` CLI):** `ast_guard_validator`, `dast_sandbox_runner`, `oracle_evaluator_l3`, `sbfl_pytest_bridge`, `rsi_convergence_engine`, `nk_transcript_tools`.
5. **`DOM-05` (`5` CLI + `1` `L0`):** `memory_3tier_engine`, `quality_baseline_manager`, `nk_context_sentry`, `nk_compliance_checker`, `nk_session_handoff`, `schemas/handoff_contracts.py`.
6. **`Grid-7` (`7/7 GREEN`, `76` Contracts `C-001..C-076`):** covers `18` test files (`G0..G6`). Live metrics reside in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---

## 6. Recent Milestones Summary

* **`NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` (`2026-11-30`):** completes `Sub-Wave 1..4` (`Security Core`, `8` dead-code purge, `_internal/ <= 350` LOC, `-22.37%` `.agents/`, `Grid-7` `7/7 GREEN` on `76` contracts).
* **`NK-GEN-6.1.0-SOVEREIGN-HARDENING` (`2026-11-30`):** completes `S-OMEGA v1.1` (`D1..D5` HMAC grants, `TIER_A` fast-path, `605/605 PASS` in `23.09s`, `90.74% / 82.22% / 88.31%`).
* **`NK-GEN-6.0.0-SOVEREIGN-AUTONOMY` (`2026-11-29`):** introduces `S-OMEGA v1.0` (`3-Tier`, `TokenBroker`, `nk-sovereign-mcp` `8` tools, `TIER_C` lock).
* **Full History:** active notes in **[PATCH_NOTES.md](../nk_genome/PATCH_NOTES.md)** and pre-`5.0.0` archive in **[PATCH_NOTES_PRE_5_0_0.md](../nk_tracking/archive/PATCH_NOTES_PRE_5_0_0.md)**.

---
*NK Hub Generation (`v7.0.0-Generation`) | Milestone `NK-GEN-7.0.0-OPTIMIZED-CHECKPOINT` | Core ABI `1.0.0-Generation`*
