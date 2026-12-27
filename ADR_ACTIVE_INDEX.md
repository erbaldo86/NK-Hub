# `NK_Hub` — Active ADR Index (`O(1)` Lookup)

Read-optimized index derived from append-only [DECISIONS.md](DECISIONS.md) (`137,280` B, SHA-256 `c5e6019c2b73`, `epoch8=10b9c880`, `chain_valid=true`). Covers all **`69` ADRs** (**`19` active** enforcing **`326` live invariants**; **`50` superseded**). NEVER edit/truncate `DECISIONS.md`; append only via `scripts/adr_engine.py --append`.

## Active ADRs (`19` entries · `326` live invariants)

| ID | Date | Inv | `sha8` | Decision Summary |
| :--- | :---: | :---: | :---: | :--- |
| `ADR-0002` | 2026-12-11 | 0 | `cca6a039` | Unified Local NTFS Workspace Migration (C:\Antigravity) with DR and RSI Certification |
| `ADR-0003` | 2026-12-11 | 0 | `890fa51e` | Permanent 4-Stratum TEMP Isolation, Bounded O(1) WAL Hygiene and Periodic Self-Healing… |
| `ADR-0004` | 2026-12-12 | 0 | `70ba78de` | Clean-Room Audit Remediation, Scope-5 Hardening & Zero-Staging Parity |
| `ADR-0006` | 2026-12-12 | 0 | `8e0d4de6` | Unified NK Hub Release Branding and Backward-Compatible ABI |
| `ADR-0007` | 2026-12-12 | 2 | `8dc56fb3` | WS-1 Off-Repo EX-06 Governance Seal (gov-seal-v1), Pure SHA-256 Manifest (gov-manifest… |
| `ADR-0009` | 2026-12-12 | 1 | `3b1e1288` | WS-3 Work-Conserving Budgeted TEMP GC, Streaming Min-Heap & Adaptive Stamp (--preflight… |
| `ADR-0010` | 2026-12-12 | 2 | `d713a9cf` | WS-4 TCB Hardening (Verified Source Loader, No-Bytecode), Holdout AST Anti-Weakening &… |
| `ADR-0015` | 2026-12-12 | 2 | `f600b6c6` | Unified External App Polyglot Layout (python, fullstack, node-ts), Windows Package-Mana… |
| `ADR-0020` | 2026-12-13 | 1 | `012eefba` | AppSec Doctor, Intake Traceability and Blind Panel Promises |
| `ADR-0024` | 2026-12-14 | 0 | `b9314ce9` | Audit Remediation Waves R3..R5, Honest QBM v4.2 and Grid G2 Rebalance |
| `ADR-0025` | 2026-12-14 | 0 | `b7008877` | Full Ecosystem Audit Cleanup, Fail-Closed Parity and Grid-7 Coverage Hardening |
| `ADR-0040` | 2026-12-18 | 0 | `6e962015` | Cabina v3.0 Spin-Off Hook Boundary, L0 Isolation and Extended Temp/Session GC |
| `ADR-0057` | 2026-12-21 | 12 | `9979f68f` | GitHub Showcase v2.0.3 Architecture, Diataxis Bilingual Split, Dark/Light SVG Assets an… |
| `ADR-0064` | 2026-12-24 | 65 | `195860fc` | NK-CodeShape-v3.1 Single-Envelope Policy, Monotonic Baseline Ratchet & Legacy LOC Conso… |
| `ADR-0065` | 2026-12-25 | 11 | `08c5993b` | PLAN-034 Residual & Phase 2 Hub Governance Alignment (--audit-golfing, HTTP .patch, Pre… |
| `ADR-0066` | 2026-12-26 | 119 | `fb1c1bca` | Wave 4A: 4-Layer Logical DAG, Zero Cross-Package SCCs & <=750L/42KB Envelope Split |
| `ADR-0067` | 2026-12-26 | 93 | `d8912c17` | Wave 4A Completeness Amendment: Full 186/186 Upward 4-Layer DAG Enforcements |
| `ADR-0068` | 2026-12-27 | 12 | `8132b94e` | Wave G0+G1: NK-CodeShape-v3.1 Governance Propagation & Hardening |
| `ADR-0069` | 2026-12-27 | 6 | `10b9c880` | Wave H1: NK_Hub SSOT Foundation (Multi-Layout CodeShape, Pre-Commit, Hardening & NO-GO) |

## Superseded ADRs (`50` entries · preserved in hash chain)

| ID | Replaced By | `sha8` | Historical Scope |
| :--- | :---: | :---: | :--- |
| `ADR-0001` | `ADR-0064` | `b1fe935a` | NK_Hub v10.0-Sovereign-Lean Dual-Track ADR and RSI… |
| `ADR-0005` | `ADR-0013` | `b1b38fd8` | Hybrid Certification Architecture Layer-1 Lean Kern… |
| `ADR-0008` | `ADR-0061` | `c33f65f0` | WS-2 External SaaS & Polyglot E2E Support (TIER_C C… |
| `ADR-0011` | `ADR-0061` | `4fe33930` | WS-5 Hook Latency <80ms, Stop Superset, 3-Lane FAST… |
| `ADR-0012` | `ADR-0061` | `9932c1dd` | WS-6 Fail-Honest Polyglot AppSec, Browser Loopback… |
| `ADR-0013` | `ADR-0041` | `45e061d1` | WS-7 Anti-Goodhart AST Guard, Blind Verifier Panel… |
| `ADR-0014` | `ADR-0041` | `c2a7276b` | WS-8 Architectural De-Debt (host_adapter Wiring, _b… |
| `ADR-0016` | `ADR-0061` | `541245d4` | Permanent Anti-Bias LLM Routines (DEAD_NEW_CODE, Sc… |
| `ADR-0017` | `ADR-0041` | `5da66597` | Official Unified NK Hub Release (NK-HUB-1.0.0, Core… |
| `ADR-0018` | `ADR-0061` | `ed4bf4c3` | Vibe Coding 1.1.0 Foundation: Tri-State Alignment… |
| `ADR-0019` | `ADR-0061` | `31e18647` | Vibe Coding 1.1.0 Monotonic Polyglot Intake Compile… |
| `ADR-0021` | `ADR-0050` | `54dd5b95` | Zero-Friction Onboarding, Exact STT nkab Alias and… |
| `ADR-0022` | `ADR-0064` | `b2bdb10f` | Bounded O(1) Cold Bootstrap, Dry-Run Temp GC and Li… |
| `ADR-0023` | `ADR-0061` | `e415f72a` | Sub-80ms Hook Fast-Paths, Lazy write_gate and O(dir… |
| `ADR-0026` | `ADR-0041` | `fd8399c7` | Cross-OS CI Portability (Ubuntu/Windows, Python 3.1… |
| `ADR-0027` | `ADR-0041` | `c0708505` | CI Round-2 Linux/Windows Parity, POSIX Flock 2PC Mu… |
| `ADR-0028` | `ADR-0041` | `480c014f` | CI Round-3 Ambient XDG_DATA_HOME Isolation, LF Tail… |
| `ADR-0029` | `ADR-0041` | `36d8a7a6` | CI Round-4 NTFS Clock-Skew Guard, Watchdog Timer St… |
| `ADR-0030` | `ADR-0041` | `9c14a44e` | CI Round-5 Ubuntu psutil Isolation, Deterministic P… |
| `ADR-0031` | `ADR-0041` | `d5aead17` | CI Round-6 Facade Order Precedence, psutil KeyError… |
| `ADR-0032` | `ADR-0041` | `b5bdd967` | Windows CI Defender-Safe 7th-Attempt Retry in Sessi… |
| `ADR-0033` | `ADR-0041` | `4b7ce928` | CI Round 8 Wall-Time Optimization: Parallel Coverag… |
| `ADR-0034` | `ADR-0041` | `2420e52b` | CI Round 9 Windows Fast-Guard Asyncio Preload in te… |
| `ADR-0035` | `ADR-0041` | `0fb1ab8f` | CI Round 10 Windows Step 20 Throughput & G6 Transcr… |
| `ADR-0036` | `ADR-0041` | `a7650559` | CI Round 11 Windows 8.3 Temp Path Canonicalization… |
| `ADR-0037` | `ADR-0041` | `2efd2766` | CI Round 12 Windows Coverage Throughput & Monkeypat… |
| `ADR-0038` | `ADR-0041` | `63944301` | CI Round 13 Windows Tier-1 Fast Gate Junction and R… |
| `ADR-0039` | `ADR-0041` | `47977c31` | CI Round 14 Windows Step 22 QBM Coverage Duration A… |
| `ADR-0041` | `ADR-0064` | `f1b5e470` | Wave 2 MADR-Lite ADR Consolidation, _internal 1200… |
| `ADR-0042` | `ADR-0064` | `efc670e7` | Wave 3 Night-Shift Queue, Anti-Fork-Bomb Guardrails… |
| `ADR-0043` | `ADR-0064` | `8b7a2bbd` | Wave 4 NK Janitor, Memory Consolidation, Single-Run… |
| `ADR-0044` | `ADR-0060` | `84b3dc17` | External Forensic Remediation (Waves R1-R5): RO Sec… |
| `ADR-0045` | `ADR-0060` | `f58f5ccb` | Cabina Bidirectional L0 Contract, Passive PreInvoca… |
| `ADR-0046` | `ADR-0049` | `b0a1e2b1` | NK-Verify / TAS v7 Clean-Room Post-Write Validator… |
| `ADR-0047` | `ADR-0050` | `fa4c09c5` | Write-Lite Phase 2: External Locale FAST_LOCAL Thre… |
| `ADR-0048` | `ADR-0061` | `39cb5cbf` | Cabina Forensic Remediation, Hook Gate Modular Spli… |
| `ADR-0049` | `ADR-0061` | `0fe898d9` | Hardened NK-Verify Clean-Room Engine, Sandbox Allow… |
| `ADR-0050` | `ADR-0060` | `859eb71b` | Fail-Closed Write-Lite Phase 2 Routing, Allowlist S… |
| `ADR-0051` | `ADR-0064` | `d3a0d855` | Residual Hook-Gate, Canary, Handoff Hardening & App… |
| `ADR-0052` | `ADR-0061` | `bdabe68d` | Cross-OS POSIX Path Safety, Flag Parsing Normalizat… |
| `ADR-0053` | `ADR-0060` | `d7ab5ae8` | Cold-Start LPT Sharding for Large Fast Suites, Sing… |
| `ADR-0054` | `ADR-0060` | `e9c71d2d` | Restore Low-Overhead Cold-Start LPT Sharding to Pre… |
| `ADR-0055` | `ADR-0060` | `cfd28014` | Calibrate Ubuntu CI Read-Only Coverage Duration Cei… |
| `ADR-0056` | `ADR-0061` | `9423336d` | Optional Tail Hardening (O3/O6/O7/O9) & write_gate_… |
| `ADR-0058` | `ADR-0060` | `f985169f` | Mirror LICENSE and docs in NVMe Base Cache, Apply N… |
| `ADR-0059` | `ADR-0060` | `eb978b9e` | Portable Control-Plane Autopilot v2.2 Thin TCB Runn… |
| `ADR-0060` | `ADR-0063` | `a7d66bbf` | NK-LeanCore v5.1 Governance Simplification, Diff-Co… |
| `ADR-0061` | `ADR-0064` | `bbfe477a` | NK-LeanCore v5.1 Deep Governance Diet (Retire MCP… |
| `ADR-0062` | `ADR-0063` | `320e3909` | Autopilot v2.3 Punto 3: Plane 1 Runner, Capsule Gat… |
| `ADR-0063` | `ADR-0064` | `81fdf4a0` | Triad Decoupling: Sovereign worker-fence/v1 and Aut… |
