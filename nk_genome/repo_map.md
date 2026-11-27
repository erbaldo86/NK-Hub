# REPO-MAP (AST Snapshot)

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `verify_telemetry_chain, run_ab_benchmark, append_telemetry_record, compute_files_state_hash, run_benchmark_suite, run_convergence_loop, compute_fitness, evaluate_canary_holdout`
  `class RSIConvergenceEngine cont`: `verify_ecosystem, verify_cli_flags_cove, snapshot_mgr, __init__, get_max_iterations, check_hard_gate_regression, is_converged, emit_gt14_bundle`
  `class RSIConvergenceEngine cont`: `compute_delta, run_vibe_check, compute_fitness_v2, verify_convergence`
  `class RSIProfileConfig`: `empty`
  `class RSIProfileRegistry`: `get, list_profiles, get_strict, is_legacy_alias`
  `functions`: `reconfigure_streams, main, init_nk_facade, resolve_workspace_root, run_rsi_cli, run_ab_benchmark, emit_gt14_bundle, evaluate_canary_holdout`
  `functions cont`: `ensure_canary_holdout_file, register_lazy_hooks, compute_candidate_sort_key, compute_fitness, verify_ste100_compliance, compute_delta, compute_fitness_v2, audit_sast_report_payload`
  `functions cont`: `audit_coverage_report_payload`

## 📄 `scripts/deterministic_api_cache.py`
  `class DeterministicApiCache`: `__init__, close, compute_hash, get, set, health_check, clear, get_stats`
  `functions`: `_resolve_scoped_db_path, _unregister_atexit_close, main, ensure_nvme_local_dir, is_cloud_mount_path, repo_path_hash12`

## 📄 `scripts/memory_3tier_engine.py`
  `class Tier1Item`: `empty`
  `class Tier1DomainState`: `empty`
  `class MemoryEpisode`: `empty`
  `class HybridRRFSearchEngine`: `__init__, search`
  `class PureBM25`: `__init__, score, _tokenize`
  `class DenseEmbedder`: `vector_from_text, cosine_similarity`
  `class Tier1CoreMemory`: `get_token_usage, set_item, __init__, _enforce_budget, get_context_string`
  `class ThreeTierMemoryEngine`: `consolidate_similar_episodes, sync_tier1_capsule, append_episode, get_tier2_episodes, recall_hybrid, __init__, get_tier3_episodes`
  `functions`: `main, init_nk_facade, resolve_domain, win32_atomic_replace, rotate_circular_backups, estimate_tokens, consolidate_similar_episodes, sync_tier1_capsule`

## 📄 `scripts/builder_mutation_gate.py`
  `class MutationGateReport`: `empty`
  `class MutantOutcome`: `empty`
  `class MutantSpec`: `empty`
  `class SharedBaseNVMeWorkerPool`: `_checkout_slot, __exit__, run_baseline, evaluate_mutants, close, run_mutant, __enter__, __init__`
  `functions`: `main, init_nk_facade, atomic_write_json, reconfigure_streams, run_mutation_gate, generate_differential_mutants, find_touched_functions, generate_audit_mutants`
  `functions cont`: `run_multi_module_audit, run_full_module_audit, select_hotspot_functions`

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

## 📄 `scripts/schemas/dual_ledgers_models.py`
  `class TaskDAGNode`: `create, verify_integrity`
  `class ProgressEvent`: `empty`
  `functions`: `canonical_json_bytes, sha256_hex, _attach_optional_dag_fields`

