<div align="right">
<sub>🌐 <strong>English</strong> · <a href="README.it.md">Italiano</a></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg">
    <img alt="NK Hub — Guardrails enforced by code for Google Antigravity 2.0" src="docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

<h3 align="center">Guardrails enforced by code, not polite prompt suggestions.</h3>

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Hub/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-2563eb"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-0d9488">
  <a href="https://github.com/erbaldo86/NK-Hub/actions/workflows/ci.yml"><img alt="Grid-7 1,208/1,208 PASS" src="https://img.shields.io/badge/Grid--7-1%2C208%2F1%2C208_PASS-16a34a"></a>
  <a href="nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-059669"></a>
  <a href="DECISIONS.md"><img alt="ADRs 57" src="https://img.shields.io/badge/ADRs-57-4f46e5"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-eab308">
</p>

| Start here | Destination |
| :--- | :--- |
| **Start in 60s** *(Tutorial)* | [Installation Guide (IT)](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) · [60-Second Quick Start](#quick-start) |
| **Operate & Contribute** *(How-To)* | [Night-Shift Runbook (IT)](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) |
| **Understand Architecture** *(Explanation)* | [Library Map (IT)](nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [DECISIONS.md](DECISIONS.md) · [Validator Charter (IT)](nk_genome/validator/CHARTER.md) |
| **Verify Facts & History** *(Reference)* | [Genome Index (IT)](nk_genome/00_GENOME_INDEX.md) · [Patch Notes (IT)](nk_genome/PATCH_NOTES.md) · [quality_baseline.json](nk_tracking/quality_baseline.json) |

Getting a first script or web page running with an AI assistant feels effortless. Problems arrive a few sessions later: rules drift out of context, edits overwrite healthy files, and tests get softened just to wrap up a long task. **NK Hub** wraps Google Antigravity 2.0 in an upfront routing gate (**`L0`**), isolated staging lanes, isolated Python `-I -S -B -u` security hooks, atomic `2PC` promotion, and independent read-only verification.

> [!NOTE]
> **Who it is for:** NK Hub is built for developers and builders who want predictable engineering rigor inside Antigravity without hand-assembling custom hooks, lock manifests, and verification pipelines for every repo. Veterans who prefer crafting bespoke per-repo tooling from scratch do not need an opinionated sovereign hub.

> [!TIP]
> **Two-track reading:** Sections 1–3 walk through **`L0`**, real-world outcomes, and 60-second setup in plain language. Section 4 dives into cryptographic locks, routing regimes, clean-room `/validate`, `24` indexed scripts, and live benchmarks.

---

<a id="l0-in-10-seconds"></a>
## 1. See `L0` in 10 Seconds

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/l0-terminal-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/l0-terminal-light.svg">
    <img alt="NK Hub L0 Conceptual Mirror and routing terminal walkthrough" src="docs/assets/l0-terminal-dark.svg" width="100%">
  </picture>
</p>

On disk, NK Hub isolates its own engine from your applications and protected mirrors:

```text
<workspace>/
├── NK_Hub/           # Engine, rules, gates, tests, and local memory
├── NK Proget/
│   ├── Locale/       # Your active apps (isolated .staging/lanes/ + 2PC)
│   └── Online/       # Read-only reference mirror (write-blocked)
└── .agents/          # Zero-discovery bridge (AGENTS, plugins, skills)
```

Every request passes through **`L0` (`vibe_sprint_router.py`) before a single file changes**:

1. **Intent cleanup:** Turns rough typing or dictated voice prompts into a concrete scope.
2. **Conceptual Mirror:** States the restated goal, risk regime (`R0..R4`), target folder (`NK Proget/Locale/<App>`), and exact tools before touching disk.
3. **Isolated execution:** After your confirmation, work lands inside `.staging/lanes/<lane_id>/` instead of overwriting healthy source files.
4. **Verified promotion:** Read-only checks confirm real test execution, anti-Goodhart rules, and path safety before atomic promotion and decision logging (`DECISIONS.md`).

Next session, asking *"add email delivery"* resumes from verified state instead of re-explaining your rules.

---

<a id="why-nk-hub"></a>
## 2. Why NK Hub `2.0.3`

| Unprotected AI Assistant | NK Hub `2.0.3` | Concrete Outcome |
| :--- | :--- | :--- |
| You repeat rules and pick agents every chat | **`L0` routing + `5` on-demand workflows** | Consistent execution without manual prompt wiring |
| Rushes straight into vague or spoken prompts | Upfront **Conceptual Mirror** before disk writes | Zero wasted churn in the wrong direction |
| Engine scripts, drafts, and apps tangle together | Split across `NK_Hub/`, `NK Proget/Locale/`, `Online/` (RO) | Clean separation across parallel projects |
| Edits land directly on working source files | `.staging/lanes/` + **Win32 `2PC` Commit Train** | Healthy code stays intact until checks pass |
| Same chat grades its own code and tests | **Clean-room `/validate` (`TAS v7`, 100% RO)** | Independent proof, zero author confirmation bias |
| Tests softened or mocked to hit green fast | **AST guards + `monkeypatch_density <= 0.45`** | Real assertions verified before release |
| Long sessions lose constraints and decisions | **`3-Tier` Genome + `ADR-0001..0057` + handoff capsules** | Durable continuity across `/compact` and days |

**Flagship `2.0.x` Highlights:**
* **`Write-Lite` Phase 1/2 (`ADR-0050`):** Low-friction local iteration with strict fail-closed `TIER_A` allowlists (`<= 3` files / `<= 250` LOC on `NK_Hub`; `<= 8` files / `<= 600` LOC on `NK Proget/Locale/*`).
* **Clean-Room `/validate` (`TAS v7`):** Model-neutral, 100% read-only post-write auditor producing `SARIF 2.1.0`, `M1..M7` metrics, Adversarial Disprover, sandboxed Executable Prover, and SHA-256 `fix_handoff.json`.
* **`5` On-Demand Workflows:** `/swarm`, `/teamwork`, `/adr`, `/rsi`, and `/validate` — invoked only when needed.
* **Autonomous Ops:** **`Night-Shift Queue`** (`Mode A/B`, `STOP_QUEUE`, `Morning Report`) and **`NK Janitor`** (3-stage hygiene + capsule consolidation).
* **Boundary & AppSec Hardening:** **`NK_Cabina v3.0`** opt-in isolation (`ADR-0045` + forensic hardening) and **`opengrep v2.2.0`** split runner (`12/12` rules cleanly validated, telemetry disabled via `SEMGREP_SEND_METRICS=off`).

---

<a id="quick-start"></a>
## 3. 60-Second Quick Start

Clone directly into `<workspace>/NK_Hub` (Python `3.11+`, `3.12+` recommended, Google Antigravity 2.0):

```bash
git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
cd NK_Hub
```

Run the installer for your OS:

**Windows (PowerShell):**
```powershell
.\nk_docs_and_setup\install.ps1
```

**Linux / macOS (Bash):**
```bash
bash ./nk_docs_and_setup/install.sh
```

*(Installs [`requirements.txt`](nk_docs_and_setup/requirements.txt), activates `generation` while preserving `standard` compatibility, provisions local `EX-06` keys, syncs `../.agents/`, and runs integrity smoke checks.)*

Open [`nk_docs_and_setup/Antigravity.code-workspace`](nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 and type **`"avvia nk hub"`** (or **`"avvia generation"`**).

**Verify your install:**

```bash
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```

*Prefer a packaged archive?* Grab the optional One-Click Release ZIP from **[GitHub Releases (latest)](https://github.com/erbaldo86/NK-Hub/releases/latest)** — no raw branch binaries required. See the full [Installation Guide (IT)](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) for `ExecutionPolicy`, Drive FS warnings, and POSIX notes.

<details>
<summary>All 16 launch triggers and 3 shorthand aliases</summary>

* **Generation (`8`):** `"avvia generation"`, `"avvia nk generation"`, `"avvia nk hub generation"`, `"avvia ambiente generation"`, `"start generation"`, `"start nk generation"`, `"attiva generation"`, `"attiva ambiente generation"`.
* **Legacy (`8`):** `"avvia ambiente nk"`, `"avvia nk hub"`, `"avvia nk"`, `"avvia hub"`, `"start nk"`, `"start hub"`, `"attiva nk"`, `"attiva ambiente nk"`.
* **Shorthand aliases (`3`):** `nk hub`, `nk_hub`, `nkab`.

</details>

---

<a id="technical-deep-dive"></a>
## 4. Technical Deep-Dive

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/arch-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/arch-light.svg">
    <img alt="NK Hub architecture: hook gate, L0 router, Single-SSOT agents, 2PC Commit Train, and locks" src="docs/assets/arch-dark.svg" width="100%">
  </picture>
</p>

### 4.1 Security & Integrity (`S-OMEGA v2.0`, `nk-gate`, `EX-06`, `Win32 2PC`)

* **`4-Tier` Classifier ([`tier_classifier.py`](scripts/_internal/win32_2pc_engine/tier_classifier.py)):** Routes staged paths into `TIER_A` (allowlisted docs/tracking), `TIER_B` (code/tests, `6` MCP proofs), `TIER_C` (kernel `scripts/`, `.agents/`, `nk_genome/configs/`, AST transitive closure of verifiers, `9` MCP proofs under `TIER_ALL` grants), and blocked `TIER_REDLINE` (`.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, `NK Proget/Online/`).
* **Isolated Hook Engine (`-I -S -B -u`):** [`nk_hook_gate.py`](scripts/nk_hook_gate.py) runs [`hooks.json`](.agents/plugins/nk-gate/hooks.json) in isolated Python with `<80ms` read-only fast-path, `Mode D` Q&A pre-checks, `L0` gate enforcement, `D4` confidentiality blocks (`EX-06`, `oracle_holdout`, out-of-allowlist `~/.gemini/`), `TURBO_GIT_DENIED` on raw shell `git push`, `git config -e/--edit` blocking (`O6`), and `600s` HMAC browser loopback sessions.
* **Sovereign MCP (`9` Tools) & `_VerifiedSourceLoader`:** [`nk_sovereign_mcp.py`](scripts/nk_sovereign_mcp.py) verifies module hashes in RAM (anti-TOCTOU, zero `.pyc`) and validates the off-repo `EX-06` `gov-seal-v1` seal. Exposed tools: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe`, and `nk_git_push` (RepoRole-aware, diff secret scanning, force-push guard).
* **Commit Train CAS & `3` SHA-256 Locks:** [`win32_2pc_engine.py`](scripts/win32_2pc_engine.py) uses `Win32NamedMutex` and Commit Train `Seqlock` CAS (`expected_head_seq`) with atomic `lock_refreeze` across [`oracle_lock.json`](nk_tracking/oracle_lock.json) (strictly scoped to `tests/**` per `ADR-0043`), [`oracle_lock_holdout.json`](nk_tracking/oracle_lock_holdout.json), and [`governance_lock.json`](nk_tracking/governance_lock.json) (`gov-manifest-v2` + off-repo `EX-06` `gov-seal-v1`).

### 4.2 `L0` Routing, Regimes `R0..R4` & `Write-Lite` Phase 2

| Mode / Lane / Regime | Workload | Scope Limit | Active Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Q&A, inspection, RO audit | `0` disk mutations | `<80ms` RO fast-path, `O(1)` Genome lookup, `ADR_NONE` |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Surgical edits | `<= 3` files / `<= 250` LOC (`NK_Hub`) · `<= 8` / `<= 600` LOC (`Locale/*`) | Fail-closed `TIER_A` allowlist, `--quality-diff`, `2PC` swap |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Multi-file fixes / refactors | `NK-Builder-Agent` lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, `3` SHA-256 locks |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Structured waves (`/swarm`, `/teamwork`) | `4` `Single-SSOT` agents + lanes | `Pentad 4+1`, `Blind Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 4.3 Clean-Room `/validate` (`NK-Verify / TAS v7`)

Defined in [`nk_genome/validator/CHARTER.md` (IT)](nk_genome/validator/CHARTER.md) and powered by [`scripts/nk_verify_engine.py`](scripts/nk_verify_engine.py):

* **Zero writer history & 100% RO:** Runs in a fresh chat with no knowledge of writer justifications and never alters production code or tests.
* **Model-neutral:** Always inherits whichever model the user selected for the session.
* **Anti-bias & proof pipeline:** Atomic diff slicing, deterministic diff shuffling, **Adversarial Disprover** (consults `memories.md`, drops FPs with `confidence >= 80`), and **Executable Prover** (`nk_sandbox_` isolated reproduction with strict import allowlist).
* **`7` Metrics (`M1..M7`):** `diff_coverage_pct` (`>= 85%`), `diff_mutation_kill_rate` (`>= 80%`), `blast_radius_risk` (`LOW..CRITICAL`), `sarif_verified_density` (`>= 0.80`), `executable_proof_rate`, `disprover_fp_rejection_rate`, and `calibration_f2_score` (Recall/Precision/F2 `>= 0.80`).
* **Canonical output:** `audit_sarif.json` (`SARIF 2.1.0`), `audit_report.md`, and SHA-256-digested `fix_handoff.json` under `nk_tracking/reports_and_briefs/audits/<audit_id>/`.

### 4.4 `Single-SSOT` Agents, Skills & `5` Workflows

All `4` native leaf sub-agents lock `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only `DOM-01` invokes `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Node / Domain | Canonical Skill (`6`) | Native Sub-Agent (`4`) | Write Access | Core Role |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | MCP Host | `L0` routing, `R0..R4`, `Tensor-RSI`, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Async Python, SQLite WAL, Next.js UI in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `SAST L1..L3`, AppSec, DAST sandbox, `SBFL Ochiai` |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` `CRV 6.0` gates, Blind Panel, `3` locks & `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | `3-Tier` Genome, [`PATCH_NOTES.md` (IT)](nk_genome/PATCH_NOTES.md), handoff capsules |

| Workflow | Scope | Key Mechanism |
| :--- | :--- | :--- |
| **`/swarm`** | `NK_Hub` only | Parallel lanes in `.staging/lanes/` (`workspace="inherit"`) + `2PC` |
| **`/teamwork`** | `NK Proget/Locale/*` | Isolated app branch (`workspace="branch"`) + `--external-app` |
| **`/adr`** | `DECISIONS.md` | MADR-Lite (`<= 250` words) + SHA-256 chain + AST invariants |
| **`/rsi`** | `scripts/rsi_loop.py` | Bounded self-improvement loop with strict gate check |
| **`/validate`** | Clean-room RO chat | `nk_verify_engine.py` (`TAS v7`, `M1..M7`, `SARIF 2.1.0`) |

### 4.5 Autonomous Ops & Control Plane

* **`Night-Shift Queue` (`nk_night_queue.py`, `ADR-0042`):** Overnight `Mode A/B` job execution on dedicated `night/*` branches with `TIER_B_OVERNIGHT` grants, `STOP_QUEUE` kill-switch, and untracked `MORNING_REPORT_*.md`. See [NIGHT_SHIFT_RUNBOOK.md (IT)](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md).
* **`NK Janitor` (`nk_janitor.py`, `ADR-0043`):** 3-stage workspace hygiene covering orphaned temp drain, `handoff_capsule.json` consolidation, `session_anchor.jsonl` rotation, and `cabina_sweep.py`.
* **`NK_Cabina v3.0` (`ADR-0045`):** Opt-in boundary hardening with `_CABINA_DATA_EXTS` allowlist, `18` blocked execution extensions, NTFS hardlink/junction guards, and `1-shot/epoch` L0 re-anchor nudge.
* **`opengrep v2.2.0` Split (`ADR-0051`):** Extracted `opengrep_runner.py` and `npm_audit_runner.py` out of `appsec_engine.py` (`923 -> 709` LOC), running `12/12` rules cleanly with `SEMGREP_SEND_METRICS=off` and honest 4-state verdicts (`PASS` / `UNVERIFIED` / `TOOL_MISSING` / `FAIL`).

### 4.6 Full `24`-Script Inventory & Live Benchmarks

<details>
<summary>Expand exact 24 indexed scripts (nk_registry_manifest.json) and live HEAD fe9bf9d metrics</summary>

[`nk_registry_manifest.json`](nk_genome/nk_registry_manifest.json) indexes **`24` scripts** (`20` top-level CLI/engine facades + `_boot.py` + `_hook_inline_helpers.py` + `2` `L0` schemas) backed by **`229` total `.py` files** under `scripts/` (`0` Tarjan import-time cycles, top-level facades `<= 600` LOC, `_internal/` cap `800` warn / `1,200` hard LOC per `ADR-0041`):

| Domain (`domain_id`) | Indexed Scripts (`24` Exact Keys) |
| :--- | :--- |
| **`DOM-01`** *(Gov & Routing, `10`)* | `adr_engine.py`, `nk_hook_gate.py`, `nk_night_queue.py`, `nk_session_bootstrap.py`, `nk_sovereign_mcp.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py` |
| **`DOM-02`** *(Ideation & Arch)* | Uses `ast_guard_validator.py --repo-map`, `nk_session_bootstrap.py --scaffold-external`, and `--probe-env` |
| **`DOM-03`** *(Build & Heal, `4`)* | `builder_mutation_gate.py`, `platform_runner.py`, `_boot.py`, `_hook_inline_helpers.py` |
| **`DOM-04`** *(Audit, DAST & Verify, `7`)* | `ast_guard_validator.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_transcript_tools.py`, `nk_verify_engine.py`, `rsi_convergence_engine.py`, `rsi_loop.py` |
| **`DOM-05`** *(Memory & Release, `3`)* | `nk_janitor.py`, `nk_session_handoff.py`, `quality_baseline_manager.py` |

**Live Verified Metrics — HEAD `fe9bf9d` (Dec 21, 2026) · `NK-HUB-2.0.3-Hardening-And-Opt-Tail` (+ `NK-HUB-CI-FIX-R8`):**

| Metric | Live Value | Threshold / Budget |
| :--- | :--- | :--- |
| **Grid-7 Suite (`Schema v4.3`)** | **`1,208/1,208 PASS`** (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) | `0` failed, `0` skipped |
| **Contracts & Test Files** | **`98/98`** (`C-001..C-098`) · `57` target files (`62` `.py` in `tests/`) | `100%` contract parity |
| **Statement / Branch / Combined Coverage** | **`92.63%`** / **`86.72%`** / **`90.91%`** | QBM floors `>= 92.46%` / `>= 86.22%` / `>= 90.64%` |
| **Local NVMe Full-Grid + Coverage** | **`41.06s`** | `<= 60.0s` local ratchet |
| **Cross-OS CI Single-Run Coverage** | `ubuntu-latest` (`~48s` AWS / `79s` Azure) · `windows-latest` (`~80–86s`) | `<= 110.0s` Ubuntu · `<= 120.0s` Windows |
| **`monkeypatch_density`** | **`0.4332`** recorded baseline | `<= 0.45` |
| **Tarjan Import Cycles & Module Caps** | **`0` cycles** · `229` `.py` under `scripts/` | Top-level `<= 600` · `_internal/` `800` warn / `1,200` hard |
| **ADR Hash-Chain** | **`57` ADRs** (`ADR-0001..ADR-0057`, with `ADR-0057` appended in this promotion) | `adr_engine.py --verify --check-invariants` |

</details>

---

<a id="scope-and-trade-offs"></a>
## 5. Scope, Trade-Offs & Non-Goals

Being transparent about what NK Hub is *not*:

* **Host & runtime:** Built specifically for **Google Antigravity 2.0** with **Python `3.11+`**. It is not a host-agnostic CLI agent framework.
* **Local filesystem requirement:** Designed for local NTFS/POSIX workspaces. **Never run raw `pytest` on cloud-synced Drive FS (`G:\`)** — always use `platform_runner.py --pytest-isolated`, which clones safely onto local `%TEMP%`/NVMe.
* **Security overhead vs. ad-hoc prototyping:** Fail-closed hooks, `EX-06` seals, and `2PC` promotion add deliberate ceremony compared to firing raw shell commands. For throwaway one-file scripts, plain chat is faster.
* **Single-user sovereign workspace:** Built for one developer's local machine and projects — not multi-tenant SaaS orchestration or team RBAC servers.

---

<a id="roadmap-and-governance"></a>
## 6. Roadmap, Contributing, Security & License

**Roadmap:**
- [x] `v2.0.0` — Unified Refactor: `Night-Shift Queue`, `NK Janitor`, single-run CI coverage, `oracle_lock.json` scoped to `tests/**`
- [x] `v2.0.1`–`v2.0.2` — `NK_Cabina` L0 re-anchor nudge & forensic boundary hardening
- [x] `v2.0.3` — Optional tail `O1..O9` hardening, `write_gate_targets.py` split, `opengrep v2.2.0` runner, POSIX `EX-06` CI parity (`1,208/1,208 PASS`, `98/98` contracts)
- [ ] `v2.1` — Expanded `TAS v7` calibration fixtures and multi-language `NK Proget/Locale/*` templates
- [ ] `v2.2` — Automated dashboard telemetry export for `Night-Shift` morning summaries

**Community & Governance:**
* **Contributing:** [CONTRIBUTING.md](CONTRIBUTING.md)
* **Security Policy & Disclosure:** [SECURITY.md](SECURITY.md)
* **Architecture Decisions:** [DECISIONS.md](DECISIONS.md) (`ADR-0001..ADR-0057`)
* **Release History:** [nk_genome/PATCH_NOTES.md (IT)](nk_genome/PATCH_NOTES.md)
* **CI Workflow:** [.github/workflows/ci.yml](.github/workflows/ci.yml)
* **License:** Released under the [MIT License](LICENSE).

---
<p align="center"><sub>NK Hub <code>v2.0.3</code> · Milestone <code>NK-HUB-2.0.3-Hardening-And-Opt-Tail</code> (+ <code>NK-HUB-CI-FIX-R8</code>) · Core ABI <code>1.0.0-Generation</code> · <code>ADR-0001..ADR-0057</code></sub></p>
