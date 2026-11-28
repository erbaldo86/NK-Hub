# REPO-MAP (AST Snapshot)

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `snapshot_mgr, run_ab_benchmark, emit_gt14_bundle, is_converged, compute_delta, verify_telemetry_chain, check_hard_gate_regression, append_telemetry_record`
  `class RSIConvergenceEngine cont`: `get_max_iterations, compute_fitness_v2, compute_fitness, run_benchmark_suite, compute_files_state_hash, run_vibe_check, verify_convergence, run_convergence_loop`
  `class RSIConvergenceEngine cont`: `evaluate_canary_holdout, __init__, verify_cli_flags_cove, verify_ecosystem`
  `class RSIProfileConfig`: `empty`
  `class RSIProfileRegistry`: `list_profiles, get_strict, get, is_legacy_alias`
  `functions`: `reconfigure_streams, main, init_nk_facade, resolve_workspace_root, emit_gt14_bundle, run_ab_benchmark, run_rsi_cli, evaluate_canary_holdout`
  `functions cont`: `ensure_canary_holdout_file, register_lazy_hooks, compute_fitness, compute_fitness_v2, compute_delta, verify_ste100_compliance, compute_candidate_sort_key, audit_coverage_report_payload`
  `functions cont`: `audit_sast_report_payload`

## 📄 `scripts/deterministic_api_cache.py`
  `class DeterministicApiCache`: `__init__, close, compute_hash, get, set, health_check, clear, get_stats`
  `functions`: `main, init_nk_facade, close_wal_connection, init_api_cache_schema, open_wal_sqlite_connection, resolve_cache_db_path, is_cloud_mount_path, ensure_nvme_local_dir`
  `functions cont`: `repo_path_hash12`

## 📄 `scripts/memory_3tier_engine.py`
  `class MemoryEpisode`: `empty`
  `class Tier1Item`: `empty`
  `class Tier1DomainState`: `empty`
  `class DenseEmbedder`: `vector_from_text, cosine_similarity`
  `class PureBM25`: `score, __init__, _tokenize`
  `class HybridRRFSearchEngine`: `__init__, search`
  `class Tier1CoreMemory`: `_enforce_budget, get_token_usage, set_item, __init__, get_context_string`
  `class ThreeTierMemoryEngine`: `get_tier2_episodes, recall_hybrid, consolidate_similar_episodes, sync_tier1_capsule, get_tier3_episodes, append_episode, __init__`
  `functions`: `main, init_nk_facade, estimate_tokens, resolve_domain, rotate_circular_backups, win32_atomic_replace, sync_tier1_capsule, consolidate_similar_episodes`

## 📄 `scripts/builder_mutation_gate.py`
  `class MutantOutcome`: `empty`
  `class MutationGateReport`: `empty`
  `class MutantSpec`: `empty`
  `class SharedBaseNVMeWorkerPool`: `__exit__, close, evaluate_mutants, run_mutant, run_baseline, __enter__, _checkout_slot, __init__`
  `functions`: `main, init_nk_facade, atomic_write_json, reconfigure_streams, run_mutation_gate, find_touched_functions, generate_differential_mutants, generate_audit_mutants`
  `functions cont`: `run_full_module_audit, run_multi_module_audit, select_hotspot_functions`

