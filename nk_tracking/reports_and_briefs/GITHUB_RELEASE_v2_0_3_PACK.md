# GitHub UI Metadata & Release `v2.0.3` Copy-Paste Pack

> Ready-to-paste fields for `github.com/erbaldo86/NK-Hub` repository settings and Release **`v2.0.3`** (`NK-HUB-2.0.3-Hardening-And-Opt-Tail` + `NK-HUB-CI-FIX-R8`, HEAD `fe9bf9d`, Dec 21, 2026).

---

## 1. Repository `About` Description (`159` / `160` chars)

```text
Guardrails enforced by code for Google Antigravity 2.0: L0 routing, isolated lanes, -I -S security hooks, Win32 2PC, clean-room /validate, 1,208 passing tests.
```

## 2. GitHub Topics (`12` lowercase hyphenated tags)

```text
google-antigravity
ai-coding-assistant
agentic-workflow
code-verification
guardrails
python
static-analysis
sarif
security-hooks
developer-tools
mcp
open-source
```

## 3. Release Metadata

* **Tag:** `v2.0.3`
* **Target commit:** release commit containing the unified showcase promotion (`ADR-0057`, rebased on `fe9bf9d`)
* **Title:** `NK Hub v2.0.3 — Hardening, Opt-Tail & Clean-Room Showcase`
* **Website / Homepage (optional):** `https://github.com/erbaldo86/NK-Hub#readme`
* **Optional Asset to Attach:** `NK_Hub_OneClick_Package_v2.0.3.zip`

Build command (run from `NK_Hub/`):

```bash
python -B -u scripts/nk_session_handoff.py --root . --build-release-zip ./NK_Hub_OneClick_Package_v2.0.3.zip --json
```

*(Note: verify SHA-256 checksum of the ZIP before uploading to GitHub Releases. The root and setup READMEs link exclusively to `https://github.com/erbaldo86/NK-Hub/releases/latest` — zero raw branch ZIP URLs.)*

## 4. Release Notes Markdown (Copy-Paste Body)

```markdown
## NK Hub `v2.0.3` — Hardening, Opt-Tail & Clean-Room Showcase

> **Milestone:** `NK-HUB-2.0.3-Hardening-And-Opt-Tail` (+ `NK-HUB-CI-FIX-R8`) · **Core ABI:** `1.0.0-Generation` · **ADRs:** `ADR-0001..ADR-0057`

### Highlights

* **Optional Tail Hardening (`O1..O9`, `ADR-0051`, `ADR-0056`):**
  * Split `write_gate_targets.py` out of `write_gate.py` (`793 -> 531` LOC, `0` import cycles, `36/36` symbols re-exported).
  * Added defensive `acs_spike_match` fallback in `tensor_rsi/schemas.py` (`O3`), `git config -e/--edit` blocking (`O6`), `DOM-06` validator artifact indexing (`O7`), bounded alias-graph hops in `ast_alias_guard.py`, and direct-stem priority (`max_tests=8`) in `value_matrix.py` (`O9`).
* **Cross-OS & CI Parity (`ADR-0052..ADR-0055`, `NK-HUB-CI-FIX-R8`):**
  * Fixed POSIX `EX-06` fallback parity in `test_opt_tail_o8_write_gate_targets_and_git_val_flag_mutants` (`tmp_path/.local/share`).
  * Restored low-overhead cold-start LPT sharding (`801 -> 88` CLI targets) and calibrated `ubuntu-latest` CI coverage budget to `<= 110.0s` for Azure `eastus` variance (local NVMe ratchet remains `<= 60.0s`, Windows CI `<= 120.0s`).
* **AppSec & Boundary Hardening (`ADR-0045`, `ADR-0051`):**
  * Split `opengrep_runner.py` and `npm_audit_runner.py` out of `appsec_engine.py` (`923 -> 709` LOC), cleanly validating `12/12` `opengrep v2.2.0` rules with `SEMGREP_SEND_METRICS=off`.
  * Hardened `NK_Cabina v3.0` opt-in boundary controls (`_CABINA_DATA_EXTS` allowlist, NTFS hardlink/junction checks, `1-shot/epoch` L0 nudge).
* **Unified Showcase & Governance Docs:**
  * Split root showcase into dedicated English (`README.md`) and Italian (`README.it.md`) documents with dark/light SVG visuals, Diátaxis navigation, zero 404 binary links, and synced `nk_docs_and_setup/` mirrors.

### Verified Metrics (HEAD `fe9bf9d`, Dec 21, 2026)

| Check | Result | Budget / Floor |
| :--- | :--- | :--- |
| **Grid-7 Suite (`Schema v4.3`)** | **`1,208/1,208 PASS`** (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) | `0` failed, `0` skipped |
| **Contracts & Test Files** | **`98/98`** (`C-001..C-098`) · `57` target files (`62` `.py` under `tests/`) | `100%` parity |
| **Statement / True-Branch / Combined Coverage** | **`92.63%`** / **`86.72%`** / **`90.91%`** | QBM floors `>= 92.46%` / `>= 86.22%` / `>= 90.64%` |
| **Local NVMe Full-Grid + Coverage** | **`41.06s`** | `<= 60.0s` |
| **CI Single-Run Budgets (`ci.yml`)** | `ubuntu-latest <= 110.0s` · `windows-latest <= 120.0s` | Single-run `--coverage` |
| **Scripts Inventory** | **`24` indexed** (`229` `.py` in `scripts/`, `0` Tarjan cycles) | Facades `<= 600` LOC, `_internal/` `800` warn / `1,200` hard |
| **`monkeypatch_density`** | **`0.4332`** recorded baseline | `<= 0.45` |
| **ADR Chain** | **`ADR-0001..ADR-0057`** (`57` ADRs) | `adr_engine.py --verify --check-invariants` |

### Install or Upgrade

```bash
git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
cd NK_Hub
# Windows: .\nk_docs_and_setup\install.ps1
# Linux/macOS: bash ./nk_docs_and_setup/install.sh
```

Or download **`NK_Hub_OneClick_Package_v2.0.3.zip`** attached below, extract it into your `<workspace>/` folder, and run the installer for your OS.

### Verify Your Install

```bash
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```
```

## 5. Social Preview Image Guidance (`1280x640`)

1. Open `docs/assets/hero-dark.svg` in Chromium, Figma, Inkscape, or Illustrator.
2. Export as a crisp PNG at **`1280 x 640 px`** (2:1 aspect ratio, `< 1 MB`, keep key text inside a `64 px` safe margin).
3. In GitHub: **Settings → General → Social preview → Edit → Upload an image...**
4. Optionally check contrast at thumbnail width (`~600 px`) so the headline and NK Hub badge stay legible on X/LinkedIn/Discord cards.
