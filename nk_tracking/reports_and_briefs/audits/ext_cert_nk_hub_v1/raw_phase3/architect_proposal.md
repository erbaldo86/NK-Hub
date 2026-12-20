# Phase 3 Architectural Remediation Options — `ext_cert_nk_hub_v1`

> **Baseline:** 143 surviving findings (`P0=3, P1=58, P2=68, P3=14`; `53 CONFIRMED_EXEC`, `90 VERIFIED_STATIC`, `7 DISPROVED`).
> **Sovereignty & Boundary:** Zero model/vendor names. `cabina_remed_r1` is strictly **NO-TOUCH** (all 18 `declared_write_set` + 6 shared staged metadata files). `validator_cleanroom_guard.py` and `pre_invocation_l0.py` are **NOT** in `cabina_remed_r1`.
> **Disjoint 3-Sublane Target:** `nk_cert_s1_verify` | `nk_cert_s2_router` | `nk_cert_s3_gov_tests`.

---

## Cluster 1 — `prover_sandbox.py` Hardening (`nk_cert_s1_verify`)
**Findings:** `B-01` (P0), `B-02` (P1), `B-12` (P1), `B-14` (P1), `A-18` (P1), `B-15` (P2), `A-19` (P2), `A-20`/`B-13` (P2), `A-21` (P2), `A-22` (P2) (+ `A-23`/`A-24` P3 if present).

| Option | Design | Karpathy / ADR / LOC Trade-off |
| :--- | :--- | :--- |
| **A (Patch Blocklist)** | Add `_pickle`, `logging`, etc. to `_BLOCKED_IMPORTS`, keep blocklist AST gate & lexical fallback. | ❌ Fails completeness: denylists always leak C-ext/stdlib gadgets. |
| **B (Recommended — Allowlist + Hardened Audit + Pre-Copy Filter)** | Convert `_BLOCKED_IMPORTS` to strict **import allowlist** (pure safe stdlib + `pytest` + workspace modules only) while removing receiver-blind benign attr blocks (`replace`, `format`, `format_map`, `write` gated only on risky targets/calls); install PEP 578 hook **before** `import pytest` & fail-closed when `_getfinalpathname` fails on non-existent write targets (validate nearest existing parent via `_getfinalpathname`); add `os.stat/lstat/readlink/chdir`, `_winapi.*` (deny-by-default), `_posixsubprocess.fork_exec`; prepend workspace path on `sys.path`; strip `PYTHONHOME`, `VIRTUAL_ENV`, `NODE_PATH`, scrub `PATH` to interpreter dirs only; pre-filter copytree (skip `.venv`, `.git`, `node_modules`, `.aws`, `.ssh`, `.gnupg`, `.kube`, `credentials*`, `secrets.*`, `.crt`, `.ppk`, `.kdbx`, `.git-credentials`) + clear read-only bit before unlink; require structured pytest assertion/expected marker for `CONFIRMED_EXEC` (never bare exit `1`). | ✅ Surgical, minimal debt, stops gadget-chasing permanently. Fits inside ADR-0048 `max_package_loc: 2400`. |
| **C (OS Container / Sub-VM)** | Move prover execution to container/Windows Sandbox/AppContainer. | ❌ Heavy host dependency, violates portable zero-dep stdlib contract. |

