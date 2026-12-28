# Architectural Decision Records (NK Hub)

## ADR-0001: NK_Hub v10.0-Sovereign-Lean Dual-Track ADR and RSI Architecture
- status: ACCEPTED
- date: 2026-12-11
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/adr_engine.py"},{"type":"require_file","path":"scripts/_boot.py"},{"type":"max_loc","glob":"scripts/*.py","max":600}]
- prev_event_sha256: 0000000000000000000000000000000000000000000000000000000000000000
- event_sha256: b1fe935a1cd43b08283dfd2149b2433fb66356b0ad5ef963527a04f394f67136

Adopts v10.0-Sovereign-Lean: 3-lane governance, 17 top-level scripts with _boot.py, 6 skills / 4 native agents / 2 profiles / 3 unified locks, C4 full-TCB governance_lock HMAC, isolated FE shadow cache, RepoRole boundary security, Dual-Track ADR+RSI with 4 G_hard invariants and 5-layer PI shield.

## ADR-0002: Unified Local NTFS Workspace Migration (C:\Antigravity) with DR and RSI Certification
- status: ACCEPTED
- date: 2026-12-11
- supersedes: none
- invariants: []
- prev_event_sha256: b1fe935a1cd43b08283dfd2149b2433fb66356b0ad5ef963527a04f394f67136
- event_sha256: cca6a03926e8845e1529e3671494bc0d617900d1d5c72c155f79e9a1c5a522dd

Migrates the unified Antigravity workspace (NK_Hub, NK Proget/Locale, NK Proget/Online RO, NK_External_Projects, data, .agents) from virtual FAT32 Google Drive (G:\Il mio Drive\) to local NTFS C:\Antigravity\ without junctions or symlinks. Eliminates cloud-FS I/O bottlenecks, enables native NTFS CoW hardlinks for Grid-7, aligns NK Proget with Antigravity.code-workspace and tier_classifier, preserves G:\ untouched as cold Disaster Recovery backup, commits and pushes NK-GEN-10.0.0 to GitHub, and provides a 1-click Desktop shortcut.

## ADR-0003: Permanent 4-Stratum TEMP Isolation, Bounded O(1) WAL Hygiene and Periodic Self-Healing GC
- status: ACCEPTED
- date: 2026-12-11
- supersedes: none
- invariants: []
- prev_event_sha256: cca6a03926e8845e1529e3671494bc0d617900d1d5c72c155f79e9a1c5a522dd
- event_sha256: 890fa51ea4ea9ea9f9131486a4794656d86a265d22f32a746fc6c47a77fabb42

Adopt a 4-stratum permanent defense against Windows TEMP bloat and cold-bootstrap regression: (1) isolate TEMP, TMP, TMPDIR and NK_HOOKS_TEMP_DIR inside mutation-gate and 2PC pre-swap canary sandboxes, (2) prevent WriteAheadLogManager read/purge empty-bucket creation and prune emptied buckets on recover(), (3) bound wal_hygiene temp-bucket scans to <=256 buckets and <=0.35s with inline empty-bucket pruning, and (4) run rate-limited 6h self-healing GC across nk_2pc_wal, nk_hooks, nk_bootstrap and orphan nk_* directories on cold bootstrap while preserving warm Fast-Pass latency.

## ADR-0004: Clean-Room Audit Remediation, Scope-5 Hardening & Zero-Staging Parity
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: []
- prev_event_sha256: 890fa51ea4ea9ea9f9131486a4794656d86a265d22f32a746fc6c47a77fabb42
- event_sha256: 70ba78de1257ca2fe4429beeead1e5ff2e44456a37258848457b76a2a063af8b

Applies objective external audit findings across NK Hub core: removes dead legacy modules, hardens nk_sovereign_mcp self-integrity startup diagnostics, eliminates duplicate staging/registry drift, preserves G:\Il mio Drive\Antigravity read-only cold DR backup at 53ae9e7, and aligns CI and installers.

## ADR-0005: Hybrid Certification Architecture Layer-1 Lean Kernel and Layer-2 Blind Verifier Panel
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: []
- prev_event_sha256: 70ba78de1257ca2fe4429beeead1e5ff2e44456a37258848457b76a2a063af8b
- event_sha256: b1b38fd83430d37924d151e1f2b99b39344fbe208239964150cc5a6f1ffdd006

Replaces unbounded Golden test accumulation with a two-layer certification model. Layer-1 enforces deterministic invariants via a Lean Kernel Grid-7 portfolio (80..350 tests, currently 335/335 PASS in 21.923s covering 95/95 contracts, Schema v4 duration ceiling <= 25.0s, monkeypatch_density <= 0.50, and QBM coverage floors >= 92.18/85.52/90.27%). Layer-2 instantiates isolated read-only NK-RSI-Auditor verifier subagents with fresh context and prompt-injection neutralization (min_quorum >= 2).

## ADR-0006: Unified NK Hub Release Branding and Backward-Compatible ABI
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: []
- prev_event_sha256: b1b38fd83430d37924d151e1f2b99b39344fbe208239964150cc5a6f1ffdd006
- event_sha256: 8e0d4de67bcb33218db5d8021250cb9067e7ff2e086858323e38df5463607261

Consolidates product branding to NK Hub across documentation, PATCH_NOTES, genome index, CI workflow, and NK_Hub_OneClick_Package.zip while preserving technical backward compatibility for the NK_Hub directory, legacy trigger phrases, Core ABI 1.0.0-Generation, and model profiles generation/standard.

## ADR-0007: WS-1 Off-Repo EX-06 Governance Seal (gov-seal-v1), Pure SHA-256 Manifest (gov-manifest-v2) & Release Packager
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_common/governance_seal.py"},{"type":"require_file","path":"scripts/_internal/nk_common/release_packager.py"}]
- prev_event_sha256: 8e0d4de67bcb33218db5d8021250cb9067e7ff2e086858323e38df5463607261
- event_sha256: 8dc56fb342771f6c9fa53aeb3d3a44960ad940c66dd8fbc550e15f76ba6e6832

Adopts off-repo EX-06 sidecar seal gov-seal-v1 and pure SHA-256 gov-manifest-v2 (including ../.agents/plugins/nk-gate/hooks.json, forbidding inline HMAC fields), unifies require_hmac across all 11 call-sites, eliminates prev_dur duration spoofing in QBM and CI, hardens install.ps1/install.sh with clean-room CI verification, and adds deterministic --build-release-zip.

## ADR-0008: WS-2 External SaaS & Polyglot E2E Support (TIER_C Canary, RepoRole Push, Scaffolder & AST Mapper)
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/external_tier_rules.py"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/hooks_canary_validator.py"},{"type":"require_file","path":"scripts/_internal/nk_sovereign_mcp/git_push_ops.py"},{"type":"require_file","path":"scripts/_internal/external_project_scaffolder/templates.py"}]
- prev_event_sha256: 8dc56fb342771f6c9fa53aeb3d3a44960ad940c66dd8fbc550e15f76ba6e6832
- event_sha256: c33f65f0eee2b35f026045834ea8084410e335e704c131b943a97643111a2c89

Enables native external-app TIER_C pre-swap/post-swap canary validation, RepoRole-aware nk_git_push with secret hygiene blocking .env/private keys, polyglot scaffolder (--template python|node-ts|fullstack emitting nk_project.json without empty scripts/), polyglot resolve_coverage_source + GT-14 probes, frontend staging cache (nk_fe_cache for frontend/pnpm/yarn/npm), and TypeScript/SQL/Prisma/lane support in ast_repo_mapper.

## ADR-0009: WS-3 Work-Conserving Budgeted TEMP GC, Streaming Min-Heap & Adaptive Stamp (--preflight gc-drain)
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_session_bootstrap/temp_gc.py"}]
- prev_event_sha256: c33f65f0eee2b35f026045834ea8084410e335e704c131b943a97643111a2c89
- event_sha256: 3b1e12887682ebb88ebe15d255c807b77aa2b60ea27468bef1a41fb05b4960eb

Replaces monolithic temp cleanup with deterministic budget-sliced temp_gc.py using O(K) streaming min-heap retention (dast_last/pytest_last K=10, repo_map/cov K=3), TTL expiration for l0_gate_*/session_start_cache_* (72h) and browser_loopback_* (600s), single-pass os.scandir, adaptive post-GC stamp (60s/21600s), fail-closed .staging/lanes scanning without synthetic offsets, and --preflight gc-drain CLI.

## ADR-0010: WS-4 TCB Hardening (Verified Source Loader, No-Bytecode), Holdout AST Anti-Weakening & Grant Tightening
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/dast_sandbox_runner/holdout_verify.py"},{"type":"require_file","path":"scripts/_internal/nk_common/session_grant_store.py"}]
- prev_event_sha256: 3b1e12887682ebb88ebe15d255c807b77aa2b60ea27468bef1a41fb05b4960eb
- event_sha256: d713a9cfcfbfa97db16cacece245f8c5e4d4db5f9229bad97301af7b9cc3f518

Closes 5 TCB flaws in nk_sovereign_mcp.py via _VerifiedSourceLoader anti-TOCTOU RAM loading, .pyc rejection, removal of NK_GOVERNANCE_HMAC_KEY_PATH, temp-confined NK_TEST_EX06_ROOT, POSIX ~/.local/share/nk_hub 0o700/0o600, and locked hooks.json. Hardens holdout_verify.py (NOT_APPLICABLE_EXTERNAL_APP, per-lock policies STRICT_IMMUTABLE/GOVERNANCE_STRICT/TESTS_AST_GUARDED, AST anti-weakening) and removes broad bypasses from session_grant_store.py.

## ADR-0011: WS-5 Hook Latency <80ms, Stop Superset, 3-Lane FAST_LOCAL Wiring, Session-Isolated Auto-Checkpoint & ADR Hardening
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_hook_gate/pregate_fast.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/pregate_stop.py"}]
- prev_event_sha256: d713a9cfcfbfa97db16cacece245f8c5e4d4db5f9229bad97301af7b9cc3f518
- event_sha256: 4fe3393094efa71e4c8b5855ca822cb8c97b8358bc73bf7a73321d1c9fdca13a

Adds Mode D Q&A PreInvocation allowlist, <80ms read-only fast-path on NK_Hub/, Stop superset + fastguard idle skip, end-to-end 3-Lane/FAST_LOCAL wiring preserving C7, sanitize_adr_for_prompt in router and handoff, session_only=True auto-checkpoint isolation for active_context.md, and 6 hardening fixes in adr_engine.py (segment-aware glob, NTFS junction 0x400, zero-ADR/invalid-status rejection, extended forbid_import, --lane-id).

## ADR-0012: WS-6 Fail-Honest Polyglot AppSec, Browser Loopback HMAC Sandbox, Oracle Pentad Doc Policy & Playwright C6
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/ast_guard_validator/appsec_engine.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/polyglot_adapters.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/browser_loopback_state.py"},{"type":"require_file","path":"scripts/_internal/nk_common/oracle_policy.py"},{"type":"require_file","path":"scripts/_internal/dast_sandbox_runner/playwright_c6_runner.py"}]
- prev_event_sha256: 4fe3393094efa71e4c8b5855ca822cb8c97b8358bc73bf7a73321d1c9fdca13a
- event_sha256: 9932c1ddb7eebe81040b9107abe4d9ddc18eb01c7f5d64560fb72e3ae45b4fd9

Wires honest 3-state AppSec and polyglot lint (--appsec, --polyglot-lint, --strict-appsec emitting UNVERIFIED/TOOL_MISSING, never silent fake passed: True), enforces HMAC-signed 600s browser loopback sessions in %TEMP%\nk_hooks blocking port 5387/CDP/DB/external origins, centralizes ORACLE_EXCLUDED_GENOME_DOCS unlocking the 4 Pentad docs in lock_refreeze.py and oracle_and_grounding.py, and wires playwright_c6_runner.py with honest UNVERIFIED status.

## ADR-0013: WS-7 Anti-Goodhart AST Guard, Blind Verifier Panel Wiring, QBM Schema v4.1 ([120..500], <=25.0s) & Honest Test Decomposition
- status: ACCEPTED
- date: 2026-12-12
- supersedes: ADR-0005
- invariants: [{"type":"require_file","path":"scripts/_internal/ast_guard_validator/anti_goodhart_rules.py"},{"type":"require_file","path":"scripts/_internal/rsi_convergence_engine/blind_verifier_panel.py"},{"type":"require_file","path":"scripts/_internal/quality_baseline_manager/profile_bounds.py"}]
- prev_event_sha256: 9932c1ddb7eebe81040b9107abe4d9ddc18eb01c7f5d64560fb72e3ae45b4fd9
- event_sha256: 45e061d126f8f88f99c45971082caa5e01733650c3bc9b8ce39fdad8001a5d13

Enforces unconditional Anti-Goodhart AST checks (QD-TEST-HELPER-MAX-LOC=50, QD-TEST-ASSERT-WRAPPER, QD-TEST-PACKED-ASSERT, transitive QD-TEST-MONKEYPATCH-CAP including custom context managers) across tests/*.py, wires blind_verifier_panel.py into QBM, RSI CLI, Gate 6, GT-14 and CI, upgrades QBM to Schema 4.1 (hub_lean [120..500], external_app [1..100000], <= 25.0s, --duration-ceiling-s, mandatory monkeypatch_density <= 0.50), and decomposes tests/test_g0..g6_fast.py honestly to 495 tests with zero Goodhart debt.

## ADR-0014: WS-8 Architectural De-Debt (host_adapter Wiring, _boot Facades, SBFL Tri-Pass, Registry & DI Sovereign Fakes)
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_common/host_adapter.py"},{"type":"require_file","path":"tests/fakes/sovereign_fakes.py"},{"type":"max_loc","scope_glob":"scripts/**/*.py","limit":600}]
- prev_event_sha256: 45e061d126f8f88f99c45971082caa5e01733650c3bc9b8ce39fdad8001a5d13
- event_sha256: c2a7276b96db34476916cf1de85bca64a8bfe36fcf32553f366eb6fccfdbc5f0

Wires host_adapter.py across all 14 production callers, migrates remaining 12 facade scripts onto scripts/_boot.py, removes dead SBFL code and wires --tri-pass + AST def_use_weights, fixes registry_core.py (include_tests=False), standardizes DEFAULT_MILESTONE_ID="NK-HUB-1.0.0-UNIFIED-RELEASE", introduces DI seams with tests/fakes/sovereign_fakes.py, and locks the scripts/**/*.py <= 600 LOC architectural invariant.

## ADR-0015: Unified External App Polyglot Layout (python, fullstack, node-ts), Windows Package-Manager Resolution & Nested TIER_C
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_common/project_layout.py"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/external_tier_rules.py"}]
- prev_event_sha256: c2a7276b96db34476916cf1de85bca64a8bfe36fcf32553f366eb6fccfdbc5f0
- event_sha256: f600b6c6bad6d3bcd79c7f15a7f8aa59c7a795d9208f2c41b37fcd1608404de3

Unifies external app discovery via nk_common/project_layout.py (nk_project.json + backend/frontend/web/client/src layout) across nvme_base_cache, gt14_probes, benchmark_runner, e2e_and_audit, holdout_verify and platform_runner; resolves npm/pnpm/yarn via shutil.which with shell=False on Windows, confines pnpm symlinks, removes fake unit_tests_total:1 seeding on node-ts/fullstack templates, excludes node_modules/.next/dist/build in scans/repo-map with lane-aware cache keys, and classifies nested config manifests as TIER_C.

## ADR-0016: Permanent Anti-Bias LLM Routines (DEAD_NEW_CODE, Schema v4.2 [120..1050], Honest Tri-State & QD-SILENT-FAIL-OPEN)
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/ast_guard_validator/dead_code_guard.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/anti_goodhart_rules.py"},{"type":"require_file","path":"scripts/_internal/nk_common/prompt_routing_rules.py"}]
- prev_event_sha256: f600b6c6bad6d3bcd79c7f15a7f8aa59c7a795d9208f2c41b37fcd1608404de3
- event_sha256: 541245d43de0a82f6109eb85ada743ebd2a5162cbf0801cfdf9c2513d2b72900

Embeds 3 permanent anti-bias LLM routines directly into existing guards: (1) diff-aware DEAD_NEW_CODE reachability check in dead_code_guard.py wired into ast_guard_validator; (2) QBM Schema v4.2 ([120..1050] preserving v4.1 <=500, 25.0s non-cov / 60.0s cov_pass ceiling, mandatory real monkeypatch_density <=0.50 closing @pytest.fixture and direct global mutations, QD-TEST-LAMBDA-TABLE/QD-TEST-FOR-ASSERT-PACK, dismantling mega-fixtures/lambda tables into 792 granular tests); (3) honest tri-state PASS|PASS_WITH_UNVERIFIED|UNVERIFIED|FAIL across DAST/AppSec/polyglot/ratchet plus QD-SILENT-FAIL-OPEN AST guard and shared Q&A/write-verb SSOT in prompt_routing_rules.py.

