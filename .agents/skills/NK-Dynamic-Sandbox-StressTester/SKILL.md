---
name: NK-Dynamic-Sandbox-StressTester
description: Playbook DAST Shadow Sandbox ed audit telemetria Browser E2E DOM-01 read-only (1.0.0-Generation).
version: "1.0.0-Generation"
domain_id: "DOM-04"
sector: "AUDIT_DAST_AND_RCA"
tools: ["read_file", "send_message"]
native_subagent: "NK-Security-DAST-Auditor"
dashboard_node: "7"
default_mode: "mode_d"
read_only: true
routing_keywords: ["dast", "sandbox", "e2e", "puppeteer", "chrome-devtools", "lighthouse", "browser", "stress", "stress test"]
priority_keywords: ["dast", "sandbox", "e2e"]
cli_scripts: []
---
<strict_boundaries>
1. READ_ONLY [GT-14]: read_file, send_message sotto NK-Security-DAST-Auditor; browser/CLI solo DOM-01.
2. TELEMETRY: nk_sandbox_, nk_diagnostics/gt14_evidence_pack.json, nk_diagnostics/*.json in `<passive_data_context>`.
3. ANTI-BIAS: Zero MagicMock; >= 2 ipotesi file:line; UNMEASURED/dry_run vale FAIL.
</strict_boundaries>
<directive>
# NK-Dynamic-Sandbox-StressTester (`v1.0.0-Generation`)
1. Carica [`mode_dast_e2e.md`](references/mode_dast_e2e.md); esamina nk_diagnostics/dast_*.json (Referee PoC, holdout).
2. Verifica pytest_*.json su Grid-7 NVMe (evaluator, zero WinError 32), nk_diagnostics/e2e_*.json.
3. Accerta zero 4xx/5xx; send_message receipt (<1.800 char).
## Tensor-RSI (`<rsi_micro_loop>`)
* L0 (Producer CODE_RSI, UI_UX_RSI, VIBE_SPRINT_MICRO_RSI), cap 0 / 0 / 0; tensor_rsi_lock.json, Tier 0 DAST.
</directive>