**Concrete File Spec (`s1`):**
- `scripts/_internal/nk_verify_engine/prover_sandbox.py` (159 → ~270 LOC, +111):
  - Replace `_BLOCKED_IMPORTS` with `_ALLOWED_SAFE_IMPORTS` + dynamic workspace top-level module check (`B-01`).
  - Narrow `_BLOCKED_SYMBOLS` to remove benign `str.replace`/`format`/`format_map` false blocks (`A-19`).
  - Move `sys.addaudithook(_h)` before `import pytest` & usersite injection; deny `_winapi.*` (except safe constants/wait) & `_posixsubprocess.fork_exec`, `os.chdir`; add nearest-existing-ancestor `_getfinalpathname` resolution for non-existent write/mkdir/symlink/link targets (`B-02`, `B-12`).
  - Narrow `_SAFE_ENV_ALLOWLIST` in `_build_prover_env` / `build_sanitized_env` to drop `PYTHONHOME`, `VIRTUAL_ENV`, `NODE_PATH`, `PYTHONPATH`, scrub `PATH` (`B-13`, `A-20`).
  - Prepend `ws_dir` at `sys.path.insert(0, ...)`; fix `\\?\UNC\` prefix stripping (`A-21`).
  - Replace post-copy secret strip with `shutil.copytree(..., ignore=...)` filter (plus post-copy double-check & `os.chmod(fp, 0o600)` before unlink) covering `.git/.aws/.ssh/.gnupg/.kube`, `credentials*`, `secrets.*`, `.crt/.ppk/.kdbx/.git-credentials` (`B-14`, `A-22`).
  - Emit structured marker (`NK_REPRO_ASSERT_FAIL` / parsed pytest failure summary) to distinguish `AssertionError` (`CONFIRMED_EXEC`) from unhandled runtime bugs (`PROVER_ERROR`) (`A-18`, `B-15`).

---

## Cluster 2 — NK-Verify / TAS v7 Engine, SARIF, Diff/M1/M2/M6/M7, Calibration & Handoff (`nk_cert_s1_verify`)
**Findings:** `F-002`/`A-03`, `F-003`/`A-02`, `F-004`/`A-49`, `F-005`/`A-25`/`A-51`/`C-18`, `F-006` (`lens_panel`/`calibration`), `F-008`, `F-012`/`A-50`/`C-19`, `F-013`, `A-01`, `A-04..A-08`, `A-16`, `A-26`, `A-27`, `A-29`, `A-30`, `A-31..A-36`, `A-39..A-42`, `A-44..A-48`, `A-52`, `A-53`, `C-07..C-10`, `C-12..C-17`, `C-34` (+ P3 `A-11..A-17`, `A-28`, `A-38`, `A-43`, `A-54`).

| Option | Design | Karpathy / ADR / LOC Trade-off |
| :--- | :--- | :--- |
| **A (Minimal CLI Patches)** | Only fix `mypy` flags & UTF-8 decoding. | ❌ Leaves 22k noise, untracked blind spot, Goodharted M6/calibration, broken `--finalize`. |
| **B (Recommended — End-to-End Fail-Closed Contract Alignment)** | Fix scoping/noise at scanner source, track hunk counts in diff parser, wire M1/M2 CLI flags cleanly, unify `_is_info_noise` & `DISPROVED` precedence, align M4/M6/M7 labels + strict fail-closed handoff status, anchor `memories.md` exclusions with TTL, fix `doctor` tri-state (`PASS`/`PARTIAL`/`UNVERIFIED`). | ✅ Eliminates every structural skew with zero new packages/deps. Fits ADR-0048 (`nk_verify_engine.py <= 400`, pkg `<= 2400`). |
| **C (Rewrite Engine as SARIF-only Wrapper)** | Drop Python lens/prover/calibration orchestration. | ❌ Breaks ADR-0046 contract & M5/M6/M7 telemetry. |

**Concrete File Specs (`s1` + `s3` for `CHARTER.md`/`memories.md`/`manifest.json`):**
- `scripts/nk_verify_engine.py` (285 → ~365 LOC, +80):
  - `_git_out`: add `encoding="utf-8", errors="replace"`, `-c core.quotepath=false`, `--no-ext-diff --no-textconv` (`A-01`, `A-49`).
  - `_resolve_changes`: add `git ls-files --others --exclude-standard` + `--diff-filter=d`; never silently convert `files=[]` into repo-wide `None` unless explicit `--all` flag (`F-004`, `A-49`, `A-52`).
  - `_handle_doctor`: emit `PASS` (all core present), `PARTIAL` (subset present), `UNVERIFIED` (0 core present) (`F-012`, `A-50`, `C-19`).
  - CLI wiring: add `--coverage-file` and pass `coverage_json` + default `builder_mutation_gate` runner into `run_dynamic_probes`; split `--prover-results` vs `--repro-file`; pass `--base-ref`/`--diff-file` into `_handle_finalize`; emit `M1/M2/M3/M7` + filter raw SARIF through disprover/`memories.md` before merge; return non-zero exit code on `FAIL` (`F-005`, `A-51`, `A-52`, `A-53`, `C-17`, `C-18`, `C-34`).
  - `_handle_prepare_capsule`: embed compact `sarif_summary` counts/top-N instead of full raw blob (`A-53`).
- `scripts/_internal/nk_verify_engine/sarif_normalizer.py` (+~110 LOC):
  - Enforce `encoding="utf-8", errors="replace"` on all `subprocess.run` (`A-01`).
  - Pass `--mypy-path scripts --explicit-package-bases`, scoped ruff rules, bandit `-x tests,...`; batch args to stay `< 24k` chars on Win32 (`F-002`, `A-03`, `A-04`).
  - Scope `gitleaks`/`eslint`/`tsc` to `files` (temp dir/manifest list for gitleaks; honor `FP-001` only via anchored rule+path match) (`F-003`, `A-02`).
  - Fix `pip-audit` manifest-driven gate (`A-05`), non-zero exit empty-JSON handling (`A-06`), rich merged dedup w/ normalized case-folded path (`A-07`), percent-encoded URI + `max(1, line)` (`A-08`), consistent early-return schema (`A-16`).
- `scripts/_internal/nk_verify_engine/dynamic_probes.py` (+~75 LOC):
  - Stateful hunk line-counter in diff parser (`A-26`).
  - Only count executable code lines as missed when absent from coverage; normalize matching (`A-27`).
  - Wire default `mutation_runner` to `builder_mutation_gate.run_mutation_gate`; validate numeric scale & reason on `total_mutants <= 0` (`A-25`, `A-29`).
- `scripts/_internal/nk_verify_engine/lens_panel.py` (+~70 LOC):
  - Fix `mypy` `union-attr` narrowing (`A-30`).
  - Prevent `DISPROVED` (even low-conf) from falling through to `VERIFIED_STATIC` (`A-31`).
  - Fix `M6` denominator/numerator to count only true FP disprovals (`A-32`).
  - Fix `_norm_conf` (`float <= 1.0` vs `int 1` ambiguity) (`A-33`).
  - Tighten `memories.md` anchored matching + expiry check (`A-34`), hunk-aware non-git diff split + unquote labels (`A-35`), bounded per-lens slices (`A-36`). Note `F-013` Bandit B105 on Italian literal: add targeted `# nosec B105` only if still flagged (`A-37` was DISPROVED).