## ADR-0017: Official Unified NK Hub Release (NK-HUB-1.0.0, Core ABI 1.0.0-Generation), Win32 Resilient Cache & Blind RSI Convergence
- status: ACCEPTED
- date: 2026-12-12
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_session_bootstrap/temp_gc_diag.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/stop_evidence.py"},{"type":"max_loc","scope_glob":"scripts/**/*.py","limit":600}]
- prev_event_sha256: 541245d43de0a82f6109eb85ada743ebd2a5162cbf0801cfdf9c2513d2b72900
- event_sha256: 5da66597a77ead31118cf157b0886a30ccde0f148651ee4111d2e31585591eb6

Freezes the consolidated NK Hub 1.0.0 core preserving Core ABI 1.0.0-Generation, NK_Hub/ layout, generation/standard profiles and legacy triggers; ships recursive temp_gc_diag.py cleanup, wired stop_evidence/_can_skip_idle_ckpt, browser loopback/port hardening, external SAST repo_hash12 binding, Win32 retry on session cache read/replace with per-key Commit Train mutex, and blind RSI-1..RSI-3 convergence (17/17 CI, 3/3 external E2E templates, 0 P0, 0 P1, 100.0% integrity score).

## ADR-0018: Vibe Coding 1.1.0 Foundation: Tri-State Alignment, Intake Catalog TCB & Presenter Split
- status: ACCEPTED
- date: 2026-12-13
- supersedes: none
- invariants: [{"type":"require_file","path":"nk_genome/configs/vibe_intake_catalog.json"}]
- prev_event_sha256: 5da66597a77ead31118cf157b0886a30ccde0f148651ee4111d2e31585591eb6
- event_sha256: ed4bf4c30908170d1400c16485194758cebb73dcfbe0123e1754e1651a969f9d

Establishes Vibe Coding 1.1.0 foundations on branch feat/nk-vibe-1.1.0: aligns honest PASS_WITH_UNVERIFIED tri-state across DAST, guards_ratchet, handlers_exec, report_sanitizers, and mcp_batch, hardens R4 utf-8-sig and multi-target external AST root detection, registers TCB catalog nk_genome/configs/vibe_intake_catalog.json across governance_seal and nk_sovereign_mcp, splits vibe_presenter.py from envelope_builder.py, and extends MetaPromptGateContract with ux_mode/mission_kind/intake preserving backward compatibility.

## ADR-0019: Vibe Coding 1.1.0 Monotonic Polyglot Intake Compiler & Zero-Mock IDOR Templates
- status: ACCEPTED
- date: 2026-12-13
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/vibe_sprint_router/intake_compiler.py"}]
- prev_event_sha256: ed4bf4c30908170d1400c16485194758cebb73dcfbe0123e1754e1651a969f9d
- event_sha256: 31e18647019a740a0d4c273f04eceb54825548159b349a73534d6f6f82a647f9

Adds monotonic polyglot intake_compiler.py (strictly using adr_engine 4 legal invariant types, M1 TIER_C vs M2 TIER_A dual-target routing, REFINE-A supersede guard, HMAC intake_seal) plus opt-in zero-mock IDOR guard/test templates in security_templates.py and nk_trace pytest markers.

## ADR-0020: AppSec Doctor, Intake Traceability and Blind Panel Promises
- status: ACCEPTED
- date: 2026-12-13
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/nk_appsec_doctor.py"}]
- prev_event_sha256: 31e18647019a740a0d4c273f04eceb54825548159b349a73534d6f6f82a647f9
- event_sha256: 012eefba4108354554bfb808347607defc546d713ab8375c61dbc81fbb6062af

Enables trace_enabled, adds RO intake_trace and monkeypatch_density audit in RSI/MCP/Blind Panel, adds Windows WSL Semgrep fallback to UNSUPPORTED_OS_WINDOWS, and adds RO+confirm-gated nk_appsec_doctor.py.

## ADR-0021: Zero-Friction Onboarding, Exact STT nkab Alias and VSR Short-Circuit
- status: ACCEPTED
- date: 2026-12-13
- supersedes: none
- invariants: [{"type":"max_loc","scope_glob":"scripts/vibe_sprint_router.py","limit":600},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/*.py","limit":600},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","module":"adr_engine"}]
- prev_event_sha256: 012eefba4108354554bfb808347607defc546d713ab8375c61dbc81fbb6062af
- event_sha256: 54dd5b9549e0199e89deb64eee4fd923dbc33f500bf4dc6d09c6634a0be91613

Preserves ONBOARDING_TRIGGERS (16) while adding ONBOARDING_ALIASES (nk hub, nk_hub, nkab) and ALL_ONBOARDING_TRIGGERS; normalizes nkab to nk hub strictly on exact whole-prompt match; short-circuits pure onboarding before DECISIONS.md/mission_intake; fixes 1-word _SHELL_META_TOKENS bypass and [0]..[4] dashboard selector; restores Zero-Discovery directives in .agents/.

## ADR-0022: Bounded O(1) Cold Bootstrap, Dry-Run Temp GC and Live EX-06 Governance Seal
- status: ACCEPTED
- date: 2026-12-13
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_session_bootstrap/temp_gc_diag.py"},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/integrity_and_fasttrack.py","module":"nk_sovereign_mcp"},{"type":"max_loc","scope_glob":"scripts/nk_session_bootstrap.py","limit":600}]
- prev_event_sha256: 54dd5b9549e0199e89deb64eee4fd923dbc33f500bf4dc6d09c6634a0be91613
- event_sha256: b2bdb10f9880e9bd8b51089a2ba115c4d7eb082966649ad457c82ebe43ba52e1

Bounds latest_tree_mtime with deadline, max_entries=64 and max_depth=3 failing safe to time.time(); fixes gc-drain --check-only dry_run=True; applies exponential backoff (60s..21600s) on GC stamp; combines transcript tail scans into one 64KB backward pass; checks governance_lock.json EX-06 gov-seal-v1 live on every SessionStart via nk_common/governance_seal.py without importing nk_sovereign_mcp while excluding only volatile nk_tracking subdirs.

## ADR-0023: Sub-80ms Hook Fast-Paths, Lazy write_gate and O(dir) Sovereign MCP TCB
- status: ACCEPTED
- date: 2026-12-13
- supersedes: none
- invariants: [{"type":"forbid_import","scope_glob":"scripts/nk_hook_gate.py","module":"difflib"},{"type":"max_loc","scope_glob":"scripts/nk_hook_gate.py","limit":600},{"type":"max_loc","scope_glob":"scripts/nk_sovereign_mcp.py","limit":600}]
- prev_event_sha256: b2bdb10f9880e9bd8b51089a2ba115c4d7eb082966649ad457c82ebe43ba52e1
- event_sha256: e415f72a198cca1a31d1992cd3c852b0c12352c1dc3efad4f0a2ed08763ba38c

Replaces import json with fail-closed dup-key/depth<=32 _json.scanstring inline parser, restricts nk_tracking RO allowlist strictly to read_file/view_file on active_context.md/quality_baseline.json/reports_and_briefs, enables inline clean-idle Stop fast-allow synced to profile Z0 thresholds, defers heavy write_gate and nk_sovereign_mcp handler imports after full C4 RAM pinning, memoizes ancestor reparse per single _verify_self_integrity pass, and uses LF-first single-pass SHA-256.

## ADR-0024: Audit Remediation Waves R3..R5, Honest QBM v4.2 and Grid G2 Rebalance
- status: ACCEPTED
- date: 2026-12-14
- supersedes: none
- invariants: []
- prev_event_sha256: e415f72a198cca1a31d1992cd3c852b0c12352c1dc3efad4f0a2ed08763ba38c
- event_sha256: b9314ce9aadabdd41a3cb187616b61e3418646ceb7ce99b610fba7c55c3883ca

Certifies Waves R3..R5 remediation on fix/nk-hub-1.1.1-audit-remediation with honest QBM v4.2 60s ceiling, dead_code_guard eviction, Win32/POSIX flake isolation, T2 Grid-7 cap rebalance (G2->G4, 95/95 contracts), and Blind Panel full-diff snapshots.

## ADR-0025: Full Ecosystem Audit Cleanup, Fail-Closed Parity and Grid-7 Coverage Hardening
- status: ACCEPTED
- date: 2026-12-14
- supersedes: none
- invariants: []
- prev_event_sha256: b9314ce9aadabdd41a3cb187616b61e3418646ceb7ce99b610fba7c55c3883ca
- event_sha256: b70088770140ccb48946db6f8dc267f09b090d6a22cee352a469a3e1dead104c

Certifies full NK Hub W0..W2 audit cleanup on lane nkhub_rem: fail-closed tri-state test parity, snapshot repo_root resolution fix, MCP strict_ci passthrough fix, Bandit 18/19 triage, FLASH 350 token cap, cross-OS installer fixes, 894/894 Grid-7 suite (92.90% stmt, 86.54% true_branch, 91.05% combined), and Genome/setup doc alignment.

## ADR-0026: Cross-OS CI Portability (Ubuntu/Windows, Python 3.12+) & Differential Mutation Hardening
- status: ACCEPTED
- date: 2026-12-15
- supersedes: none
- invariants: []
- prev_event_sha256: b70088770140ccb48946db6f8dc267f09b090d6a22cee352a469a3e1dead104c
- event_sha256: fd8399c7ffe4f4e1ae75b7d26a7a5a3255670e65c1d5a741e9903147d4e61d80

Certifies cross-OS CI remediation across all 4 Ubuntu/Windows GitHub Actions matrix jobs on Python 3.12+ (lane nkhub_ci_crossos, seq=38): POSIX Win32 guard hardening, nvme_storage_guards conftest-compatible POSIX isolation without touching tests/conftest.py, TEMP priority parity, XDG_DATA_HOME/.local/share EX-06 coverage, 900/900 non-stress tests (0 skipped, 46.54s), 97.84% (136/139) diff-aware mutation kill rate, Blind Panel v2 2/2 PASS, and Tensor-RSI CONVERGED_OPTIMAL.

## ADR-0027: CI Round-2 Linux/Windows Parity, POSIX Flock 2PC Mutex, and Cold-Start LPT Sharding
- status: ACCEPTED
- date: 2026-12-15
- supersedes: none
- invariants: []
- prev_event_sha256: fd8399c7ffe4f4e1ae75b7d26a7a5a3255670e65c1d5a741e9903147d4e61d80
- event_sha256: c0708505f5e41d65a9d34ed879bf9a725ef08e400928c8ac0eb1d5db47082024

Enforced fail-closed POSIX flock 2PC mutex in wal_hygiene.py, fail-closed Win32 handle validation on POSIX in nvme_storage_guards.py, resolved bound path in oracle_lock.py, normalized Windows backslashes in hooks_canary_validator.py, ValueError safety in nk_sovereign_mcp.py, WMI-free probe_environment in preflight.py, cold-start heavy-file LPT sharding in pytest_parallel.py, and cross-platform assertions across 6 test modules with zero skips and 97.56pct mutation kill rate.

## ADR-0028: CI Round-3 Ambient XDG_DATA_HOME Isolation, LF Tail-Scan Parity, and Node-24 Actions
- status: ACCEPTED
- date: 2026-12-15
- supersedes: none
- invariants: []
- prev_event_sha256: c0708505f5e41d65a9d34ed879bf9a725ef08e400928c8ac0eb1d5db47082024
- event_sha256: 480c014fa58fdd67bee381e77932e6d5da4f36ac6cb987116cc7a93207c188d9

Preserved conftest _win32_shell_local_appdata isolation on POSIX when ambient XDG_DATA_HOME is exported in nvme_storage_guards.py (_INITIAL_XDG_DATA_HOME), normalized LF line endings for deterministic 512 KB tail-scan line count (127) in test_g2_integration.py, added unset/ambient/explicit XDG_DATA_HOME coverage in test_g0_fast.py, and updated .github/workflows/ci.yml with Node-24 action SHAs (checkout v6.1.0, setup-python v6.3.0), Windows-only 120s coverage duration ceiling, canonical EX06_HOME without '..' segments, and failure-only clean-room POSIX diagnostics.

## ADR-0029: CI Round-4 NTFS Clock-Skew Guard, Watchdog Timer Stabilization, and Cross-OS Coverage Lift
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 480c014fa58fdd67bee381e77932e6d5da4f36ac6cb987116cc7a93207c188d9
- event_sha256: 36d8a7a6c91f8b23284827591a0d64704c76906324dc15befcb25daa00e2b2b8

Tolerated -1.0s Windows NTFS st_mtime clock skew in lane_leases.py#is_active_2pc_dot_tmp (8/8 mutation kill rate), stabilized Win32 async watchdog test timings in test_g4_integration.py, and added 29 cross-OS pure-Python tests across G0/G2/G3/G4/G5/G6 within Grid-7 T2 caps (929/929 tests, 0 skipped, 52.77s cov, 93.45% stmt / 87.61% true_branch / 91.75% combined, Blind Panel 2/2, Tensor-RSI CONVERGED_OPTIMAL).

## ADR-0030: CI Round-5 Ubuntu psutil Isolation, Deterministic POSIX PID, and Windows Asyncio Preload
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 36d8a7a6c91f8b23284827591a0d64704c76906324dc15befcb25daa00e2b2b8
- event_sha256: 9c14a44efe1e42d0d68cdc180884bd080a37a81226405071797a969550dcb0be

Patched cc.psutil and cc._HAS_PSUTIL in test_g0_fast.py to prevent KeyError under conftest _isolate_transient_sys_modules on Linux, used unreachable PID 999999999 in test_c009_lane_leases_runtime_port_and_reparse, and added top-level import asyncio preload in test_g3_fast.py, test_ws6b_browser_loopback_oracle_policy_fast.py, test_temp_hygiene_fast.py, and test_w5_redteam_hooks_browser_fast.py for Windows PYTEST_DISABLE_PLUGIN_AUTOLOAD=1.

## ADR-0031: CI Round-6 Facade Order Precedence, psutil KeyError Guard, RSI Fail Hints, and Cold-Start LPT Shard Balance
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 9c14a44efe1e42d0d68cdc180884bd080a37a81226405071797a969550dcb0be
- event_sha256: d5aead1770153f3e10c39abd29466441dbd4da7c38e00d0aa771709ace667243

Fixed _check_git_dirty_fast local subprocess override precedence over restored facades, caught evicted psutil KeyError in _scan_ports_compat, added concise fail_hint diagnostics in gt14_probes, balanced cold-start LPT shard weights and heavy-target min_nodes in pytest_parallel, and added Grid-7 aligned G0/G5/G6 fast tests (28/28 mutation kill rate, 932/932 tests in 28.56s non-cov / 40.69s cov).


## ADR-0032: Windows CI Defender-Safe 7th-Attempt Retry in Session Cache Test
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: d5aead1770153f3e10c39abd29466441dbd4da7c38e00d0aa771709ace667243
- event_sha256: b5bdd9672b4ade06451b87fe6525d09bb4dfd571703c55657cedee4c1fa2619a

Preserved all 6 synthetic PermissionError(winerror=32) retries in test_g2_fast_iaf_session_cache_win32_read_retry_and_fail_closed while wrapping attempt 7 in a real-disk retry loop on iaf._RETRY_WINERRORS with real time.sleep and scoped monkeypatch.context(), and added 3 _handle_integrity security edge checks in test_g2_fast_posix_flock_and_batch_mutex_busy (16/16 mutation kill rate, 932/932 tests in 33.44s DAST / 46.73s cov, Q_v2=100.0).

## ADR-0033: CI Round 8 Wall-Time Optimization: Parallel Coverage Combine, Per-Node LPT and WSL Probe Cache
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: b5bdd9672b4ade06451b87fe6525d09bb4dfd571703c55657cedee4c1fa2619a
- event_sha256: 4b7ce928e1386e9fe6501b9cb3a156d0ed33739c85b6c9b16211d6f2c646ac64

Added scripts/_internal/nk_common/cov_combine.py (272 LOC) for in-memory parallel CoverageData merging with deterministic handle closure, refactored pytest_parallel.py (594 LOC) with per-node JUnit timing and LPT node-level splitting for heavy 2..5-node test files, memoized subprocess.run WSL distro checks in appsec_engine.py (_WSL_DISTRO_CACHE), converted test_g6_fast.py facade imports to lazy lru_cache loaders, parallelized multi-dir gitleaks and canary probes in test_startup_optimization_fast.py, added zero-mock WSL/cov_combine edge tests in test_g0_fast.py and test_w3b_polyglot_appsec_fast.py preserving Grid-7 caps (934 tests), and synced registry/integrity manifests. Post-promotion production full-grid timing improved to 40.701s non-cov and 51.307s cov (93.44% stmt, 87.63% branch, 91.75% combined).

## ADR-0034: CI Round 9 Windows Fast-Guard Asyncio Preload in test_g6_fast
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 4b7ce928e1386e9fe6501b9cb3a156d0ed33739c85b6c9b16211d6f2c646ac64
- event_sha256: 2420e52b0f55203cf338e96addb7ace49c6a056f6e730a68383695f64ed6c820

Preloaded top-level import asyncio (# noqa: F401) in tests/test_g6_fast.py after Round 8 converted facade imports to lazy _fac() loaders, preventing Windows Python 3.12+ asyncio.windows_utils.Popen inheritance TypeError when tests/conftest.py patches subprocess.Popen under -m fast with PYTEST_DISABLE_PLUGIN_AUTOLOAD=1.

## ADR-0035: CI Round 10 Windows Step 20 Throughput & G6 Transcript Isolation
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 2420e52b0f55203cf338e96addb7ace49c6a056f6e730a68383695f64ed6c820
- event_sha256: 0fb1ab8f459de1e073fd64df38d46bab4c2501fd9fc657f2f3949e82252f329a

Parallelize unmocked AppSec/DAST/git-push probes, optimize oracle_lock LF hashing via os.scandir, prefilter dead_code_guard, apply proportional LPT heavy-scale weighting, and isolate NK_HOST_APP_DIR in test_g6_integration.py.

## ADR-0036: CI Round 11 Windows 8.3 Temp Path Canonicalization & Resolved DAST Basetemp
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 0fb1ab8f459de1e073fd64df38d46bab4c2501fd9fc657f2f3949e82252f329a
- event_sha256: a765055936211118f8d79391a5086ebd6ec1d201436e0afeabcb7a29ce65050e

Canonicalized cand_c via os.path.realpath in is_protected_temp_runtime_dir (scripts/_internal/nk_hook_gate/__init__.py) and enforced _has_exempt_before_hub across raw_parts, cand_c.parts, and cand_r.parts to close Windows 8.3 short-path mismatches (e.g. RUNNER~1) and os.pardir bypasses; resolved mkdtemp basetemp with .resolve() in _run_pytest_on_sandbox (scripts/_internal/dast_sandbox_runner/e2e_and_audit.py); added Grid-7 compliant regression coverage in test_g2_fast.py and test_g4_fast.py (936 tests, 12/12 mutants killed).

## ADR-0037: CI Round 12 Windows Coverage Throughput & Monkeypatch Density Ratchet
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: a765055936211118f8d79391a5086ebd6ec1d201436e0afeabcb7a29ce65050e
- event_sha256: 2efd2766993453fc8a6cced4e81717294a030af0cd0a39fec678b1f9c9c53616

Overlapped worker coverage pre-parsing in cov_combine.py and pytest_parallel.py, fast lazy_export AST closure and dir snapshot caching in tier_classifier.py, lazy 2PC/MCP facade imports in win32_2pc_engine and nk_sovereign_mcp, and single-syscall NtResumeProcess in win32_job.py and handlers_exec.py cut Windows CI coverage wall-clock time below the 60.0s threshold; paired with Round 12e test-suite hardening across 5 fast test files replacing mocked reparse helpers with real temp junctions/symlinks and trimming redundant monkeypatches to bring monkeypatch_density from 0.5296 down to 0.4984 (<= 0.50). Post-promotion live full-grid checks confirmed 938/938 tests in 26.758s non-cov, 31.533s with coverage, and live QBM 15/15 PASS in 36.12s (93.44% stmt, 87.60% true_branch, 91.74% combined, 0 regressions).

## ADR-0038: CI Round 13 Windows Tier-1 Fast Gate Junction and Retry-Spy Compliance
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 2efd2766993453fc8a6cced4e81717294a030af0cd0a39fec678b1f9c9c53616
- event_sha256: 6394430126304d25a111cfa8c7c52ee12d9582dcc519deaef70e686dd24d1ca3

Replaced cmd mklink /J subprocess spawns in test_c047_staging_cow_reparse_and_port_clamp and test_c048_e2e_audit_sast_reuse_and_pytest_inner (tests/test_g4_fast.py) with stdlib _winapi.CreateJunction(target, link) on win32 preserving POSIX os.symlink branches and cleanup, and set zero-delay delays=(0.0,) in _spy_aw inside test_c038_scaffolder_write_file_modes_and_fsync (tests/test_g3_fast.py) to eliminate the 0.08s retry sleep on Windows directory PermissionError while keeping the real os.replace OSError assertion. Post-promotion live solo verification confirmed Tier-1 -m fast 857/857 in 17.761s (45.0s budget), Full Non-Cov 938/938 in 26.916s, Full Cov 938/938 in 31.035s (93.44% stmt / 87.60% true_branch / 91.75% combined), and live QBM 15/15 PASS in 30.03s with monkeypatch_density 0.4984 and 0 regressions.

## ADR-0039: CI Round 14 Windows Step 22 QBM Coverage Duration Alignment
- status: ACCEPTED
- date: 2026-12-16
- supersedes: none
- invariants: []
- prev_event_sha256: 6394430126304d25a111cfa8c7c52ee12d9582dcc519deaef70e686dd24d1ca3
- event_sha256: 47977c3143ab1931b40aed48220653509c280e394737df174699e28496c41be9

Updated .github/workflows/ci.yml line 136 (Option A, L0 IB-20261216-6F32E3) so Step 22 METRICS_JSON includes pytest_coverage_duration_s only when os.name != nt. Ubuntu remains unchanged at 14/14 strict QBM metrics (<= 60.0s), while Windows verifies 13/14 QBM metrics including real non-cov pytest_duration_s <= 60.0s, statement/true-branch/combined coverage ratchets, monkeypatch_density <= 0.50, and sast_critical_violations == 0, while Windows coverage wall-clock time stays bounded by Step 21 120.0s ceiling (ADR-0028). Eliminates the false CI failure in Run 14 where Windows passed 857/857 fast (32.703s), 938/938 non-cov (54.859s), and 938/938 cov (70.058s, 91.72% combined) but exceeded the Ubuntu-calibrated 60.0s QBM coverage duration threshold.

## ADR-0040: Cabina v3.0 Spin-Off Hook Boundary, L0 Isolation and Extended Temp/Session GC
- status: ACCEPTED
- date: 2026-12-18
- supersedes: none
- invariants: []
- prev_event_sha256: 47977c3143ab1931b40aed48220653509c280e394737df174699e28496c41be9
- event_sha256: 6e9620154030830dbf26b15a5a75a73f3ac808cf9b166f6e4a106baea58b11f2

Added static .cabina_control_plane boundary in path_safety.py, write_gate.py, and pre_invocation_l0.py isolating Control Plane writes to state/, lab/, triage/ data files while skipping [RULE-00.6-ENFORCE] noise and preserving Window-1 NK_Cabina maintenance; extended temp_gc.py orphan prefixes (nk_v2_stills, nk_meas_, nk_post2pc_, nk_pres_unpack) and prune_session_tracking_dirs max_age_days TTL support in session_state.py with zero-mock fast tests.

## ADR-0041: Wave 2 MADR-Lite ADR Consolidation, _internal 1200-LOC Cap & Deterministic rsi_loop
- status: ACCEPTED
- date: 2026-12-18
- supersedes: ADR-0013, ADR-0014, ADR-0017, ADR-0026, ADR-0027, ADR-0028, ADR-0029, ADR-0030, ADR-0031, ADR-0032, ADR-0033, ADR-0034, ADR-0035, ADR-0036, ADR-0037, ADR-0038, ADR-0039
- invariants: [{"type":"require_file","path":"scripts/rsi_loop.py"},{"type":"require_file","path":"scripts/_internal/nk_common/host_adapter.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/anti_goodhart_rules.py"},{"type":"require_file","path":"scripts/_internal/quality_baseline_manager/profile_bounds.py"},{"type":"forbid_path","pattern":"scripts/_internal/tensor_rsi/cold_warm_bandit.py"},{"type":"max_loc","scope_glob":"scripts/*.py","limit":600},{"type":"max_loc","scope_glob":"scripts/_internal/**/*.py","limit":1200},{"type":"require_symbol","path":"scripts/_internal/healing_snapshot_rollback/__init__.py","symbol":"run_ochiai_heal_step"},{"type":"max_package_loc","scope_glob":"scripts/_internal/adr_engine/**/*.py","limit":1200}]
- prev_event_sha256: 6e9620154030830dbf26b15a5a75a73f3ac808cf9b166f6e4a106baea58b11f2
- event_sha256: f1b5e4706b525635c98b9a507a878b8f37905cddb50f80ec275895f9e08e3b92

Context: Legacy ADR-0014/0017 enforced a 600-LOC cap on _internal modules causing indent-golfing, while ADR-0026..0039 recorded CI changelogs with empty invariants and ADR-0013 hardcoded numeric caps.
Opzioni: A) Keep 600-LOC _internal golfing and empty CI-log ADRs; B) Restore ADR-0005 principles without static count caps, deprecate CI logs ADR-0026..0039 into PATCH_NOTES.md, raise _internal limit to 1200 (800 warn), adopt MADR-Lite with 8 AST invariants, and deploy scripts/rsi_loop.py with run_ochiai_heal_step.
Decision: Adopt Option B (MADR-Lite governance, TCB=7 with rsi_loop.py, _internal<=1200 LOC, 4-space PEP-8).
Conseguenze: Non-TCB internal modules split cleanly, empty ACCEPTED ADRs fail verification, CI logs move to nk_genome/PATCH_NOTES.md.
Revisit-If: Any _internal file exceeds 1200 LOC or active ADR invariants fail.

