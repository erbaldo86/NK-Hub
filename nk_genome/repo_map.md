# REPO-MAP (AST Snapshot)

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `compute_fitness_v2, run_benchmark_suite, evaluate_canary_holdout, compute_files_state_hash, get_max_iterations, snapshot_mgr, check_hard_gate_regression, compute_delta`
  `class RSIConvergenceEngine cont`: `verify_cli_flags_cove, append_telemetry_record, verify_telemetry_chain, __init__, run_vibe_check, verify_convergence, emit_gt14_bundle, verify_ecosystem`
  `class RSIConvergenceEngine cont`: `run_ab_benchmark, run_convergence_loop, compute_fitness, is_converged`
  `class RSIProfileConfig`: `empty`
  `class RSIProfileRegistry`: `get, is_legacy_alias, get_strict, list_profiles`
  `functions`: `reconfigure_streams, main, init_nk_facade, resolve_workspace_root, run_rsi_cli, emit_gt14_bundle, run_ab_benchmark, ensure_canary_holdout_file`
  `functions cont`: `evaluate_canary_holdout, register_lazy_hooks, compute_delta, compute_candidate_sort_key, compute_fitness, verify_ste100_compliance, compute_fitness_v2, audit_coverage_report_payload`
  `functions cont`: `audit_sast_report_payload`

## 📄 `scripts/deterministic_api_cache.py`
  `class DeterministicApiCache`: `__init__, close, compute_hash, get, set, health_check, clear, get_stats`
  `functions`: `main, init_nk_facade, open_wal_sqlite_connection, init_api_cache_schema, close_wal_connection, resolve_cache_db_path, ensure_nvme_local_dir, is_cloud_mount_path`
  `functions cont`: `reconfigure_streams, repo_path_hash12`

## 📄 `scripts/memory_3tier_engine.py`
  `class Tier1Item`: `empty`
  `class Tier1DomainState`: `empty`
  `class MemoryEpisode`: `empty`
  `class PureBM25`: `__init__, _tokenize, score`
  `class HybridRRFSearchEngine`: `search, __init__`
  `class DenseEmbedder`: `cosine_similarity, vector_from_text`
  `class Tier1CoreMemory`: `_enforce_budget, get_token_usage, __init__, get_context_string, set_item`
  `class ThreeTierMemoryEngine`: `consolidate_similar_episodes, get_tier2_episodes, append_episode, __init__, get_tier3_episodes, close, recall_hybrid, sync_tier1_capsule`
  `functions`: `main, init_nk_facade, win32_atomic_replace, rotate_circular_backups, resolve_domain, estimate_tokens, consolidate_similar_episodes, sync_tier1_capsule`

## 📄 `scripts/builder_mutation_gate.py`
  `class MutantOutcome`: `empty`
  `class MutationGateReport`: `empty`
  `class MutantSpec`: `empty`
  `class SharedBaseNVMeWorkerPool`: `run_baseline, __init__, run_mutant, evaluate_mutants, close`
  `functions`: `main, init_nk_facade, atomic_write_json, reconfigure_streams, run_mutation_gate, find_touched_functions, generate_differential_mutants, generate_audit_mutants`
  `functions cont`: `run_multi_module_audit, run_full_module_audit, select_hotspot_functions`

## 📄 `scripts/win32_2pc_engine.py`
  `class Win32LockTimeoutError`: `empty`
  `class Win32LockError`: `empty`
  `class TwoPhaseCommitError`: `empty`
  `class TwoPhaseCommitEngine`: `__init__, prepare, atomic_write, create_ipc_pointer, commit, abort`
  `class BatchJournalV2`: `cleanup_journal, recover_crashed_batches, collect_preimage_entries, rollback_from_manifest, get_journal_root, begin_batch`
  `class Win32NamedMutex`: `__enter__, release, acquire, __init__, __exit__, _cleanup_handle, _get_posix_held_map`
  `class WriteAheadLogManager`: `update_wal_state, get_wal_path, write_wal, recover, purge_wal, __init__`
  `functions`: `main, has_commit_train_store, init_nk_facade, no_dup_pairs_hook, reconfigure_stdio_utf8, compute_crc32, compute_sha256, is_protected_governance_path`
  `functions cont`: `win32_atomic_replace, ensure_governance_hmac_key, verify_governance_token, resolve_governance_hmac_key_path, mint_governance_token, authorize_governance_override, get_repo_batch_mutex_name, get_mutex_name_for_path`
  `functions cont`: `promote_staging_to_production, quarantine_staging, record_governance_override_audit, validate_staging_json_files, record_session_anchor_commit, validate_sandbox_report_not_dry_run`