- `scripts/_internal/nk_verify_engine/calibration.py` (+~50 LOC):
  - Fix `mypy` narrowing (`A-39`).
  - Remove calibration-only `_is_info_noise` skew; share exact production filter (`A-40`).
  - Require `expected_rule_hint` match for TP; reject empty hints on POS cases (`A-41`).
  - Preserve original casing for scanner calls; collision-free `_batch_rel_name` (`A-42`).
- `scripts/_internal/nk_verify_engine/handoff_contract.py` (+~35 LOC):
  - Fail-closed missing `status` (reject raw un-disproved findings) + safe int parsing (`A-44`).
  - Fix docstrings/labels: unkeyed `payload_sha256` integrity digest, `allow_nan=False` (`A-45`).
  - Fix M4/M6 report table labels to match exact formulas (`A-46`).
- `scripts/_internal/nk_verify_engine/blast_radius.py` (+~35 LOC):
  - Return `truncated: bool` when hitting `max_files`; normalize absolute/rel paths; module-path import matching + caller-inclusive `_SENSITIVE_TOKENS` check (`A-47`, `A-48`).
- `s3` companion edits: `nk_genome/validator/CHARTER.md` (`C-12`, `C-13`, `C-14`), `nk_genome/validator/memories.md` (`C-15`, `C-16`: tighten `FP-003` + add anchored schema/TTL), `nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json` (`F-008`, `C-07..C-10`: fix `POS-022`/`POS-026`, strengthen non-Py hints & near-miss negatives), `.agents/workflows/validate.md` (`C-14`, `C-19`).

---

