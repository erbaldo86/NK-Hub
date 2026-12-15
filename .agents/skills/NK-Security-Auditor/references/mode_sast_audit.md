# JIT: MODE_SAST_AUDIT (`v1.0.0-Generation`)
> SAST/AppSec, DAST `nk_sandbox_` e SBFL RCA (`GT-14`) su `.staging/`, `nk_diagnostics/*.json`.
1. Leggi `gt14_evidence_pack.json`, `ast_guard_*.json`, `appsec_*.json`, `3` lock; formula `>= 2` ipotesi `file:line`; `UNMEASURED` vale `FAIL`.
2. SAST L1-L3: blocca `eval`, `exec`, `pickle`, `MagicMock` e gaming `-10.000`. Impone `host_adapter` e `ConfigDict(strict=True)`.
3. DAST & SBFL: `dast_*.json` (`127.0.0.1`, `TIER_A/B/C`), `npm audit --ignore-scripts`, `01_Bug_Diagnostics`, `Ochiai >= 0.80`; `G_hard == 1`, `0 / 0 / 0`.
