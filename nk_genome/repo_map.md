# REPO-MAP (AST Snapshot)

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `compute_fitness, verify_telemetry_chain, emit_gt14_bundle, run_vibe_check, run_convergence_loop, evaluate_canary_holdout, verify_ecosystem, is_converged`
  `class RSIConvergenceEngine cont`: `snapshot_mgr, verify_cli_flags_cove, compute_delta, get_max_iterations, check_hard_gate_regression, append_telemetry_record, compute_files_state_hash, __init__`
  `class RSIConvergenceEngine cont`: `compute_fitness_v2, verify_convergence, run_benchmark_suite`
  `class RSIProfileRegistry`: `get, list_profiles, is_legacy_alias, get_strict`
  `class RSIProfileConfig`: `target_latency_ms, delta_weight, delta_scale, weights, test_weight, name, profile_id`
  `functions`: `reconfigure_streams, main, resolve_facade_workspace_root, init_nk_facade, evaluate_canary_holdout, ensure_canary_holdout_file, register_lazy_hooks, emit_gt14_bundle`
  `functions cont`: `run_rsi_cli, compute_delta, compute_fitness_v2, compute_candidate_sort_key, verify_ste100_compliance, compute_fitness, audit_coverage_report_payload, audit_sast_report_payload`

## 📄 `scripts/deterministic_api_cache.py`
  `class DeterministicApiCache`: `__init__, close, compute_hash, get, set, health_check, clear, get_stats`
  `class FailClosedNamedMutex`: `release, __init__, acquire`
  `functions`: `main, init_nk_facade, open_wal_sqlite_connection, init_api_cache_schema, resolve_cache_db_path, close_wal_connection, ensure_nvme_local_dir, is_cloud_mount_path`
  `functions cont`: `reconfigure_streams, repo_path_hash12`

## 📄 `scripts/schemas/handoff_contracts.py`
  `class ManifestTopologyV1`: `pattern, critic_role, worker_role`
  `class ManifestPentadPathsV1`: `concept_map, structural_tree, implementation_plan, repo_map, modules_dir`
  `class ManifestRSIStateV1`: `iteration, delta_k, fitness_q, status`
  `class ManifestCriticStateV1`: `fsm_state, correction_attempts, last_cold_review_gate`
  `class NKHandoffManifestV1`: `manifest_version, handoff_type, timestamp, source_conversation_id, topology, active_mode, milestone_anchor_id, pentad_paths`
  `class NKHandoffManifestV1 cont`: `rsi_state, critic_state`
  `class StagingEntryV2`: `rel_path, sha256, size_bytes, mtime_ns, ownership`
  `class StagingFileDiffV2`: `_enforce_external_ownership_policy`
  `class PatchNotesHeadV2`: `present_on_disk, rel_path, patch_notes_sha256, first_section_title, first_section_excerpt`
  `class RepoSnapshotV2`: `_validate_snapshot_invariants`
  `class RequirementClauseV2`: `req_id, text, status`
  `class PassiveStandbyPayloadV2`: `handoff_mode, ecosystem_repos, transcript_raw_jsonl_included, ignored_non_nk_dirs`
  `class ActiveContinuationPayloadV2`: `handoff_mode, active_brief_id, target_repo_ids, ecosystem_repos, requirements, staging_diffs, failed_reasoning_included`
  `class NKHandoffEnvelopeV2`: `schema_version, handoff_id, manifest, payload, pii_redacted_count, external_live_calls_prohibited, canonical_bootstrap_cmd, envelope_sha256`
  `class NKHandoffEnvelopeV2 cont`: `version, milestone, conversation_id, steps, steps_tail_window, tokens, actual_tokens, estimated_tokens`
  `class NKHandoffEnvelopeV2 cont`: `turn, turn_phase, handoff_template, standby_mode, baseline_tests, baseline_pass_rate_pct, prompt_lint, state_sha256`
  `class NKHandoffEnvelopeV2 cont`: `staging_state_sha256, dirty_files, project_root, project_dirty_files, stash_patch, unverified_claims, intent_brief_path, intent_brief_sha256`
  `class NKHandoffEnvelopeV2 cont`: `pending_actions, last_summary, last_failed_checks`
  `functions`: `_coerce_list_to_tuple, compute_envelope_sha256, verify_envelope_v2_dict`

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

## 📄 `scripts/nk_compliance_checker.py`
  `class NKComplianceChecker`: `_lookup_rsi_telemetry_score, __init__, audit_transcript`
  `functions`: `main, init_nk_facade, make_lazy_getattr, find_active_transcript, reconfigure_streams`