## Cluster 3 — Write-Lite Phase 2 Routing, Cleanroom Guard, L0 Hook & 2PC Tier Classifier (`nk_cert_s2_router`)
**Findings:** `B-03` (P0), `B-06..B-11`, `B-16..B-18`, `B-24..B-39`, `C-33`.

| Option | Design | Karpathy / ADR / LOC Trade-off |
| :--- | :--- | :--- |
| **A (Patch Denylist Entries)** | Append `.git`, `active.json`, `canary_v1.json`, `holdout` to denylist. | ❌ Still fails open on unknown Hub files (`setup.py`, `app/main.py`, future configs). |
| **B (Recommended — Fail-Closed Allowlist + Pre-HMAC Fix + Unresolved Reparse Check)** | Flip `validator_routing.py` to **explicit `TIER_A` allowlist** for external apps (`src/`, `app/`, `components/`, etc. minus sensitive dirs/files) and **default `TIER_C`** for unknown/Hub paths; add Win32 8.3 expansion, fail-closed `workspace_root=None`/`changed_lines=None`, `fix_handoff.json` TTL+hash binding; unify NFKC + `\u00ad` + full destructive/write verbs across `validator_cleanroom_guard.py` & `pre_invocation_l0.py`; move cleanroom bypass **after** HMAC L0 gate check; fix `tier_classifier.py` to inspect reparse **before** `.resolve()`, expand 8.3 names, and never import `adr_engine` from untrusted target repo. | ✅ Closes `B-03` P0 and entire bypass class cleanly. Fits ADR-0049 (`validator_routing <= 580`, `intent_track_classifier <= 680`, `envelope_builder <= 680`) and ADR-0048 (`validator_cleanroom_guard <= 220`). |
| **C (Disable External Write-Lite Fast-Track)** | Revert ADR-0047 entirely. | ❌ Restores unnecessary friction on `NK Proget/Locale/*` authoring. |

**Concrete File Specs (`s2`):**
- `scripts/_internal/vibe_sprint_router/validator_routing.py` (446 → ~555 LOC, +109):
  - Fix `mypy arg-type` narrowing at L166 (`B-06`, `F-006`).
  - Flip `classify_non_tier_a_path` to **allowlist** for `TIER_A` (default `TIER_C` for `.git`, `active.json`, `canary_v1.json`, `oracle_holdout`, `commit_train`, `tensor_sessions`, `benchmark_suite`, `evals`, `holdout`, `setup.py`, `.gitignore`, unknown Hub paths) (`B-03`).
  - Add 8.3 short-name expansion via `GetLongPathNameW` (fallback reject `~\d` segments) (`B-07`).
  - Fail closed when `workspace_root` missing/non-existent (`B-08`) or `changed_lines is None` (`B-10`).
  - Enforce `fix_handoff.json` max-age TTL, nonce/replay check, and target-file SHA-256 binding (`B-09`).
  - Extend `_PROMPT_PATH_CAND_RE` for bare sensitive filenames & spaced paths (`B-11`).
- `scripts/_internal/vibe_sprint_router/intent_track_classifier.py` (599 → ~655 LOC, +56):
  - Never downgrade `TIER_C`/`TIER_REDLINE` to `TIER_A` on `read_only=True` (`B-24`).
  - Gate cleanroom route on `has_code_files`, `changed_lines`, `phase_count` using full normalized prompt (`B-25`).
  - Add `tests/holdout/`, `tests/evals/`, `.git/`, `active.json`, `canary_v1.json` to Tier C rules (`B-26`).
- `scripts/_internal/vibe_sprint_router/envelope_builder.py` (599 → ~640 LOC, +41):
  - Require verified reparse-safe `workspace_root` for `FAST_LOCAL_TIER_A_BYPASS` (`B-27`).
  - Fail closed on concurrent multi-chat ambiguity in `_resolve_cid` (`B-28`).
- `scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py` (565 → ~615 LOC, +50):
  - Reparse check, size cap, `no_dup_pairs_hook`, logged errors on capsule load (`B-29`).
  - Workspace containment + `..` traversal check + case-insensitive `.py` ext (`B-30`).
