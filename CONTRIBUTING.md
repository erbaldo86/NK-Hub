# Contributing to NK Hub

Thank you for contributing to **NK Hub (`v2.0.3` / `Core ABI 1.0.0-Generation`)**.
All changes go through deterministic verification, isolated staging, and atomic promotion.

## Prerequisites

- **Python `3.11+`** (standard library + dependencies in `nk_docs_and_setup/requirements.txt`)
- **Google Antigravity 2.0** (recommended IDE environment for hooks, skills, and sub-agents)
- **Git** and **Windows PowerShell 5.1+** (primary reference target) or POSIX shell

## Local Setup

1. Clone the repository and run the installer for your OS:
   - Windows: `.\nk_docs_and_setup\install.ps1`
   - Linux/macOS: `./nk_docs_and_setup/install.sh`
2. Verify your environment before editing anything:
   ```bash
   python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
   ```
3. For full setup details, see [GUIDA_INSTALLAZIONE.md](nk_docs_and_setup/GUIDA_INSTALLAZIONE.md).

## Isolated Staging Rule (No Direct Production Edits)

Never edit production files under `scripts/`, `tests/`, `.agents/`, or `nk_genome/` directly while iterating on a multi-file change.

1. Stage edits strictly inside `.staging/lanes/<lane_id>/` (mirroring the target relative paths).
2. Keep `Write-Lite` Phase 2 changes focused:
   - `NK_Hub`: `<= 3` files and `<= 250` LOC per fast lane.
   - `NK Proget/Locale/*`: `<= 8` files and `<= 600` LOC per fast lane.
3. Promote verified lanes exclusively via `scripts/win32_2pc_engine.py` (Win32 2PC atomic swap with SHA-256 lock verification).
4. Record architectural changes in [DECISIONS.md](DECISIONS.md) using `scripts/adr_engine.py`.

## Mandatory Verification Commands

Run these checks before opening a PR or promoting a lane:

```bash
# 1. Isolated Grid-7 test suite (Schema v4.3: 1,208 tests, 98 contracts)
python -B -u scripts/platform_runner.py --pytest-isolated

# 2. AST structural guards & test anti-mock audit
python -B -u scripts/ast_guard_validator.py --target all --audit-tests

# 3. ADR chain integrity & invariants
python -B -u scripts/adr_engine.py --verify --check-invariants

# 4. Convergence & ecosystem gate
python -B -u scripts/rsi_loop.py --check-gate --strict --with-ecosystem
```

## Clean-Room `/validate` Workflow

Before merging high-impact changes (`R2..R4` or `TIER_B+`), run the read-only `/validate` (TAS v7) clean-room audit (`M1..M7`, SARIF 2.1.0, and sandbox prover where applicable). See [CHARTER.md](nk_genome/validator/CHARTER.md) for the validator charter and independence guarantees.

## Anti-Goodhart & Zero-MagicMock Policy

- **Zero `MagicMock` / fabricated assertions:** Test real contracts, real files, and deterministic fixtures.
- **Monkeypatch budget:** Maintain `monkeypatch_density <= 0.45` across the test suite.
- **QBM coverage floors:** Preserve statement coverage `>= 92.46%`, true-branch coverage `>= 86.22%`, and combined coverage `>= 90.64%` (live baseline: `92.63%` / `86.72%` / `90.91%`).
- **Architectural limits:** Keep `0` Tarjan import cycles, top-level facades `<= 600` LOC, and `_internal` modules within `800/1200` LOC limits.
- **Never weaken locks or floors** to make a failing check pass.

## Pull Request Checklist

- [ ] Changes were developed inside `.staging/lanes/<lane_id>/` (or an isolated branch for `NK Proget/Locale/*`).
- [ ] All 4 mandatory verification commands pass with zero regressions.
- [ ] No `MagicMock`, skipped assertions, or unapproved lock/baseline modifications.
- [ ] Relevant ADRs updated in [DECISIONS.md](DECISIONS.md) when architecture or governance contracts change.
- [ ] Security impact reviewed against [SECURITY.md](SECURITY.md) (especially for `nk-gate`, `2PC`, or sandbox changes).
- [ ] Commit messages and PR descriptions remain concise, accurate, and grounded in executed test output.
