# NK Hub
### Organized, Safe, Autonomous Multi-Agent Development Environment for Google Antigravity 2.0

![Release](https://img.shields.io/badge/Release-NK_Hub-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--HUB--1.0.0--UNIFIED--RELEASE-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigation:** **[English (Active)](README.md)** · **[Italiano](README.it.md)** · [90s Quick Start](#quick-start-en) · [Qualitative Leap](#upgrade-en) · [3-Step Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [Install Guide](GUIDA_INSTALLAZIONE.md) · [Library Map](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)

> [!TIP]
> **Choose your track:** Start with **[90s Quick Start](#quick-start-en)** for a clear overview. Jump to **[Technical Deep-Dive](#deep-dive-en)** for contracts, `4-Tier`, `R0..R4`, and hybrid certification internals.

---

<a id="quick-start-en"></a>
## 1. 90-Second Quick Start (Non-Expert Track)

### Why `NK Hub` Exists
Building software with AI starts fast, yet growing projects hit three common issues:
1. **Cluttered folders:** engine scripts, local apps, and tests get mixed in the same root.
2. **Risky live edits:** the assistant overwrites working files without testing changes in isolation.
3. **Forgotten rules and bloated tests:** long chats lose track of rules or accumulate redundant, gamed checks.

**`NK Hub` (`Core ABI 1.0.0-Generation`) solves these three issues at the root.**  
It separates design, isolated coding, and two-layer verification (Lean Kernel + fresh Blind Verifier Panel) before any change reaches production.

```text
NK_Hub/            -> Core engine, rules, automated checks, and memory
NK Proget/Locale/  -> Your active applications and local projects
NK Proget/Online/  -> Protected read-only reference mirrors (Online RO)
```

### Immediate Benefits

| Traditional AI Behavior | `NK Hub` Solution |
| :--- | :--- |
| Engine files mixed with apps | **Separated Spaces:** engine in `NK_Hub/`, apps in `NK Proget/Locale/`, `NK Proget/Online/` RO |
| Hasty start on vague prompts | **1-Click Confirmation:** summarizes goal and plan before creating or editing files |
| Direct edits on healthy code | **Isolated Trial Lanes:** edits build in `.staging/lanes/` and promote only after checks pass |
| Same assistant grading itself | **Independent Panel:** fresh isolated `NK-RSI-Auditor` panel (`write: false`, quorum `k >= 2`) |
| Risk of altered or gamed tests | **Hybrid Certification:** `3` `SHA-256` locks, Lean Kernel `Grid-7`, AST `monkeypatch_density <= 0.50` |
| Long-chat context saturation | **Compact Resume:** `/compact -> procedi` resumes safely via `PAUSED_COMPACT` and `compaction_epoch` |

---

<a id="upgrade-en"></a>
## 2. Qualitative Leap: `NK Hub` Hybrid Certification

`NK Hub` preserves full backward compatibility (`NK_Hub/`, `Core ABI 1.0.0-Generation`, legacy triggers, `generation`/`standard`) across **5 pillars**:

1. **`4-Tier` Autonomy & `S-OMEGA v2.0`:** Autonomous `TIER_C` via `TIER_ALL` (`9` RAM proofs, strict un-overlaid canary, rollback) and immutable `TIER_REDLINE`.
2. **`9` MCP Tools & `nk_git_push`:** `nk-sovereign-mcp` exposes `9` tools including `nk_git_push` with `3`-lock verify, circuit breaker, and HMAC ledger.
3. **Hybrid Layer-1 + Layer-2 Certification:** Lean Kernel `Grid-7` (`335` tests in `[80..350]`, `95/95` contracts, `<= 25.0s`) paired with isolated `NK-RSI-Auditor` blind review and `monkeypatch_density <= 0.50`.
4. **Compact `.agents/` Diet:** Consolidates `4` native agents in `.agents/plugins/nk-gate/agents/*.md`, `6` canonical skills, and `2` model profiles (`generation`, `standard`).
5. **Modular Core (`<= 600` LOC) & ADR Chain:** Dual-Track `ADR-0001..ADR-0006` in [`DECISIONS.md`](../DECISIONS.md) governing architecture, `TEMP` hygiene, and certification.

---

<a id="setup-en"></a>
## 3. Quick Setup in 3 Steps

1. **Extract the workspace:** unpack `NK_Hub/` into your workspace root (see [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Run the Installer:** open a terminal inside `NK_Hub/` and launch your OS script (`.\nk_docs_and_setup\install.ps1` or `bash ./nk_docs_and_setup/install.sh`).
3. **Start NK Hub:** open [`Antigravity.code-workspace`](Antigravity.code-workspace) and type **`"avvia nk hub"`** (or legacy **`"avvia generation"`**).

---

<a id="deep-dive-en"></a>
## 4. Technical Deep-Dive (Expert Track)

```mermaid
flowchart LR
    U["User Prompt"] --> HG["nk-gate Plugin (python -I -S -B -u)"]
    HG --> R["NK-Orchestrator + regime_selector (R0..R4)"]
    R -->|"R0 / Mode D"| RO["NK-Specifier-Agent / NK-RSI-Auditor RO"]
    R -->|"R1 / Mode C"| FB["Fast-Bypass .staging/lanes/"]
    R -->|"R2..R4 / Mode A,B"| SW["4 Single-SSOT Agents + 6 Skills"]
    SW --> AU["Layer-1 Lean Kernel + Layer-2 Blind Panel + 3 Locks"]
    FB --> TPC["Commit Train 2PC + TokenBroker (6/9 proofs)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + PAUSED_COMPACT)"]
```

### 4.1 The `4` Single-SSOT Sub-Agents (`GT-14`, `.agents/plugins/nk-gate/agents/`)

All `4` leaf sub-agents enforce `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only `DOM-01` runs `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Sub-Agent (Single-SSOT) | Domain | Flags (`GT-14`) | Role |
| :--- | :---: | :--- | :--- |
| **[NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md)** | `DOM-02` | `write: true` | Discovery, SCAMPER, `Pentad 4+1`, UX/UI (`8px/HSL`), Kahn DAG, ADR |
| **[NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md)** | `DOM-03` | `write: true` | Python async, UI Next.js, surgical refactors, Forge in `.staging/lanes/` |
| **[NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md)** | `DOM-04` | **`write: false`** | Unified RO SAST `L1..L3`, DAST, SBFL, `6` CRV Gates, Blind Panel (`k=2`) |
| **[NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md)** | `DOM-05` | `write: true` | SSOT docs, `repo_map.md`, `PATCH_NOTES.md`, `RRF` memory |

### 4.2 The `5`-Node Dashboard (`Hub` + `[0]..[4]`) & `6` Canonical Skills

| Node | Skill Playbook | Domain | Sub-Agent | Responsibility |
| :---: | :--- | :---: | :--- | :--- |
| **Hub** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `DOM-01` | `Orchestrator-Direct` | `2-Tier` routing, `R0..R4`, MCP, `Commit Train` |
| **`[0]`** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | `DOM-02` | `NK-Specifier-Agent` | Discovery, SCAMPER, `Pentad 4+1`, `8px/HSL`, DAG, Dual-Track ADR |
| **`[1]`** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | `DOM-03` | `NK-Builder-Agent` | Python async, SQLite WAL, UI Next.js, Refactors, Forge STE-100 |
| **`[2]`** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `SAST L1..L3`, `CoVe`, DAST sandbox, `SBFL Ochiai` RCA |
| **`[3]`** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | `DOM-04` | `NK-RSI-Auditor` | `6` CRV Gates, `1:1` alignment, `3` `SHA-256` locks |
| **`[4]`** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | `DOM-05` | `NK-Scribe-Agent` | `PATCH_NOTES.md`, shards, `3-Tier` `RRF` memory |

### 4.3 SSOT & Rules

* Rules live in [`.agents/AGENTS.md`](../.agents/AGENTS.md), [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md), and [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md).
* Plugin hooks mount via [hooks.json](../.agents/plugins/nk-gate/hooks.json).
* Registry manifest in [`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) and active telemetry in [`quality_baseline.json`](../nk_tracking/quality_baseline.json).

---
*NK Hub | Core ABI `1.0.0-Generation`*