- `scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py` (128 → ~195 LOC, +67, still pure stdlib `-I -S`):
  - Add `unicodedata.normalize("NFKC", ...)` + `\u00ad` in `_ZERO_WIDTH_RE` (`B-16`).
  - Sync `_DESTRUCTIVE_RE` (`del`, `rmdir`, `rd`, `erase`, `unlink`, mutating `git *`, Win32 device prefixes) with `validator_routing.py` (`B-17`).
  - Allowlist `run_id` charset & reject control/zero-width/BiDi chars in `is_valid_audit_artifact_path` (`B-18`).
- `scripts/_internal/nk_hook_gate/pre_invocation_l0.py` (626 → ~690 LOC, +64):
  - Run HMAC L0 gate check **before** `is_validator_cleanroom_prompt` (`B-34`).
  - Add English write verbs to `_WRITE_VERB_FAST_RE` (`B-35`).
  - Harden janitor sidecar validation against destructive/mutating tokens (`B-36`).
  - Require `ts` + `ttl_seconds` & `no_dup_pairs_hook` in `_load_verified_l0_gate` (`B-37`).
  - Remove `prompt_sha=None` stale-gate fallback on confirmation (`B-38`).
  - Do not strip untrusted metadata wrapper tags before safety classification (`B-39`).
- `scripts/_internal/win32_2pc_engine/tier_classifier.py` (633 → ~685 LOC, +52):
  - Inspect `_has_reparse_in_root` **before** calling `.resolve()` (`B-31`).
  - Expand Windows 8.3 short names before tier/AST-closure lookup (`B-32`).
  - Gate dynamic `adr_engine` import strictly to trusted Hub script dir when `repo_role == HUB_SOVEREIGN` and non-reparse (`B-33`).

---

## Cluster 4 — AppSec Engine, Opengrep Rules & `nk_appsec_doctor` (`nk_cert_s2_router`)
**Findings:** `F-007`/`B-05`, `B-19..B-23`, `C-24`, `C-25`.

| Option | Design | Karpathy / ADR / LOC Trade-off |
| :--- | :--- | :--- |
| **A (Add `'scripts'` only)** | Fix `0_TARGETS` bug only. | ❌ Keeps offline downgrade, bandit `rc!=0` PASS, ReDoS/rule bypasses, doctor blind spot. |
| **B (Recommended — Full Fail-Closed AppSec Fix)** | Add `'scripts'` to `_APP_ROOT_DIRS`, fix finding serialization, anchor offline detection to tool stderr/network error codes, fail bandit on `rc!=0` regardless of empty JSON, rewrite overlapping regexes to linear-time + expand secret/exec/SQLi patterns in `nk_core_security.yml`, scrub proxy/auth env vars, add `opengrep` & `hypothesis` to `nk_appsec_doctor.py` `_CORE_TOOLS` + fix custom `which_fn` WSL logic. | ✅ Minimal, surgical, closes silent-PASS security flaws. |
| **C (Replace Bandit/Regex with External Only)** | Require `opengrep`/`semgrep` unconditionally. | ❌ Breaks offline / missing-binary Windows dev hosts. |

**Concrete File Specs (`s2`):**
- `scripts/_internal/ast_guard_validator/appsec_engine.py` (740 → ~810 LOC, +70, well under ADR-0041 1200):
  - Add `"scripts"` to `_APP_ROOT_DIRS` & return structured findings instead of dropping details (`F-007`, `B-05`).
  - Restrict `_OFFLINE_ERR_TOKENS` to exact error lines/stderr patterns when tool exited non-zero (`B-19`).
  - Fail bandit when `rc != 0` even if JSON `results == []` (`B-20`).
  - Fix `_SQL_FSTRING_RE` overlapping quantifiers (ReDoS) & expand `_SECRET_RE` (`ASIA*`, `gho_`, `ghu_`, `ghs_`, etc.) (`B-21`).
  - Strip `WSLENV`, `HTTP_PROXY`/`HTTPS_PROXY`, `PIP_INDEX_URL`, `SMTP_*` in `_sanitized_scanner_env` (`B-22`).
- `nk_genome/configs/opengrep_rules/nk_core_security.yml` (+~40 lines):
  - Cover `execSync`, named `import { exec }`, `spawn`/`execFile` with `{ shell: true }`, indirect SQLi patterns (`B-23`).
