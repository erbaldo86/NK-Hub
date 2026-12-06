# REPO-MAP (AST Snapshot)

## 📄 `scripts/ast_guard_validator.py`
  `class ValidationReport`: `post_symbol_count, is_valid, pre_symbol_count, metrics, violations`
  `class FunctionSignatureSnapshot`: `posonly_args, annotations, kwarg, parent_class, kw_defaults_count, pos_args, is_async, vararg`
  `class FunctionSignatureSnapshot cont`: `kwonly_with_defaults, name, defaults_count, return_annotation, kwonly_args`
  `class GuardViolation`: `column, message, violation_type, severity, symbol_name, diff_context, line_number`
  `class ViolationType`: `SAST_VIOLATION, UNAUTHORIZED_DELETION, UNDEFINED_NAME, SYNTAX_ERROR, TYPE_MISMATCH, MALFORMED_IMPORT, SIGNATURE_MUTATION`
  `class QualityDiffViolation`: `symbol_name, rule_id, line_number, message, file_path, severity`
  `class QualityDiffReport`: `files_checked, violations, passed, high_count, medium_count, low_count, delta_cc_by_file`
  `class SASTConstructChecker`: `__init__, visit_FunctionDef, visit_Attribute, visit_ImportFrom, visit_Constant, visit_ClassDef, visit_AsyncFunctionDef, visit_Compare`
  `class SASTConstructChecker cont`: `visit_Assign, visit_AugAssign, visit_Import, visit_AnnAssign, visit_Name, visit_Delete, visit_Lambda, visit_Subscript`
  `class SASTConstructChecker cont`: `visit_Call, visit_NamedExpr, visit_BinOp, visit_JoinedStr`
  `class ScopeIntegrityChecker`: `visit_For, visit_AsyncWith, visit_AsyncFunctionDef, visit_Match, visit_Import, visit_SetComp, visit_Assign, visit_NamedExpr`
  `class ScopeIntegrityChecker cont`: `visit_Nonlocal, __init__, visit_GeneratorExp, visit_ExceptHandler, visit_Module, visit_ListComp, visit_FunctionDef, visit_Name`
  `class ScopeIntegrityChecker cont`: `visit_If, visit_AsyncFor, visit_AugAssign, visit_Delete, visit_ImportFrom, visit_Global, visit_DictComp, visit_Lambda`
  `class ScopeIntegrityChecker cont`: `visit_TypeAlias, visit_kv, visit_With, visit_AnnAssign, visit_ClassDef`
  `class SignatureCollector`: `visit_Import, visit_AsyncFor, visit_With, visit_ClassDef, visit_For, visit_FunctionDef, visit_ImportFrom, visit_ExceptHandler`
  `class SignatureCollector cont`: `visit_TypeAlias, visit_AsyncWith, __init__, visit_AsyncFunctionDef, visit_Assign, visit_AnnAssign`
  `class ASTGuardValidator`: `check_sast_constructs, validate_code_edit, validate_pydantic_catalog_records, __init__`
  `functions`: `main, init_nk_facade, make_lazy_getattr, resolve_facade_workspace_root, collect_cli_raw_targets_with_lane, format_compact_violation, expand_py_files_from_targets, resolve_staging_dir`
  `functions cont`: `check_python_quality_diff, compute_file_delta_cc, check_allowed_files, validate_pydantic_catalog_records, scan_frontend_directory, scan_frontend_code`

## 📄 `scripts/rsi_convergence_engine.py`
  `class RSIConvergenceEngine`: `run_vibe_check, compute_fitness, snapshot_mgr, check_hard_gate_regression, run_convergence_loop, compute_files_state_hash, run_benchmark_suite, verify_ecosystem`
  `class RSIConvergenceEngine cont`: `emit_gt14_bundle, append_telemetry_record, compute_fitness_v2, __init__, get_max_iterations, verify_convergence, verify_telemetry_chain, evaluate_canary_holdout`
  `class RSIConvergenceEngine cont`: `verify_cli_flags_cove, compute_delta, is_converged`
  `class RSIProfileConfig`: `weights, profile_id, name, target_latency_ms, delta_scale, test_weight, delta_weight`
  `class RSIProfileRegistry`: `get_strict, is_legacy_alias, get, list_profiles`
  `functions`: `reconfigure_streams, main, init_nk_facade, resolve_facade_workspace_root, ensure_canary_holdout_file, evaluate_canary_holdout, register_lazy_hooks, emit_gt14_bundle`
  `functions cont`: `run_rsi_cli, compute_fitness, compute_candidate_sort_key, compute_fitness_v2, verify_ste100_compliance, compute_delta, audit_coverage_report_payload, audit_sast_report_payload`

