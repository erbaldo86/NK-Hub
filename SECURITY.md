# Security Policy

NK Hub (`v2.0.3` / `Core ABI 1.0.0-Generation`) treats execution guardrails, hook isolation, and cryptographic lock verification as part of its **Trusted Computing Base (TCB)**.

## Supported Versions

| Version | ABI | Status |
| :--- | :--- | :--- |
| `2.0.3` | `1.0.0-Generation` | Supported (active security fixes) |
| `< 2.0.3` | Legacy / earlier | Unsupported |

## Trust Boundary & 4-Tier Classifier

Every mutation is classified before execution or promotion:

- **`TIER_A` (Low Risk):** Documentation (`README.md`, `nk_docs_and_setup/`, `docs/`), localized `NK Proget/Locale/` app edits, and non-sensitive tracking reports.
- **`TIER_B` (Standard Logic):** Runtime modules, tests, skills, `nk_genome/` updates, and append-only non-TCB `DECISIONS.md` entries verified through Grid-7, AST guards, and `6` MCP proofs.
- **`TIER_C` (Governance & TCB):** `scripts/` kernel facades (including `nk_hook_gate.py`, `win32_2pc_engine.py`, `nk_sovereign_mcp.py`), `.agents/plugins/nk-gate/`, `.agents/rules/`, `nk_genome/configs/`, `nk_genome/validator/`, `nk_tracking/reports_and_briefs/audits/` (`fix_handoff.json`), and AST transitive verifier closures (`9` MCP proofs under `TIER_ALL` grants).
- **`TIER_REDLINE` (Immutable Boundary):** `.git/`, `nk_tracking/oracle_holdout/`, `tests/holdout/`, `NK Proget/Online/`, `nk_tracking/commit_train/`, `nk_tracking/tensor_sessions/`, and the `7` protected lock/canary basenames (`oracle_lock.json`, `oracle_lock_holdout.json`, `governance_lock.json`, `tensor_rsi_lock.json`, `tests_holdout_lock.json`, `active.json`, `canary_v1.json`). Blocked from autonomous promotion.

## Core Security Controls

- **Isolated Hook Engine (`nk-gate`):** Runs via `python -I -S -B -u` (`scripts/nk_hook_gate.py`) to prevent `PYTHONPATH`, user-site, or `.pyc` tampering during tool interception.
- **In-Memory Verified Loading (`_VerifiedSourceLoader`):** Loads security-critical modules directly from integrity-checked source bytes in RAM rather than trusting mutable bytecode caches.
- **Off-Repo Seal (`EX-06 gov-seal-v1`):** Externalized governance sealing protects lock verification against in-repo tampering.
- **Three SHA-256 Locks (under `nk_tracking/`):**
  - `oracle_lock.json` — scoped to `tests/**` to detect silent test tampering.
  - `oracle_lock_holdout.json` — protects holdout evaluation integrity.
  - `governance_lock.json` — anchors core governance, rules, and TCB artifacts.
- **Read-Only Mirror Enforcement:** `NK Proget/Online/` is strictly read-only. Active development is restricted to `NK Proget/Locale/<Project>/` and isolated staging lanes (`.staging/lanes/<lane_id>/`).
- **Loopback Browser Sandbox:** `scripts/_internal/nk_hook_gate/browser_loopback_state.py` issues HMAC-authenticated loopback session tokens with a `600s` TTL, while `scripts/dast_sandbox_runner.py` enforces `127.0.0.1:<port>` pinning and triple-lock opt-in.
- **AppSec Scanning (`opengrep v2.2.0`):** Static analysis and clean-room `/validate` (TAS v7: `M1..M7`) emit SARIF 2.1.0 findings via `scripts/nk_appsec_doctor.py` and the RO Validator charter ([CHARTER.md](nk_genome/validator/CHARTER.md)).

## Reporting a Vulnerability

Please **do not** open public issues for security vulnerabilities.

Report privately via **GitHub Security Advisories**:
- [https://github.com/erbaldo86/NK-Core/security/advisories/new](https://github.com/erbaldo86/NK-Core/security/advisories/new)

Include in your report:
1. Affected component, script, or lock boundary (e.g., `nk-gate`, `2PC`, sandbox, lock check).
2. Clear reproduction steps or a minimal proof of concept.
3. Expected security invariant vs. observed behavior.
4. Impact assessment (e.g., boundary bypass, lock tampering, secret exposure).

## Response Expectations

- **Initial acknowledgment:** Within `72` hours.
- **Triage & severity classification:** Mapped to `TIER_A..TIER_REDLINE` once reproduced.
- **Remediation:** Developed in an isolated staging lane, verified via Grid-7 + clean-room `/validate`, and documented in [DECISIONS.md](DECISIONS.md) when invariants change.
- **Disclosure:** Coordinated after a fix is promoted and SHA-256 locks are re-frozen.