- `scripts/nk_appsec_doctor.py` (+~40 LOC, verify <=600):
  - Add `opengrep` and `hypothesis` to `_CORE_TOOLS`, cross-platform install hints, fix custom `which_fn` vs `wsl_distro_check_fn` branch (`C-24`, `C-25`).

---

## Cluster 5 — QBM v4.3, ADR Invariants/LOC, Governance/Docs/Grid/Registry & Test Quality (`nk_cert_s3_gov_tests`)
**Findings:** `F-001`, `C-22`, `C-23`, `F-009`, `C-21`, `C-33`, `C-26`, `C-27`, `C-29`, `C-30`, `C-31`, `F-011`, `B-45`, `C-01..C-06`, `C-11`, `C-32` (+ note `F-015` 19 residual scratch files, `C-28` split with `CABINA_HANDOFF`).

| Option | Design | Karpathy / ADR / LOC Trade-off |
| :--- | :--- | :--- |
| **A (Raise Baseline Numbers Only)** | Hardcode 1100 tests & 180s duration in JSON. | ❌ Pure symptom masking; ignores exact `ratchet_helpers.py:185` & `benchmark_runner.py:592` bugs. |
| **B (Recommended — Root-Cause QBM Fix + ADR-0048/0049 + Real-Contract Tests)** | Align `ratchet_helpers.py:185` to `profile_bounds.py:158` (`>= (4,3) -> EXTERNAL_APP_TESTS_CEIL`), separate `pytest_duration_s` from `pytest_coverage_duration_s` when `measure_base_duration=False`, append ADR-0048/0049, fix `invariants.py` fail-open on missing `DECISIONS.md`, register `test_write_lite_phase2_fast.py` + update stale grid caps/titles (`carbon` → neutral), sync `.agents/*` docs to Write-Lite Phase 2 & v4.3, fix `NK-Security-Auditor/SKILL.md` tool contradiction, tighten `registry_taxonomy.py`, fix `test_g0_fast.py` unique per-process mutex, remove oracle-leak/stub Goodharting in fast tests. | ✅ Surgical root-cause fixes, zero baseline gaming, clean test signal. |
| **C (Full Test Harness Rewrite)** | Rewrite fast suite & QBM schema to v5.0. | ❌ High churn, breaks locked `governance_lock.json` / `oracle_lock.json` continuity. |