### Moduli Secondari
- `scripts/* (31)`: `memory_3tier_engine.py, ast_guard_validator.py, builder_mutation_gate.py, ...`
- `scripts/schemas/* (6)`: `dual_ledgers_models.py, dual_ledgers.py, nk_sovereign_contracts.py, ...`
- `scripts/_internal/rsi_convergence_engine/* (23)`: `profiles.py, benchmark_and_vibe.py, ecosystem_verify.py, ...`
- `scripts/_internal/win32_2pc_engine/* (35)`: `ipc_fallback.py, constants.py, nonce_store.py, ...`
- `scripts/_internal/nk_common/* (62)`: `ledger_lock_io.py, report_signing.py, autonomous_queue.py, ...`
- `scripts/_internal/memory_3tier_engine/* (7)`: `search_bm25_dense.py, engine_core.py, tier1_capsule.py, ...`
- `scripts/_internal/ast_guard_validator/* (30)`: `signature_collector.py, validator_helpers.py, validator.py, ...`
- `scripts/_internal/nk_sovereign_mcp/* (13)`: `handlers_exec.py, git_push_ops.py, broker_proofs.py, ...`
- `scripts/_internal/nk_hook_gate/* (50)`: `orch_tree_state.py, facade_exports.py, command_context.py, ...`
- `scripts/_internal/vibe_sprint_router/* (22)`: `router_core.py, ast_risk_and_capsule.py, transcript_and_cli.py, ...`
- `scripts/_internal/builder_mutation_gate/* (9)`: `audit_mode.py, value_matrix.py, __init__.py, ...`
- `scripts/_internal/auto_heal_pipeline/* (7)`: `models_and_slice.py, runner.py, schemas.py, ...`
- `scripts/_internal/nk_registry_indexer/* (19)`: `manifest_sync.py, cache_and_skills.py, indexer.py, ...`
- `scripts/_internal/tensor_rsi/* (15)`: `ticket_auth.py, active_slot_io.py, rsi_v4_gates.py, ...`
- `scripts/_internal/healing_snapshot_rollback/* (3)`: `models_and_io.py, manager_and_cli.py, __init__.py`
- `scripts/_internal/nk_session_handoff/* (17)`: `lane_isolation.py, session_state.py, cli_t12_helpers.py, ...`
- `scripts/_internal/dast_sandbox_runner/* (20)`: `sandbox_fs.py, fe_shadow.py, constants.py, ...`
- `scripts/_internal/nk_context_sentry/* (6)`: `cli.py, transcript_tail.py, transcript_tail_helpers.py, ...`
- `scripts/_internal/nk_mission_hub/* (7)`: `contracts.py, security_guards.py, __init__.py, ...`
- `scripts/_internal/sbfl_pytest_bridge/* (10)`: `models.py, scoring_helpers.py, matrix_engine.py, ...`
- `scripts/_internal/preflight_health_check/* (8)`: `wal_hygiene.py, cleanup_and_wal.py, checker.py, ...`
- `scripts/_internal/quality_baseline_manager/* (9)`: `cas_guard.py, constants.py, cli.py, ...`
- `scripts/_internal/oracle_evaluator_l3/* (6)`: `models_and_dom.py, gate_validators.py, expectations.py, ...`
- `scripts/_internal/external_project_scaffolder/* (3)`: `scaffolder_cli.py, templates.py, __init__.py`
- `scripts/_internal/ast_repo_mapper/* (11)`: `subgraph_query.py, map_rendering.py, graph_linker.py, ...`
- `scripts/_internal/nk_compliance_checker/* (7)`: `cli.py, holdout_turn_detector.py, transcript_scan.py, ...`
- `scripts/_internal/nk_session_bootstrap/* (15)`: `bootstrap.py, handoff_verify.py, handoff_verify_io.py, ...`
- `scripts/_internal/nk_acs_fastguard/* (10)`: `constants.py, z2_and_l0.py, z2_and_l0_helpers.py, ...`
- `scripts/_internal/nk_transcript_tools/* (8)`: `oracle_and_grounding.py, cli.py, locate_helper.py, ...`
- `scripts/_internal/* (2)`: `platform_runner_cache.py, __init__.py`
- `scripts/_internal/safe_cleanup_dev_servers/* (5)`: `win32_proc.py, cleanup_cli.py, win32_proc_helpers.py, ...`
- `scripts/_internal/platform_runner/* (2)`: `__init__.py, facade_helpers.py`
- `.agents/workflows/* (1)`: `nk_wave_dispatch.py`
- `tests/* (16)`: `test_g0_fast.py, test_g1_fast.py, test_g4_fast.py, ...`
- `tests/stress/* (3)`: `test_g4_stress.py, test_g1_stress.py, test_g5_stress.py`
