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
  `class MutationGateReport`: `touched_functions, passed, elapsed_sec, message, outcomes, min_kill_rate, baseline_passed, status`
  `class MutationGateReport cont`: `budget_exhausted, report_signature, mutants_timed_out, mutants_crashed, mutants_killed, mutants_total, kill_rate, target_file`
  `class MutationGateReport cont`: `mutants_survived`
  `class MutantOutcome`: `function_name, mutant_id, exit_code, duration_sec, timed_out, crashed, line_number, operator`
  `class MutantOutcome cont`: `killed`
  `class MutantSpec`: `rel_path, line_number, original_snippet, mutant_id, function_name, mutated_source, operator, mutated_snippet`
  `class SharedBaseNVMeWorkerPool`: `run_baseline, run_mutant, close, evaluate_mutants, __init__`
  `functions`: `main, init_nk_facade, atomic_write_json, reconfigure_streams, run_mutation_gate, generate_audit_mutants, find_touched_functions, generate_differential_mutants`
  `functions cont`: `run_multi_module_audit, run_full_module_audit, select_hotspot_functions`

## 📄 `scripts/win32_2pc_engine.py`
  `class TwoPhaseCommitError`: `empty`
  `class Win32LockTimeoutError`: `empty`
  `class Win32LockError`: `empty`
  `class TwoPhaseCommitEngine`: `atomic_write, commit, create_ipc_pointer, prepare, abort, __init__`
  `class BatchJournalV2`: `get_journal_root, begin_batch, rollback_from_manifest, cleanup_journal, collect_preimage_entries, recover_crashed_batches`
  `class Win32NamedMutex`: `__init__, _get_posix_held_map, acquire, release, __enter__, __exit__, _cleanup_handle`
  `class WriteAheadLogManager`: `update_wal_state, purge_wal, recover, __init__, get_wal_path, write_wal`
  `functions`: `main, has_commit_train_store, init_nk_facade, no_dup_pairs_hook, reconfigure_stdio_utf8, is_protected_governance_path, compute_sha256, compute_crc32`
  `functions cont`: `win32_atomic_replace, resolve_governance_hmac_key_path, authorize_governance_override, mint_governance_token, verify_governance_token, ensure_governance_hmac_key, get_mutex_name_for_path, get_repo_batch_mutex_name`
  `functions cont`: `promote_staging_to_production, quarantine_staging, record_session_anchor_commit, validate_staging_json_files, record_governance_override_audit, validate_sandbox_report_not_dry_run`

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

## 📄 `scripts/healing_snapshot_rollback.py`
  `class SnapshotBundle`: `empty`
  `class FitnessVerdict`: `REGRESSION, PASSED, IMPROVED, REFACTOR_EQUIVALENT, NEUTRAL`
  `class FileSnapshot`: `empty`
  `class FitnessReport`: `empty`
  `class HealingSnapshotManager`: `cleanup_snapshot, evaluate_fitness, cleanup, create_snapshot, rollback, __init__`
  `functions`: `main, init_nk_facade, atomic_write_text, atomic_write_bytes, reconfigure_streams`

### Moduli Secondari
- `scripts/* (27)`: `vibe_sprint_router.py, nk_context_sentry.py, nk_hook_gate.py, ...`
- `scripts/schemas/* (7)`: `dual_ledgers_models.py, handoff_contracts.py, dual_ledgers.py, ...`
- `scripts/_internal/rsi_convergence_engine/* (22)`: `profiles.py, benchmark_and_vibe.py, ecosystem_verify.py, ...`
- `scripts/_internal/memory_3tier_engine/* (7)`: `search_bm25_dense.py, engine_core.py, tier1_capsule.py, ...`
- `scripts/_internal/nk_common/* (60)`: `ledger_lock_io.py, report_signing.py, session_grant_store.py, ...`
- `scripts/_internal/nk_sovereign_mcp/* (7)`: `handlers_exec.py, token_broker.py, broker_proofs.py, ...`
- `scripts/_internal/vibe_sprint_router/* (21)`: `router_core.py, ast_risk_and_capsule.py, transcript_and_cli.py, ...`
- `scripts/_internal/builder_mutation_gate/* (9)`: `audit_mode.py, value_matrix.py, __init__.py, ...`
- `scripts/_internal/win32_2pc_engine/* (32)`: `constants.py, nonce_store.py, mutex.py, ...`
- `scripts/_internal/auto_heal_pipeline/* (7)`: `models_and_slice.py, runner.py, schemas.py, ...`
- `scripts/_internal/tensor_rsi/* (14)`: `schemas.py, ticket_auth.py, oracle_bridge.py, ...`
- `scripts/_internal/sbfl_pytest_bridge/* (10)`: `models.py, scoring_helpers.py, matrix_engine.py, ...`
- `scripts/_internal/ast_guard_validator/* (29)`: `sast_checker.py, validator.py, quality_diff_rules.py, ...`
- `scripts/_internal/nk_registry_indexer/* (19)`: `manifest_sync.py, cache_and_skills.py, indexer.py, ...`
- `scripts/_internal/healing_snapshot_rollback/* (3)`: `models_and_io.py, manager_and_cli.py, __init__.py`
- `scripts/_internal/nk_session_handoff/* (15)`: `lane_isolation.py, anchor_store.py, handoff_engine.py, ...`
- `scripts/_internal/dast_sandbox_runner/* (18)`: `sandbox_fs.py, fe_shadow.py, constants.py, ...`
- `scripts/_internal/nk_context_sentry/* (6)`: `cli.py, transcript_tail.py, transcript_tail_helpers.py, ...`
- `scripts/_internal/ast_repo_mapper/* (11)`: `map_rendering.py, generator.py, symbol_extractor.py, ...`
- `scripts/_internal/preflight_health_check/* (7)`: `wal_hygiene.py, cleanup_and_wal.py, checker.py, ...`
- `scripts/_internal/quality_baseline_manager/* (9)`: `cas_guard.py, constants.py, cli.py, ...`
- `scripts/_internal/oracle_evaluator_l3/* (6)`: `models_and_dom.py, gate_validators.py, expectations.py, ...`
- `scripts/_internal/external_project_scaffolder/* (3)`: `scaffolder_cli.py, templates.py, __init__.py`
- `scripts/_internal/nk_hook_gate/* (34)`: `command_context.py, target_classifier.py, json_io.py, ...`
- `scripts/_internal/nk_session_bootstrap/* (15)`: `bootstrap.py, resilience_tail.py, handoff_verify.py, ...`
- `scripts/_internal/nk_compliance_checker/* (7)`: `cli.py, holdout_turn_detector.py, transcript_scan.py, ...`
- `scripts/_internal/nk_acs_fastguard/* (8)`: `constants.py, z2_and_l0.py, l0_exempt_rules.py, ...`
- `scripts/_internal/nk_transcript_tools/* (8)`: `oracle_and_grounding.py, cli.py, locate_helper.py, ...`
- `scripts/_internal/* (2)`: `platform_runner_cache.py, __init__.py`
- `scripts/_internal/safe_cleanup_dev_servers/* (4)`: `win32_proc.py, cleanup_cli.py, cleanup_reporting.py, ...`
- `tests/* (16)`: `test_g0_fast.py, test_g1_fast.py, test_g4_fast.py, ...`
- `tests/stress/* (3)`: `test_g4_stress.py, test_g1_stress.py, test_g5_stress.py`