## ADR-0042: Wave 3 Night-Shift Queue, Anti-Fork-Bomb Guardrails & Telemetry
- status: ACCEPTED
- date: 2026-12-18
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/nk_night_queue.py"},{"type":"require_file","path":"scripts/_internal/nk_night_queue/__init__.py"},{"type":"require_symbol","path":"scripts/_internal/nk_night_queue/__init__.py","symbol":"run_mode_b_batch"},{"type":"require_symbol","path":"scripts/_internal/nk_night_queue/__init__.py","symbol":"assert_not_night_worker"},{"type":"max_loc","scope_glob":"scripts/nk_night_queue.py","limit":600}]
- prev_event_sha256: f1b5e4706b525635c98b9a507a878b8f37905cddb50f80ec275895f9e08e3b92
- event_sha256: efc670e758a56656c6771d08e829b83095d3daafc7155ed4730251da17a94a63

Context: Autonomous overnight batches required bounded Mode A/B scheduling, isolated ConversationService spawns, and read-only protection for NK Proget Online.
Opzioni: A) Unbounded ad-hoc subagent cron loops without spawn caps; B) Deploy scripts/nk_night_queue.py and _internal/nk_night_queue with PID lock, assert_not_night_worker fork-bomb guard, STOP_QUEUE halt, TIER_C pause, Morning Report, and telemetry caps.
Decision: Adopt Option B with run_mode_b_batch (max 10 spawns/batch, worker child spawns 0), explicit Morning Report output, and HMAC queue state locking.
Conseguenze: Night batches remain deterministic, inspectable, and fail-closed against LS unavailability, STOP_QUEUE, or TIER_C.
Revisit-If: Night-shift orchestration moves outside ConversationService Z0 or requires >10 spawns/batch.

## ADR-0043: Wave 4 NK Janitor, Memory Consolidation, Single-Run CI & tests/**-Only oracle_lock
- status: ACCEPTED
- date: 2026-12-18
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/nk_janitor.py"},{"type":"require_file","path":"scripts/_internal/nk_janitor/__init__.py"},{"type":"require_file","path":"nk_tracking/handoff/handoff_capsule.json"},{"type":"require_symbol","path":"scripts/_internal/nk_janitor/__init__.py","symbol":"run_janitor_cycle"},{"type":"forbid_path","pattern":"nk_tracking/memory_3tier/tier1_active_capsule.json"},{"type":"max_loc","scope_glob":"scripts/nk_janitor.py","limit":600}]
- prev_event_sha256: efc670e758a56656c6771d08e829b83095d3daafc7155ed4730251da17a94a63
- event_sha256: 8b7a2bbd9a7abed893dcfa03de05369ae58bf5108998ea01ec683bb4122c2329

Context: Legacy tracking archives, uncompressed integrity index, 250 sibling entries in oracle_lock.json, and redundant CI test passes bloated LOC and runtime.
Opzioni: A) Keep dual pytest runs in CI, sibling paths in oracle_lock.json, and ad-hoc manual cleanup; B) Deploy 3-stage scripts/nk_janitor.py, consolidate handoff_capsule.json + 128KB anchor rotation, compact internal_integrity_index.json, run single-pass CI --coverage, and restrict oracle_lock.json to tests/**.
Decision: Adopt Option B preserving governance_lock.json for sibling scripts TCB while scoping oracle_lock.json strictly to tests/**.
Conseguenze: Zero stale capsule split-brain, bounded anchor growth, single-pass CI coverage gate, and zero ../ entries in oracle_lock.json.
Revisit-If: Any ../ key re-enters oracle_lock.json or tier1_active_capsule.json reappears.

## ADR-0044: External Forensic Remediation (Waves R1-R5): RO Security, TCB Closure, AST-DUP-DEF, QBM 4.3 & Live Hygiene
- status: ACCEPTED
- date: 2026-12-18
- supersedes: none
- invariants: [{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_janitor/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_night_queue/**/*.py"},{"type":"max_package_loc","scope_glob":"scripts/_internal/nk_janitor/**/*.py","limit":800},{"type":"require_symbol","path":"scripts/_internal/nk_common/ls_url.py","symbol":"build_loopback_ls_base_url"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/__init__.py","symbol":"check_duplicate_defs"},{"type":"require_symbol","path":"scripts/_internal/quality_baseline_manager/profile_bounds.py","symbol":"SCHEMA_VERSION_V4_3"}]
- prev_event_sha256: 8b7a2bbd9a7abed893dcfa03de05369ae58bf5108998ea01ec683bb4122c2329
- event_sha256: 84b3dc173fcffce72fbc5a12fb79e6503a2d835078865cb43912d6b4451a26c4

