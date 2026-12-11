# REPO-MAP (AST Snapshot)

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `verify_ecosystem, verify_telemetry_chain, run_convergence_loop, run_benchmark_suite, snapshot_mgr, compute_delta, verify_cli_flags_cove, emit_gt14_bundle`
  `class RSIConvergenceEngine cont`: `append_telemetry_record, evaluate_canary_holdout, __init__, verify_convergence, compute_files_state_hash, is_converged, run_vibe_check, compute_fitness_v2`
  `class RSIConvergenceEngine cont`: `get_max_iterations, compute_fitness, check_hard_gate_regression`
  `class RSIProfileConfig`: `test_weight, delta_scale, target_latency_ms, profile_id, name, weights, delta_weight`
  `class RSIProfileRegistry`: `is_legacy_alias, get, get_strict, list_profiles`
  `functions`: `reconfigure_streams, main, init_nk_facade, resolve_facade_workspace_root, emit_gt14_bundle, evaluate_canary_holdout, run_rsi_cli, ensure_canary_holdout_file`
  `functions cont`: `register_lazy_hooks, compute_fitness_v2, compute_candidate_sort_key, compute_fitness, verify_ste100_compliance, compute_delta, audit_coverage_report_payload, audit_sast_report_payload`

## 📄 `scripts/schemas/nk_ipc_contracts.py`
  `class MetaPromptGateContract`: `brief_id, fsm_state, gate_mode, enabled, bypassed, bypass_reason, bypass_scope, auto_bypass_eligible`
  `class MetaPromptGateContract cont`: `standby_mode, conceptual_mirror, optimized_meta_prompt, requirements_r_ids, voice_corrections_applied, out_of_scope, ambiguities, recommended_mode`
  `class MetaPromptGateContract cont`: `primary_agent, matched_skills, native_subagent, tools_allowed, intrinsic_protocols, autonomous_slash_equivalence, intent_hash_sha256, ttl_seconds`
  `class MetaPromptGateContract cont`: `classified_track, intent_track, rsi_profile, mission_brief_pointer, recommended_regime, regime_rationale, quota_impact`
  `class IPCPointerReturn`: `status, pointer_uri, sha256, crc32, byte_size, mime_type`
  `class OchiaiDiagnosticPayload`: `_coerce_spectrum_tuple, _coerce_top_candidates, to_compact_json, estimate_token_count`
  `class TwoPhaseCommitPrepare`: `transaction_id, target_path, staging_path, expected_sha256, crc32, timeout_ms, timestamp_utc`
  `class TwoPhaseCommitVerdict`: `transaction_id, verdict, reason, committed_path, execution_time_ms`
  `class MicroUIHUDState`: `session_id, hud_status, active_task, progress_pct, metrics, updated_at`
  `class RootCauseAnalysis`: `blocked_resource_type, resource_identifier, error_message, stack_trace_snippet, zero_mock_violation_prevented`
  `class StagingSnapshot`: `staging_path, modified_files, sha256_tree_hash`
  `class GoalFailureManifest`: `schema_version, manifest_version, timestamp, session_id, milestone_anchor_id, status, root_cause_analysis, staging_snapshot`
  `class GoalFailureManifest cont`: `user_remediation_steps, resume_command`
  `class RoutingIntentContract`: `recommended_mode, is_discovery, read_only, primary_agent, classified_track, intent_track, rsi_profile, recommended_regime`
  `class RoutingIntentContract cont`: `regime_rationale, quota_impact`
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

## 📄 `scripts/vibe_sprint_router.py`
  `class _ASTDepthVisitor`: `generic_visit, __init__`
  `class VibeSprintRouter`: `resolve_intrinsic_vibe_protocols, load_prewarmed_capsule, classify_prompt_intent, build_meta_prompt_envelope, is_gate_exempt, compute_ast_risk_score, evaluate_meta_prompt_gate, generate_env_capsule`
  `class VibeSprintRouter cont`: `normalize_voice_stt_input, generate_inline_micro_spec, is_passive_state_handoff, validate_generated_prompt, format_compact_env_capsule, __init__, format_meta_prompt_markdown, resolve_domain_from_manifest`
  `functions`: `detect_outbound_handoff_intent, detect_active_continuation_handoff, main, make_lazy_getattr, init_nk_facade, reconfigure_streams, is_passive_state_handoff, lint_nk_prompt`
  `functions cont`: `format_meta_prompt_markdown, run_test, is_gate_exempt, normalize_voice_stt_input, format_compact_env_capsule, classify_prompt_intent, build_meta_prompt_envelope, validate_generated_prompt`
  `functions cont`: `resolve_domain_from_manifest, evaluate_meta_prompt_gate, resolve_intrinsic_vibe_protocols, load_prewarmed_capsule, dispatch_router_cli, generate_env_capsule, detect_outbound_handoff_intent_impl, detect_active_continuation_handoff_impl`

