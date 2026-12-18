# NK Hub
### Guided AI Development in Google Antigravity 2.0 with L0 Intent Control, Isolated Lanes, and Real Checks

![Release](https://img.shields.io/badge/Release-NK_Hub-blue)
![Milestone](https://img.shields.io/badge/Milestone-NK--HUB--1.1.3--CI--CROSS--OS--PARITY-indigo)
![Core ABI](https://img.shields.io/badge/Core_ABI-1.0.0--Generation-teal)
![Grid-7](https://img.shields.io/badge/Grid--7-995%2F995_PASS-brightgreen)
![Python](https://img.shields.io/badge/Python-3.11%2B-yellow)

> **Navigation:** **[English (Active)](README.md)** · **[Italiano](README.it.md)** · [How It Works](#quick-start-en) · [Concrete Example (L0)](#example-en) · [Why Choose NK Hub](#why-en) · [Setup](#setup-en) · [Technical Deep-Dive](#deep-dive-en) · [Install Guide](GUIDA_INSTALLAZIONE.md) · [Library Map](00_MAPPA_LIBRERIA_NK.md) · [Patch Notes](../nk_genome/PATCH_NOTES.md)

Getting a first script or web page running with an AI coding assistant usually feels effortless. Problems show up a few sessions later: rules slip out of context, edits land directly on healthy source files, and checks get loosened just to finish a long task. **NK Hub** organizes Google Antigravity 2.0 around an upfront routing layer (**L0**), isolated work lanes, and independent reviewers that inspect changes before production files move.

> [!NOTE]
> **Who NK Hub is built for:** this environment is not meant for the Antigravity veteran who prefers hand-crafting custom rules, hooks, and pipelines for every repository. It is built for developers and builders who want clean structure, safety, and solid engineering outcomes in Antigravity without a staff-level systems background, and without assembling every guardrail from scratch.

> [!TIP]
> **Two tracks for two audiences:** the first part walks through **L0**, automated orchestration, a concrete project example, and practical trade-offs in plain language. The [Technical Deep-Dive](#deep-dive-en) covers security seals, routing regimes, state machines, and test metrics.

---

<a id="quick-start-en"></a>
## 1. How It Works (Quick Overview)

On disk, NK Hub keeps its own engine separate from your projects with a minimal folder layout:

```text
<workspace>/
├── NK_Hub/            -> Core engine, rules, automated checks, and operational memory
├── Workspace/Local/   -> Your active projects (web apps, backends, utilities)
└── Workspace/Online/  -> Protected read-only reference copies
```

The real shift, though, happens **before any file is touched**. Every prompt goes through **L0** (the entry gate with a *Conceptual Mirror* and automatic router). L0 cleans up vague phrasing or voice notes, estimates scope and risk, pairs the right tools and specialists, and puts a short summary in front of you for confirmation.

Once you approve, **L0 coordinates execution on its own**, picking the right track (fast read-only inspection, small isolated fix, or full multi-step build). Code and real checks are written inside a temporary staging copy, then reviewed by read-only auditors to rule out faked tests or basic gaps before files move into your live app and decisions are logged for future sessions.

---

<a id="example-en"></a>
## 2. Concrete Example: How L0 Orchestrates a Project from One Prompt

Open the workspace and dictate, or type, an informal request:

> *"Build a web app where I can prepare client quotes, store them in an archive, and export clean PDFs."*

Left unguided, an ordinary assistant tends to generate scattered files right away, pick ad-hoc packages without clarifying details, and consider a rough preview done.

In **NK Hub**, **L0** intercepts the prompt first. It strips out ambiguity and recognizes that this is not a small tweak, but a full application combining storage, web UI, and PDF generation. Before writing to disk, L0 displays its *Conceptual Mirror* with the clarified goal, the tools it plans to run, and the target app (`Workspace/Local/QuoteApp`), waiting for one click to proceed.

As soon as you confirm, you do not need to pick commands or wire agents by hand: L0 orchestrates the whole chain. Architecture planning maps out data storage and routes; the builder writes the app along with genuine tests (database persistence, input validation, PDF export) inside an isolated staging lane without touching other apps or `Workspace/Online/`. Read-only reviewers then inspect the package for mocked checks or broken paths before promoting the finished app. Technical decisions stay saved locally, so asking *"add email delivery"* the next day lets L0 continue from verified state rather than starting over.

---

<a id="why-en"></a>
## 3. Why Choose NK Hub

When building real software with an AI assistant, you often end up acting as project manager, code reviewer, and prompt engineer at the same time: repeating rules in every chat, guessing which tools to invoke, and checking that a new feature did not quietly break yesterday's work.

NK Hub moves that discipline into the workspace itself. Thanks to **L0 and automatic orchestration**, you describe what needs to be built while the environment selects the workflow, specialists, and checks for you, leaving standard readable software (`Python`, `Next.js/TypeScript`, regular Git repos) in your hands with zero vendor lock-in.

| Without Guardrails | Inside NK Hub (`1.1.3`) | Practical Advantage |
| :--- | :--- | :--- |
| You have to know which prompts, agents, and checks to run manually | **L0 routing + automatic tool & agent orchestration** | Consistent engineering discipline without building custom pipelines |
| Assistant rushes ahead on rough or spoken requests | Upfront *Conceptual Mirror* asking explicit confirmation before disk writes | Clear alignment on scope before files are created |
| Tooling scripts, drafts, and apps mixed in one folder | Clean split across `NK_Hub/`, `Workspace/Local/`, and read-only `Workspace/Online/` | Projects stay organized across months of parallel work |
| Edits written straight over working source files | Isolated development in `.staging/lanes/` followed by atomic promotion | Healthy code stays safe until updates pass checks |
| Author assistant acting as judge of its own work | Read-only reviewers separated from builders | Logic regressions, broken paths, and security bugs caught early |
| Risk of skipped checks or softened tests to finish fast | Integrity guards verifying real test execution and blocking shortcuts | Dependable code before shipping or pushing to GitHub |
| Long chats losing constraints and prior decisions | Local decision log and structured checkpoint recovery | Multi-session work continues without re-explaining everything |

---

<a id="setup-en"></a>
## 4. 3-Step Setup

1. **Clone [`NK-Hub`](https://github.com/erbaldo86/NK-Hub)** into your chosen `<workspace>/NK_Hub` folder (see [GUIDA_INSTALLAZIONE.md](GUIDA_INSTALLAZIONE.md)).
2. **Run the installer** from a terminal inside `NK_Hub/`: `.\nk_docs_and_setup\install.ps1` (Windows) or `bash ./nk_docs_and_setup/install.sh` (Linux/macOS).
3. **Open [`Antigravity.code-workspace`](Antigravity.code-workspace)** in Google Antigravity 2.0 and type **`"avvia nk hub"`** (or **`"avvia generation"`**).

---

<a id="deep-dive-en"></a>
## 5. Technical Deep-Dive (Expert Track)

```mermaid
flowchart LR
    U["User Request"] --> HG["nk-gate Hook Engine (python -I -S -B -u)"]
    HG --> R["L0 vibe_sprint_router (R0..R4) + NK-Orchestrator"]
    R -->|"R0 / DIRECT_RO"| RO["NK-Specifier-Agent / NK-RSI-Auditor RO"]
    R -->|"R1 / FAST_LOCAL"| FB["Isolated Lane .staging/lanes/ (<= 250 LOC)"]
    R -->|"R2..R4 / ORCHESTRATED"| SW["4 Single-SSOT Agents + 6 Canonical Skills"]
    SW --> AU["Layer-1 Lean Kernel v4.3 + Layer-2 Blind Panel + 3 Locks + EX-06"]
    FB --> TPC["Win32 2PC Commit Train + TokenBroker (6/9 proofs)"]
    AU --> TPC
    TPC --> SCR["NK-Scribe-Agent (Handoff V2 + ADR-0001..0044 + PAUSED_COMPACT)"]
```

### 5.1 `S-OMEGA v2.0` Autonomy, `nk-gate` TCB & Off-Repo `EX-06` Seal

* **`4-Tier` Path Classifier (`tier_classifier.py`):** [`tier_classifier.py`](../scripts/_internal/win32_2pc_engine/tier_classifier.py) partitions staged files into `TIER_A`, `TIER_B` (`6` MCP proofs), `TIER_C` (kernel `scripts/`, `.agents/`, `nk_genome/configs/`, AST transitive closure hits under `TIER_ALL` grants), and immutable `TIER_REDLINE` (`.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, read-only Online mirror).
* **Isolated Hook Gate (`python -I -S -B -u`):** [`nk_hook_gate.py`](../scripts/nk_hook_gate.py) runs [`hooks.json`](../.agents/plugins/nk-gate/hooks.json) under Python `-I -S -B -u` with `<80ms` read-only fast-path on `NK_Hub/`, `L0` gate enforcement, `D4` confidentiality protection on `EX-06`/`~/.gemini/`, `TURBO_GIT_DENIED` on raw shell `git push`, and `600s` HMAC browser loopback sessions.
* **Sovereign MCP (`9` Tools) & `Win32 2PC`:** [`nk_sovereign_mcp.py`](../scripts/nk_sovereign_mcp.py) (`_VerifiedSourceLoader` RAM loading, `EX-06` `gov-seal-v1`) exposes `9` tools including RepoRole-aware `nk_git_push` with secret hygiene. [`win32_2pc_engine.py`](../scripts/win32_2pc_engine.py) guards promotion with `Win32NamedMutex`, Commit Train Seqlock CAS, and lock refreeze across [`oracle_lock.json`](../nk_tracking/oracle_lock.json), [`oracle_lock_holdout.json`](../nk_tracking/oracle_lock_holdout.json), and [`governance_lock.json`](../nk_tracking/governance_lock.json).

### 5.2 `L0` Routing Modes (`vibe_sprint_router.py`), `3-Lane` & Regimes `R0..R4`

| Mode / Lane / Regime | Workload | Execution Lane | Active Verification Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Questions, codebase inspection, RO audit | `<80ms` read-only access | `O(1)` Genome index, `ADR_NONE`, zero disk mutation |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Surgical edits `<= 250` LOC | `.staging/lanes/<lane_id>/` | `ast_guard_validator --quality-diff`, `--vibe-check`, `2PC` |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Targeted fixes or multi-file refactors | `NK-Builder-Agent` with lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, triple `SHA-256` locks |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Structured waves (`/swarm` or `/teamwork`) | `4` `Single-SSOT` Agents + lanes | `Pentad 4+1`, `Blind Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 5.3 `Single-SSOT` Sub-Agents (`GT-14`) & `5`-Node Dashboard

All `4` leaf sub-agents lock `enable_subagent_tools: false` and `enable_mcp_tools: false`; only `DOM-01` invokes `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Node / Domain | Skill Playbook | Native Sub-Agent | Flags (`GT-14`) | Core Responsibility |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](../.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | MCP Orchestrator | `2-Tier` routing, `3-Lane`, `R0..R4`, `Tensor-RSI` FSM, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](../.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](../.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, Kahn DAG, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](../.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](../.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Async Python, SQLite WAL, Next.js UI, Refactor, Forge in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](../.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `SAST L1..L3`, AppSec, DAST sandbox, `SBFL Ochiai`, Blind Panel |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](../.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](../.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` `CRV 6.0` Gates, `1:1` parity, `3` `SHA-256` locks & `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](../.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](../.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | `3-Tier` Genome, [`PATCH_NOTES.md`](../nk_genome/PATCH_NOTES.md), `Handoff V2`, `RRF` memory |

### 5.4 `scripts/` Inventory, `Grid-7` Certification (`995/995`) & `SSOT`

* **Inventory (`23` indexed scripts, `212` `.py` files under `scripts/` `<= 600` LOC top-level):** [`nk_registry_manifest.json`](../nk_genome/nk_registry_manifest.json) (`0` Tarjan cycles), covering [`adr_engine.py`](../scripts/adr_engine.py), [`ast_guard_validator.py`](../scripts/ast_guard_validator.py), [`builder_mutation_gate.py`](../scripts/builder_mutation_gate.py), [`dast_sandbox_runner.py`](../scripts/dast_sandbox_runner.py), [`nk_appsec_doctor.py`](../scripts/nk_appsec_doctor.py), [`nk_hook_gate.py`](../scripts/nk_hook_gate.py), [`nk_janitor.py`](../scripts/nk_janitor.py), [`nk_night_queue.py`](../scripts/nk_night_queue.py), [`nk_session_bootstrap.py`](../scripts/nk_session_bootstrap.py), [`nk_session_handoff.py`](../scripts/nk_session_handoff.py), [`nk_sovereign_mcp.py`](../scripts/nk_sovereign_mcp.py), [`nk_transcript_tools.py`](../scripts/nk_transcript_tools.py), [`platform_runner.py`](../scripts/platform_runner.py), [`quality_baseline_manager.py`](../scripts/quality_baseline_manager.py), [`rsi_convergence_engine.py`](../scripts/rsi_convergence_engine.py), [`rsi_loop.py`](../scripts/rsi_loop.py), [`tensor_rsi.py`](../scripts/tensor_rsi.py), [`vibe_sprint_router.py`](../scripts/vibe_sprint_router.py), [`win32_2pc_engine.py`](../scripts/win32_2pc_engine.py), `_boot.py`, `_hook_inline_helpers.py`, and `2` `L0` schemas.
* **`Grid-7` Schema `v4.3` Certification (`995/995` tests across `55` test files):** full isolated NVMe + coverage run in `42.25s` (`<= 120.0s` Win / `<= 60.0s` Linux), `92.46%` stmt, `86.22%` true branch, `90.64%` combined, `monkeypatch_density 0.4332 <= 0.45`, `0` unmapped scripts, `q_v2 = 100.0`, `g_hard = 1`, `ADR-0001..ADR-0044` in [`DECISIONS.md`](../DECISIONS.md), and single-run cross-OS CI (`ubuntu-latest` + `windows-latest`) in [ci.yml](../.github/workflows/ci.yml).
* **SSOT & Rules:** [`.agents/AGENTS.md`](../.agents/AGENTS.md), [win32_io_and_testing.md](../.agents/rules/win32_io_and_testing.md), [rsi_and_sovereign_cli.md](../.agents/rules/rsi_and_sovereign_cli.md), and `generation` (`1,200` tok) / `standard` (`350` tok) profiles in [`tensor_rsi_v3.json`](../nk_genome/configs/tensor_rsi/tensor_rsi_v3.json).

---
*NK Hub | Milestone `NK-HUB-1.1.3-CI-CROSS-OS-PARITY` | Core ABI `1.0.0-Generation` | `ADR-0001..ADR-0044`*