### Moduli Secondari
- `scripts/*`: `win32_2pc_engine.py, vibe_sprint_router.py, healing_snapshot_rollback.py, nk_context_sentry.py, nk_compliance_checker.py, sbfl_pytest_bridge.py, dast_sandbox_runner.py, async_heartbeat_signaler.py`
- `scripts/*`: `nk_registry_indexer.py, preflight_health_check.py, auto_heal_pipeline.py, oracle_evaluator_l3.py, external_project_scaffolder.py, nk_session_bootstrap.py, tensor_rsi.py, platform_runner.py`
- `scripts/*`: `nk_hook_gate.py, ast_guard_validator.py, quality_baseline_manager.py, nk_transcript_tools.py, env_capability_probe.py, safe_cleanup_dev_servers.py, ast_repo_mapper.py, nk_session_handoff.py`
- `scripts/*`: `nk_acs_fastguard.py, __init__.py, test_grid_selector.py, test_grid_gardener.py`
- `scripts/schemas/*`: `dual_ledgers.py, handoff_contracts.py, nk_catalog_contracts.py, __init__.py, test_grid_contracts.py`
- `scripts/_internal/rsi_convergence_engine/*`: `profiles.py, benchmark_and_vibe.py, ecosystem_verify.py, lane_audit_helpers.py, engine.py, loop_and_cove.py, report_sanitizers.py, constants.py`
- `scripts/_internal/rsi_convergence_engine/*`: `gt14_probes.py, vibe_report_helpers.py, sast_scanner.py, eco_audits.py, ecosystem_gates_ext.py, canary_holdout.py, __init__.py`
- `scripts/_internal/memory_3tier_engine/*`: `search_bm25_dense.py, engine_core.py, sqlite_store.py, models.py, tier1_capsule.py, cli.py, __init__.py`
- `scripts/_internal/nk_common/*`: `commit_train_store.py, ledger_lock_io.py, nvme_storage_guards.py, repo_snapshot_cache.py, lane_registry.py, dag_wave_scheduler.py, parallel_cli_ops.py, preflight_conflict_predictor.py`
- `scripts/_internal/nk_common/*`: `isolated_test_runner.py, nvme_base_cache.py, lane_leases.py, pytest_parallel.py, worker_budget.py, ledger_runtime.py, commit_train_contracts.py, parallel_contracts.py`
- `scripts/_internal/nk_common/*`: `win32_mutex.py, nvme_mirror_helpers.py, io.py, staging_manifest.py, paths.py, facade_boot.py, oracle_lock.py, wal_scope.py`
- `scripts/_internal/nk_common/*`: `lane_paths.py, lane_lease_probe.py, epistemic_firewall_patterns.py, prompt_linter_core.py, epistemic_firewall_wire.py, catalog_loader.py, thresholds.py, catalog_routing.py`
- `scripts/_internal/nk_common/*`: `transcript_guards.py, ast_exports.py, transcript_io.py, grid_tia.py, gt14_envelope.py, epistemic_firewall_rules.py, tas_ssot_io.py, catalog.py`
- `scripts/_internal/nk_common/*`: `prompt_linter_rules.py, diff_coverage.py, __init__.py`
- `scripts/_internal/builder_mutation_gate/*`: `audit_mode.py, __init__.py, value_matrix.py, report_builders.py, runner.py, mutant_gen.py, target_prep.py, hotspot_audit.py`
- `scripts/_internal/builder_mutation_gate/*`: `operators.py`
- `scripts/_internal/vibe_sprint_router/*`: `ast_risk_and_capsule.py, transcript_and_cli.py, router_core.py, cli_handlers.py, write_intent.py, intent_track_classifier.py, intent_classifier.py, prompt_linter.py`
- `scripts/_internal/vibe_sprint_router/*`: `envelope_builder.py, stt_normalize.py, routing_helpers.py, stt_helpers.py, constants_core.py, domain_matcher.py, intent_builders.py, envelope_renderers.py`
- `scripts/_internal/vibe_sprint_router/*`: `constants_stt.py, write_intent_rules.py, keywords_core.py, __init__.py`
- `scripts/_internal/win32_2pc_engine/*`: `constants.py, nonce_store.py, mutex.py, commit_train_queue.py, journal_multi.py, lock_refreeze.py, commit_train_orchestrator.py, engine.py`
- `scripts/_internal/win32_2pc_engine/*`: `wal.py, journal.py, io_and_paths.py, post_commit_consolidator.py, tensor_session_guard.py, sublane_consolidator.py, delta_regate.py, guards_ratchet.py`
- `scripts/_internal/win32_2pc_engine/*`: `promoter.py, promoter_helpers.py, staging_guards.py, governance_auth.py, occ_and_ast_gate.py, guards_sandbox.py, __init__.py`
- `scripts/_internal/tensor_rsi/*`: `schemas.py, ticket_auth.py, policy_tensor.py, oracle_bridge.py, co_executor.py, gate_mapper.py, step_handlers.py, active_slot_io.py`
- `scripts/_internal/tensor_rsi/*`: `cold_warm_bandit.py, pareto_gate.py, materializer.py, helper_ops.py, config_loader.py, __init__.py`
- `scripts/_internal/oracle_evaluator_l3/*`: `models_and_dom.py, gate_validators.py, expectations.py, evaluator_core.py, cli.py, __init__.py`
- `scripts/_internal/healing_snapshot_rollback/*`: `models_and_io.py, manager_and_cli.py, __init__.py`
- `scripts/_internal/auto_heal_pipeline`: `models_and_slice.py, runner.py, schemas.py, diagnose_helper.py, rsi_bridge_helpers.py, cli.py, __init__.py`
- `scripts/_internal/sbfl_pytest_bridge`: `models.py, scoring_helpers.py, bridge_core.py, matrix_engine.py, pass_tracer.py, runner_and_cli.py, frame_extractor.py, plugin_template.py, __init__.py`
