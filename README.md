<div align="right">
<sub><strong>English</strong> · <a href="README.it.md">Italiano</a></sub>
</div>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/hero-light.svg">
    <img alt="NK Hub by Kronos &amp; Kairos: guardrails, isolated lanes, and independent verification for Google Antigravity 2.0" src="docs/assets/hero-dark.svg" width="100%">
  </picture>
</p>

<h3 align="center">Code-enforced guardrails and isolated staging for Google Antigravity 2.0, by Kronos &amp; Kairos.</h3>

<p align="center">
  <a href="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/erbaldo86/NK-Core/releases/latest"><img alt="Release v2.0.3" src="https://img.shields.io/badge/Release-v2.0.3-185862?style=flat-square"></a>
  <img alt="Core ABI 1.0.0-Generation" src="https://img.shields.io/badge/Core_ABI-1.0.0--Generation-13161B?style=flat-square">
  <a href="https://github.com/erbaldo86/NK-Core/actions/workflows/ci.yml"><img alt="Grid-7 1,208 Tests" src="https://img.shields.io/badge/Grid--7-1%2C208_Tests-22583F?style=flat-square"></a>
  <a href="nk_genome/configs/tensor_rsi/test_grid_manifest.json"><img alt="Contracts 98/98" src="https://img.shields.io/badge/Contracts-98%2F98-22583F?style=flat-square"></a>
  <a href="DECISIONS.md"><img alt="ADRs 58" src="https://img.shields.io/badge/ADRs-58-2F357F?style=flat-square"></a>
  <a href="LICENSE"><img alt="License MIT" src="https://img.shields.io/badge/License-MIT-4A545E?style=flat-square"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-8F4C19?style=flat-square">
</p>