**Concrete File Specs (`s3` + `s1`/`s2` test files):**
- `scripts/_internal/quality_baseline_manager/ratchet_helpers.py`: line 185 add `if parse_schema_version_tuple(schema_version, (4, 0)) >= (4, 3): ceil = EXTERNAL_APP_TESTS_CEIL` (+2 LOC) (`F-001`, `C-22`).
- `scripts/_internal/quality_baseline_manager/benchmark_runner.py`: lines 492-494 & 592-594 — when `with_coverage=True` and `measure_base_duration=False`, store `duration_s` in `pytest_coverage_duration_s` and leave `pytest_duration_s=None` (do **not** copy 168.2s coverage runtime into 60s non-coverage budget) (`F-001`, `C-23`).
- `scripts/_internal/adr_engine/invariants.py`: fail-closed error when `DECISIONS.md` missing (avoid `return []`) (`C-21`).
- `DECISIONS.md`: append **ADR-0048** & **ADR-0049** (exact specs below) (`F-009`, `C-33`).
- `nk_genome/configs/tensor_rsi/test_grid_manifest.json`: register `tests/test_write_lite_phase2_fast.py` in G2; add ADR-0045/0046/0047 coverage; replace legacy codename `carbon` & stale governor caps (`C-26`, `C-27`).
- `scripts/_internal/nk_session_handoff/registry_taxonomy.py`: add alternate write/exec tools (`multi_replace_file_content`, `apply_patch`, `delete_file`, `bash`, `powershell`) to `_WRITE_CAPABLE_AGENT_TOOLS` / `CRIT01_FORBIDDEN_TOOLS`; deduplicate `schemas/nk_ipc_contracts.py` (`C-31`, `C-28` code side only — `SKILL_INDEX.md` stays in `CABINA_HANDOFF`).
- `.agents/AGENTS.md`, `.agents/rules/rsi_and_sovereign_cli.md`, `.agents/agents/NK-Builder-Agent.md`, `.agents/skills/NK-Python-Async-Builder/SKILL.md`, `.agents/skills/NK-Security-Auditor/SKILL.md`, `.agents/workflows/mode_validate_cleanroom.md`: sync to Write-Lite Phase 2 & QBM v4.3; resolve `NK-Security-Auditor` tools (`invoke_subagent`/`run_command` or adjust workflow) (`C-22`, `C-29`, `C-30`).
- `tests/test_g0_fast.py`: randomize/PID-scope mutex name instead of hardcoded `Local\NK_Acq_Test` (`F-011`).
- `tests/test_startup_optimization_fast.py`: clean line 646 pragma (`B-45`).
- `tests/test_vibe_eval_and_coverage_fast.py`: replace brittle exact `.md`/workflow count assertions with invariant checks (`C-32`).
- `tests/test_nk_verify_cleanroom_fast.py` (`s1`): add real `nk_sandbox_` subprocess tests (`C-03`), remove oracle-leak echo detector (`C-01`), tighten calibration/stubbed runner assertions (`C-02`, `C-04`, `C-06`), expand neutrality scan to cover `.py` tokens (`C-05`).
- `tests/test_write_lite_phase2_fast.py` (`s2`): assert `bypassed`/`bypass_reason` via public APIs, drop private helper coupling (`C-11`).
- **Residual scratch files (`F-015`, DISPROVED P3):** Do **not** mix into code lanes; quarantine/delete 19 stale files in `nk_tracking/reports_and_briefs/audits/` as a separate hygiene commit after Phase 4 sign-off.

---

