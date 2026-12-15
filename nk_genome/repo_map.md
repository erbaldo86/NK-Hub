# REPO-MAP (AST Snapshot)

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `compute_delta, append_telemetry_record, check_hard_gate_regression, compute_files_state_hash, verify_telemetry_chain, run_benchmark_suite, is_converged, evaluate_canary_holdout`
  `class RSIConvergenceEngine cont`: `run_vibe_check, verify_cli_flags_cove, get_max_iterations, __init__, emit_gt14_bundle, verify_ecosystem, run_convergence_loop, compute_fitness`
  `class RSIConvergenceEngine cont`: `verify_convergence, snapshot_mgr, compute_fitness_v2`
  `class RSIProfileRegistry`: `get, get_strict, list_profiles, is_legacy_alias`
  `class RSIProfileConfig`: `weights, test_weight, target_latency_ms, delta_weight, profile_id, delta_scale, name`
  `functions`: `reconfigure_streams, main, resolve_facade_workspace_root, run_rsi_cli, emit_gt14_bundle, ensure_canary_holdout_file, evaluate_canary_holdout, compute_fitness_v2`
  `functions cont`: `compute_candidate_sort_key, verify_ste100_compliance, compute_fitness, compute_delta, audit_sast_report_payload, audit_coverage_report_payload, measure_monkeypatch_density, run_blind_panel_aggregate_cli`
  `functions cont`: `build_blind_verifier_prompt, sanitize_passive_diff_data, audit_blind_panel_report_payload, run_blind_panel_prepare_cli, build_diff_snapshot_for_panel, measure_monkeypatch_density_for_files, aggregate_panel_verdicts, audit_intake_traceability`
  `functions cont`: `audit_overlay_monkeypatch_density`

## 📄 `scripts/schemas/nk_ipc_contracts.py`
  `class IntakeSignalV1`: `schema_version, mission_kind, status, data_isolation, questions, answers, missing_slots, derived_invariants`
  `class IntakeSignalV1 cont`: `extra_scopes`
  `class MetaPromptGateContract`: `brief_id, fsm_state, gate_mode, enabled, bypassed, bypass_reason, bypass_scope, auto_bypass_eligible`
  `class MetaPromptGateContract cont`: `standby_mode, conceptual_mirror, optimized_meta_prompt, requirements_r_ids, voice_corrections_applied, out_of_scope, ambiguities, recommended_mode`
  `class MetaPromptGateContract cont`: `primary_agent, matched_skills, native_subagent, tools_allowed, intrinsic_protocols, autonomous_slash_equivalence, intent_hash_sha256, ttl_seconds`
  `class MetaPromptGateContract cont`: `classified_track, intent_track, rsi_profile, mission_brief_pointer, recommended_regime, regime_rationale, quota_impact, execution_lane`
  `class MetaPromptGateContract cont`: `adr_mode, effective_tier, adr_context_passive, ux_mode, mission_kind, intake`
  `class IPCPointerReturn`: `status, pointer_uri, sha256, crc32, byte_size, mime_type`
  `class OchiaiDiagnosticPayload`: `_coerce_spectrum_tuple, _coerce_top_candidates, to_compact_json, estimate_token_count`
  `class TwoPhaseCommitPrepare`: `transaction_id, target_path, staging_path, expected_sha256, crc32, timeout_ms, timestamp_utc`
  `class TwoPhaseCommitVerdict`: `transaction_id, verdict, reason, committed_path, execution_time_ms`
  `class RoutingIntentContract`: `recommended_mode, is_discovery, read_only, primary_agent, classified_track, intent_track, rsi_profile, recommended_regime`
  `class RoutingIntentContract cont`: `regime_rationale, quota_impact, execution_lane, adr_mode, effective_tier, adr_context_passive`
  `class RSIDefectVector`: `effective_totals`
  `class RSIIterationRecord`: `_validate_defects, to_hash_payload`
  `class RSISessionReport`: `_validate_history`
  `class SessionAuthGrantV1`: `_reject_default_conv_id, _validate_expiry_window`
  `class TierClassificationResultV1`: `schema_version, effective_tier, target_paths, tier_redline_paths, tier_c_paths, tier_b_paths, tier_a_paths, reverse_closure_hits`
  `class TierClassificationResultV1 cont`: `requires_human_approval, broker_eligible, reason`
  `class BrokerPromotionRequestV1`: `schema_version, conv_id, grant_id, lane_id, batch_id, target_paths, staging_manifest_sha256, tier_result`
  `class BrokerPromotionRequestV1 cont`: `requested_at`
  `class ReportSignatureV1`: `version, domain, repo_hash12, staging_manifest_sha256, issued_at, hmac_sha256`
  `class SovereignMCPReceiptV1`: `schema_version, tool_name, status, conv_id, lane_id, tier, exit_code, reason`
  `class SovereignMCPReceiptV1 cont`: `ledger_seq, ledger_record_hash, staging_manifest_sha256, details, timestamp_utc, report_signature`
  `class AutonomousQueueStateV1`: `_validate_promotion_quota`
  `class AutonomousQueueEnvelopeV1`: `repo_hash12, lane_retries, pause_reason, queue_hmac`
  `functions`: `_coerce_list_to_tuple`