| Start here | Where to go |
| :--- | :--- |
| **Install in 60s** | [60-Second Quick Start](#quick-start) · [Installation Guide (IT)](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) |
| **Day-to-Day Ops** | [Night-Shift Runbook (IT)](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) |
| **Architecture & Design** | [Library Map (IT)](nk_docs_and_setup/00_MAPPA_LIBRERIA_NK.md) · [DECISIONS.md](DECISIONS.md) · [Validator Charter (IT)](nk_genome/validator/CHARTER.md) |
| **Facts & Release History** | [Genome Index (IT)](nk_genome/00_GENOME_INDEX.md) · [Patch Notes (IT)](nk_genome/PATCH_NOTES.md) · [quality_baseline.json](nk_tracking/quality_baseline.json) |

Building a first prototype with an AI coding assistant is easy. Keeping the codebase intact ten sessions later is much harder: instructions fall out of context, hasty edits break working files, and tests get relaxed just to get a green run. **NK Hub** puts real checks inside Google Antigravity 2.0 so those rules are enforced by Python code before anything lands in production.

> [!NOTE]
> **Best fit:** Solo builders and engineers using Google Antigravity 2.0 who want repeatable safety checks without rebuilding hooks, lock manifests, and verification scripts inside every repository. If you enjoy assembling lightweight per-project tooling from scratch, plain Antigravity will feel simpler.

> [!TIP]
> **How to read this page:** Sections 1 to 3 cover the workflow, practical differences, and setup. Section 4 goes deep into the hook engine, cryptographic locks, independent audit pipeline, script inventory, and measured benchmarks.

---

<a id="l0-in-10-seconds"></a>
## 1. How a Request Flows Through `L0`

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/l0-terminal-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/l0-terminal-light.svg">
    <img alt="NK Hub L0 Conceptual Mirror walkthrough" src="docs/assets/l0-terminal-dark.svg" width="100%">
  </picture>
</p>

On disk, the engine stays completely separate from your active apps and read-only reference copies:

```text
<workspace>/
├── NK_Hub/           # Core engine, rules, gates, tests, and local memory
├── NK Proget/
│   ├── Locale/       # Your active apps (isolated .staging/lanes/ + 2PC)
│   └── Online/       # Read-only reference mirror (writes blocked by hook)
└── .agents/          # IDE discovery bridge (AGENTS, plugins, skills)
```

Before any file changes, the **`L0` router (`vibe_sprint_router.py`)** pauses and lays out a short plan:

1. **Cleanup.** It turns rough notes or voice-dictated prompts into a clear task scope.
2. **Conceptual Mirror.** You see the restated goal, risk level (`R0..R4`), target folder (`NK Proget/Locale/<App>`), and exact tools before anything writes to disk.
3. **Isolated staging.** Once you confirm, edits go into `.staging/lanes/<lane_id>/`. Your working source tree stays untouched while work is in progress.
4. **Independent checks and promotion.** Read-only checks verify real test execution, anti-mock limits, and path safety. Only then does an atomic swap move files into production and record the decision in `DECISIONS.md`.

When you come back tomorrow and ask for email delivery, the session picks up from the last verified state and existing architecture records.

---

<a id="why-nk-hub"></a>
## 2. What Changes Day to Day

| Without guardrails | With NK Hub `2.0.3` | What you actually get |
| :--- | :--- | :--- |
| You restate rules and pick agents every chat | **`L0` router + `5` on-demand workflows** | Consistent execution across sessions |
| Vague or spoken prompts trigger immediate edits | **Conceptual Mirror** before any disk write | Fewer false starts and throwaway diffs |
| Engine code, drafts, and apps share one folder | Separate `NK_Hub/`, `NK Proget/Locale/`, and `Online/` (RO) | Cleaner parallel projects |
| Draft edits overwrite healthy files right away | `.staging/lanes/` + **Win32 `2PC` Commit Train** | Working code remains safe until checks pass |
| The same chat grades its own patch and tests | **Independent `/validate` (`TAS v7`, read-only)** | Review free of author confirmation bias |
| Tests get heavily mocked just to pass quickly | **AST guards + `monkeypatch_density <= 0.45`** | Assertions exercise real behavior |
| Long sessions lose constraints and history | **`3-Tier` Genome + `ADR-0001..0058` + handoff capsules** | Context survives `/compact` and restarts |

**What landed in `2.0.x`:**

* **Faster local edits (`Write-Lite` Phase 2, `ADR-0050`).** Small doc and app tweaks move through fail-closed `TIER_A` limits (`<= 3` files / `<= 250` LOC on `NK_Hub`; `<= 8` files / `<= 600` LOC on `NK Proget/Locale/*`).
* **Independent read-only review (`/validate`, `TAS v7`).** A separate auditor session checks your diff without seeing writer rationale, filters false positives in a reproduction sandbox, and emits `SARIF 2.1.0`, metrics `M1..M7`, and a SHA-256 `fix_handoff.json`.
* Five on-demand workflows (`/swarm`, `/teamwork`, `/adr`, `/rsi`, `/validate`) stay dormant until a task calls for them.
* Overnight runs (`Night-Shift Queue`) execute queued `Mode A/B` jobs with a `STOP_QUEUE` kill-switch and morning reports, while `NK Janitor` drains orphaned temp files, consolidates capsules, and rotates logs.
* `NK_Cabina v4` adds opt-in filesystem boundary hardening (`ADR-0045`), and `opengrep v2.2.0` runs offline (`SEMGREP_SEND_METRICS=off`) in a dedicated module (`ADR-0051`) across `12/12` validated rules.

---

<a id="quick-start"></a>
## 3. Quick Start (About 60 Seconds)

You need **Python `3.11+`** (`3.12+` recommended) and **Google Antigravity 2.0**. Clone directly into `<workspace>/NK_Hub`:

```bash
git clone https://github.com/erbaldo86/NK-Core.git NK_Hub
cd NK_Hub
```

Run the installer for your platform:

**Windows (PowerShell):**
```powershell
.\nk_docs_and_setup\install.ps1
```

**Linux / macOS (Bash):**
```bash
bash ./nk_docs_and_setup/install.sh
```

The script installs [`requirements.txt`](nk_docs_and_setup/requirements.txt), enables the `generation` profile (keeping `standard` compatibility), generates local `EX-06` keys, syncs `../.agents/`, and runs smoke checks.

Open [`nk_docs_and_setup/Antigravity.code-workspace`](nk_docs_and_setup/Antigravity.code-workspace) in Google Antigravity 2.0 and type **`"avvia nk hub"`** (or **`"avvia generation"`**).

To verify everything from a terminal:

```bash
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```

Optional One-Click Release ZIPs live on **[GitHub Releases (latest)](https://github.com/erbaldo86/NK-Core/releases/latest)**. Check the [Installation Guide (IT)](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md) for PowerShell `ExecutionPolicy`, Drive FS warnings, and POSIX notes.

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
    <img alt="NK Hub architecture pipeline: hook gate, L0 router, execution lanes, read-only /validate, Win32 2PC, and locks" src="docs/assets/arch-dark.svg" width="100%">
  </picture>
</p>

### 4.1 Security & Integrity (`S-OMEGA v2.0`, `nk-gate`, `EX-06`, `Win32 2PC`)

Every change is classified before it runs or promotes. That keeps documentation edits fast while holding kernel scripts and lock manifests behind strict proofs:

* **Four-tier path classifier ([`tier_classifier.py`](scripts/_internal/win32_2pc_engine/tier_classifier.py)).**
  * `TIER_A`: allowlisted docs and tracking files.
  * `TIER_B`: application code and tests (`6` MCP proofs).
  * `TIER_C`: kernel `scripts/`, `.agents/`, `nk_genome/configs/`, and AST transitive closures of verifiers (`9` MCP proofs under `TIER_ALL` grants).
  * `TIER_REDLINE`: `.git/`, `oracle_holdout/`, `commit_train/`, `tensor_sessions/`, and `NK Proget/Online/` (always blocked).
* **Isolated hook engine (`-I -S -B -u`).** [`nk_hook_gate.py`](scripts/nk_hook_gate.py) runs [`hooks.json`](.agents/plugins/nk-gate/hooks.json) in isolated Python so `PYTHONPATH` and user-site packages cannot interfere. Read-only calls take a `<80ms` fast path. Write checks enforce the `L0` gate, confidentiality boundaries (`EX-06`, `oracle_holdout`, out-of-allowlist `~/.gemini/`), shell `git push` blocking (`TURBO_GIT_DENIED`), `git config -e/--edit` blocking, and `600s` HMAC browser loopback sessions.
* **Sovereign MCP (`9` tools).** [`nk_sovereign_mcp.py`](scripts/nk_sovereign_mcp.py) checks module hashes directly in memory (`_VerifiedSourceLoader`, zero `.pyc` trust) and verifies the off-repo `EX-06` `gov-seal-v1` seal. Tools exposed: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`, `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe`, and `nk_git_push` (role-aware with diff secret scanning and force-push protection).
* **Atomic promotion and three SHA-256 locks.** [`win32_2pc_engine.py`](scripts/win32_2pc_engine.py) serializes promotions with `Win32NamedMutex` and Commit Train `Seqlock` CAS (`expected_head_seq`). Affected locks re-freeze atomically across [`oracle_lock.json`](nk_tracking/oracle_lock.json) (`tests/**` only per `ADR-0043`), [`oracle_lock_holdout.json`](nk_tracking/oracle_lock_holdout.json), and [`governance_lock.json`](nk_tracking/governance_lock.json) (`gov-manifest-v2` + `EX-06` `gov-seal-v1`).

### 4.2 `L0` Routing, Regimes `R0..R4` & `Write-Lite` Phase 2

| Mode / Lane / Regime | Typical Work | Scope Limit | Active Gate |
| :--- | :--- | :--- | :--- |
| **`Mode D` / `DIRECT_RO` / `R0`** | Q&A, code reading, RO audits | `0` disk writes | `<80ms` fast path, `O(1)` Genome lookup, `ADR_NONE` |
| **`Mode C` / `FAST_LOCAL` / `R1`** | Small targeted edits | `<= 3` files / `<= 250` LOC (`NK_Hub`) · `<= 8` / `<= 600` LOC (`Locale/*`) | `TIER_A` allowlist, `--quality-diff`, `2PC` swap |
| **`Mode B` / `ORCHESTRATED` / `R2`** | Multi-file fixes or refactors | `NK-Builder-Agent` lease | `ADR_LITE`/`COUNCIL`, `SBFL Ochiai`, `3` SHA-256 locks |
| **`Mode A` / `ORCHESTRATED` / `R3..R4`** | Parallel waves (`/swarm`, `/teamwork`) | `4` `Single-SSOT` agents + lanes | `Pentad 4+1`, `Blind Panel (k >= 2)`, `Tensor-RSI v4`, `Commit Train` |

### 4.3 Independent `/validate` (`NK-Verify / TAS v7`)

When a single assistant reviews its own code, it tends to defend its own choices. `/validate` separates the roles completely (defined in [`nk_genome/validator/CHARTER.md` (IT)](nk_genome/validator/CHARTER.md) and powered by [`scripts/nk_verify_engine.py`](scripts/nk_verify_engine.py)):

* **Fresh, read-only context.** It runs in a clean session with zero access to the writer's reasoning and never edits source files or tests.
* **Model-neutral.** It always inherits whichever model you selected.
* **Anti-bias verification.** Diffs are sliced atomically and shuffled deterministically. An **Adversarial Disprover** checks known false-positive patterns in `memories.md` (dropping entries with `confidence >= 80`), and an **Executable Prover** reproduces findings inside an isolated `nk_sandbox_` with a strict import allowlist.
* **Seven tracked metrics (`M1..M7`).** `diff_coverage_pct` (`>= 85%`), `diff_mutation_kill_rate` (`>= 80%`), `blast_radius_risk` (`LOW..CRITICAL`), `sarif_verified_density` (`>= 0.80`), `executable_proof_rate`, `disprover_fp_rejection_rate`, and `calibration_f2_score` (`>= 0.80`).
* **Artifacts.** Writes `audit_sarif.json` (`SARIF 2.1.0`), `audit_report.md`, and SHA-256-digested `fix_handoff.json` under `nk_tracking/reports_and_briefs/audits/<audit_id>/`.

### 4.4 Agents, Skills & On-Demand Workflows

All `4` native sub-agents set `enable_subagent_tools: false` and `enable_mcp_tools: false`. Only the Hub orchestrator (`DOM-01`) can call `research`, `browser`, `image-generator`, and `nk-sovereign-mcp`.

| Node / Domain | Skill (`6`) | Sub-Agent (`4`) | Write Access | Responsibility |
| :---: | :--- | :--- | :---: | :--- |
| **Hub (`DOM-01`)** | [NK-Orchestrator](.agents/skills/NK-Orchestrator/SKILL.md) | `Orchestrator-Direct` | MCP Host | `L0` routing, `R0..R4`, `Tensor-RSI`, `TokenBroker` |
| **`[0]` (`DOM-02`)** | [NK-System-Architect](.agents/skills/NK-System-Architect/SKILL.md) | [NK-Specifier-Agent](.agents/plugins/nk-gate/agents/NK-Specifier-Agent.md) | `write: true` | Discovery, `SCAMPER`, `Pentad 4+1`, `8px/HSL`, `ADR` |
| **`[1]` (`DOM-03`)** | [NK-Python-Async-Builder](.agents/skills/NK-Python-Async-Builder/SKILL.md) | [NK-Builder-Agent](.agents/plugins/nk-gate/agents/NK-Builder-Agent.md) | `write: true` | Async Python, SQLite WAL, Next.js UI in `.staging/lanes/` |
| **`[2]` (`DOM-04`)** | [NK-Security-Auditor](.agents/skills/NK-Security-Auditor/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `SAST L1..L3`, AppSec, DAST sandbox, `SBFL Ochiai` |
| **`[3]` (`DOM-04`)** | [NK-Oracle-Evaluator](.agents/skills/NK-Oracle-Evaluator/SKILL.md) | [NK-RSI-Auditor](.agents/plugins/nk-gate/agents/NK-RSI-Auditor.md) | **`write: false`** | `6` `CRV 6.0` gates, Blind Panel, `3` locks & `EX-06` |
| **`[4]` (`DOM-05`)** | [NK-Scribe-Memory](.agents/skills/NK-Scribe-Memory/SKILL.md) | [NK-Scribe-Agent](.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md) | `write: true` | `3-Tier` Genome, [`PATCH_NOTES.md` (IT)](nk_genome/PATCH_NOTES.md), handoff capsules |

| Workflow | Scope | How it runs |
| :--- | :--- | :--- |
| **`/swarm`** | `NK_Hub` | Parallel lanes in `.staging/lanes/` (`workspace="inherit"`) + `2PC` |
| **`/teamwork`** | `NK Proget/Locale/*` | Isolated app branch (`workspace="branch"`) + `--external-app` |
| **`/adr`** | `DECISIONS.md` | MADR-Lite (`<= 250` words) + SHA-256 chain + AST invariants |
| **`/rsi`** | `scripts/rsi_loop.py` | Bounded self-improvement loop with strict gate check |
| **`/validate`** | Fresh RO session | `nk_verify_engine.py` (`TAS v7`, `M1..M7`, `SARIF 2.1.0`) |

### 4.5 Unattended Ops & Boundary Controls

* **`Night-Shift Queue` (`nk_night_queue.py`, `ADR-0042`).** Runs queued `Mode A/B` tasks overnight on `night/*` branches under `TIER_B_OVERNIGHT` grants, with a `STOP_QUEUE` kill-switch and untracked `MORNING_REPORT_*.md` summaries. See [NIGHT_SHIFT_RUNBOOK.md (IT)](nk_docs_and_setup/NIGHT_SHIFT_RUNBOOK.md).
* **`NK Janitor` (`nk_janitor.py`, `ADR-0043`).** Cleans orphaned temp files, consolidates `handoff_capsule.json`, rotates `session_anchor.jsonl`, and calls `cabina_sweep.py`.
* **`NK_Cabina v4` (`ADR-0045`).** Opt-in filesystem boundary hardening using `_CABINA_DATA_EXTS`, `18` blocked execution extensions, NTFS hardlink/junction guards, and a one-shot `L0` re-anchor nudge per epoch.
* **`opengrep v2.2.0` (`ADR-0051`).** Split out into `opengrep_runner.py` and `npm_audit_runner.py` (`appsec_engine.py` reduced from `923` to `709` LOC), validating `12/12` rules offline (`SEMGREP_SEND_METRICS=off`) with explicit 4-state verdicts (`PASS` / `UNVERIFIED` / `TOOL_MISSING` / `FAIL`).

### 4.6 Script Inventory (`24` Indexed) & Verified Benchmarks

<details>
<summary>Expand the 24 indexed scripts (nk_registry_manifest.json) and live v2.0.3 metrics</summary>

[`nk_registry_manifest.json`](nk_genome/nk_registry_manifest.json) tracks **`24` scripts** (`20` top-level facades, `_boot.py`, `_hook_inline_helpers.py`, and `2` `L0` schemas) backed by **`229` `.py` files** under `scripts/`. Import graphs stay acyclic (`0` Tarjan cycles), top-level facades stay `<= 600` LOC, and `_internal/` modules stay within `800` warn / `1,200` hard LOC (`ADR-0041`).

| Domain (`domain_id`) | Indexed Scripts (`24` Exact Keys) |
| :--- | :--- |
| **`DOM-01`** *(Gov & Routing, `10`)* | `adr_engine.py`, `nk_hook_gate.py`, `nk_night_queue.py`, `nk_session_bootstrap.py`, `nk_sovereign_mcp.py`, `tensor_rsi.py`, `vibe_sprint_router.py`, `win32_2pc_engine.py`, `schemas/nk_ipc_contracts.py`, `schemas/test_grid_contracts.py` |
| **`DOM-02`** *(Ideation & Arch)* | Uses `ast_guard_validator.py --repo-map`, `nk_session_bootstrap.py --scaffold-external`, and `--probe-env` |
| **`DOM-03`** *(Build & Heal, `4`)* | `builder_mutation_gate.py`, `platform_runner.py`, `_boot.py`, `_hook_inline_helpers.py` |
| **`DOM-04`** *(Audit, DAST & Verify, `7`)* | `ast_guard_validator.py`, `dast_sandbox_runner.py`, `nk_appsec_doctor.py`, `nk_transcript_tools.py`, `nk_verify_engine.py`, `rsi_convergence_engine.py`, `rsi_loop.py` |
| **`DOM-05`** *(Memory & Release, `3`)* | `nk_janitor.py`, `nk_session_handoff.py`, `quality_baseline_manager.py` |

**Verified `v2.0.3` Metrics (Schema `v4.3`):**

| Metric | Live Value | Threshold / Budget |
| :--- | :--- | :--- |
| **Grid-7 Suite** | **`1,208/1,208` green** (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) | `0` failed, `0` skipped |
| **Contracts & Test Files** | **`98/98`** (`C-001..C-098`) · `57` target files (`62` `.py` in `tests/`) | `100%` contract parity |
| **Statement / Branch / Combined Coverage** | **`92.63%`** / **`86.72%`** / **`90.91%`** | QBM floors `>= 92.46%` / `>= 86.22%` / `>= 90.64%` |
| **Local NVMe Full-Grid + Coverage** | **`41.06s`** | `<= 60.0s` local ratchet |
| **Cross-OS CI Single-Run Coverage** | `ubuntu-latest` (`~48s` AWS / `79s` Azure) · `windows-latest` (`~80–86s`) | `<= 110.0s` Ubuntu · `<= 120.0s` Windows |
| **`monkeypatch_density`** | **`0.4332`** recorded baseline | `<= 0.45` |
| **Tarjan Import Cycles & Module Caps** | **`0` cycles** · `229` `.py` under `scripts/` | Top-level `<= 600` · `_internal/` `800` warn / `1,200` hard |
| **ADR Hash-Chain** | **`58` ADRs** (`ADR-0001..ADR-0058`) | `adr_engine.py --verify --check-invariants` |

</details>

---

<a id="scope-and-trade-offs"></a>
## 5. Limits & Trade-Offs

* **IDE and runtime lock-in.** NK Hub targets **Google Antigravity 2.0** and **Python `3.11+`**. It is tied to Antigravity's hook and plugin model rather than trying to be a generic CLI wrapper.
* **Local disk required.** Use local NTFS or POSIX folders. Avoid running raw `pytest` on cloud-synced Drive FS (`G:\`); always go through `platform_runner.py --pytest-isolated`, which clones onto local `%TEMP%`/NVMe first.
* **Extra ceremony for small scripts.** Fail-closed hooks, `EX-06` seals, and `2PC` swaps pay off on long-running apps. For a quick throwaway script, a plain chat is faster.
* **Single-developer workspace.** Everything assumes one local developer managing their own projects, without multi-tenant auth or team RBAC servers.

---

<a id="roadmap-and-governance"></a>
## 6. Roadmap, Contributing, Security & License

**Roadmap:**
- [x] `v2.0.0` — Unified refactor: `Night-Shift Queue`, `NK Janitor`, single-run CI coverage, `oracle_lock.json` scoped to `tests/**`
- [x] `v2.0.1`–`v2.0.2` — `NK_Cabina` L0 re-anchor nudge and boundary hardening
- [x] `v2.0.3` — Hardening (`write_gate_targets.py` split, `opengrep v2.2.0` runner, POSIX `EX-06` parity, `LICENSE`/`docs` mirror fix), updated dark/light SVG visuals, and bilingual docs (`1,208` tests, `98/98` contracts, `58` ADRs)
- [ ] `v2.1` — Expanded `TAS v7` calibration fixtures and additional `NK Proget/Locale/*` templates
- [ ] `v2.2` — Automated dashboard telemetry export for `Night-Shift` morning summaries

**Links:**
* [CONTRIBUTING.md](CONTRIBUTING.md)
* [SECURITY.md](SECURITY.md)
* [DECISIONS.md](DECISIONS.md) (`ADR-0001..ADR-0058`)
* [nk_genome/PATCH_NOTES.md (IT)](nk_genome/PATCH_NOTES.md)
* [.github/workflows/ci.yml](.github/workflows/ci.yml)
* [MIT License](LICENSE)

---
<p align="center"><sub>NK Hub <code>v2.0.3</code> · by Kronos &amp; Kairos · Core ABI <code>1.0.0-Generation</code> · <code>ADR-0001..ADR-0058</code></sub></p>