## 📄 `scripts/schemas/nk_ipc_contracts.py`
  `class MetaPromptGateContract`: `empty`
  `class IPCPointerReturn`: `empty`
  `class OchiaiDiagnosticPayload`: `_coerce_spectrum_tuple, _coerce_top_candidates, to_compact_json, estimate_token_count`
  `class TwoPhaseCommitPrepare`: `empty`
  `class TwoPhaseCommitVerdict`: `empty`
  `class MicroUIHUDState`: `empty`
  `class RootCauseAnalysis`: `empty`
  `class StagingSnapshot`: `empty`
  `class GoalFailureManifest`: `empty`
  `class RoutingIntentContract`: `empty`
  `class RSIDefectVector`: `effective_totals`
  `class RSIIterationRecord`: `_validate_defects, to_hash_payload`
  `class RSISessionReport`: `_validate_history`

## 📄 `scripts/vibe_sprint_router.py`
  `class _ASTDepthVisitor`: `generic_visit, __init__`
  `class VibeSprintRouter`: `resolve_intrinsic_vibe_protocols, normalize_voice_stt_input, format_meta_prompt_markdown, validate_generated_prompt, compute_ast_risk_score, format_compact_env_capsule, load_prewarmed_capsule, is_passive_state_handoff`
  `class VibeSprintRouter cont`: `generate_env_capsule, classify_prompt_intent, evaluate_meta_prompt_gate, generate_inline_micro_spec, resolve_domain_from_manifest, is_gate_exempt, __init__, build_meta_prompt_envelope`
  `functions`: `detect_outbound_handoff_intent, detect_active_continuation_handoff, main, init_nk_facade, reconfigure_streams, is_passive_state_handoff, lint_nk_prompt, normalize_voice_stt_input`
  `functions cont`: `load_prewarmed_capsule, format_compact_env_capsule, resolve_domain_from_manifest, resolve_intrinsic_vibe_protocols, classify_prompt_intent, evaluate_meta_prompt_gate, generate_env_capsule, is_gate_exempt`
  `functions cont`: `build_meta_prompt_envelope, format_meta_prompt_markdown, validate_generated_prompt, detect_outbound_handoff_intent_impl, detect_active_continuation_handoff_impl, dispatch_router_cli, run_test`

## 📄 `scripts/nk_compliance_checker.py`
  `class NKComplianceChecker`: `_lookup_rsi_telemetry_score, __init__, audit_transcript`
  `functions`: `main, init_nk_facade, find_active_transcript, reconfigure_streams`