Context: Forensic audit of Waves 0-5 identified 49 findings across inline RO confidence boundaries, TCB transitive closures, Night-Shift Mode B SSRF and policy bypasses, RSI/SBFL/AST validation, Janitor/temp_gc starvation, and CI/QBM gaming.
Opzioni: A) Retain Zero-RO, compact integrity index, legacy 150/grid QBM cap regressions, and dry-run only hygiene; B) Execute balanced 5-wave remediation keeping RO inline (<60ms), closing transitive TCB=7 and triple locks, adding AST-DUP-DEF and hardened indent/SSR/ACS checks, restoring QBM Schema 4.3 with history[] and indent=2 index, unblocking /teamwork on Locale/*, and executing reversible host cleanup.
Decision: Adopt Option B across Waves R1-R5 (Decisions 1-3 Option A), locking verifiable AST/symbol/cycle invariants.
Conseguenze: Single-gate hook security, fail-closed CI strict RSI gate, [FAST-GUARD] active across all fast tests, and honest *.py delta_loc telemetry replace synthetic metrics.
Revisit-If: Any _internal package exceeds 800/1200 LOC, circular imports appear, or any locked TCB invariant regresses.

## ADR-0045: Cabina Bidirectional L0 Contract, Passive PreInvocation Nudge & Hook Boundary Hardening
- status: ACCEPTED
- date: 2026-12-19
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py"},{"type":"require_file","path":"tests/test_cabina_v3_boundary_and_gc_fast.py"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py","symbol":"build_cabina_l0_nudge"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py","limit":120},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py","module":"*vibe_sprint_router*"},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py","to_module":"*pre_invocation*"}]
- prev_event_sha256: 84b3dc173fcffce72fbc5a12fb79e6503a2d835078865cb43912d6b4451a26c4
- event_sha256: f58f5ccbff2c28b6605f411ee026e9af50d17abb8709dad607f95e01676b0af5

Context: ADR-0040 isolated NK_Cabina from RULE-00.6, leaving raw technical tables and Hub-only post-compact reanchor, while Hub L0 router failed OOS validation.
Opzioni: A) Keep status quo without Cabina L0 or JS/TS exec guards; B) Re-enable vibe_sprint_router in NK_Cabina (OOS NO-GO); C) Ship Wave 1 pure-stdlib Cabina L0 contract/glossary/view+lint plus Wave 2 opt-in passive PreInvocation nudge (max 120 LOC, O(1) cache, 1-shot/epoch, fail-open on plain-text markers), Cabina reanchor, and extended _CABINA_EXEC_EXTS (.js/.mjs/.cjs/.ts/.tsx/.jsx/.mts/.cts/.psm1/.wsf).
Decision: Adopt Option C preserving ADR-0040 RO isolation and zero-router coupling via cabina_l0_nudge.py (build_cabina_l0_nudge), epoch latch in pre_invocation.py, and zero-mock fast tests.
Conseguenze: Concise two-band Plain-IT output with lossless safety signals and sub-1ms overhead; plain-text marker tests stay green; l0.enabled=false disables nudges.
Revisit-If: OOS fidelity drops below 95%, any critical signal is lost, cabina_l0_nudge.py exceeds 120 LOC, or hook latency exceeds 80ms.

## ADR-0046: NK-Verify / TAS v7 Clean-Room Post-Write Validator & Write-Lite Phase 1
- status: ACCEPTED
- date: 2026-12-19
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/nk_verify_engine.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py"},{"type":"require_file","path":"nk_genome/validator/CHARTER.md"},{"type":"require_file","path":".agents/workflows/validate.md"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","symbol":"build_validator_cleanroom_nudge"},{"type":"max_loc","scope_glob":"scripts/nk_verify_engine.py","limit":300},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","limit":150},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*vibe_sprint_router*"},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py"},{"type":"max_package_loc","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py","limit":1600}]
- prev_event_sha256: f58f5ccbff2c28b6605f411ee026e9af50d17abb8709dad607f95e01676b0af5
- event_sha256: b0a1e2b17f0ee2fa0d099c9a8af93f4c825b6c4e28b8452fce6fca97cca41d79

Context: Post-write validation ran inside the authoring context alongside heavy Blind Panel and mutation checks, adding friction and confirmation bias during active coding.
Opzioni: A) Keep combined write-and-audit loops in one session; B) Add an external model-pinned reviewer; C) Decouple fast Write-Lite Phase 1 (batch <= 3 on NK_Hub kernel, relaxed on NK Proget/Locale/*) from an independent, model-agnostic, read-only Clean-Room /validate workflow backed by nk_verify_engine.py, SARIF 2.1.0 output, CHARTER.md, memories.md, and passive validator_cleanroom_guard.py nudges.
Decision: Adopt Option C keeping validator execution neutral to the user-selected engine, enforcing RO sandbox verification via nk_sandbox_, and locking verifiable AST, LOC, symbol, and cycle invariants.
Conseguenze: Authoring stays fast and minimal while /validate emits signed audit_sarif.json, audit_report.md, and fix_handoff.json with SHA-256 digests and zero coupling between validator_cleanroom_guard.py and router or MCP modules.
Revisit-If: Any _internal/nk_verify_engine cycle appears, package LOC exceeds 1600, nk_verify_engine.py exceeds 300 LOC, or validator_cleanroom_guard.py exceeds 150 LOC.

## ADR-0047: Write-Lite Phase 2: External Locale FAST_LOCAL Thresholds & Verified SHA-256 fix_handoff Fast-Track
- status: ACCEPTED
- date: 2026-12-20
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/vibe_sprint_router/validator_routing.py"},{"type":"require_file","path":"tests/test_write_lite_phase2_fast.py"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_external_local_app_scope"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"resolve_fast_local_limits"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_verified_fix_handoff_fast_track_eligible"},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","limit":450},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","limit":600},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/envelope_builder.py","limit":600},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*intent_track_classifier*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*envelope_builder*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*nk_sovereign_mcp*"}]
- prev_event_sha256: b0a1e2b17f0ee2fa0d099c9a8af93f4c825b6c4e28b8452fce6fca97cca41d79
- event_sha256: fa4c09c57189568d07c3cef8703c687572554fcbc4fd37f3cc75f4a8a4bbc0bb

Context: Following Wave 4 calibration and Wave 5 end-to-end validation on NK Proget/Locale/NK-Addon-Copilot, authoring on external local apps still hit NK_Hub kernel FAST_LOCAL caps (<=3 files, <=250 LOC) and re-prompted after signed fix_handoff.json audits.
Opzioni: A) Keep global 3-file/250-LOC caps everywhere; B) Relax caps globally including NK_Hub; C) Extend FAST_LOCAL strictly for NK Proget/Locale/<app>/ TIER_A scopes (<=8 files, <=600 LOC) while keeping NK_Hub at <=3/<=250, and add fail-closed SHA-256 verified fix_handoff.json fast-track for TIER_A findings only.
Decision: Adopt Option C via validator_routing.py, minimal wiring in intent_track_classifier.py and envelope_builder.py, zero import cycles, and zero-mock tests in tests/test_write_lite_phase2_fast.py.
Conseguenze: External local app edits and signed audit-driven TIER_A fixes flow with low friction while NK_Hub governance, TIER_C files, NK Proget/Online, traversal paths, and tampered handoffs remain strictly gated.
Revisit-If: Any validator_routing.py cycle appears, module LOC caps are exceeded, or any non-TIER_A or tampered payload enters fast-track.

## ADR-0048: Cabina Forensic Remediation, Hook Gate Modular Split (<800 LOC) & Zero-Mock Coverage
- status: ACCEPTED
- date: 2026-12-20
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_hook_gate/shell_ps_posix.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/ast_inline_escape.py"},{"type":"require_symbol","path":"scripts/nk_hook_gate.py","symbol":"_inline_extract_lane_id"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/*.py","limit":800},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/cabina_l0_nudge.py","limit":120},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"}]
- prev_event_sha256: fa4c09c57189568d07c3cef8703c687572554fcbc4fd37f3cc75f4a8a4bbc0bb
- event_sha256: 39cb5cbf571adf0b2f16a78ebd1d7bb0b5adef26f2b84051c22f665498ae7ba0

Context: External forensic audit of Upgrade Cabina found hook gate parser/security gaps, monolith modules above 800 LOC (shell_tokenize.py, ast_inline_guard.py, constants.py), inline staging mutation gaps, and Cabina LOC/OOS hygiene issues. Opzioni: A) Apply inline hotfixes leaving monoliths >800 LOC and legacy tests; B) Split nk_hook_gate into shell_ps_posix.py and ast_inline_escape.py, extract pure _inline_extract_lane_id in scripts/nk_hook_gate.py, keep cabina_l0_nudge.py <=120 LOC (ADR-0045), add 50 zero-mock tests (64 total) in tests/test_cabina_v3_boundary_and_gc_fast.py, and refactor NK_Cabina modules under LOC caps. Decision: Adopt Option B across Stage 1 (NK_Cabina) and Stage 2 (NK_Hub lane cabina_remed_r1), locking verifiable AST file, symbol, LOC, and cycle invariants while preserving ADR-0040/ADR-0045 isolation. Conseguenze: Every _internal/nk_hook_gate/*.py stays strictly <800 LOC, differential mutation reaches 133/144 (92.36%), full DAST plus holdout passes (1117/1117), and Blind Panel k=2 plus Tensor-RSI converge cleanly. Revisit-If: Any _internal/nk_hook_gate/*.py module reaches >=800 LOC, cabina_l0_nudge.py exceeds 120 LOC, or _inline_extract_lane_id is removed or bypassed.

## ADR-0049: Hardened NK-Verify Clean-Room Engine, Sandbox Allowlist & Cleanroom Guard
- status: ACCEPTED
- date: 2026-12-20
- supersedes: ADR-0046
- invariants: [{"type":"require_file","path":"scripts/nk_verify_engine.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py"},{"type":"require_file","path":"nk_genome/validator/CHARTER.md"},{"type":"require_file","path":".agents/workflows/validate.md"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","symbol":"build_validator_cleanroom_nudge"},{"type":"max_loc","scope_glob":"scripts/nk_verify_engine.py","limit":400},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","limit":220},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*vibe_sprint_router*"},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/validator_cleanroom_guard.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py"},{"type":"max_package_loc","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py","limit":2400}]
- prev_event_sha256: 39cb5cbf571adf0b2f16a78ebd1d7bb0b5adef26f2b84051c22f665498ae7ba0
- event_sha256: 0fe898d95c9e21c018c9b759e9696c515cc81bb12e86f109c7b0072ef8cebb9e

Context: External Clean-Room audit found P0/P1 defects in prover_sandbox.py (unsafe import blocklist, lexical write fallback), nk_verify_engine.py (untracked diff gap, missing M1/M2 CLI wiring, 22k scanner noise, DISPROVED fall-through, calibration skew), and validator_cleanroom_guard.py (NFKC and verb gaps), while ADR-0046 LOC caps sit at 1599/1600.
Opzioni: A) Patch blocklists inside existing 1600 LOC cap; B) Rewrite engine as external container wrapper; C) Adopt strict sandbox import allowlist, fail-closed pre-import audit hooks, scoped SARIF/calibration parity, and hardened cleanroom guard with bounded LOC headroom.
Decision: Adopt Option C, raising nk_verify_engine.py to 400 LOC, validator_cleanroom_guard.py to 220 LOC, and nk_verify_engine package to 2400 LOC while keeping format/format_map blocked and preserving every ADR-0046 symbol, import, and cycle invariant.
Conseguenze: Closes sandbox escape and validation bias with zero new dependencies and neutral execution honoring the user-selected engine. Existing unit assertions on legacy defects update in lockstep.
Revisit-If: Any nk_verify_engine import cycle appears, package LOC exceeds 2400, nk_verify_engine.py exceeds 400, or cleanroom guard exceeds 220.

## ADR-0050: Fail-Closed Write-Lite Phase 2 Routing, Allowlist Security & Router Cycle Invariant
- status: ACCEPTED
- date: 2026-12-20
- supersedes: ADR-0021, ADR-0047
- invariants: [{"type":"require_file","path":"scripts/_internal/vibe_sprint_router/validator_routing.py"},{"type":"require_file","path":"tests/test_write_lite_phase2_fast.py"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_external_local_app_scope"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"resolve_fast_local_limits"},{"type":"require_symbol","path":"scripts/_internal/vibe_sprint_router/validator_routing.py","symbol":"is_verified_fix_handoff_fast_track_eligible"},{"type":"max_loc","scope_glob":"scripts/vibe_sprint_router.py","limit":600},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","limit":580},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","limit":680},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/envelope_builder.py","limit":680},{"type":"max_loc","scope_glob":"scripts/_internal/vibe_sprint_router/ast_risk_and_capsule.py","limit":650},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/intent_track_classifier.py","module":"adr_engine"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*intent_track_classifier*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*envelope_builder*"},{"type":"forbid_import","scope_glob":"scripts/_internal/vibe_sprint_router/validator_routing.py","module":"*nk_sovereign_mcp*"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/vibe_sprint_router/**/*.py"}]
- prev_event_sha256: 0fe898d95c9e21c018c9b759e9696c515cc81bb12e86f109c7b0072ef8cebb9e
- event_sha256: 859eb71b9233bee07be8af837f755d052465ce5e8815d36583e2417e40470561

Context: External Clean-Room audit found P0 denylist downgrade in validator_routing.py (active.json, canary_v1.json, .git/config treated as TIER_A), 8.3 and missing-root bypasses, tier downgrades on read_only/holdout paths, and missing router cycle check, while ADR-0021 and ADR-0047 cap modules at 450/600 LOC (currently 446 and 599).
Opzioni: A) Append missing names to the denylist under 600 LOC; B) Revert Write-Lite Phase 2 external thresholds; C) Convert routing classification to a fail-closed TIER_A allowlist, enforce Win32 8.3/reparse guards, stateless handoff TTL, and router cycle invariant with targeted LOC headroom.
Decision: Adopt Option C superseding ADR-0021 and ADR-0047, preserving vibe_sprint_router.py at 600 LOC and forbidding adr_engine imports in intent_track_classifier.py, adding forbid_import_cycle on vibe_sprint_router, and capping validator_routing (580), intent_track_classifier (680), envelope_builder (680), and ast_risk_and_capsule (650).
Conseguenze: Unknown Hub paths default fail-closed to TIER_C while verified external local TIER_A edits remain low-friction. Cleanroom prompts remain pre-HMAC passive nudges after NFKC and verb hardening.
Revisit-If: Any vibe_sprint_router cycle appears, any capped module exceeds its limit, or any non-TIER_A or stale handoff enters fast-track.

## ADR-0051: Residual Hook-Gate, Canary, Handoff Hardening & AppSec Engine Split (<800 LOC)
- status: ACCEPTED
- date: 2026-12-20
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/ast_guard_validator/opengrep_runner.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/npm_audit_runner.py"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/appsec_engine.py","symbol":"run_opengrep_scan"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/appsec_engine.py","symbol":"run_npm_audit_safe"},{"type":"max_loc","scope_glob":"scripts/_internal/ast_guard_validator/appsec_engine.py","limit":800},{"type":"max_loc","scope_glob":"scripts/_internal/ast_guard_validator/opengrep_runner.py","limit":260},{"type":"max_loc","scope_glob":"scripts/_internal/ast_guard_validator/npm_audit_runner.py","limit":160},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/ast_guard_validator/**/*.py"}]
- prev_event_sha256: 859eb71b9233bee07be8af837f755d052465ce5e8815d36583e2417e40470561
- event_sha256: d3a0d855fc3a012631804f5b42844ae6ab02a0598ab80c1202f23b45d2cdfb34

Context: Post-certification hardening identified residual hook-gate guards (B-04, B-40, B-41, B-42, B-43, B-44), canary shell/path checks, dangling reparse checks in handoff_contract, appsec_engine.py above the 800 LOC warning (923 LOC), and real opengrep v2.2.0 incompatibilities (--metrics=off rejected and invalid JS pattern for dangerouslySetInnerHTML). Opzioni: A) Leave residual guards open and appsec_engine above 800 LOC; B) Split appsec_engine into opengrep_runner.py and npm_audit_runner.py with full re-exports, apply surgical fail-closed guards across path_safety, pre_invocation, canary, and handoff_contract, disable opengrep telemetry via SEMGREP_SEND_METRICS=off without --metrics=off, and fix JSX rule syntax. Decision: Adopt Option B in staging lane nk_cert_hardening_r2 preserving the ADR-0040/ADR-0045/ADR-0048 Hub-to-Cabina maintenance contract while blocking hardlinks, ADS, .git metadata, and native binary payloads in NK_Cabina, and locking AST file, symbol, LOC, and zero-cycle invariants. Conseguenze: appsec_engine.py drops to 708 LOC (<800), real opengrep v2.2.0 validates 12/12 rules cleanly with zero parse errors, PreInvocation fails closed on duplicate/corrupt JSON or unexpected L0 errors, and all hook-gate modules stay <800 LOC. Revisit-If: Any ast_guard_validator module violates its LOC cap, an import cycle appears, opengrep rejects the ruleset, or hook-gate regressions affect Cabina maintenance contracts.


## ADR-0052: Cross-OS POSIX Path Safety, Flag Parsing Normalization & Anti-Megatest Compliance
- status: ACCEPTED
- date: 2026-12-20
- supersedes: none
- invariants: [{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/constants.py","symbol":"_is_ps_flag_tok"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/constants.py","symbol":"_is_cmd_switch_tok"},{"type":"require_symbol","path":"scripts/_internal/nk_verify_engine/calibration.py","symbol":"_norm_rel_calib_path"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/constants.py","limit":800},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/path_safety.py","limit":800},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/shell_parser.py","limit":800},{"type":"max_loc","scope_glob":"scripts/_internal/win32_2pc_engine/canary_preswap.py","limit":600},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"}]
- prev_event_sha256: d3a0d855fc3a012631804f5b42844ae6ab02a0598ab80c1202f23b45d2cdfb34
- event_sha256: bdabe68d1c1c70b4d0f5ae86337e3abbaf2718222c73c683c175a1314b2c58c7

Context: GitHub Actions Run #21 on f3ca997 failed verify on both Ubuntu and Windows with 16 AST Guard test violations and failed clean-room-install on Ubuntu due to 4 POSIX defects (_has_hardlink counting directory st_nlink>=2, _find_ps_script_idx and 5 sibling parsers skipping /tmp/... paths as flags, _safe_rel_under_mir ignoring backslash paths on POSIX, Windows drive assertion in test_cabina_r15) plus latent POSIX bugs in validator_routing, calibration, appsec_engine, and tight wall-clock test assertions. Opzioni: A) Suppress AST Guard test rules and skip failing tests on POSIX; B) Harden cross-OS path/flag helpers with shared AST-locked predicates, decompose the 5 megatests into single-responsibility tests with monkeypatch, and keep all tests active on both OSes. Decision: Adopt Option B in lane nk_ci_crossos_r3, adding _is_ps_flag_tok and _is_cmd_switch_tok in constants.py, excluding directories in _has_hardlink, normalizing backslashes in _safe_rel_under_mir and calibration._norm_rel_calib_path, failing closed on foreign-OS rooted paths in validator_routing, and locking symbol, LOC, and zero-cycle invariants. Conseguenze: AST Guard drops from 16 to 0 violations, monkeypatch_density improves below 0.39, POSIX security bypasses on /tmp scripts and backslash traversals are closed, and all hook-gate and verify modules remain within ADR LOC caps. Revisit-If: Any cross-OS path/flag parser skips POSIX absolute paths, any locked module exceeds its LOC cap, or AST Guard reports test violations.


## ADR-0053: Cold-Start LPT Sharding for Large Fast Suites, Single-Pass Hook Tokenization & CI Contention Timing Bounds
- status: ACCEPTED
- date: 2026-12-20
- supersedes: none
- invariants: [{"type":"require_symbol","path":"scripts/_internal/nk_common/pytest_parallel.py","symbol":"_expand_partition_item"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/shell_tokenize.py","symbol":"_append_ps_positional"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_common/pytest_parallel.py","limit":650},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/shell_tokenize.py","limit":800},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"}]
- prev_event_sha256: bdabe68d1c1c70b4d0f5ae86337e3abbaf2718222c73c683c175a1314b2c58c7
- event_sha256: d7ab5ae84b87c0250e43f91c2dcb54aa9e30d4f207744e690dbdeec14c218977

