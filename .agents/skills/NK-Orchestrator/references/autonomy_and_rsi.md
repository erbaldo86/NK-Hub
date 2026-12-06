# Autonomia Sovrana `S-OMEGA v2.0` e `Tensor-RSI v4` (`v1.0.0-Generation`)

> **Ambito:** `4-Tier`, `TokenBroker`, `nk-sovereign-mcp`, `PAUSED_COMPACT`, `Tensor-RSI v4` (`[RULE-STE100]`).

## 1. Modello `4-Tier` (`tier_classifier.py`)
`scripts/_internal/win32_2pc_engine/tier_classifier.py` (`classify_staging_tier`):
- `TIER_A`: `NK Proget/Locale/`, `NK_EXTERNAL_PROJECTS/`, `docs/`, `nk_docs_and_setup/`, `nk_tracking/{reports,reports_and_briefs,anchor}/`, `PATCH_NOTES.md`.
- `TIER_B`: `scripts/`, `tests/`, `.agents/skills/`, `nk_genome/`, `quality_baseline.json` (`SessionAuthGrantV1`, `6` prove).
- `TIER_C` (`TIER_ALL`): `VERIFIER_ENTRYPOINTS`, `TIER_C_EXACT/BASENAMES/PREFIXES`, `compute_verifier_ast_closure` (`9` prove, canary, rollback).
- `TIER_REDLINE`: `oracle_holdout/`, `tests/holdout/`, `NK Proget/Online/`, `oracle_lock*.json`, `governance_lock.json`, `tensor_rsi_lock.json`, `tests_holdout_lock.json`, `active.json` (`TIER_REDLINE_BLOCKED`).

## 2. `nk-sovereign-mcp` (`9` Tool, `[CRIT-01]`)
- Solo `DOM-01` (`call_mcp_tool`) usa `nk-sovereign-mcp`; foglie: `enable_mcp_tools: false`, `enable_subagent_tools: false`.
- `nk_sovereign_mcp.py` (`python -I -S -B -u`, `governance_lock.json`, `_AntiStagingFinder`, `Win32 Job Object`, `shell=False`, `SovereignMCPReceiptV1` `HMAC-SHA256`).
`1..5`: `nk_preflight_status`, `nk_lane_ops`, `nk_verify_nvme`, `nk_promote_and_refreeze`, `nk_tensor_rsi_step`.
- `6..9`: `nk_session_grant_control`, `nk_queue_and_handoff`, `nk_staging_and_scribe`, `nk_git_push` (`3/min`, `10/h`, no force `main`/`master`/`production`/`release/*`, `NK Proget/Online/`).

## 3. `TokenBroker` (`6/9` Prove) e `PAUSED_COMPACT`
1. `SessionAuthGrantV1` (`session_grant_store.py`, `ttl_sec<=43200`, `max_promotions<=100`, `l0_brief_id`), `l0_gate_<cid>.json` (`HMAC-SHA256`).
2. `1..6`: HMAC, `scope_prefixes`, no redline/`l0_brief_id`, `ACTIVE.json` (`conv_id`, `staging_manifest_sha256`), DAST (`f_holdout==0`), RSI (`g_hard==1`, `q_v2>=100.0`).
3. `7..9` (`TIER_C`): `allowed_tier=="TIER_ALL"`, `broker_eligible`, `3` lock, `PreToolUse` (`hooks.json`), canary (`-I -S`), rollback.
4. `v2-bound:` (`ttl<=60s`) per `win32_2pc_engine.py --broker-promote-stdin`. `autonomous_queue.py`: `PAUSED_COMPACT`, `/compact -> procedi`, `deferred_z2_<conv_id>.json`. Halt: `TIER_REDLINE`, `f_holdout>0`, `branch -D`, `tag -d`, `issue` MCP.

## 4. `Tensor-RSI v4` (`tensor_rsi.py`)
1. `tensor_rsi.py`: `trsi1.<payload>.<hmac>`, `step_seq`, `Win32NamedMutex`, `IMPROVEMENT`, `OPTIMIZATION`, `CONTROL`, `DOC_SPEC`.
2. ACS (`fastguard_<cid>.json`, `Z0..Z3`): `3->1` su `Z1/Z2`, blocca `Z3`.
3. `G_hard_code`/`G_hard_doc`, `cmp_wilson_z`, `epsilon`-Pareto, `strip_l3_persuasive_narrative(bundle)`.
4. `ParetoArchive<=12`, `NoveltyGate`, `CladeBandit` (`K=4`), `ACTIVE.json`, `true_branch>=82.0%`, `tensor_rsi_lock.json`, `CONVERGED_OPTIMAL` (`g_hard==1`, `q_v2==100.0`).