## 📄 `scripts/win32_2pc_engine.py`
  `class TwoPhaseCommitError`: `empty`
  `class Win32LockError`: `empty`
  `class Win32LockTimeoutError`: `empty`
  `class TwoPhaseCommitEngine`: `__init__, commit, abort, prepare, create_ipc_pointer, atomic_write`
  `class BatchJournalV2`: `_prune_orphan_v2_batch_dirs, collect_preimage_entries, recover_crashed_batches, get_journal_root, rollback_from_manifest, cleanup_journal, begin_batch, _write_json_fsync`
  `class Win32NamedMutex`: `__enter__, __init__, release, _get_posix_held_map, __exit__, _cleanup_handle, acquire`
  `class WriteAheadLogManager`: `write_wal, __init__, update_wal_state, recover, get_wal_path, purge_wal`
  `functions`: `main, init_nk_facade, reconfigure_stdio_utf8, is_protected_governance_path, compute_crc32, compute_sha256, win32_atomic_replace, ensure_governance_hmac_key`
  `functions cont`: `verify_governance_token, resolve_governance_hmac_key_path, authorize_governance_override, mint_governance_token, get_mutex_name_for_path, get_repo_batch_mutex_name, promote_staging_to_production, quarantine_staging`
  `functions cont`: `validate_staging_json_files, record_session_anchor_commit, record_governance_override_audit, validate_sandbox_report_not_dry_run`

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
  `class VibeSprintRouter`: `build_meta_prompt_envelope, evaluate_meta_prompt_gate, format_compact_env_capsule, is_gate_exempt, validate_generated_prompt, resolve_intrinsic_vibe_protocols, resolve_domain_from_manifest, load_prewarmed_capsule`
  `class VibeSprintRouter cont`: `format_meta_prompt_markdown, normalize_voice_stt_input, generate_env_capsule, compute_ast_risk_score, generate_inline_micro_spec, is_passive_state_handoff, classify_prompt_intent, __init__`
  `functions`: `detect_outbound_handoff_intent, detect_active_continuation_handoff, main, init_nk_facade, reconfigure_streams, is_passive_state_handoff, lint_nk_prompt, evaluate_meta_prompt_gate`
  `functions cont`: `format_compact_env_capsule, classify_prompt_intent, format_meta_prompt_markdown, normalize_voice_stt_input, resolve_intrinsic_vibe_protocols, build_meta_prompt_envelope, validate_generated_prompt, resolve_domain_from_manifest`
  `functions cont`: `is_gate_exempt, generate_env_capsule, load_prewarmed_capsule, detect_outbound_handoff_intent_impl, detect_active_continuation_handoff_impl, dispatch_router_cli, run_test`

## 📄 `scripts/nk_compliance_checker.py`
  `class NKComplianceChecker`: `audit_transcript, _lookup_rsi_telemetry_score, __init__`
  `functions`: `main, init_nk_facade, find_active_transcript, reconfigure_streams`