### Moduli Secondari
- `scripts/*`: `healing_snapshot_rollback.py, nk_context_sentry.py, nk_hook_gate.py, sbfl_pytest_bridge.py, async_heartbeat_signaler.py, dast_sandbox_runner.py, nk_sovereign_mcp.py, preflight_health_check.py`
- `scripts/*`: `auto_heal_pipeline.py, nk_registry_indexer.py, oracle_evaluator_l3.py, external_project_scaffolder.py, nk_session_bootstrap.py, tensor_rsi.py, platform_runner.py, nk_transcript_tools.py`
- `scripts/*`: `ast_guard_validator.py, quality_baseline_manager.py, env_capability_probe.py, safe_cleanup_dev_servers.py, ast_repo_mapper.py, nk_session_handoff.py, nk_acs_fastguard.py, __init__.py`
- `scripts/*`: `test_grid_selector.py, test_grid_gardener.py`
- `scripts/schemas/*`: `dual_ledgers_models.py, handoff_contracts.py, dual_ledgers.py, nk_catalog_contracts.py, nk_sovereign_contracts.py, __init__.py, test_grid_contracts.py`
- `scripts/_internal/rsi_convergence_engine/*`: `profiles.py, benchmark_and_vibe.py, ecosystem_verify.py, lane_audit_helpers.py, engine.py, constants.py, report_sanitizers.py, gt14_probes.py`
- `scripts/_internal/rsi_convergence_engine/*`: `report_sanitizers_dast.py, vibe_report_helpers.py, loop_and_cove.py, probe_cache_helpers.py, sast_scanner.py, eco_audits.py, sast_scanner_helpers.py, eco_audits_helpers.py`
- `scripts/_internal/rsi_convergence_engine/*`: `ecosystem_gates_ext.py, gt14_probe_runners.py, ecosystem_gates_helpers.py, canary_holdout.py, cli.py, __init__.py`
- `scripts/_internal/memory_3tier_engine/*`: `search_bm25_dense.py, engine_core.py, sqlite_store.py, models.py, tier1_capsule.py, cli.py, __init__.py`
- `scripts/_internal/nk_common/*`: `ledger_lock_io.py, report_signing.py, session_grant_store.py, commit_train_store.py, autonomous_queue.py, command_ledger.py, evidence_cache.py, commit_train_crypto.py`
- `scripts/_internal/nk_common/*`: `repo_snapshot_cache.py, lane_leases.py, nvme_storage_guards.py, preflight_conflict_predictor.py, lane_registry.py, isolated_test_runner.py, parallel_cli_ops.py, oracle_lock.py`
- `scripts/_internal/nk_common/*`: `nvme_base_cache.py, worker_budget.py, lane_registry_io.py, isolated_test_env.py, dag_wave_scheduler.py, pytest_parallel.py, pytest_shard_timings.py, ledger_runtime.py`
- `scripts/_internal/nk_common/*`: `commit_train_contracts.py, win32_mutex.py, nvme_mirror_helpers.py, io.py, win32_atomic_replace.py, session_grant_validation.py, chain_anchor.py, commit_train_io.py`
- `scripts/_internal/nk_common/*`: `staging_manifest.py, paths.py, facade_boot.py, transcript_guards.py, api_cache_helpers.py, shell_utils.py, lane_paths.py, wal_scope.py`
- `scripts/_internal/nk_common/*`: `lane_lease_probe.py, catalog_loader.py, thresholds.py, epistemic_firewall_wire.py, epistemic_firewall_patterns.py, prompt_linter_core.py, catalog_routing.py, ast_exports.py`
- `scripts/_internal/nk_common/*`: `grid_tia_audit.py, grid_tia.py, transcript_io.py, gt14_envelope.py, diff_coverage.py, tas_ssot_io.py, epistemic_firewall_rules.py, catalog.py`
- `scripts/_internal/nk_common/*`: `prompt_linter_rules.py, __init__.py`
- `scripts/_internal/nk_sovereign_mcp/*`: `handlers_exec.py, token_broker.py, broker_proofs.py, handlers_core.py, win32_job.py, handlers_schema.py, __init__.py`
- `scripts/_internal/vibe_sprint_router/*`: `router_core.py, ast_risk_and_capsule.py, transcript_and_cli.py, cli_handlers.py, write_intent.py, intent_track_classifier.py, intent_classifier.py, routing_helpers.py`
- `scripts/_internal/vibe_sprint_router/*`: `prompt_linter.py, envelope_builder.py, stt_normalize.py, stt_helpers.py, intent_builders.py, constants_core.py, domain_matcher.py, envelope_renderers.py`
- `scripts/_internal/vibe_sprint_router/*`: `constants_stt.py, domain_matcher_helpers.py, write_intent_rules.py, keywords_core.py, __init__.py`
- `scripts/_internal/builder_mutation_gate/*`: `audit_mode.py, value_matrix.py, __init__.py, mutant_gen.py, target_prep.py, runner.py, report_builders.py, hotspot_audit.py`
- `scripts/_internal/builder_mutation_gate/*`: `operators.py`
- `scripts/_internal/auto_heal_pipeline/*`: `models_and_slice.py, runner.py, schemas.py, diagnose_helper.py, rsi_bridge_helpers.py, cli.py, __init__.py`
- `scripts/_internal/tensor_rsi/*`: `schemas.py, ticket_auth.py, policy_tensor.py, oracle_bridge.py, gate_mapper.py, co_executor.py, step_handlers.py, pareto_gate.py`
- `scripts/_internal/tensor_rsi/*`: `active_slot_io.py, cold_warm_bandit.py, materializer.py, config_loader.py, helper_ops.py, __init__.py`
- `scripts/_internal/sbfl_pytest_bridge/*`: `models.py, scoring_helpers.py, matrix_engine.py, bridge_core.py, pass_tracer.py, coverage_matrix.py, frame_extractor.py, runner_and_cli.py`
- `scripts/_internal/sbfl_pytest_bridge/*`: `plugin_template.py, __init__.py`