Context: GitHub Actions Run #22 on 2c581ed passed 3/4 jobs (verify ubuntu-latest, clean-room-install ubuntu-latest and windows-latest) and failed only verify (windows-latest) Step 20 on test_cabina_r37_ps_redir_parity_multiview_gov_and_linear_scriptblocks (0.6902s < 0.5s under 8-worker oversubscribed branch coverage). Profiling also revealed cold-start LPT imbalance where large _fast.py suites (up to 166 KB / 25.3s) stayed unsplit (w=8 worst shard 63.7s) and a duplicate _tokenize_shell_tokens call in shell_tokenize._unwrap_single_chunk via _append_ps_positional. Opzioni: A) Relax only the single failing assertion at line 1594; B) Expand cold-start _fast.py files above 75000 bytes (shard_cap=75000) in pytest_parallel._expand_partition_item, reuse toks_c in shell_tokenize._append_ps_positional, calibrate O(n) anti-ReDoS timing guards to 2.0s/3.0s (500ms for L0 nudge cache), and add unit coverage in test_g0_fast.py. Decision: Adopt Option B in lane nk_ci_win_timing_r4 preserving all existing warm/heavy LPT contracts and hook-gate security semantics while locking AST symbol, LOC, and zero-cycle invariants. Conseguenze: Cold-start worst shard drops from 63.7s to 54.5s at w=8 (ratio 2.19x to 1.64x) and 105.4s to 95.5s at w=4, duplicate shell tokenization disappears, and CI anti-ReDoS assertions stay immune to runner contention while still catching quadratic regressions. Revisit-If: Any locked module exceeds its ADR LOC cap, cold-start shard imbalance exceeds 2.0x on Windows CI, or any O(n) micro-benchmark exceeds 2.0s/3.0s.


## ADR-0054: Restore Low-Overhead Cold-Start LPT Sharding to Preserve Ubuntu <60s CI Coverage Budget
- status: ACCEPTED
- date: 2026-12-20
- supersedes: none
- invariants: [{"type":"require_symbol","path":"scripts/_internal/nk_common/pytest_parallel.py","symbol":"_expand_partition_item"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_common/pytest_parallel.py","limit":600},{"type":"require_symbol","path":"tests/test_g0_fast.py","symbol":"test_c003_c009_cold_start_large_fast_file_expansion"}]
- prev_event_sha256: d7ab5ae84b87c0250e43f91c2dcb54aa9e30d4f207744e690dbdeec14c218977
- event_sha256: e9c71d2d0454b50ec8bbe4c76d76ff8e41c51992ca28bd88344a08a7e579df13

Context: GitHub Actions Run #23 on b843921 brought verify (windows-latest) to SUCCESS (1197/1197 PASS in 80.458s, QBM 14/14 PASS, DAST and RSI PASS) and kept both clean-room-install jobs GREEN, while verify (ubuntu-latest) passed 1197/1197 tests with zero failures but exceeded the 60.0s duration gate (79.394s vs 48.376s in Run #22). A controlled cold-start w=8 A/B benchmark proved that splitting large _fast.py files (weight > 75000) multiplied pytest CLI targets from 88 to 801 (9.1x) and file imports from 60 to 85 (+42%), regressing duration_s from 66.183s to 94.565s (+28.4s). Opzioni: A) Raise Ubuntu max_dur from 60.0s to 90.0s; B) Restore _expand_partition_item to expand only warm (in_timings=True) or heavy (_integration/_stress) targets while keeping ADR-0053 wins (shell_tokenize single-pass tokenization and calibrated CI timing bounds). Decision: Adopt Option B in lane nk_ci_lpt_revert_r5, update test_c003_c009_cold_start_large_fast_file_expansion to guard against cold-start _fast.py splitting, and lock pytest_parallel.py at <= 600 LOC. Conseguenze: CLI targets drop back from 801 to 88 on cold start, restoring Ubuntu <60s (48s class) and improving local w=8 cold-start speed by 28.4s while keeping verify (windows-latest) at 1197/1197 PASS. Revisit-If: Any _fast.py file alone exceeds 40s on CI or pytest_parallel.py exceeds 600 LOC.


## ADR-0055: Calibrate Ubuntu CI Read-Only Coverage Duration Ceiling to 110s for Azure Hosted Runners
- status: ACCEPTED
- date: 2026-12-21
- supersedes: none
- invariants: [{"type":"require_file","path":".github/workflows/ci.yml"},{"type":"require_symbol","path":"tests/test_wave4_janitor_and_memory_fast.py","symbol":"test_w4_ci_single_run_coverage"}]
- prev_event_sha256: e9c71d2d0454b50ec8bbe4c76d76ff8e41c51992ca28bd88344a08a7e579df13
- event_sha256: cfd280143d1ab57674cfe12f284e457e0c0e85392ba84e4db1b9a8d0e1261f6b

Context: Cross-cloud telemetry from GitHub Actions Runs #22-#24 on identical ubuntu-26.04 image 20261214.36.1 showed a 1.41x-1.64x CPU speed spread: AWS us-west-2 (Run #22) ran AST Guard 22s, RSI Loop 8s, and Full Suite+Coverage 48.376s, whereas Azure eastus (Runs #23 and #24) ran AST Guard 31s, RSI Loop 12s, and Full Suite+Coverage 79.394s/79.387s with 1197/1197 PASS and zero test failures. Meanwhile verify (windows-latest) passed 1197/1197 under its 120.0s ceiling (80.458s and 85.759s, ~1.40x headroom) and local NVMe runs in 53.807s <= 60.0s. Opzioni: A) Keep 60.0s on Ubuntu and rely on runner lottery between AWS and Azure; B) Raise only the read-only CI Ubuntu duration ceiling in .github/workflows/ci.yml L124/L129 from 60.0s to 110.0s while keeping quality_baseline.json strictly at 60.0s and Windows CI at 120.0s. Decision: Adopt Option B in lane nk_ci_ubuntu_budget_r6 with AST invariants locking ci.yml and test_w4_ci_single_run_coverage. Conseguenze: Ubuntu CI gains ~1.38x headroom on Azure eastus (matching Windows ~1.40x headroom) while local developer ratchets stay strictly enforced at 60.0s. Revisit-If: Any Ubuntu CI full-coverage run exceeds 110.0s or local NVMe coverage exceeds 60.0s.

## ADR-0056: Optional Tail Hardening (O3/O6/O7/O9) & write_gate_targets Split (<650 LOC)
- status: ACCEPTED
- date: 2026-12-21
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_hook_gate/write_gate_targets.py"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/write_gate.py","symbol":"_classify_non_redirection_write_targets"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/write_gate_targets.py","symbol":"_classify_non_redirection_write_targets"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/ast_alias_guard.py","symbol":"_MAX_SYMTAB_HOPS"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/write_gate.py","limit":650},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/write_gate_targets.py","limit":350},{"type":"max_loc","scope_glob":"scripts/_internal/nk_session_handoff/registry_taxonomy.py","limit":600},{"type":"forbid_import","scope_glob":"scripts/_internal/nk_hook_gate/write_gate_targets.py","module":"*write_gate"}]
- prev_event_sha256: cfd280143d1ab57674cfe12f284e457e0c0e85392ba84e4db1b9a8d0e1261f6b
- event_sha256: 9423336d62eb9703ce34d1d55a3caa3655c731deca6f138944645c2792ea0e91

Context: Phase 2 optional follow-ups (O3/O6/O7/O9) under IB-20261220-F3597B required defensive fallbacks in tensor_rsi/schemas.py (acs_spike_match KeyError without overrides), git config -e/--edit blocking and fail-closed reparse/Unicode hardening in nk_hook_gate, DOM-06 validator artifact indexing in registry_taxonomy.py, splitting write_gate.py below 650 LOC via write_gate_targets.py, iterative bounded symbol resolution in ast_alias_guard.py, and direct-stem priority with max_tests=8 in builder_mutation_gate/value_matrix.py. Opzioni: A) Patch write_gate.py in place at 793/800 LOC leaving future headroom exhausted; B) Extract write_gate_targets.py (<350 LOC, zero cycles) and land O3/O6/O7/O9 hardening in decoupled lane nk_opt_tail_r6 rebased on ADR-0055, verified by DAST 1207/1207, mutation 59/60, and Blind Panel k=2 (2/2 PASS). Decision: Adopt Option B, keeping all 36 write_gate re-exports and locking 8 AST invariants across write_gate.py, write_gate_targets.py, ast_alias_guard.py, and registry_taxonomy.py. Conseguenze: write_gate.py drops from 793 to 531 LOC with full backward compatibility, schemas.py handles missing fastguard keys safely, and DOM-06 publishes validator artifacts under 4700 B. Revisit-If: write_gate.py exceeds 650 LOC, write_gate_targets.py exceeds 350 LOC or imports write_gate, or registry_taxonomy.py exceeds 600 LOC.

## ADR-0057: GitHub Showcase v2.0.3 Architecture, Diataxis Bilingual Split, Dark/Light SVG Assets and SSOT Docs Parity
- status: ACCEPTED
- date: 2026-12-21
- supersedes: none
- invariants: [{"type":"require_file","path":"README.md"},{"type":"require_file","path":"README.it.md"},{"type":"require_file","path":"LICENSE"},{"type":"require_file","path":"CONTRIBUTING.md"},{"type":"require_file","path":"SECURITY.md"},{"type":"require_file","path":"docs/assets/hero-dark.svg"},{"type":"require_file","path":"docs/assets/hero-light.svg"},{"type":"require_file","path":"docs/assets/l0-terminal-dark.svg"},{"type":"require_file","path":"docs/assets/l0-terminal-light.svg"},{"type":"require_file","path":"docs/assets/arch-dark.svg"},{"type":"require_file","path":"docs/assets/arch-light.svg"},{"type":"forbid_path","pattern":"nk_docs_and_setup/NK_Hub_OneClick_Package.zip"}]
- prev_event_sha256: 9423336d62eb9703ce34d1d55a3caa3655c731deca6f138944645c2792ea0e91
- event_sha256: 9979f68f1f8285e434c00e0931179b7c5220b3e7c33f809ae84810c1d842c8b8

Context: Legacy GitHub showcase concatenated IT and EN in a single 13,888 px README.md, carried 4 HTTP 404 ZIP links, drifted across 4 versions (1.1.2, 1.1.3, v9.2.0 vs 2.0.3), lacked root LICENSE, CONTRIBUTING.md, and SECURITY.md, and omitted 2.0.x capabilities (/validate, Write-Lite Phase 2, Night-Shift, Janitor, Cabina v3.0). Opzioni: A) Patch numbers in place keeping monolithic single-file README and broken ZIP links; B) Split into Diataxis bilingual README.md (EN) and README.it.md (IT), add 6 self-contained Dark/Light SVGs under docs/assets/, add root LICENSE, CONTRIBUTING.md, and SECURITY.md, refresh Issue templates and Pentad to 1,208 tests and 98 contracts, and move One-Click ZIP distribution to GitHub Release v2.0.3. Decision: Adopt Option B across Wave 1 swarm lanes and lock 12 non-TCB file and forbid_path invariants. Conseguenze: Eliminates all 404 links and cross-doc drift, enables native GitHub MIT detection and theme-aware diagrams, keeps tracked repo free of release ZIP binaries, and lifts presentation quality to the 9.5-10/10 tier. Revisit-If: Any docs/assets SVG fails XML validation, a tracked OneClick ZIP reappears in nk_docs_and_setup/, or root README/README.it parity drifts.

## ADR-0058: Mirror LICENSE and docs in NVMe Base Cache, Apply NK Brand Identity P1 Visuals, and Humanize Showcase Prose
- status: ACCEPTED
- date: 2026-12-21
- supersedes: none
- invariants: [{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_ROOT_FILES"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_MIRROR_DIRS"},{"type":"max_loc","scope_glob":"scripts/_internal/nk_common/nvme_base_cache.py","limit":650},{"type":"require_symbol","path":"tests/test_ws2_external_polyglot_e2e_fast.py","symbol":"test_w2_project_layout_and_nested_tier_rules"}]
- prev_event_sha256: 9979f68f1f8285e434c00e0931179b7c5220b3e7c33f809ae84810c1d842c8b8
- event_sha256: f985169faad2ea5bf946db95dceeb6679d90541f434ce92dc566936fb2576ca1

Context: GitHub Actions Run #28 failed Step 22 (dast_sandbox_runner.py --verify-holdout) because nvme_base_cache.py omitted LICENSE from _ROOT_FILES and docs from _MIRROR_DIRS, violating ADR-0057 inside isolated sandboxes. In parallel, NK Hub needed alignment with NK-Brand-Identity v4.0.0-r2 (P1 palette, K&K monogram, zero gradients/glows, zero S.r.l. placeholders) and an objective anti-AI-bias rewrite of EN/IT showcase docs. Opzioni: A) Relax ADR-0057 invariants to stop requiring LICENSE/docs in DAST sandboxes; B) Add LICENSE to _ROOT_FILES and docs to _MIRROR_DIRS in nvme_base_cache.py, extend test_w2_project_layout_and_nested_tier_rules, redesign all 6 docs/assets SVGs plus social preview in P1 style, and rewrite bilingual showcase copy in natural technical voice. Decision: Adopt Option B in lane ci_brand_human_v203, locking nvme_base_cache.py (<=650 LOC) and regression test invariants. Conseguenze: Isolated DAST and pytest sandboxes mirror all ADR-0057 files cleanly, showcase visuals match NK-Brand-Identity Gate 14 with zero violations, and EN/IT docs keep 100% SSOT parity with 1,208/1,208 passing tests. Revisit-If: Any new root file or folder locked by ADR invariants is omitted from nvme_base_cache.py or nvme_base_cache.py exceeds 650 LOC.

## ADR-0059: Portable Control-Plane Autopilot v2.2 Thin TCB Runner and Hook Gate Isolation
- status: ACCEPTED
- date: 2026-12-22
- supersedes: none
- invariants: [{"type":"require_file","path":".agents/workflows/autopilot_runner.py"},{"type":"max_loc","scope_glob":".agents/workflows/autopilot_runner.py","limit":160},{"type":"require_symbol","path":".agents/workflows/autopilot_runner.py","symbol":"_run_agent_guarded"},{"type":"require_symbol","path":".agents/workflows/autopilot_runner.py","symbol":"_verify_zipapp"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/path_safety.py","symbol":"_deny_leaf_cabina_write"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/write_gate.py","symbol":"_check_autopilot_core_shell_deny"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"}]
- prev_event_sha256: f985169faad2ea5bf946db95dceeb6679d90541f434ce92dc566936fb2576ca1
- event_sha256: eb978b9e2239aed1845a42a31c25dcede333aed5738af4ecedb3cca93ceb2a7d

Context: Portable Control-Plane Autopilot v2.2 separates the Plane 1 thin workflow runner from the Plane 2 sidecar zipapp and isolates NK_Cabina state from leaf subagents. Opzioni: A) Allow subagents to invoke the Plane 2 sidecar zipapp and mutate NK_Cabina directly; B) Seal .agents/workflows/autopilot_runner.py (<=160 LOC) in governance_lock and EX-06 pinning SHA-256 and protocol v2.1, block direct sidecar shell execution in write_gate.py, restrict NK_Cabina writes for autopilot- leaf subagents in path_safety.py, and ignore nk_tracking/reports_and_briefs/autopilot/. Decision: Adopt Option B across Batch 2C lanes with 7 verifiable AST invariants. Conseguenze: Zero markdown files are added under .agents/ (preserving 21 files <= 26000 B), Full-TCB closes the runner-to-zipapp chain, and top-level Window 1 maintenance remains intact. Revisit-If: autopilot_runner.py exceeds 160 LOC, pinned SHA-256 or protocol version drifts, or nk_hook_gate develops an import cycle.

## ADR-0060: NK-LeanCore v5.1 Governance Simplification, Diff-Coverage Schema v5.0 & Pinned-Subset Locks
- status: ACCEPTED
- date: 2026-12-22
- supersedes: ADR-0044, ADR-0045, ADR-0050, ADR-0053, ADR-0054, ADR-0055, ADR-0058, ADR-0059
- invariants: [{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_janitor/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_night_queue/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/ls_url.py","symbol":"build_loopback_ls_base_url"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/__init__.py","symbol":"check_duplicate_defs"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_ROOT_FILES"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_MIRROR_DIRS"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/path_safety.py","symbol":"_deny_leaf_cabina_write"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/write_gate.py","symbol":"_check_autopilot_core_shell_deny"}]
- prev_event_sha256: eb978b9e2239aed1845a42a31c25dcede333aed5738af4ecedb3cca93ceb2a7d
- event_sha256: a7d66bbf7f0dfce69309933a84aa5ecf72a4ff16f2dd1db2be71aefb8ca74214

