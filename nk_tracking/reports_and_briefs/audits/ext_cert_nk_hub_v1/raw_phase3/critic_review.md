# Adversarial Critic & RSI Audit — Phase 3 Proposal (`ext_cert_nk_hub_v1`)

Verified against live files in `C:\Antigravity\NK_Hub` (`DECISIONS.md`, `inventory_and_locks.json`, `tier_classifier.py`, `pre_invocation_l0.py`, `pre_invocation.py`, `validator_cleanroom_guard.py`, `validator_routing.py`, `prover_sandbox.py`, `handoff_contract.py`, `lens_panel.py`, `calibration.py`, `dynamic_probes.py`, `sarif_normalizer.py`, `blast_radius.py`, `nk_verify_engine.py`, `appsec_engine.py`, `nk_appsec_doctor.py`, `profile_bounds.py`, `ratchet_helpers.py`, `benchmark_runner.py`, `invariants.py`, `chain_and_prompt.py`, `registry_taxonomy.py`, `NK-Security-Auditor/SKILL.md`, and fast test suites).

---

## Cluster Verdicts

| Cluster | Scope | Verdict | Primary Blocking / Risk Finding |
| :--- | :--- | :--- | :--- |
| **1** | `prover_sandbox.py` (`s1`) | `ADOPTED_WITH_CONSTRAINTS` | Unblocking `format`/`format_map` re-opens C-level attr traversal; `import pytest` allowlist conflicts with test `:587`; pre-`import pytest` PEP 578 hook unverified under real `-I -S` Windows subprocess; marker gate breaks fake-output tests. |
| **2** | NK-Verify / TAS v7 Engine (`s1` + `s3` docs) | `ADOPTED_WITH_CONSTRAINTS` | Multiple intentional breaking contract fixes (`handoff_contract.py:55`, `lens_panel.py:275-291`, `M6`, `_walk_sources`, `A-25`) hit existing assertions in `test_nk_verify_cleanroom_fast.py`; hidden `s1`↔`s3` coupling between `calibration.py` (`A-40/41`) and `manifest.json` (`F-008`). |
| **3** | Write-Lite Phase 2, Cleanroom Guard, L0 Hook, 2PC Tier (`s2`) | **`REJECTED_REWORK`** | (1) Moving cleanroom check post-HMAC (`pre_invocation_l0.py:617`) **breaks zero-gate `/validate` UX & test `:73-76`**; (2) `B-09` nonce/file-SHA binding requires undeclared `s1` `handoff_contract.py` change & risks RO disk writes; (3) `B-10` rejecting `changed_lines=None` breaks `:141-143,490,761`; (4) **`ADR-0021` still caps `vibe_sprint_router/*.py` at 600 LOC**; (5) `B-39` risks breaking `<USER_REQUEST>`/`<ADDITIONAL_METADATA>` parsing. |
| **4** | AppSec Engine, Opengrep, `nk_appsec_doctor.py` (`s2`) | `ADOPTED_WITH_CONSTRAINTS` | `_CORE_TOOLS` expansion shifts `missing_core`/`status` at `test_nk_verify_cleanroom_fast.py:152-155`; `B-20` bandit `rc!=0` empty JSON must emit `UNVERIFIED` (matching `sarif_normalizer.py:159` & `:557`); keep `_resolve_opengrep_bin` signature stable for `s1`. |
| **5** | QBM v4.3, ADRs, Governance/Docs/Grid/Registry, Tests (`s3`) | `ADOPTED_WITH_CONSTRAINTS` | **CRITICAL:** Adding `invoke_subagent`/`run_command` to `NK-Security-Auditor/SKILL.md` **violates `registry_taxonomy.py:85,89` (`CRIT01_FORBIDDEN_TOOLS` / `_WRITE_CAPABLE_AGENT_TOOLS`)**. `invariants.py:392` must not fail closed on external/temp repos lacking `DECISIONS.md`. Wrong file paths & missed `NK-Scribe-Agent.md` vs `test_vibe_eval_and_coverage_fast.py:228`. |
| **6** | `cabina_remed_r1` Lease Boundary (`CABINA_HANDOFF.md`) | `ADOPTED_WITH_CONSTRAINTS` | No-touch strategy and `B-44` (`validator_cleanroom_nudge_epoch` missing at `pre_invocation.py:26-30`) are verified valid. **Fix count error:** `inventory_and_locks.json:791-822` shows **18 declared + 10 non-declared = 28 staged files** (not "18 + 6"). |