### Moduli Secondari
- `scripts/*`: `healing_snapshot_rollback.py, nk_context_sentry.py, sbfl_pytest_bridge.py, dast_sandbox_runner.py, async_heartbeat_signaler.py, auto_heal_pipeline.py, preflight_health_check.py, oracle_evaluator_l3.py`
- `scripts/*`: `nk_registry_indexer.py, external_project_scaffolder.py, nk_session_bootstrap.py, tensor_rsi.py, platform_runner.py, nk_hook_gate.py, quality_baseline_manager.py, ast_guard_validator.py`
- `scripts/*`: `nk_transcript_tools.py, env_capability_probe.py, safe_cleanup_dev_servers.py, ast_repo_mapper.py, nk_session_handoff.py, nk_acs_fastguard.py, __init__.py, test_grid_selector.py`
- `scripts/*`: `test_grid_gardener.py`
- `scripts/schemas/*`: `dual_ledgers_models.py, dual_ledgers.py, handoff_contracts.py, nk_catalog_contracts.py, __init__.py, test_grid_contracts.py`
- `scripts/_internal/rsi_convergence_engine/*`: `profiles.py, ecosystem_verify.py, benchmark_and_vibe.py, lane_audit_helpers.py, engine.py, report_sanitizers.py, constants.py, loop_and_cove.py`
- `scripts/_internal/rsi_convergence_engine/*`: `gt14_probes.py, vibe_report_helpers.py, eco_audits.py, sast_scanner.py, sast_scanner_helpers.py, eco_audits_helpers.py, ecosystem_gates_ext.py, ecosystem_gates_helpers.py`
- `scripts/_internal/rsi_convergence_engine/*`: `canary_holdout.py, __init__.py`
- `scripts/_internal/memory_3tier_engine/*`: `search_bm25_dense.py, engine_core.py, models.py, sqlite_store.py, tier1_capsule.py, cli.py, __init__.py`
- `scripts/_internal/nk_common/*`: `commit_train_crypto.py, commit_train_store.py, ledger_lock_io.py, lane_leases.py, repo_snapshot_cache.py, nvme_storage_guards.py, lane_registry.py, isolated_test_runner.py`
- `scripts/_internal/nk_common/*`: `parallel_cli_ops.py, worker_budget.py, isolated_test_env.py, preflight_conflict_predictor.py, nvme_base_cache.py, lane_registry_io.py, dag_wave_scheduler.py, pytest_parallel.py`
- `scripts/_internal/nk_common/*`: `pytest_shard_timings.py, ledger_runtime.py, commit_train_contracts.py, win32_mutex.py, nvme_mirror_helpers.py, io.py, staging_manifest.py, facade_boot.py`
- `scripts/_internal/nk_common/*`: `paths.py, api_cache_helpers.py, epistemic_firewall_patterns.py, lane_paths.py, prompt_linter_core.py, wal_scope.py, epistemic_firewall_wire.py, oracle_lock.py`
- `scripts/_internal/nk_common/*`: `lane_lease_probe.py, thresholds.py, catalog_loader.py, catalog_routing.py, ast_exports.py, transcript_guards.py, transcript_io.py, grid_tia_audit.py`
- `scripts/_internal/nk_common/*`: `grid_tia.py, gt14_envelope.py, epistemic_firewall_rules.py, diff_coverage.py, tas_ssot_io.py, catalog.py, win32_atomic_replace.py, prompt_linter_rules.py`
- `scripts/_internal/nk_common/*`: `__init__.py`
- `scripts/_internal/builder_mutation_gate/*`: `audit_mode.py, value_matrix.py, __init__.py, mutant_gen.py, runner.py, target_prep.py, report_builders.py, hotspot_audit.py`
- `scripts/_internal/builder_mutation_gate/*`: `operators.py`
- `scripts/_internal/auto_heal_pipeline/*`: `models_and_slice.py, runner.py, schemas.py, diagnose_helper.py, rsi_bridge_helpers.py, cli.py, __init__.py`
- `scripts/_internal/vibe_sprint_router/*`: `ast_risk_and_capsule.py, transcript_and_cli.py, router_core.py, write_intent.py, intent_track_classifier.py, intent_classifier.py, cli_handlers.py, prompt_linter.py`
- `scripts/_internal/vibe_sprint_router/*`: `envelope_builder.py, stt_normalize.py, routing_helpers.py, constants_core.py, stt_helpers.py, domain_matcher.py, intent_builders.py, envelope_renderers.py`
- `scripts/_internal/vibe_sprint_router/*`: `constants_stt.py, write_intent_rules.py, keywords_core.py, __init__.py`
- `scripts/_internal/win32_2pc_engine/*`: `constants.py, nonce_store.py, mutex.py, commit_train_queue.py, journal_multi.py, lock_refreeze.py, engine.py, commit_train_orchestrator.py`
- `scripts/_internal/win32_2pc_engine/*`: `wal.py, journal.py, io_and_paths.py, delta_regate.py, sublane_consolidator.py, tensor_session_guard.py, delta_regate_helpers.py, post_commit_consolidator.py`
- `scripts/_internal/win32_2pc_engine/*`: `sublane_io.py, tensor_session_helpers.py, guards_ratchet.py, promoter.py, promoter_helpers.py, governance_auth.py, staging_guards.py, occ_and_ast_gate.py`
- `scripts/_internal/win32_2pc_engine/*`: `guards_sandbox.py, __init__.py`
- `scripts/_internal/tensor_rsi/*`: `schemas.py, ticket_auth.py, policy_tensor.py, oracle_bridge.py, co_executor.py, gate_mapper.py, step_handlers.py, pareto_gate.py`
- `scripts/_internal/tensor_rsi/*`: `active_slot_io.py, cold_warm_bandit.py, materializer.py, config_loader.py, helper_ops.py, __init__.py`
- `scripts/_internal/healing_snapshot_rollback/*`: `models_and_io.py, manager_and_cli.py, __init__.py`
- `scripts/_internal/sbfl_pytest_bridge`: `models.py, scoring_helpers.py, bridge_core.py, matrix_engine.py, pass_tracer.py, frame_extractor.py, runner_and_cli.py, plugin_template.py, __init__.py`