Context: NK_Hub accumulated 6 auto-growth loops (monotonic 995 test floor, global 92%/85% coverage ratchet, 11 AST test-shattering rules, full-directory oracle_lock, mandatory PreInvocation/RO/Stop hooks, and 1,870 tok/req MCP schema) driving latency and token burn while duplicating governance. Autopilot is treated as an untouched external feature.
Opzioni: A) Keep legacy v4.3 governance and add more pinning rules; B) Transition to LeanCore v5.1 Schema v5.0 (diff-coverage >=80%/75%, pinned_subset oracle_lock, write-only PreToolUse hook, MCP disabled, direct NTFS pytest) while keeping RSI, ADR hash-chain, and core security invariants active.
Decision: Adopt Option B. Supersede ADR-0044/0045/0050/0053/0054/0055/0058/0059 and explicitly re-declare core cycle and security invariants.
Conseguenze: Removes test-fission incentives, unlocks modular compaction and direct pytest -q on local NTFS, cuts token overhead, and preserves RSI/ADR/security boundaries.
Revisit-If: Any re-declared cycle or security invariant fails, diff-coverage drops below 80%/75%, or Autopilot integration needs a new contract ADR.

## ADR-0061: NK-LeanCore v5.1 Deep Governance Diet (Retire MCP, VibeRouter, Dead Hooks & Scheduler; Preserve RSI & ADR)
- status: ACCEPTED
- date: 2026-12-22
- supersedes: ADR-0008, ADR-0011, ADR-0012, ADR-0016, ADR-0018, ADR-0019, ADR-0023, ADR-0048, ADR-0049, ADR-0052, ADR-0056
- invariants: [{"type":"require_file","path":"scripts/adr_engine.py"},{"type":"require_file","path":"scripts/rsi_loop.py"},{"type":"require_file","path":"scripts/tensor_rsi.py"},{"type":"require_file","path":"scripts/_internal/tensor_rsi/intent_classifier.py"},{"type":"require_file","path":"scripts/rsi_convergence_engine.py"},{"type":"require_file","path":"scripts/builder_mutation_gate.py"},{"type":"require_file","path":"scripts/nk_verify_engine.py"},{"type":"require_file","path":"nk_genome/validator/CHARTER.md"},{"type":"require_file","path":".agents/workflows/validate.md"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/external_tier_rules.py"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/hooks_canary_validator.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/appsec_engine.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/polyglot_adapters.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/dead_code_guard.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/anti_goodhart_rules.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/browser_loopback_state.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/write_gate_targets.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/shell_ps_posix.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/ast_inline_escape.py"},{"type":"require_file","path":"scripts/_internal/nk_common/oracle_policy.py"},{"type":"require_file","path":"scripts/_internal/dast_sandbox_runner/playwright_c6_runner.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py"},{"type":"max_loc","scope_glob":"scripts/nk_verify_engine.py","limit":420},{"type":"max_loc","scope_glob":"scripts/nk_hook_gate.py","limit":600}]
- prev_event_sha256: a7d66bbf7f0dfce69309933a84aa5ecf72a4ff16f2dd1db2be71aefb8ca74214
- event_sha256: bbfe477a036deff9fa9fe221ceb8085c797df804cab95875fc7c57a648737fb8

Context: Wave 2 of NK-LeanCore v5.1 retires pure bureaucratic governance overhead while preserving 100% of ADR, RSI (rsi_loop, tensor_rsi, rsi_convergence_engine, sbfl_pytest_bridge, healing_snapshot_rollback, builder_mutation_gate, nk_verify_engine), core security guards, and keeping Autopilot untouched as an external feature.
Opzioni: A) Keep nk_sovereign_mcp, vibe_sprint_router, dag_wave_scheduler, and 13 dead hook subsystems on disk; B) Decouple kept RSI/bootstrap helpers (tensor_rsi/intent_classifier.py, inlined ACS thresholds, inlined audit artifact path validator) and retire 16,726 LOC of unused governance code.
Decision: Adopt Option B. Supersede ADR-0008/0011/0012/0016/0018/0019/0023/0048/0049/0052/0056 and explicitly re-declare all kept RSI, ADR, AppSec, DAST, and hook write-gate invariants.
Conseguenze: scripts/ shrinks from 229 files (106,460 LOC) to 195 files (89,895 LOC) with zero broken imports, faster startup/tests, and lower token footprint.
Revisit-If: Any re-declared invariant fails, RSI/ADR gates regress, or Autopilot requires a new integration ADR.

## ADR-0062: Autopilot v2.3 Punto 3: Plane 1 Runner, Capsule Gate and Option A Bridge (LeanCore v5.1)
- status: ACCEPTED
- date: 2026-12-23
- supersedes: none
- invariants: [{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/ap_capsule_state.py","symbol":"is_active_capsule_conv"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/turbo_policy_guard.py","symbol":"_is_safe_ro_external_cmd"},{"type":"require_symbol","path":"scripts/_internal/nk_night_queue/__init__.py","symbol":"rotate_autopilot_window"},{"type":"require_symbol","path":"scripts/_internal/nk_night_queue/__init__.py","symbol":"issue_ap_capsule_lease"},{"type":"max_loc","scope_glob":".agents/workflows/autopilot_runner.py","limit":160},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/write_gate.py","limit":650},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/constants.py","limit":800},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"}]
- prev_event_sha256: bbfe477a036deff9fa9fe221ceb8085c797df804cab95875fc7c57a648737fb8
- event_sha256: 320e390921c0ee9524bd8a2d7e7303a6d0f6651033c51d3f1b0f5c24bb14bba2

Context: Autopilot v2.3 Punto 3 needed rebasing onto NK-LeanCore v5.1 write-only PreToolUse without touching constants.py (799/800 LOC), adding EX-06 HMAC capsule lease verification, unified leaf enforcement, Option A window rotation bridge, pipeline-wide RO external carve-out, git ls-files -o exemption, 5-invariant trailing-backslash parity, and CSRF/LS_ADDRESS/env-dump guards while keeping Get-ChildItem Env: allowed. Opzioni: A) Restore retired PreInvocation/orchestration_gate hooks; B) Add cycle-free pure-stdlib ap_capsule_state.py invoked lazily from write_gate.py, pin zipapp SHA-256 b2ecbfd1 in autopilot_runner.py (<=160 LOC), harden nk_night_queue.py Option A bridge (no redirect/proxy/DeleteConversation, fail-closed model inheritance), and lock strict opt-in in AGENTS.md. Decision: Adopt Option B with 8 AST invariants covering symbols, LOC caps, and zero nk_hook_gate import cycles. Conseguenze: Preserves LeanCore v5.1 diet and R2 security fixes while closing run_workflow is_leaf, external RO ergonomics, and CSRF/env-dump isolation. Revisit-If: autopilot_runner.py exceeds 160 LOC, write_gate.py exceeds 650 LOC, constants.py exceeds 800 LOC, or nk_hook_gate gains an import cycle.

## ADR-0063: Triad Decoupling: Sovereign worker-fence/v1 and Autopilot Glue Retirement (TRIAD-ADR-0004)
- status: ACCEPTED
- date: 2026-12-23
- supersedes: ADR-0060, ADR-0062
- invariants: [{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_janitor/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_night_queue/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/ls_url.py","symbol":"build_loopback_ls_base_url"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/__init__.py","symbol":"check_duplicate_defs"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_ROOT_FILES"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_MIRROR_DIRS"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/path_safety.py","symbol":"_deny_leaf_cabina_write"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/turbo_policy_guard.py","symbol":"_is_safe_ro_external_cmd"},{"type":"require_file","path":"scripts/nk_worker_fence.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/worker_fence_state.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/ro_security_rules.py"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/write_gate.py","symbol":"_check_worker_fence_cli_deny"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/worker_fence_state.py","symbol":"evaluate_worker_fence_pretool"},{"type":"max_loc","scope_glob":"scripts/nk_worker_fence.py","limit":115},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/worker_fence_state.py","limit":235},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/write_gate.py","limit":650},{"type":"max_loc","scope_glob":"scripts/_internal/nk_hook_gate/constants.py","limit":800},{"type":"forbid_path","pattern":".agents/workflows/autopilot_runner.py"},{"type":"forbid_path","pattern":"scripts/_internal/nk_hook_gate/ap_capsule_state.py"},{"type":"forbid_path","pattern":"scripts/_internal/nk_night_queue/ap_bridge.py"}]
- prev_event_sha256: 320e390921c0ee9524bd8a2d7e7303a6d0f6651033c51d3f1b0f5c24bb14bba2
- event_sha256: 81fdf4a0ba9103fc953a994eda552b92633f71c17f7862650ef94ef456b60157

Context: Triad Decoupling requires zero orchestrator monolith inside NK_Hub while preserving all LeanCore v5.1 security, cycle, and LOC invariants. Opzioni: A) Keep legacy runner, capsule state, and bridge flags inside NK_Hub; B) Retire autopilot_runner.py, ap_capsule_state.py, ap_bridge.py, and --ap-* flags, and introduce sovereign domain-agnostic worker-fence/v1 signed with EX-06 HMAC and enforced in-band by PreToolUse. Decision: Adopt Option B. Supersede ADR-0060 and ADR-0062 while re-declaring all surviving cycle, security, RO carve-out, and LOC invariants. Add scripts/nk_worker_fence.py (<=115 LOC), scripts/_internal/nk_hook_gate/worker_fence_state.py (<=235 LOC, bottom-of-DAG), _check_worker_fence_cli_deny in write_gate.py, and wf_*.json fast-path bailouts in nk_hook_gate.py and cli_dispatch.py. Enforce fail-closed empty write_allow, expiry, HMAC tamper, reparse, and exact fence_id revocation with sovereign key verification. Conseguenze: Removes ~1,200 LOC of external orchestrator coupling from NK_Hub, enforces worker containment strictly inside PreToolUse, preserves constants.py (799/800), path_safety.py (798/800), and target_classifier.py (800/800), and unlocks standalone purity testing. Revisit-If: Any re-declared invariant fails, worker-fence introduces an import cycle, or nk_worker_fence.py/worker_fence_state.py exceed their LOC caps.

## ADR-0064: NK-CodeShape-v3.1 Single-Envelope Policy, Monotonic Baseline Ratchet & Legacy LOC Consolidation
- status: ACCEPTED
- date: 2026-12-24
- supersedes: ADR-0001, ADR-0022, ADR-0041, ADR-0042, ADR-0043, ADR-0051, ADR-0061, ADR-0063
- invariants: [{"type":"require_file","path":"scripts/adr_engine.py"},{"type":"require_file","path":"scripts/_boot.py"},{"type":"require_file","path":"scripts/_internal/nk_session_bootstrap/temp_gc_diag.py"},{"type":"require_file","path":"scripts/rsi_loop.py"},{"type":"require_file","path":"scripts/_internal/nk_common/host_adapter.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/anti_goodhart_rules.py"},{"type":"require_file","path":"scripts/_internal/quality_baseline_manager/profile_bounds.py"},{"type":"forbid_path","pattern":"scripts/_internal/tensor_rsi/cold_warm_bandit.py"},{"type":"require_symbol","path":"scripts/_internal/healing_snapshot_rollback/__init__.py","symbol":"run_ochiai_heal_step"},{"type":"require_file","path":"scripts/nk_night_queue.py"},{"type":"require_file","path":"scripts/_internal/nk_night_queue/__init__.py"},{"type":"require_symbol","path":"scripts/_internal/nk_night_queue/__init__.py","symbol":"run_mode_b_batch"},{"type":"require_symbol","path":"scripts/_internal/nk_night_queue/__init__.py","symbol":"assert_not_night_worker"},{"type":"require_file","path":"scripts/nk_janitor.py"},{"type":"require_file","path":"scripts/_internal/nk_janitor/__init__.py"},{"type":"require_file","path":"nk_tracking/handoff/handoff_capsule.json"},{"type":"require_symbol","path":"scripts/_internal/nk_janitor/__init__.py","symbol":"run_janitor_cycle"},{"type":"forbid_path","pattern":"nk_tracking/memory_3tier/tier1_active_capsule.json"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/opengrep_runner.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/npm_audit_runner.py"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/appsec_engine.py","symbol":"run_opengrep_scan"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/appsec_engine.py","symbol":"run_npm_audit_safe"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/ast_guard_validator/**/*.py"},{"type":"require_file","path":"scripts/tensor_rsi.py"},{"type":"require_file","path":"scripts/_internal/tensor_rsi/intent_classifier.py"},{"type":"require_file","path":"scripts/rsi_convergence_engine.py"},{"type":"require_file","path":"scripts/builder_mutation_gate.py"},{"type":"require_file","path":"scripts/nk_verify_engine.py"},{"type":"require_file","path":"nk_genome/validator/CHARTER.md"},{"type":"require_file","path":".agents/workflows/validate.md"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/external_tier_rules.py"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/hooks_canary_validator.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/appsec_engine.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/polyglot_adapters.py"},{"type":"require_file","path":"scripts/_internal/ast_guard_validator/dead_code_guard.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/browser_loopback_state.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/write_gate_targets.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/shell_ps_posix.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/ast_inline_escape.py"},{"type":"require_file","path":"scripts/_internal/nk_common/oracle_policy.py"},{"type":"require_file","path":"scripts/_internal/dast_sandbox_runner/playwright_c6_runner.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_hook_gate/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_verify_engine/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_janitor/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_night_queue/**/*.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/ls_url.py","symbol":"build_loopback_ls_base_url"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/__init__.py","symbol":"check_duplicate_defs"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_ROOT_FILES"},{"type":"require_symbol","path":"scripts/_internal/nk_common/nvme_base_cache.py","symbol":"_MIRROR_DIRS"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/path_safety.py","symbol":"_deny_leaf_cabina_write"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/turbo_policy_guard.py","symbol":"_is_safe_ro_external_cmd"},{"type":"require_file","path":"scripts/nk_worker_fence.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/worker_fence_state.py"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/ro_security_rules.py"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/write_gate.py","symbol":"_check_worker_fence_cli_deny"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/worker_fence_state.py","symbol":"evaluate_worker_fence_pretool"},{"type":"forbid_path","pattern":".agents/workflows/autopilot_runner.py"},{"type":"forbid_path","pattern":"scripts/_internal/nk_hook_gate/ap_capsule_state.py"},{"type":"forbid_path","pattern":"scripts/_internal/nk_night_queue/ap_bridge.py"},{"type":"require_file","path":"nk_genome/configs/code_shape_policy.json"},{"type":"require_file","path":"nk_genome/configs/presets/ruff_nk_v3.toml"},{"type":"require_file","path":"ruff.toml"},{"type":"require_file","path":"nk_tracking/arch_baseline.json"},{"type":"require_file","path":"scripts/_internal/nk_common/code_shape.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/code_shape.py","symbol":"evaluate_file_shape"}]
- prev_event_sha256: 81fdf4a0ba9103fc953a994eda552b92633f71c17f7862650ef94ef456b60157
- event_sha256: 195860fc8884b7282f45e6cdcd18e4ac6778bc1f61daae98ed1a499bc11c4935

Context: Eight active ADRs (ADR-0001, ADR-0022, ADR-0041, ADR-0042, ADR-0043, ADR-0051, ADR-0061, ADR-0063) pin fragmented max_loc and max_package_loc caps (115..1200 LOC), causing indent-golfing and blocking ruff-formatted unbricking of control-plane scripts.
Opzioni: A) Keep fragmented per-file ADR LOC caps and raise each limit ad-hoc; B) Consolidate LOC governance into NK-CodeShape-v3.1 SSOT (nk_genome/configs/code_shape_policy.json with 750-line / 42KB control-plane single-envelope, presets/ruff_nk_v3.toml, root ruff.toml, monotonic nk_tracking/arch_baseline.json ratchet, and pure-stdlib scripts/_internal/nk_common/code_shape.py) while superseding the eight LOC-bearing ADRs and re-declaring 100% of their live non-LOC invariants verbatim.
Decision: Adopt Option B. Preserve all 59 live unique non-LOC invariants across superseded ADRs and add 6 W0.1 SSOT file/symbol invariants (evaluate_file_shape). Explicitly retire only the single phantom ADR-0022 forbid_import invariant targeting deleted scripts/_internal/nk_hook_gate/integrity_and_fasttrack.py.
Conseguenze: Removes conflicting ADR LOC cliffs, unbricks ast_guard_validator via policy plus baseline ratchet, keeps all security, symbol, cycle, and forbid_path invariants enforced, and blocks any new growth above 750 lines or legacy baseline.
Revisit-If: Any control-plane policy threshold changes, arch_baseline.json schema migrates, or any re-declared invariant regresses.