---

## Mandatory Constraints for Phase 4

### Cluster 1 — `prover_sandbox.py` (`s1`)
- **Do NOT remove `format` / `format_map` from `_BLOCKED_SYMBOLS`** (`prover_sandbox.py:24`): `str.format` performs C-level attribute traversal (e.g. `"{0.__init__.__globals__}".format(obj)`), bypassing AST checks on dunder names. Narrow only `replace` (PEP 578 already catches `os.replace`).
- **Keep `import pytest` blocked in AST gate** (or update `tests/test_nk_verify_cleanroom_fast.py:587` explicitly — line 587 asserts `import pytest` is rejected). Pure stdlib safe allowlist + workspace top-level modules only.
- **Prove pre-`import pytest` PEP 578 hook live (`C-03`):** moving `sys.addaudithook(_h)` before `import pytest` (`prover_sandbox.py:32-36`) must pass a real `python -I -S -B -u -X utf8 _nk_prover_boot.py` subprocess test on Windows (check `pytest` startup access to `usp`, `os.stat/lstat/readlink`, `_winapi`, and `os.putenv("PYTEST_...")` against `_rr` and `_be`).
- **Reconcile `NK_REPRO_ASSERT_FAIL` marker with unit tests:** `tests/test_nk_verify_cleanroom_fast.py:262,471` feed synthetic `b"1 failed"` / `"1 failed"` without `AssertionError` or a custom marker. Update those tests in the same sublane if enforcing the structured marker.
- **Keep `\\?\UNC\` prefix fix (`A-21`)** (`prover_sandbox.py:33`): strip to `\\server\share`, not `UNC\server\share`.
- **Keep `_SANDBOX_BOOTSTRAP` required tokens** asserted by `tests/test_nk_verify_cleanroom_fast.py:590` (`bytes.decode`, `with_traceback(None)`, `O_WRONLY`, `_winapi.CreateProcess`, `NK_PROVER_SANDBOX_READ_BLOCKED`, `NK_PROVER_SANDBOX_DIR_BLOCKED`, `gc.get_objects`, `_getfullpathname`, `_getfinalpathname`, `del _install`).

### Cluster 2 — NK-Verify / TAS v7 (`s1` + `s3` docs)
- **Package LOC:** current `scripts/_internal/nk_verify_engine/*.py` sum is **1,599 LOC** (1 LOC under `ADR-0046`'s 1,600 cap). Proposal total (~2,085 LOC) fits `ADR-0048`'s `2400` cap with ~315 LOC headroom. `nk_verify_engine.py` (285 → ~365/400) fits cleanly.
- **Reconcile 5 breaking unit-test assertions in `tests/test_nk_verify_cleanroom_fast.py`:**
  1. `handoff_contract.py:55` (fail-closed missing `status`, `A-44`): breaks `:494-497` (explicitly passes SARIF dicts without `status` expecting `verified_findings` to keep `SQLI` as `P0`). Either require `status` and update `:494-497`, or add explicit caller normalization in `nk_verify_engine._handle_finalize`.
  2. `lens_panel.py:272-291` (`DISPROVED` even at low conf, `A-31`): breaks `:502-504` (`low_dis` asserts `len(verified_findings) == 1`). Update `:502-504` in lockstep.
  3. `lens_panel.py:319` (`M6` formula, `A-32`): breaks `:309` (`disprover_fp_rejection_rate == round(4/6, 4)`). Update `:309` in lockstep.
  4. `blast_radius.py:34` (`_walk_sources` returning `truncated`, `A-47`): breaks `:443` (`len(_walk_sources(lim_dir, max_files=1)) == 1`). Keep `_walk_sources` returning `Dict[str, Path]` (add a separate flag/helper) or update `:443`.
  5. `dynamic_probes.py:190-195` (wiring default `builder_mutation_gate.run_mutation_gate`, `A-25`): breaks `:460` (`dyn_def["m2_mutation"]["status"] == "UNVERIFIED"` when no `mutation_runner` passed). Update `:460` or gate default runner behind `with_mutation=True` + explicit `test_targets`.
- **Coordinate `s1`↔`s3` calibration contract (`A-40/41` + `F-008`):** `s1` edits `calibration.py` while `s3` edits `nk_tracking/benchmark_suite/verify_calibration_v1/manifest.json`. Gate merge on `test_nk_verify_cleanroom_fast.py:344-346` (`which_fn=lambda _t: None`, `recall >= 0.80`, `fpr == 0.0`).
- **Preserve `--finalize` exit code on `UNVERIFIED`:** `test_nk_verify_cleanroom_fast.py:370` expects exit `0` when running `--finalize` with `which_fn=lambda _t: None`. Only return non-zero on `FAIL` (not `UNVERIFIED`).
- **Preserve model neutrality** checked across `nk_verify_engine/*.py` and `.md` by `test_nk_verify_cleanroom_fast.py:388-393`.
- **Safe `F-013` fix:** targeted `# nosec B105` only if Bandit still flags the literal.

### Cluster 3 — Write-Lite Phase 2, Cleanroom Guard & L0 Hook (`s2`) — Rework Required
- **Keep `is_validator_cleanroom_prompt` PRE-HMAC in `pre_invocation_l0.py:617`!** Moving it after `_find_verified_l0_gate` (`pre_invocation_l0.py:623`) fires `[RULE-00.6-ENFORCE]` on fresh `/validate` chats with no `l0_gate_<cid>.json`, **breaking cleanroom UX and `test_nk_verify_cleanroom_fast.py:73-76`**. Instead:
  - Harden `validator_cleanroom_guard.py` (`NFKC`, `\u00ad`, synced `_DESTRUCTIVE_RE` including `del/rd/rmdir/erase/unlink/git *`/Win32 device prefixes, unnegated write verbs, strict artifact path charset).
  - Verify it **never** issues a session grant or mutates `l0_pending_confirm_sha` (pure passive RO nudge).
- **Decouple `B-09` from undeclared `s1` contract changes:** `handoff_contract.py:76` currently emits NO `nonce` and NO target-file SHA-256 map (`schema_version`, `audit_id`, `verdict`, `generated_at`, `verified_findings`, `metrics`, `write_prompt_snippet`, `payload_sha256`). Either:
  - Enforce **stateless** max-age TTL against `generated_at` in `validator_routing.py` (no disk write during routing, no `s1` break), **OR** formally split the `s1`+`s2` schema bump to `nk_verify_handoff.v2` in Gate 0 before parallel lanes start.
- **Do NOT blindly fail-closed on `changed_lines is None` (`B-10`, `validator_routing.py:411-416`):** `test_write_lite_phase2_fast.py:141-143,490,761` call `build_meta_prompt_envelope` with `changed_lines=None` and assert `BYPASSED` / `VERIFIED_FIX_HANDOFF_FAST_TRACK`. Either estimate LOC from existing target files on disk or update all callers & those tests explicitly.
- **Align `B-03` `TIER_A` allowlist with tests:** `test_write_lite_phase2_fast.py:136-137` uses `docs/a.md`, `docs/b.md` on `NK_Hub`, and `:488,559,586,612,655,715,757` use bare `"a.py"` in `DemoApp`. Explicitly decide whether bare root `*.py` in external apps is allowed or `TIER_C` (and update the 7 tests if `TIER_C`).
- **`B-07` 8.3 expansion:** guard `GetLongPathNameW` behind `os.name == "nt"` and restrict fallback regex to Win32 8.3 segments (`~<digits>`) to avoid POSIX false positives.
- **`B-39` (`pre_invocation_l0.py:144-154`):** do NOT naively drop `<ADDITIONAL_METADATA>`/`<USER_REQUEST>` extraction — `transcript_full.jsonl` wraps real user prompts in them. Scan untrusted wrapper tags for safety **in addition to** extracting `<USER_REQUEST>` for framing/matching.
- **Verify `B-37`/`B-38` (`pre_invocation_l0.py:353-380,560-578`)** against `test_g2_fast.py`, `test_g2_hooks_gates_fast.py`, and `test_ws5_hooks_3lane_adr_e2e_fast.py` before removing `prompt_sha=None` fallback or requiring `ts`/`ttl_seconds`.
- **Do NOT drop `validator_routing.py` private-helper test coverage (`C-11`)** at `test_write_lite_phase2_fast.py:162,280,292,502,618,673,727` without equivalent public-API assertions preserving negative regex coverage.
- **Keep `mypy` narrowing fix** at `validator_routing.py:166` (`rel_segs is not None and bool(rel_segs) and ...`).
- **`tier_classifier.py` (633 → ~685/1200):** all proposed `B-31`/`B-32`/`B-33` fixes are clean; note `tier_classifier.py` is `TIER_C` and in `reverse_closure_hits`, requiring full 9-proof 2PC promotion.

### Cluster 4 — AppSec Engine & `nk_appsec_doctor.py` (`s2`)
- **`B-20` bandit `rc != 0` empty JSON:** return `UNVERIFIED` (not `PASS`), consistent with `sarif_normalizer.py:159` and `test_nk_verify_cleanroom_fast.py:557` (do **not** emit `FAIL` on empty crash JSON).
- **`C-24` `_CORE_TOOLS` expansion (`nk_appsec_doctor.py:51`):** adding `opengrep` & `hypothesis` changes `missing_core`/`status` at `test_nk_verify_cleanroom_fast.py:152-155`. Keep `verify_v7` payload block intact and update tests in lockstep. `nk_appsec_doctor.py` (397 → ~437 LOC) stays well under `600`.
- **Keep `appsec_engine._resolve_opengrep_bin` signature unchanged** (read-only import by `s1`'s `nk_verify_engine.py:124-126`).
- **Keep `appsec_engine._scanner_cmd("bandit", ...)` `-s B101`** asserted by `test_startup_optimization_fast.py:642`.

### Cluster 5 — QBM v4.3, Governance, Docs & Tests (`s3`)
- **QBM fixes verified valid:** `ratchet_helpers.py:185` matches `profile_bounds.py:158` (`>= (4, 3) -> EXTERNAL_APP_TESTS_CEIL`). In `benchmark_runner.py:494,594`, confirm `_format_qbm_live_result` accepts `base_dur_s=None` cleanly without emitting `0.0` or crashing.
- **DO NOT add `invoke_subagent` or `run_command` to `.agents/skills/NK-Security-Auditor/SKILL.md`!** `registry_taxonomy.py:85,89` explicitly forbids `invoke_subagent` (`CRIT01_FORBIDDEN_TOOLS`) and classifies `run_command` as `_WRITE_CAPABLE_AGENT_TOOLS`. Fix the contradiction in `.agents/workflows/validate.md` / `SKILL.md` prose instead (parent orchestrator runs `nk_verify_engine.py` and dispatches `NK-RSI-Auditor`).
- **`invariants.py:392` (`C-21`):** do **NOT** fail closed unconditionally whenever `DECISIONS.md` is missing — external apps and unit-test `tmp_path` repos omit it. Fail closed only if `decisions.md` is in `deleted_norm`, is a symlink/reparse entry, or is missing on `HUB_SOVEREIGN`.
- **Fix exact Cluster 5 paths & test drift:**
  - `.agents/agents/NK-Builder-Agent.md` → **`.agents/plugins/nk-gate/agents/NK-Builder-Agent.md`** (`inventory_and_locks.json:19`).
  - `.agents/workflows/mode_validate_cleanroom.md` → **`.agents/skills/NK-Security-Auditor/references/mode_validate_cleanroom.md`** (`inventory_and_locks.json:398`).
  - Add `.agents/plugins/nk-gate/agents/NK-Scribe-Agent.md` to sync list, AND update `tests/test_vibe_eval_and_coverage_fast.py:228` (`"v4.2"` / `"QBM v4.2"` → `"v4.3"` / `"QBM v4.3"`) in the same commit as the doc edits.
  - When relaxing `:217` exact `(21, 5)` counts, **preserve** `total_bytes <= 26_000`, `always_bytes <= 6_500`, `crlf == []`, and `ste_fails == []` (`<= 25` words/sentence).
- **Do NOT touch `cabina_remed_r1`'s 10 staged metadata files:** Phase 4 lanes must NOT run registry/integrity index rebuilds touching `nk_genome/SKILL_INDEX.md`, `nk_genome/nk_registry_manifest.json`, `nk_genome/shards/DOM-00..06.json`, or `nk_tracking/internal_integrity_index.json`.

### Cluster 6 — `cabina_remed_r1` & Locks
- **Correct `CABINA_HANDOFF.md` inventory statement:** `inventory_and_locks.json:791-822` lists **28** staged files (`18` `declared_write_set` + `10` other staged files: `SKILL_INDEX.md`, `nk_registry_manifest.json`, `DOM-00..06.json`, `internal_integrity_index.json`).
- **Locks:** `oracle_lock_holdout.json` (2 entries) is **STRICT REDLINE — NEVER touch**. `oracle_lock.json` (64 entries, `tests/**`) and `governance_lock.json` (241 entries, `scripts/**`, HMAC+seal verified) refreeze automatically on 2PC promotion — do not hand-edit.
- **No direct write overlap** verified: `pre_invocation_l0.py` and `validator_cleanroom_guard.py` are NOT in `cabina_staging_files`.

---

## Final Sign-off on ADRs

### `ADR-0048` — `ADOPTED_WITH_CONSTRAINTS`
- **Format bug to fix:** write `- supersedes: ADR-0046` (comma-separated plain text), **NOT** `["ADR-0046"]`. `scripts/_internal/adr_engine/chain_and_prompt.py:64-66` splits on `,` only — JSON brackets prevent superseding and leave `ADR-0046`'s old `300/150/1600` caps active!
- All 11 `ADR-0046` invariants are preserved with raised caps (`nk_verify_engine.py`: 400, `validator_cleanroom_guard.py`: 220, `nk_verify_engine/**/*.py`: 2400).
- Must include 5-field MADR-Lite body (`Context / Opzioni / Decision / Conseguenze / Revisit-If`) **`<= 250` words** and hash-chain via `adr_engine` (`prev_event_sha256` / `event_sha256`).
- `scripts/nk_appsec_doctor.py` stays well under `ADR-0041`'s `scripts/*.py <= 600` cap (~437 LOC).

### `ADR-0049` — `REJECTED_REWORK` (Gate 0 blocker)
- **Active ADR collision (`ADR-0021`):** `DECISIONS.md:207` **`ADR-0021` was NOT superseded by `ADR-0041`** and still enforces:
  1. `max_loc` `scripts/vibe_sprint_router.py <= 600`
  2. `max_loc` `scripts/_internal/vibe_sprint_router/*.py <= 600`  ← **breaks `intent_track_classifier.py` (~655), `envelope_builder.py` (~640), AND `ast_risk_and_capsule.py` (~615)!**
  3. `forbid_import` `adr_engine` in `scripts/_internal/vibe_sprint_router/intent_track_classifier.py`
- **Required fix (pick one before Gate 0):**
  - **Preferred:** set `- supersedes: ADR-0021, ADR-0047` (comma-separated, **NOT** JSON list!), preserve ALL remaining `ADR-0021` invariants (`scripts/vibe_sprint_router.py <= 600`, `forbid_import adr_engine` in `intent_track_classifier.py`), preserve ALL `ADR-0047` invariants, add `max_loc` for `ast_risk_and_capsule.py` (e.g. `650`), keep `forbid_import_cycle` on `scripts/_internal/vibe_sprint_router/**/*.py`, and note `validator_routing.py` (~555/580) and `intent_track_classifier.py` (~655/680) only have 25 LOC headroom.
  - **Alternative:** keep `ADR-0021` active and extract helper logic into a new small module under `scripts/_internal/vibe_sprint_router/` so every file stays `<= 600` LOC.
- Must include 5-field MADR-Lite body **`<= 250` words** and hash-chain via `adr_engine`.

### `ADR-0050` (QBM / Governance) — **UNNECESSARY**
- Do **not** add `ADR-0050`. QBM v4.3 is already authorized by `ADR-0044`; `ratchet_helpers.py:185`, `benchmark_runner.py:494,594`, and `invariants.py:392` are surgical bug fixes aligning code to existing `ADR-0044`/`ADR-0041`/`profile_bounds.py:158` invariants. Adding a new ADR creates needless churn and lock friction.
