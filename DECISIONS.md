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