## ADR-0065: PLAN-034 Residual & Phase 2 Hub Governance Alignment (--audit-golfing, HTTP .patch, Pre-Swap ADR/TIER_C Gates, RO Verifier Allowlist)
- status: ACCEPTED
- date: 2026-12-25
- supersedes: none
- invariants: [{"type":"require_symbol","path":"scripts/ast_guard_validator.py","symbol":"collect_golfing_audit_violations"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/cli_helpers.py","symbol":"collect_golfing_audit_violations"},{"type":"require_symbol","path":"scripts/_internal/ast_guard_validator/anti_goodhart_rules.py","symbol":"match_spec_mock_name"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/preswap_adr_gate.py"},{"type":"require_symbol","path":"scripts/_internal/win32_2pc_engine/preswap_adr_gate.py","symbol":"run_decisions_preswap_gate"},{"type":"require_symbol","path":"scripts/_internal/win32_2pc_engine/preswap_adr_gate.py","symbol":"is_external_tier_c_batch"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/worker_fence_ro_allowlist.py"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/worker_fence_ro_allowlist.py","symbol":"is_cmd_safe_ro_impl"},{"type":"require_file","path":"tests/test_ast_guard_golfing_mock_fast.py"},{"type":"require_file","path":"tests/test_win32_2pc_preswap_gates_fast.py"},{"type":"require_symbol","path":"tests/test_worker_fence_fast.py","symbol":"test_worker_fence_ro_verifier_allowlist_positive_and_adversarial"}]
- prev_event_sha256: 195860fc8884b7282f45e6cdcd18e4ac6778bc1f61daae98ed1a499bc11c4935
- event_sha256: 08c5993b681900b8120a07eb88cf548d792955ceb017a13be7871657bc461d95

Context: PLAN-034 residual and Phase 2 Hub alignment exposed four governance gaps: ast_guard_validator lacked an unconditional --audit-golfing CLI flag for full-repo audits; win32_2pc_engine bypassed DECISIONS.md chain/invariant checks and EXTERNAL_APP TIER_C pre-swap canaries whenever broker_attested=False; worker_fence_helpers.is_cmd_safe_ro blocked pure read-only verifier commands (python -m pytest -p no:*, node --test, ruff check --no-fix, mypy --no-incremental, pinned Hub/asset CLIs); and .agents/AGENTS.md:26 retained legacy 400 LOC / 25 KB test limits conflicting with ADR-0064 and external Opzione D.
Opzioni: A) Leave golfing checks diff-only, keep broker-only pre-swap gates, and loosen readonly fences with blocklists; B) Add --audit-golfing with JSON/exit parity, enforce unconditional pure-stdlib pre-swap ADR and external TIER_C gates via preswap_adr_gate.py, extract bottom-of-DAG positive allowlist worker_fence_ro_allowlist.py blocking shell meta, @argfile, and unsafe flags, align .agents/AGENTS.md:26 with ADR-0064 (750L/42KB control-plane; 400/600 SLOC_fmt, <=44KB app-repo), and verify HTTP .patch(...) immunity on QD-TEST-MOCK-NO-SPEC.
Decision: Adopt Option B across disjoint swarm lanes promoted via governed Win32 2PC, locking all new modules, symbols, and regression suites as AST invariants.
Conseguenze: Closes every non-broker 2PC pre-swap gap, unblocks safe readonly verification without widening attack surface, preserves pure-stdlib -I -S and Triad Purity, and harmonizes test-file caps across control-plane and external repos.
Revisit-If: Any new verifier CLI is added to readonly fences, code_shape_policy.json test caps change, or preswap_adr_gate/worker_fence_ro_allowlist regress.

## ADR-0066: Wave 4A: 4-Layer Logical DAG, Zero Cross-Package SCCs & <=750L/42KB Envelope Split
- status: ACCEPTED
- date: 2026-12-26
- supersedes: none
- invariants: [{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_hook_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.ast_guard_validator"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_transcript_tools"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.platform_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.sbfl_pytest_bridge"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"nk_hook_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_hook_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.ast_guard_validator"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.dast_sandbox_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.rsi_convergence_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.quality_baseline_manager"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"_internal.win32_2pc_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"win32_2pc_engine"},{"type":"require_file","path":"scripts/_internal/nk_common/night_queue_store.py"},{"type":"require_file","path":"scripts/_internal/nk_common/governance_token.py"},{"type":"require_file","path":"scripts/_internal/nk_common/orch_tree_reader.py"},{"type":"require_file","path":"scripts/_internal/nk_common/session_grant_store.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/project_layout.py","symbol":"resolve_frontend_dir"},{"type":"require_symbol","path":"scripts/_internal/nk_common/governance_token.py","symbol":"verify_governance_token"},{"type":"require_symbol","path":"scripts/_internal/nk_common/orch_tree_reader.py","symbol":"is_verified_teamwork_parent"},{"type":"require_file","path":"tests/test_g0_p0_fast.py"},{"type":"require_file","path":".github/workflows/ci.yml"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/nk_common/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/quality_baseline_manager/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/rsi_convergence_engine/**/*.py"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/dast_sandbox_runner/**/*.py"}]
- prev_event_sha256: 08c5993b681900b8120a07eb88cf548d792955ceb017a13be7871657bc461d95
- event_sha256: fb1c1bcac14fe26663d2d628983a45cb52101e5b945688ae8b85fe38e49eb63a

Context: On baseline 25b0e20, scripts/_internal/ formed an 8-package cross-package SCC (11 packages with lazy facade edges) caused by upward imports (nk_common->nk_hook_gate, ast_guard_validator->dast_sandbox_runner, nk_hook_gate/quality_baseline_manager->win32_2pc_engine), 14 modules exceeded the 750-line or 42,000-byte control-plane envelope, and nk_registry_manifest.json drifted on nk_worker_fence.py. Opzioni: A) Retain ad-hoc lazy imports and grandfathered >750L/>42KB files; B) Define a strict 4-layer logical DAG across all 23 _internal packages enforced by forbid_layer_dep (L0: nk_common, adr_engine; L1: nk_hook_gate, ast_guard_validator, ast_repo_mapper, nk_transcript_tools, external_project_scaffolder, safe_cleanup_dev_servers, platform_runner, sbfl_pytest_bridge, healing_snapshot_rollback; L2: dast_sandbox_runner, builder_mutation_gate, rsi_convergence_engine, quality_baseline_manager, nk_verify_engine, tensor_rsi; L3: win32_2pc_engine, memory_3tier_engine, nk_night_queue, nk_session_handoff, nk_session_bootstrap, nk_janitor), extract pure-stdlib L0 foundations (orch_tree_reader, governance_token, resolve_frontend_dir), split all 14 over-envelope files (starting with night_queue_store from oracle_lock) to <=750L/<=42KB post-ruff-format with full re-exports, and resync registry. Decision: Adopt Option B via disjoint swarm lanes and governed EX-06 2PC promotion while preserving test_g0_p0_fast.py, ci.yml, PostToolUse -I -S, and all 5 Never-Delete modules. Conseguenze: Cross-package SCCs drop to 0, upward layer imports are AST-blocked, and 0 scripts exceed 750L/42KB. Revisit-If: A new scripts/_internal/ package is added, any forbid_layer_dep fails, or any module exceeds 750L/42KB.

## ADR-0067: Wave 4A Completeness Amendment: Full 186/186 Upward 4-Layer DAG Enforcements
- status: ACCEPTED
- date: 2026-12-26
- supersedes: none
- invariants: [{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.ast_repo_mapper"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.external_project_scaffolder"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.safe_cleanup_dev_servers"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_common/**/*.py","to_module":"_internal.healing_snapshot_rollback"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.ast_repo_mapper"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_transcript_tools"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.external_project_scaffolder"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.safe_cleanup_dev_servers"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.platform_runner"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.sbfl_pytest_bridge"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.healing_snapshot_rollback"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/adr_engine/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.builder_mutation_gate"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.nk_verify_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.tensor_rsi"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_hook_gate/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_guard_validator/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/ast_repo_mapper/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_transcript_tools/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/external_project_scaffolder/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/safe_cleanup_dev_servers/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/platform_runner/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/sbfl_pytest_bridge/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.nk_night_queue"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.nk_session_handoff"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/healing_snapshot_rollback/**/*.py","to_module":"_internal.nk_janitor"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/dast_sandbox_runner/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/builder_mutation_gate/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/rsi_convergence_engine/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/quality_baseline_manager/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/nk_verify_engine/**/*.py","to_module":"_internal.nk_session_bootstrap"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"_internal.memory_3tier_engine"},{"type":"forbid_layer_dep","from_glob":"scripts/_internal/tensor_rsi/**/*.py","to_module":"_internal.nk_session_bootstrap"}]
- prev_event_sha256: fb1c1bcac14fe26663d2d628983a45cb52101e5b945688ae8b85fe38e49eb63a
- event_sha256: d8912c177fa94ccbc1e9ddc6c1f33c76e75decceb7e7b920c4a0b808102f6a07

Context: ADR-0066 established the 4-layer logical DAG across all 23 scripts/_internal/ packages (L0:2, L1:9, L2:6, L3:6 = 186 upward _internal.* pairs) and encoded 93 of 186 forbid_layer_dep invariants. Opzioni: A) Leave the remaining 93 upward pairs unenforced in DECISIONS.md; B) Rewrite uncommitted ADR-0066 by bypassing the append-only DECISIONS.md pre-swap gate; C) Append ADR-0067 as a TIER_C completeness amendment encoding the exact remaining 93 upward _internal.* forbid_layer_dep pairs. Decision: Adopt Option C via governed Broker TIER_C 2PC promotion (0 overrides), preserving strict append-only DECISIONS.md immutability while enforcing 186/186 upward layer boundaries across all 23 _internal packages. Conseguenze: Every upward cross-layer import from L0->L1/L2/L3, L1->L2/L3, and L2->L3 is AST-blocked by adr_engine.py with 0 violations and 0 cross-package SCCs, and tests/test_adr_engine_fast.py verifies 67 ADRs and full 186/186 coverage. Revisit-If: Any new package is added under scripts/_internal/ or any package changes layer assignment.

## ADR-0068: Wave G0+G1: NK-CodeShape-v3.1 Governance Propagation & Hardening
- status: ACCEPTED
- date: 2026-12-27
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/external_project_scaffolder/governance_templates.py"},{"type":"require_symbol","path":"scripts/_internal/external_project_scaffolder/governance_templates.py","symbol":"build_app_governance_files"},{"type":"require_file","path":"scripts/_internal/nk_verify_engine/sarif_scoping.py"},{"type":"require_symbol","path":"scripts/_internal/nk_verify_engine/sarif_scoping.py","symbol":"should_skip_code_shape"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/post_tool_advisory.py"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/post_tool_advisory.py","symbol":"evaluate_post_tool_advisory"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/canary_preswap.py"},{"type":"require_symbol","path":"scripts/_internal/win32_2pc_engine/canary_preswap.py","symbol":"run_code_shape_preswap_ratchet"},{"type":"require_file","path":"scripts/_internal/rsi_convergence_engine/rsi_loop_cli_helpers.py"},{"type":"require_symbol","path":"scripts/_internal/rsi_convergence_engine/rsi_loop_cli_helpers.py","symbol":"collect_static_ast_issues"},{"type":"require_file","path":"nk_docs_and_setup/root_bridge_AGENTS.md"},{"type":"require_file","path":".agents/rules/code_shape_and_hygiene.md"}]
- prev_event_sha256: d8912c177fa94ccbc1e9ddc6c1f33c76e75decceb7e7b920c4a0b808102f6a07
- event_sha256: 8132b94ea2e62fa5c165c1232a54de7d8114999eb2656661ffc422dcf9f582bf

Context: NK-CodeShape-v3.1 rules existed in NK_Hub, but external scaffolds lacked standalone always-on governance, PostToolUse advisories, and ADR-2 validate guardrails, while ruff preset version, verify SARIF scoping, preswap ratchets, and RSI static AST checks needed alignment. Opzioni: A) Keep governance manual and Hub-only; B) Duplicate monolithic templates directly into templates.py and inline hooks; C) Extract L1 leaf governance_templates.py for all templates (python, node-ts, fullstack), harden standalone fail-open code_shape_advisory.py (-I -S -B), align ruff preset to py312, and enforce PostToolUse, SARIF, preswap, and RSI static AST hooks across disjoint Wave G0+G1 lanes. Decision: Adopt Option C, locking all six propagation surfaces and symbols as 12 AST invariants in DECISIONS.md via append-only hash-chaining. Conseguenze: Every new or retrofitted app-repo inherits NK-CodeShape-v3.1 rules, standalone advisory hook, and validate workflow automatically, with 68 ADRs, 18 active entries, and 320 live invariants. Revisit-If: Any code_shape_policy.json threshold, ruff target-version, or hook payload contract changes.

## ADR-0069: Wave H1: NK_Hub SSOT Foundation (Multi-Layout CodeShape, Versioned Pre-Commit Gate, Advisory Hardening & Legacy NO-GO)
- status: ACCEPTED
- date: 2026-12-27
- supersedes: none
- invariants: [{"type":"require_file","path":".githooks/pre-commit"},{"type":"require_file","path":".githooks/pre_commit_gate.py"},{"type":"require_symbol","path":".githooks/pre_commit_gate.py","symbol":"main"},{"type":"require_symbol","path":"scripts/_internal/nk_common/code_shape.py","symbol":"_resolve_scan_dirs"},{"type":"require_symbol","path":"scripts/_internal/external_project_scaffolder/governance_templates.py","symbol":"POST_TOOL_ADVISORY_HOOK_PY"},{"type":"require_symbol","path":"scripts/_internal/rsi_convergence_engine/rsi_loop_cli_helpers.py","symbol":"parse_junit_nodeids"}]
- prev_event_sha256: 8132b94ea2e62fa5c165c1232a54de7d8114999eb2656661ffc422dcf9f582bf
- event_sha256: 10b9c880f458d4702e3175b220851d8b4aacbe919021d98481f4e644f35ba5d7

Context: Wave H1 consolidates NK_Hub SSOT governance before external rollout, addressing non-standard layouts in control-plane repos, unversioned local commit checks, advisory hook and JUnit XML hardening, and bulk-reformat risk across legacy apps. Opzioni: A) Rely on ad-hoc per-repo rules and bulk-reformat the 4 large legacy external apps; B) Embed third-party hook frameworks and duplicate CodeShape scripts; C) Extend pure-stdlib code_shape.py (<500 L, zero third-party deps) with multi-layout control-plane discovery and nk_project.json code_shape.scan_dirs, version LF-only .githooks/pre-commit and .githooks/pre_commit_gate.py under .gitattributes (core.hooksPath .githooks), harden POST_TOOL_ADVISORY_HOOK_PY (Windows ADS rejection, 1 MiB stdin cap, S_ISREG target check) and JUnit XML parsing (10 MiB cap, CDATA-safe declaration screening), ratify NO-GO for bulk-reformat legacy across the 4 large external apps, and record freeze plus Post-Refactoring Memo for NK_Cabina and nk-board. Decision: Adopt Option C, locking hook files and Wave H1 symbols as 6 AST invariants via append-only hash-chaining. Conseguenze: Repos gain deterministic commit-time Ruff and CodeShape gating without third-party hook drift; legacy apps stay protected by .githooks/pre-commit, Diff-Scoped Ruff, and code_shape --check; NK_Cabina and nk-board remain frozen pending Post-Refactoring Memo review. Total: 69 ADRs, 19 active entries, 326 live invariants. Revisit-If: External repos require non-stdlib hook runners, legacy NO-GO criteria change, or the NK_Cabina/nk-board freeze is lifted.

## ADR-0070: Topologia a 6 Piani, Quiesce MCP, Freeze ADR-0069 e Conferma Separata Online/
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"DECISIONS.md"},{"type":"require_file","path":"scripts/_boot.py"},{"type":"require_symbol","path":"scripts/_boot.py","symbol":"resolve_prod_scripts_dir"},{"type":"require_symbol","path":"scripts/_internal/nk_common/io.py","symbol":"is_reparse_entry"}]
- prev_event_sha256: 10b9c880f458d4702e3175b220851d8b4aacbe919021d98481f4e644f35ba5d7
- event_sha256: 0a2064f57ae1daadba615763d47b53342081005c61f31ed424447f3d13ccd3bf