## 📄 `scripts/deterministic_api_cache.py`
  `class DeterministicApiCache`: `__init__, close, compute_hash, get, set, health_check, clear, get_stats`
  `class FailClosedNamedMutex`: `__init__, acquire, release`
  `functions`: `main, init_nk_facade, init_api_cache_schema, open_wal_sqlite_connection, resolve_cache_db_path, close_wal_connection, is_cloud_mount_path, ensure_nvme_local_dir`
  `functions cont`: `reconfigure_streams, repo_path_hash12`

## 📄 `scripts/memory_3tier_engine.py`
  `class Tier1Item`: `value, estimated_tokens, key, priority`
  `class MemoryEpisode`: `timestamp, content, domain, metadata, vector, episode_id, tags, title`
  `class Tier1DomainState`: `domain, items, total_tokens`
  `class HybridRRFSearchEngine`: `__init__, search`
  `class PureBM25`: `score, _tokenize, __init__`
  `class DenseEmbedder`: `cosine_similarity, vector_from_text`
  `class Tier1CoreMemory`: `get_context_string, set_item, _enforce_budget, __init__, get_token_usage`
  `class ThreeTierMemoryEngine`: `__init__, close, sync_tier1_capsule, append_episode, get_tier3_episodes, consolidate_similar_episodes, get_tier2_episodes, recall_hybrid`
  `functions`: `main, make_lazy_getattr, init_nk_facade, estimate_tokens, win32_atomic_replace, rotate_circular_backups, resolve_domain, sync_tier1_capsule`
  `functions cont`: `consolidate_similar_episodes`

## 📄 `scripts/healing_snapshot_rollback.py`
  `class SnapshotBundle`: `created_at_epoch, snapshot_id, files, temp_backup_dir`
  `class FitnessVerdict`: `REGRESSION, PASSED, REFACTOR_EQUIVALENT, NEUTRAL, IMPROVED`
  `class FitnessReport`: `prev_passed, prev_failed, reason, verdict, current_passed, current_failed, exit_code`
  `class FileSnapshot`: `sha256_hash, content_b64, relative_path, content, exists_before, absolute_path`
  `class HealingSnapshotManager`: `cleanup, create_snapshot, cleanup_snapshot, rollback, __init__, evaluate_fitness`
  `functions`: `main, make_lazy_getattr, init_nk_facade, atomic_write_bytes, atomic_write_text, reconfigure_streams`

### Moduli Secondari
- `scripts/schemas/* (8)`: `handoff_contracts.py, nk_ipc_contracts.py, dual_ledgers_models.py, ...`
- `scripts/* (29)`: `builder_mutation_gate.py, win32_2pc_engine.py, vibe_sprint_router.py, ...`
- `scripts/_internal/rsi_convergence_engine/* (23)`: `profiles.py, benchmark_and_vibe.py, ecosystem_verify.py, ...`
- `scripts/_internal/nk_common/* (62)`: `ledger_lock_io.py, report_signing.py, autonomous_queue.py, ...`
- `scripts/_internal/memory_3tier_engine/* (7)`: `search_bm25_dense.py, engine_core.py, tier1_capsule.py, ...`
- `scripts/_internal/nk_sovereign_mcp/* (13)`: `handlers_exec.py, git_push_ops.py, broker_proofs.py, ...`
- `scripts/_internal/nk_hook_gate/* (50)`: `orch_tree_state.py, facade_exports.py, command_context.py, ...`
- `scripts/_internal/vibe_sprint_router/* (22)`: `router_core.py, ast_risk_and_capsule.py, transcript_and_cli.py, ...`
- `scripts/_internal/builder_mutation_gate/* (9)`: `audit_mode.py, value_matrix.py, __init__.py, ...`
- `scripts/_internal/win32_2pc_engine/* (35)`: `constants.py, nonce_store.py, mutex.py, ...`
- `scripts/_internal/auto_heal_pipeline/* (7)`: `models_and_slice.py, runner.py, schemas.py, ...`
- `scripts/_internal/ast_guard_validator/* (30)`: `sast_checker.py, quality_diff_rules.py, validator.py, ...`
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
- `scripts/_internal/ast_repo_mapper/* (11)`: `map_rendering.py, subgraph_query.py, generator.py, ...`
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
