# Architectural Decision Records (NK_Hub)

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