## 📄 `scripts/win32_2pc_engine.py`
  `class TwoPhaseCommitEngine`: `atomic_write, __init__, prepare, abort, create_ipc_pointer, commit`
  `class WriteAheadLogManager`: `purge_wal, __init__, get_wal_path, write_wal, update_wal_state, recover`
  `class TwoPhaseCommitError`: `empty`
  `class Win32LockError`: `empty`
  `class Win32LockTimeoutError`: `empty`
  `class BatchJournalV2`: `recover_crashed_batches, begin_batch, rollback_from_manifest, cleanup_journal, collect_preimage_entries, get_journal_root`
  `class Win32NamedMutex`: `acquire, __init__, release`
  `functions`: `main, has_commit_train_store, no_dup_pairs_hook, reconfigure_stdio_utf8, win32_atomic_replace, validate_staging_json_files, get_repo_batch_mutex_name, compute_sha256`
  `functions cont`: `is_protected_governance_path, compute_crc32, get_mutex_name_for_path, record_session_anchor_commit, mint_governance_token, resolve_governance_hmac_key_path, authorize_governance_override, verify_governance_token`
  `functions cont`: `record_governance_override_audit, ensure_governance_hmac_key, validate_sandbox_report_not_dry_run, promote_staging_to_production, quarantine_staging`

## 📄 `scripts/nk_sovereign_mcp.py`
  `class _VerifiedSourceLoader`: `__init__, path_stats, get_data`
  `class _VerifiedSourceFinder`: `__init__, _make_spec, _lookup_verified_rel, find_spec`
  `class _AntiStagingFinder`: `find_spec`
  `class _RpcFramingError`: `__init__`
  `functions`: `main`

## 📄 `scripts/_boot.py`
  `functions`: `resolve_prod_scripts_dir, _prepend_pkg_path, _evict_prod_nkc, boot_facade`

### Moduli Secondari
- `scripts/* (14)`: `ast_guard_validator.py, vibe_sprint_router.py, builder_mutation_gate.py, ...`
- `scripts/schemas/* (2)`: `__init__.py, test_grid_contracts.py`
- `scripts/_internal/rsi_convergence_engine/* (11)`: `ecosystem_verify.py, profiles.py, loop_and_cove.py, ...`
- `scripts/_internal/nk_common/* (28)`: `commit_train_store.py, nvme_storage_guards.py, ledger_runtime.py, ...`
- `scripts/_internal/memory_3tier_engine/* (3)`: `__init__.py, engine_core.py, storage_and_capsule.py`
- `scripts/_internal/win32_2pc_engine/* (16)`: `constants.py, governance_auth.py, lock_refreeze.py, ...`
- `scripts/_internal/nk_sovereign_mcp/* (6)`: `handlers_exec.py, __init__.py, git_push_ops.py, ...`
- `scripts/_internal/nk_hook_gate/* (26)`: `orch_tree_state.py, browser_loopback_state.py, target_classifier.py, ...`
- `scripts/_internal/ast_guard_validator/* (13)`: `signature_collector.py, validator.py, __init__.py, ...`
- `scripts/_internal/vibe_sprint_router/* (11)`: `router_core.py, ast_risk_and_capsule.py, intake_compiler.py, ...`
- `scripts/_internal/builder_mutation_gate/* (3)`: `audit_mode.py, value_matrix.py, __init__.py`
- `scripts/_internal/dast_sandbox_runner/* (10)`: `sandbox_fs.py, __init__.py, project_profile.py, ...`
- `scripts/_internal/nk_mission_hub/* (3)`: `contracts.py, __init__.py, ledger_and_blackboard.py`
- `scripts/_internal/nk_session_handoff/* (10)`: `handoff_engine.py, session_state.py, registry_core.py, ...`
- `scripts/_internal/tensor_rsi/* (6)`: `materializer.py, __init__.py, oracle_bridge.py, ...`
- `scripts/_internal/healing_snapshot_rollback/* (1)`: `__init__.py`
- `scripts/_internal/quality_baseline_manager/* (6)`: `ratchet_core.py, cli.py, __init__.py, ...`
- `scripts/_internal/ast_repo_mapper/* (4)`: `generator.py, __init__.py, symbol_extractor.py, ...`
- `scripts/_internal/external_project_scaffolder/* (3)`: `__init__.py, security_templates.py, templates.py`
- `scripts/_internal/sbfl_pytest_bridge/* (3)`: `__init__.py, bridge_core.py, matrix_engine.py`
- `scripts/_internal/nk_session_bootstrap/* (10)`: `bootstrap.py, preflight.py, resilience_tail.py, ...`
- `scripts/_internal/nk_transcript_tools/* (3)`: `oracle_and_grounding.py, __init__.py, locate_and_compliance.py`
- `scripts/_internal/platform_runner/* (1)`: `__init__.py`
- `scripts/_internal/adr_engine/* (3)`: `chain_and_prompt.py, __init__.py, invariants.py`
- `scripts/_internal/safe_cleanup_dev_servers/* (1)`: `__init__.py`
- `.agents/workflows/* (1)`: `nk_wave_dispatch.py`
- `scripts/_internal/* (1)`: `__init__.py`
- `tests/fakes/* (2)`: `sovereign_fakes.py, __init__.py`
- `tests/* (49)`: `test_g0_fast.py, test_w5_redteam_hooks_browser_fast.py, test_w3c_boundary_fast.py, ...`
- `tests/stress/* (4)`: `test_g4_stress.py, test_g1_2pc_stress.py, test_g5_stress.py, ...`