Context: La root piatta di `C:\Antigravity` mescola control-plane, orchestrazione, cache e `NK Proget\Online\` (`2` ref quarantena, `3` DB divergenti). `nk-board` (`29` moduli, `9.524` LOC, `max=498L`) supera il vecchio vincolo v9.2; `NK_Cabina` e `nk-board` restano sotto raccordo del freeze `ADR-0069` (*Post-Refactoring Memo*) e server MCP risultano attivi via plugin IDE.
Opzioni: A) Mantenere la root piatta con junction NTFS; B) Eseguire swap e cancellare `Online/` in automatico senza quiesce MCP; C) Adottare la topologia a 6 piani (`platform\NK Core`, `control\NK Cabina`, `orchestration\*`, `projects\NK Progetti\*`), zero junction NTFS (`io.py:497-502` fail-closed), nessun tag su `ed78267`, gate quiesce bloccante MCP pre-`W3`, e `W6` `Online/` solo su conferma esplicita separata dopo backup SHA-256 e bundle Git esterni.
Decision: Adottare l'Opzione C con `platform\NK Core\` confermato e raccordo esplicito al freeze `ADR-0069` per `NK_Cabina` e `nk-board`.
Conseguenze: Zero `WinError 32` e scritture concorrenti nello swap, piena tutela dei DB divergenti in `Online/` e decadimento naturale di `ed78267`.
Revisit-If: L'ecosistema introduce un settimo piano applicativo o viene revocato il freeze `ADR-0069`.

## ADR-0071: Normalizzazione Naming Umano `NK <spazio> Nome` e Split dagli Slug Tecnici Vincolati
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_common/paths.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/paths.py","symbol":"LANE_ID_RE"},{"type":"require_symbol","path":"scripts/_internal/nk_common/paths.py","symbol":"validate_lane_id"},{"type":"require_file","path":"scripts/_internal/nk_hook_gate/path_primitives.py"}]
- prev_event_sha256: 0a2064f57ae1daadba615763d47b53342081005c61f31ed424447f3d13ccd3bf
- event_sha256: 8da959be919f5cce7abb09588a79c35d7f279bd27d7204c05a4c5d71e28fca90

Context: Il censimento live rileva `62` voci Livello A (`40` con prefisso NK, `0/40` strettamente conformi), il typo `NK Proget` e `499` citazioni Livello B. Inoltre la Sandbox Pass 1 ha confermato che `paths.py` rifiuta `projects\NK Progetti\` in `resolve_nk_proget_roots` (`L133-144`), `is_nk_proget_locale_path` (`L351-358`) e `is_external_projects_staging_path` (`L361-379`), e `capsule.ts:201,236` espone ancora `'NK_Cabina/'`.
Opzioni: A) Rinominare sia cartelle che identificatori tecnici; B) Lasciare invariati nomi con `-`, `_`, `.` e typo; C) Separare rigorosamente il naming umano Livello A (`NK <spazio> Nome`, incluso `NK Proget` in `NK Progetti`) dagli slug tecnici vincolati Livello B, mantenendo mapping 1:1 in `ECOSYSTEM_INDEX.json`, aggiornando `paths.py`/`capsule.ts`/`run_tests.bat` e usando quoting sicuro PowerShell 5.1 / `shell=False`.
Decision: Adottare l'Opzione C; `NK Core` è confermato (`nk-core`/`nk_core`) e `Autopilot Kit` resta senza prefisso `NK` secondo `ADR-0063`.
Conseguenze: Piena leggibilità umana senza rompere ABI, plugin, regex di validazione o path `%LOCALAPPDATA%`. Evitare `cmd /c` senza apici esterni (`S2-01`).
Revisit-If: Un vincolo OS/CI impedisce spazi nei percorsi di produzione oppure parte una migrazione major degli ID Livello B.

## ADR-0072: Governance Condivisa (`nk-toolkit`, `nk-gate-router`), Strato `L0`, Seam v4.0 e Triad Purity
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/nk_hook_gate.py"},{"type":"require_symbol","path":"scripts/nk_hook_gate.py","symbol":"main"},{"type":"require_file","path":"scripts/_internal/nk_common/governance_seal.py"},{"type":"require_symbol","path":"scripts/_internal/nk_common/governance_seal.py","symbol":"GOV_LOCK_EXTRA_REPO_FILES"}]
- prev_event_sha256: 8da959be919f5cce7abb09588a79c35d7f279bd27d7204c05a4c5d71e28fca90
- event_sha256: 97660c425f5d9468697b4e3ce3b3435b639a886250c630867a7361c79ecc8997

Context: Regole e workflow presentano drift su `12` cartelle; inoltre i riferimenti `tools/nk_code_shape.py` e i tetti rigidi `v3.1` stanno per essere ritirati dalla Governance v4.0 (`ruff(100)` + `basedpyright` + `tach`). Le `4` suite Triad Purity richiedono isolamento totale fra i `4` repo.
Opzioni: A) Propagare `tools/nk_code_shape.py` e copiare i file per repo; B) Governance solo su `NK Core`; C) Centralizzare in `index/` `ATLAS.md` (`<= 120` righe), `ECOSYSTEM_GLOSSARY_L0.md`, `l0_profiles.json` e `plugins_catalog/{nk-toolkit, nk-gate-router}/` con regole always-on `<= 3,500` token, zero propagazione di `tools/nk_code_shape.py`/`v3.1`, zero menzioni `Autopilot Kit` in `NK Core\.agents\workflows\*` e `4` suite Triad Purity hard-gate in `W5`.
Decision: Adottare l'Opzione C; le `33` chiavi `../` di `governance_lock.json` restano repo-interne (`lock_refreeze_index.py:141,214,272` e `.agents/skills` shim) e `index/index_tcb_lock.json` sigilla `index/` (EX-06).
Conseguenze: Compatibilità diretta con Governance v4.0 senza doppio lavoro, contesto leggero `<= 3,500` token e purezza Triad certificata in `W5`.
Revisit-If: L'host IDE modifica il formato `plugins.json` o cambia la soglia token always-on.

## ADR-0073: Regolamento ADR Stratificato a 3 Livelli (`Tier 0 > Tier 1 > Tier 2`) e Neutralità Autopilot Kit
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/adr_engine.py"},{"type":"require_symbol","path":"scripts/_internal/adr_engine/chain_and_prompt.py","symbol":"verify_decisions_chain"},{"type":"require_symbol","path":"scripts/_internal/adr_engine/invariants.py","symbol":"evaluate_adr_invariants"},{"type":"require_file","path":"scripts/_internal/adr_engine/cli.py"}]
- prev_event_sha256: 97660c425f5d9468697b4e3ce3b3435b639a886250c630867a7361c79ecc8997
- event_sha256: 5dc6f1aeb59cd418401a0174c0355d8e11802b02b7d996e889086eba1d49a48f

Context: Solo `NK Core` e `9` app usano `DECISIONS.md` hash-chained. `NK Cabina` (`ADR-0001..0014`) e `NK Atlante` (`ADR-0001..0006`) sono pre-hash, mentre `NK Board`, `NK Autopilot Connectors` e `NK EU AI Act Presentazione` ne sono privi. Creare `DECISIONS.md` con `- inherits: ECO-ADR-0001` dentro `Autopilot Kit` violerebbe la neutralità `ADR-0063` / Triad Purity.
Opzioni: A) Riscrivere lo storico pre-hash; B) Nessuna gerarchia; C) `3` tier (`Tier 0`: `index/DECISIONS.md` `ECO-ADR-NNNN`; `Tier 1`: `NK Core`, `NK Cabina`, `NK Board`, `NK Atlante`, `NK Autopilot Connectors`; `Tier 2`: `10` app) con precedenza monotonica e grandfathering `prefix_sha256`, mantenendo **`Autopilot Kit` privo di `DECISIONS.md`** (tracciato solo in `index/ECOSYSTEM_INDEX.json`).
Decision: Adottare l'Opzione C preservando invariati gli hash storici e includendo `_OPTIONAL_META_KEYS` nel digest solo quando presenti.
Conseguenze: Tracciabilità completa senza violare la neutralità di `Autopilot Kit` né rompere catene storiche.
Revisit-If: Un nuovo repo richiede più di tre livelli o cambia il contratto di neutralità `ADR-0063`.

## ADR-0074: Regolamento RSI Universale Multi-Profilo (`control-plane | app-repo-fullstack | generic`) e `BlindVerifierPanel` `k=2`
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/rsi_loop.py"},{"type":"require_symbol","path":"scripts/rsi_loop.py","symbol":"run_check_gate"},{"type":"require_symbol","path":"scripts/_internal/rsi_convergence_engine/rsi_loop_cli_helpers.py","symbol":"evaluate_default_gate_components"},{"type":"require_symbol","path":"scripts/_internal/rsi_convergence_engine/rsi_loop_cli_helpers.py","symbol":"check_locks_component"},{"type":"require_symbol","path":"scripts/_internal/rsi_convergence_engine/blind_panel_diff.py","symbol":"build_blind_verifier_prompt"}]
- prev_event_sha256: 5dc6f1aeb59cd418401a0174c0355d8e11802b02b7d996e889086eba1d49a48f
- event_sha256: a1163ebdbf034cc646fe77b969ee1d1bae6f6ee813c5addd485b5f49220b7ebe

Context: `rsi_loop.py` e `rsi_loop_cli_helpers.py` hardcodano `scripts/`, `.agents/workflows/`, `tests/`, `profile="control-plane"` e i `3` lock di `NK Core`. Inoltre `shuffle_diff_hunks` (`lens_diff_slicer.py:183-196`) non è ancora cablato in `blind_panel_diff.py` (`S5-05`).
Opzioni: A) Limitare RSI a `NK Core`; B) Duplicare `rsi_loop.py` per repo; C) Disaccoppiare scoperta file, check e lock tramite **`--profile auto|control-plane|app-repo-fullstack|generic`** (con `app-repo` alias compatibile), **disaccoppiato da `governance_tier`**, e cablare `shuffle_diff_hunks` in `blind_panel_diff.py` dopo `_cap_diff_with_hash` (`L145-156`).
Decision: Adottare l'Opzione C su tutto l'ecosistema mantenendo invariata la soglia `G_hard == 1` su `NK Core`.
Conseguenze: Compatibilità nativa con la tassonomia di Governance v4.0 e futuro `nk-platform-sdk`, zero duplicazione e panel cieco anti-bias `k=2`.
Revisit-If: Viene introdotto uno stack non coperto dai profili canonici o cambia il quorum `k=2`.

## ADR-0075: Libertà Piena e Congiunta di `/swarm` e `/teamwork` su Tutto l'Ecosistema
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":".agents/workflows/nk_wave_dispatch.py"},{"type":"require_symbol","path":".agents/workflows/nk_wave_dispatch.py","symbol":"_MAX_WAVE_TASKS"},{"type":"require_symbol","path":"scripts/_internal/nk_hook_gate/inline_fast_ro.py","symbol":"_inline_post_is_orch_tool"},{"type":"require_file","path":".agents/workflows/swarm.md"},{"type":"require_file","path":".agents/workflows/teamwork.md"}]
- prev_event_sha256: a1163ebdbf034cc646fe77b969ee1d1bae6f6ee813c5addd485b5f49220b7ebe
- event_sha256: 510e9690dfa80b03e0ba1c847dc3470f043b8f02464829dc71108864c9e9fa9b

Context: I workflow attuali confinano `/swarm` al solo `NK_Hub` (`workspace="inherit"`, `fanout <= 3` fisso) e `/teamwork` al solo `NK Proget/Locale/*`. La Sandbox Pass 1 conferma i blocchi in `nk_wave_dispatch.py` (`L31`, `L132`, `L149-157`, `L162`) e il gap in `_inline_post_is_orch_tool` (`inline_fast_ro.py:610-618`).
Opzioni: A) Mantenere la segregazione artificiale; B) Rimuovere qualsiasi vincolo di coordinamento; C) Abilitare `/swarm`, `/teamwork`, `/swarm` dentro `/teamwork` e pod multi-repo su tutti i piani con `workspace in ("inherit","branch","share")` e `max_fanout` `3` (override `6`), preservando lease HMAC `%TEMP%/nk_parallel/<repo_h12>/coord_leases.json`, `2PC` + `governance_lock.json`, `Gate-0`/`Gate #2`, EX-06 e blocco RO su `Online/`.
Decision: Adottare l'Opzione C distribuendo il workflow unificato via `index/plugins_catalog/nk-toolkit/` con mirror sincronizzato in `NK Core\.agents\workflows\*` (zero menzioni esterne vietate da Triad Purity).
Conseguenze: Massima libertà operativa senza sacrificare atomicità `2PC`, isolamento lease o confini di sicurezza.
Revisit-If: L'host IDE introduce nuove primitive di orchestrazione o emerge contesa ricorrente oltre `max_fanout=6`.

## ADR-0076: Policy GC `index/gc_policy.json`, Watchdog `04:00`, Tombstone `paths.py` e Fix v9.2/v10.2
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/_internal/nk_session_bootstrap/temp_gc_ops.py"},{"type":"require_symbol","path":"scripts/_internal/nk_session_bootstrap/temp_gc_ops.py","symbol":"_ORPHAN_TEMP_DIR_PREFIXES"},{"type":"require_symbol","path":"scripts/_internal/nk_session_bootstrap/temp_gc_ops.py","symbol":"_ACTIVE_PROTECTED_TEMP_DIRS"},{"type":"require_file","path":"scripts/_internal/win32_2pc_engine/journal.py"},{"type":"require_symbol","path":"scripts/_internal/win32_2pc_engine/journal.py","symbol":"_verify_manifest_hmac"}]
- prev_event_sha256: 510e9690dfa80b03e0ba1c847dc3470f043b8f02464829dc71108864c9e9fa9b
- event_sha256: 6c24025eab2b6423d88d8f8eea1afde54113563ce3690c1b165508307d53d642

Context: Oltre ai `7` fix v9.2, la Sandbox Pass 1 ha evidenziato `io.is_reparse_entry` fail-open (`io.py:497-502`), `quarantine_and_gc.py:244-250` (`retention=10`), `temp_gc_ops.py:230` (`10` file flat), `canary_holdout.py:83-106`, `3` chiavi `autopilot_hmac.key`, empty-string shadow (`inline_io_primitives.py:229`), `connectors_registry.py:195` e `9` siti raw `LOCALAPPDATA`. Hardcodare path `autopilot-kit` in `NK Core` violerebbe `test_triad_purity.py`.
Opzioni: A) Pulizia manuale e path hardcoded; B) Cancellazione cieca `nk_*`; C) Collocare la policy in **`index/gc_policy.json`** (caricata dinamicamente da `NK Core`), centralizzare `nk_tool_cache`, sostituire `nk-janitor-weekly` con `NK_Ecosystem_Watchdog` `04:00` (`0` token), chiudere tutti i fix v9.2/v10.2 e **mantenere `is_nk_proget_online_path()` come tombstone** in `paths.py` anche dopo `W6`.
Decision: Adottare l'Opzione C con prima esecuzione dry-run e report JSON auditabile.
Conseguenze: Triad Purity preservata in `NK Core`, recupero oltre `700 MB` effimeri senza rischi sulle chiavi e zero rotture degli import downstream post-`W6`.
Revisit-If: Un nuovo strumento introduce prefissi temporanei permanenti o Windows Task Scheduler non è disponibile.

## ADR-0077: Adozione delle 7 Regole Analitiche di Rigore, Sicurezza e Doppia Certificazione Sandbox (`ACCEPTED`)
- status: ACCEPTED
- date: 2026-12-28
- supersedes: none
- invariants: [{"type":"require_file","path":"scripts/adr_engine.py"},{"type":"require_symbol","path":"scripts/_internal/adr_engine/invariants.py","symbol":"evaluate_adr_invariants"},{"type":"require_symbol","path":"scripts/_internal/adr_engine/chain_and_prompt.py","symbol":"verify_decisions_chain"},{"type":"require_symbol","path":"scripts/_internal/nk_verify_engine/lens_diff_slicer.py","symbol":"shuffle_diff_hunks"},{"type":"require_symbol","path":"scripts/_internal/rsi_convergence_engine/blind_panel_diff.py","symbol":"_cap_diff_with_hash"},{"type":"forbid_path","pattern":"**/__pycache__/**"},{"type":"forbid_import_cycle","scope_glob":"scripts/_internal/adr_engine/*.py"},{"type":"max_loc","scope_glob":"scripts/_internal/adr_engine/*.py","limit":600}]
- prev_event_sha256: 6c24025eab2b6423d88d8f8eea1afde54113563ce3690c1b165508307d53d642
- event_sha256: 1e5b32d7905bbf1b7c6339819a66646c8f6a11de8f43e8470fe5141f528426cf

Context: L'utente ha approvato esplicitamente tutte e `6` le regole proposte in `v10.0` più la settima regola di certificazione empirica in doppia sandbox isolata, prevenendo derive puntatori, discrepanze contrattuali, sprawl `%TEMP%`, rollback non provati, wave troppo grandi e claim privi di evidenza.
Opzioni: A) Mantenere le regole come proposte non vincolanti; B) Attivarle senza invarianti AST eseguibili; C) Promuovere `ADR-0077` ad `ACCEPTED` con tutte le `7` regole (`[RULE-SSOT-POINTER-ZERO-DRIFT]`, `[RULE-CONTRACT-PARITY-GATE]`, `[RULE-ZERO-RESIDUAL-TEMP-BUDGET]`, `[RULE-PRE-CUTOVER-SHADOW-REHEARSAL]`, `[RULE-UNIFIED-CHANGE-BUDGET]`, `[RULE-EVIDENCE-FIRST-L0]`, `[RULE-DOUBLE-SANDBOX-CERTIFICATION]`) e `8` invarianti zero-exec validati da `adr_engine.py`.
Decision: Adottare l'Opzione C; ogni cutover strutturale deve superare `2` passaggi completi in sandbox isolata con aggiornamento del piano tra Pass 1 e Pass 2, verifica di non-regressione in Pass 2 e pulizia verificata a residuo zero al termine di ogni sandbox.
Conseguenze: Massima copertura empirica pre-cutover, zero residui `%TEMP%` lasciati dagli stress-test, vincoli AST verificabili automaticamente e chiusura definitiva dei buchi scoperti solo in esecuzione reale.
Revisit-If: L'utente modifica la policy di certificazione o il Watchdog evidenzia falsi positivi sistematici su una delle regole.