## 📄 `scripts/schemas/__init__.py`
  `class TaskDAGNode`: `create, verify_integrity`
  `class ProgressEvent`: `event_id, task_id, step_index, event_type, timestamp, details, pid`
  `class TaskLedger`: `_load_and_verify, __init__, list_tasks, verify_dag, get_roots, get_leaves, add_task`
  `class PIDFileLock`: `release, __init__, acquire`
  `class ProgressLedger`: `__init__, append_event, read_events`
  `functions`: `canonical_json_bytes, sha256_hex, _attach_optional_dag_fields, _ensure_scripts_overlay_paths, __getattr__, __dir__`

## 📄 `scripts/platform_runner.py`
  `functions`: `reconfigure_streams, safe_subprocess_run, main, run_grid_selector_cli, run_cleanup_dev_servers_cli`

### Moduli Secondari
- `scripts/* (14)`: `ast_guard_validator.py, win32_2pc_engine.py, builder_mutation_gate.py, ...`
- `scripts/schemas/* (1)`: `test_grid_contracts.py`
- `scripts/_internal/rsi_convergence_engine/* (9)`: `profiles.py, loop_and_cove.py, ecosystem_verify.py, ...`
- `scripts/_internal/nk_common/* (22)`: `commit_train_store.py, nvme_base_cache.py, nvme_storage_guards.py, ...`
- `scripts/_internal/memory_3tier_engine/* (3)`: `__init__.py, engine_core.py, storage_and_capsule.py`
- `scripts/_internal/win32_2pc_engine/* (14)`: `constants.py, mutex.py, commit_train_orchestrator.py, ...`
- `scripts/_internal/nk_sovereign_mcp/* (5)`: `handlers_exec.py, __init__.py, token_broker.py, ...`
- `scripts/_internal/nk_hook_gate/* (24)`: `orch_tree_state.py, target_classifier.py, __init__.py, ...`
- `scripts/_internal/ast_guard_validator/* (11)`: `signature_collector.py, validator.py, __init__.py, ...`
- `scripts/_internal/vibe_sprint_router/* (8)`: `router_core.py, ast_risk_and_capsule.py, constants_core.py, ...`
- `scripts/_internal/builder_mutation_gate/* (3)`: `audit_mode.py, value_matrix.py, __init__.py`
- `scripts/_internal/dast_sandbox_runner/* (8)`: `sandbox_fs.py, __init__.py, project_profile.py, ...`
- `scripts/_internal/nk_mission_hub/* (3)`: `contracts.py, __init__.py, ledger_and_blackboard.py`
- `scripts/_internal/nk_session_handoff/* (9)`: `handoff_engine.py, session_state.py, registry_core.py, ...`
- `scripts/_internal/tensor_rsi/* (6)`: `materializer.py, __init__.py, oracle_bridge.py, ...`
- `scripts/_internal/healing_snapshot_rollback/* (1)`: `__init__.py`
- `scripts/_internal/nk_session_bootstrap/* (8)`: `preflight.py, bootstrap.py, handoff_verify.py, ...`
- `scripts/_internal/sbfl_pytest_bridge/* (3)`: `__init__.py, bridge_core.py, matrix_engine.py`
- `scripts/_internal/quality_baseline_manager/* (4)`: `ratchet_core.py, __init__.py, benchmark_runner.py, ...`
- `scripts/_internal/external_project_scaffolder/* (1)`: `__init__.py`
- `scripts/_internal/ast_repo_mapper/* (4)`: `generator.py, symbol_extractor.py, ranking_and_slicing.py, ...`
- `scripts/_internal/nk_transcript_tools/* (3)`: `oracle_and_grounding.py, __init__.py, locate_and_compliance.py`
- `scripts/_internal/platform_runner/* (1)`: `__init__.py`
- `scripts/_internal/safe_cleanup_dev_servers/* (1)`: `__init__.py`
- `.agents/workflows/* (1)`: `nk_wave_dispatch.py`
- `scripts/_internal/* (1)`: `__init__.py`
- `tests/* (21)`: `test_g0_fast.py, test_w3c_boundary_fast.py, test_g1_fast.py, ...`
- `tests/stress/* (3)`: `test_g4_stress.py, test_g1_stress.py, test_g5_stress.py`