## Cluster 6 — `cabina_remed_r1` Lease Boundary (`CABINA_HANDOFF.md` ONLY — STRICT NO-TOUCH)
**Findings:** `B-04` (P0), `B-40` (P1), `B-41` (P1), `B-43` (P1), `F-010` (P1), `B-42` (P2), `B-44` (P2), plus doc half of `C-28` (`SKILL_INDEX.md`).
- **NO-TOUCH Files:** All 18 `declared_write_set` + 6 shared staged metadata files in `.staging/lanes/cabina_remed_r1/` (`PATCH_NOTES.md`, `path_safety.py`, `pre_invocation.py`, `cabina_l0_nudge.py`, `test_cabina_v3_boundary_and_gc_fast.py`, `SKILL_INDEX.md`, `nk_registry_manifest.json`, `DOM-00..06.json`, `internal_integrity_index.json`, and all other staged `nk_hook_gate/*.py`).
- **Action:** Emit `CABINA_HANDOFF.md` with exact patches for `cabina_remed_r1` owner to apply inside its lane lease:
  1. `B-04` (P0, `path_safety.py:428,293`): enforce `_is_cabina_data_subpath` instead of `_LOCK_NAMES_LOW`-only exclusion on `NK_Cabina/` writes.
  2. `B-40` (P1, `path_safety.py:381`): stop replacing entire quoted args containing `.staging/`/`%temp%`/`.gemini/antigravity/brain/` when shell metacharacters are present.
  3. `B-41` (P1, `path_safety.py:363,377`): run `_has_ancestor_reparse_escape` **before** `_is_safe_temp_marker_path` and block arbitrary out-of-workspace redirection.
  4. `B-42` (P2, `path_safety.py:85`): reject `\\?\GLOBALROOT\` / device namespaces instead of stripping `\\?\` unconditionally; fail closed on `realpath` errors.
  5. `B-43` (P1, `pre_invocation.py:400,501,517`): fail closed instead of returning `{}` / `""` rc=0 on exceptions.
  6. `B-44` (P2, `pre_invocation.py:26,343`): add `'validator_cleanroom_nudge_epoch'` to `_EXTRA_L0_STR_KEYS`.
  7. `C-28` doc sync (`SKILL_INDEX.md:10`) + `F-010` dirty-file reconciliation before lane promote.

---

## Proposed ADRs (MADR-Lite — Append to `DECISIONS.md` **BEFORE** `s1`/`s2` Exceed Old Caps)

### `ADR-0048`: Hardened NK-Verify Clean-Room Engine, Sandbox Allowlist & Cleanroom Guard Hardening
- **status:** `ACCEPTED` | **supersedes:** `["ADR-0046"]`
- **Preserves:** All ADR-0046 `require_file`, `require_symbol`, `forbid_import`, and `forbid_import_cycle` invariants.
- **LOC Caps:** `scripts/nk_verify_engine.py`: `300 → 400` | `scripts/_internal/nk_verify_engine/**/*.py`: `1600 → 2400` | `scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py`: `150 → 220`.
- **Invariants JSON:**
```json
[{"type":"require_file","path":"scripts/nk_verify_engine.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py"},{"type":"require_file","path":"nk_genome/validator/CHARTER.md"},{"type":"require_file","path":".agents/workflows/validate.md"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","symbol":"build_validator_cleanroom_nudge"},{"type":"max_loc","scope_glob":"scripts/nk_verify_engine.py","limit":400},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","limit":220},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*vibe_sprint_router*"},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py"},{"type":"max_package_loc","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py","limit":2400}]
```

### `ADR-0049`: Fail-Closed Write-Lite Phase 2 Routing, Pre-HMAC L0 Order & Router Cycle Invariant
- **status:** `ACCEPTED` | **supersedes:** `["ADR-0047"]`
- **Preserves:** All ADR-0047 `require_file`, `require_symbol`, and `forbid_import` invariants.
- **LOC Caps:** `scripts/_internal/vibe_sprint_router/validator_routing.py`: `450 → 580` | `intent_track_classifier.py`: `600 → 680` | `envelope_builder.py`: `600 → 680` (all remain well under ADR-0041 `1200`).
- **New Invariant (`C-33`):** `forbid_import_cycle` on `scripts/_internal/vibe_sprint_router/**/*.py`.
- **Invariants JSON:**
```json
[{"type":"require_file","path":"scripts/_internal/vibe_sprint_router/validator_routing.py"},{"type":"require_file","path":"tests/test_write_lite_phase2_fast.py"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_external_local_app_scope"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"resolve_fast_local_limits"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_verified_fix_handoff_fast_track_eligible"},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","limit":580},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","limit":680},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/envelope_builder.py","limit":680},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*intent_track_classifier*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*envelope_builder*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/vibe_sprint_router/**/*.py"}]
```

---

## Phase 4 Execution Sequence & LOC Headroom Summary
1. **Gate 0 (sequential):** Append `ADR-0048` + `ADR-0049` to `DECISIONS.md` (`s3`) and emit `CABINA_HANDOFF.md` (no code touch).
2. **Parallel disjoint sublanes:**
   - `nk_cert_s1_verify`: Clusters 1 + 2 (`nk_verify_engine.py` ~365/400, pkg ~2,150/2,400, `test_nk_verify_cleanroom_fast.py`).
   - `nk_cert_s2_router`: Clusters 3 + 4 (`validator_routing.py` ~555/580, `intent_track_classifier.py` ~655/680, `envelope_builder.py` ~640/680, `validator_cleanroom_guard.py` ~195/220, `pre_invocation_l0.py`, `tier_classifier.py`, `appsec_engine.py`, `nk_appsec_doctor.py`, `nk_core_security.yml`, `test_write_lite_phase2_fast.py`).
   - `nk_cert_s3_gov_tests`: Cluster 5 (`ratchet_helpers.py`, `benchmark_runner.py`, `invariants.py`, `registry_taxonomy.py`, `test_grid_manifest.json`, `.agents/*`, `CHARTER.md`, `memories.md`, `manifest.json`, `test_g0_fast.py`, `test_startup_optimization_fast.py`, `test_vibe_eval_and_coverage_fast.py`).
3. **Note on `ast_guard_validator`/`nk_verify_engine` imports:** `s1` (`nk_verify_engine.py`) imports `appsec_engine._resolve_opengrep_bin` read-only without signature break; zero write overlap between `s1`, `s2`, `s3`.
